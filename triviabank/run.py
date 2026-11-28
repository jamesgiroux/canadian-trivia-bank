"""Fill the places in a batch, resuming from its records and try counts."""

import json
import time
from collections import Counter
from urllib.error import HTTPError

from . import bank, check, draft, llm, opentdb

FALLBACK = "+general"


def allocate(categories, size, other):
    places = {cid: 2 if cat["core"] else 0 for cid, cat in categories.items()}
    minimum = sum(places.values())
    if size < minimum or size < 1:
        raise ValueError(f"batch size must be at least {max(minimum, 1)}")
    passed = Counter(r["category"] for r in other if r["status"] == "passed")
    added = sorted((cid for cid in places if not categories[cid]["core"]), key=lambda c: passed[c])
    if size > minimum and not added and "general" not in categories:
        raise ValueError("category general is missing for the remaining places")
    for i in range(size - minimum):
        places[added[i % len(added)] if added else "general"] += 1
    return places


def try_counts(path, records, cats, other, size=None):
    sidecar = path.with_suffix(".tries.json")
    if sidecar.exists():
        counts = json.loads(sidecar.read_text(encoding="utf-8"))
    else:
        places = allocate(cats, 60 if size is None else size, other)
        counts = {cat: [0] * n for cat, n in places.items()}
    saved = Counter()
    ordinals = Counter()
    for r in records:
        key = FALLBACK if r.get("fill_gap") else r["category"]
        saved[key] += 1
        ordinals[key] = max(ordinals[key], r.get("try_number", 0))
    if saved[FALLBACK] and FALLBACK not in counts:
        regular = sum(r["status"] == "passed" and not r.get("fill_gap") for r in records)
        counts[FALLBACK] = [0] * max(1, sum(map(len, counts.values())) - regular)
    for key, n in saved.items():
        # A crash can leave the record on disk one replacement ahead of the counter.
        slots = counts.setdefault(key, [])
        if slots:
            slots[-1] += max(0, max(ordinals[key], n) - sum(slots))
    return counts


def checked(record):
    problems = bank.validate(record)
    if problems:
        return {**record, "status": "dropped",
                "note": record.get("note", "") + " | invalid: " + "; ".join(problems)}
    return check.check(record, llm.chat)


def is_outage(exc):
    """True for a connection problem. False when one question or page is the cause."""
    if isinstance(exc, HTTPError):
        return exc.code in (408, 429) or exc.code >= 500
    return isinstance(exc, OSError)


def record_ids(rows):
    return {value for row in rows for value in (row["id"], row.get("original_id")) if value}


def run(path, size, log):
    with bank.locked_batch(path, blocking=False) as rows:
        fill(path, rows, size, log)


def fill(path, rows, size, log):
    cats = bank.categories()
    other = [r for p, r in bank.all_records(path.parent) if p != path]
    counts = try_counts(path, rows, cats, other, size)
    places = {c: len(slots) for c, slots in counts.items() if c != FALLBACK}
    target = sum(places.values())
    if size is not None and size != target:
        raise ValueError(f"batch {path.stem} already has {target} planned places")
    size = target

    def save_counts():
        bank.atomic_write(path.with_suffix(".tries.json"), json.dumps(counts) + "\n")

    save_counts()
    if not path.exists():
        bank.write_batch(path, rows)
    passed = Counter(r["category"] for r in rows if r["status"] == "passed")
    seen = record_ids(other + rows)
    used = {r["note"].split("generated from ", 1)[1].split()[0]
            for r in other + rows if "generated from https://" in r.get("note", "")}
    used.update(r["topic"] for r in other + rows if r.get("topic"))
    token = None
    tick = time.monotonic()

    def save(r):
        nonlocal tick
        now = time.monotonic()
        r["seconds"] = r.get("seconds", 0) + now - tick
        tick = now
        bank.write_batch(path, rows)

    strikes = Counter()  # drafting and checking count apart: each can fail alone

    def retry(kind, operation, failed):
        """Run `operation`. An outage stops the batch, and one bad question does not.

        `failed(exc)` gives the result when the question itself is the cause. Five
        of those in a row also stop the batch, because then the tool is the cause.
        """
        for attempt in range(1, 6):
            try:
                result = operation()
                strikes[kind] = 0
                return result
            except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
                log(f"Attempt {attempt} failed: {exc}")
                # llm.chat has already tried a bad reply three times.
                if attempt < 5 and not isinstance(exc, llm.BadReply):
                    continue
                strikes[kind] += 1
                if is_outage(exc) or strikes[kind] == 5:
                    if rows:
                        save(rows[-1])
                    raise RuntimeError(f"{path.stem}: stopped after repeated errors: {exc}") from exc
                return failed(exc)

    def finish(i):
        r = retry("check", lambda: checked(rows[i]), lambda exc: {
            **rows[i], "status": "dropped", "note": f"{rows[i]['note']} | check failed: {exc}"})
        rows[i] = r
        save(r)
        if r["status"] == "passed":
            passed[r["category"]] += 1
        log(f"{r['status']} {r['category']}: {r['question']}")

    for i, r in enumerate(rows):
        if r["status"] == "draft" and passed.total() < size:
            finish(i)

    def next_record(cat, attempt):
        nonlocal token
        cid = cat["id"]
        decade = draft.choose_decade(cat, other + rows)
        ids = cat.get("opentdb")
        if ids and attempt % 2 == 0:
            if token is None:
                token = opentdb.new_token()
            items = opentdb.fetch(ids[(attempt // 2) % len(ids)], 1, token)
            if items:
                original = bank.make_id(items[0]["question"])
                if original not in seen:
                    r = draft.refine(items[0], cid, llm.chat, decade=decade)
                    return {**r, "original_id": original}
            return None
        return next(draft.generate(cid, 1, used, llm.chat, decade=decade), None)

    def append_new(r):
        # Different batch names have different run locks but share the ID namespace.
        with bank.file_lock(path.parent / ".ids.lock"):
            others = (row for p, row in bank.all_records(path.parent) if p != path)
            seen.update(record_ids(others))
            ids = record_ids([r])
            if ids & seen:
                return False
            rows.append(r)
            save(r)
            seen.update(ids)
            return True

    def turn(cid, key, slot):
        attempt = sum(counts[key])
        r = retry("draft", lambda: next_record(cats[cid], attempt), lambda exc: None)
        counts[key][slot] += 1
        if r:
            r["try_number"] = attempt + 1
            if key == FALLBACK:
                r["fill_gap"] = True
        added = r and append_new(r)
        save_counts()
        if added and r["status"] == "draft":
            finish(len(rows) - 1)
        elif not added and rows:
            save(rows[-1])

    for cid, n in places.items():
        while passed[cid] < n and passed.total() < size and sum(counts[cid]) < 20:
            turn(cid, cid, passed[cid])
    gap = size - passed.total()
    if gap:
        if "general" not in cats:
            raise ValueError("category general is missing for gap filling")
        slots = counts.setdefault(FALLBACK, [0] * gap)
        while passed.total() < size and sum(slots) < 10 * len(slots):
            turn("general", FALLBACK, max(0, len(slots) - (size - passed.total())))
    log(f"{path.stem}: {passed.total()}/{size} passed")

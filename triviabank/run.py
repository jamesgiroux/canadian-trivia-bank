"""Fill the places in a batch, resuming from its records and try counts."""

import json
import re
import time
from collections import Counter
from http.client import IncompleteRead

from . import bank, check, draft, llm, opentdb
from .web import is_outage

FALLBACK = "+general"
VACANCIES = "+vacancies"
MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
         r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
DATE_ANSWER = re.compile(rf"(?:{MONTH}(?: {DAY})?(?:,? \d{{4}})?|{DAY} {MONTH}(?: \d{{4}})?|"
                         r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})", re.I)


def date_question(rec):
    question, answer = rec.get("question"), rec.get("answer")
    if not isinstance(question, str) or not isinstance(answer, str):
        return False
    if re.search(r"\b(?:what|which) (?:year|date|month)\b|"
                 r"\bwhen (?:did|does|do|was|were|is|are|has|have|will|would)\b", question, re.I):
        return True
    if DATE_ANSWER.fullmatch(answer):
        return True
    # A four-digit quantity can look like a year.
    return bool(re.fullmatch(r"\d{4}", answer) and not re.search(
        r"\b(?:how (?:many|much|old|tall|high|long)|age|height|count|number|population)\b", question, re.I))


def date_drop(rec, rows, size):
    if date_question(rec) and sum(date_question(r) for r in rows if r["status"] == "passed") >= size // 10:
        return {**rec, "status": "dropped",
                "note": (rec.get("note", "") + " | enough date questions").strip(" |")}


def planned_size(counts):
    return sum(len(slots) for cid, slots in counts.items() if not cid.startswith("+"))


def batch_full(path, rows):
    sidecar = path.with_suffix(".tries.json")
    size = planned_size(json.loads(sidecar.read_text())) if sidecar.exists() else 60
    if sum(r["status"] == "passed" for r in rows) < size:
        return False
    return bank.batch_pass_count(path, rows) >= size


def allocate(categories, size, other):
    places = {cid: 2 if cat["core"] else 0 for cid, cat in categories.items()}
    minimum = sum(places.values())
    if size < minimum or size < 1:
        raise ValueError(f"batch size must be at least {max(minimum, 1)}")
    passed = Counter(r["category"] for r in bank.published_records(other))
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
        regular = sum(not r.get("fill_gap") for r in bank.published_records(records))
        counts[FALLBACK] = [0] * max(1, planned_size(counts) - regular)
    for key, n in saved.items():
        # A crash can leave the record on disk one replacement ahead of the counter.
        slots = counts.setdefault(key, [])
        if slots:
            slots[-1] += max(0, max(ordinals[key], n) - sum(slots))
    return counts


def checked(record, chat=None):
    problems = bank.validate(record)
    if problems:
        return {**record, "status": "dropped",
                "note": record.get("note", "") + " | invalid: " + "; ".join(problems)}
    return check.check(record, chat or llm.chat)


def update_vacancies(counts, gap, rows):
    slots = counts[FALLBACK]
    if VACANCIES not in counts:
        # Older files recorded the original gaps and which replacements passed.
        filled = sum(1 for r in rows if r.get("fill_gap") and
                     (r["status"] == "passed" or "check: passed" in r.get("note", "")
                      or r.get("note", "").count("decided by hand") >= 2))
        previous = max(0, len(slots) - filled)
        limit = 10 * len(slots) if previous else sum(slots)
    else:
        previous = counts[VACANCIES]["open"]
        limit = counts[VACANCIES]["limit"]
    opened = max(0, gap - previous)
    slots.extend([0] * opened)
    counts[VACANCIES] = {"open": gap, "limit": limit + 10 * opened if gap else sum(slots)}


def save_vacancies(path, rows):
    sidecar = path.with_suffix(".tries.json")
    if sidecar.exists():
        counts = json.loads(sidecar.read_text())
        if FALLBACK in counts:
            gap = max(0, planned_size(counts) - bank.batch_pass_count(path, rows))
            previous = counts.get(VACANCIES)
            update_vacancies(counts, gap, rows)
            if counts[VACANCIES] != previous:
                bank.atomic_write(sidecar, json.dumps(counts) + "\n")


def record_ids(rows):
    return {value for row in rows for value in (row["id"], row.get("original_id")) if value}


def run(path, size, log):
    with bank.locked_batch(path, blocking=False) as rows:
        fill(path, rows, size, log)


def fill(path, rows, size, log):
    cats = bank.categories()
    other_rows = [(p, r) for p, r in bank.all_records(path.parent) if p != path]
    other = [r for p, r in other_rows]
    counts = try_counts(path, rows, cats, other, size)
    places = {c: len(slots) for c, slots in counts.items() if not c.startswith("+")}
    target = sum(places.values())
    if size is not None and size != target:
        raise ValueError(f"batch {path.stem} already has {target} planned places")
    size = target

    def save_counts():
        bank.atomic_write(path.with_suffix(".tries.json"), json.dumps(counts) + "\n")

    published_ids = {r["id"] for r in bank.published_records(r for p, r in other_rows if p < path)}
    local_passes = list(bank.published_records(rows, published_ids))
    published_ids.update(r["id"] for r in local_passes)
    passed = Counter(r["category"] for r in local_passes)
    history = list(bank.published_records(other)) + local_passes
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
            model_ok = None

            def chat(*args, **kwargs):
                nonlocal model_ok
                model_ok = False
                reply = llm.chat(*args, **kwargs)
                model_ok = True
                return reply

            try:
                result = operation(chat)
            except (RuntimeError, OSError, IncompleteRead, ValueError, KeyError, TypeError) as exc:
                log(f"Attempt {attempt} failed: {exc}")
                # llm.chat has already tried a bad reply three times.
                if attempt < 5 and not isinstance(exc, llm.BadReply):
                    continue
                if is_outage(exc):
                    if rows:
                        save(rows[-1])
                    raise RuntimeError(f"{path.stem}: stopped after repeated errors: {exc}") from exc
                model_ok = False
                result = failed(exc)
            if model_ok is False:
                strikes[kind] += 1
            elif model_ok or result is not None:
                strikes[kind] = 0
            return result

    def stop_if_needed(kind):
        if strikes[kind] >= 5:
            raise RuntimeError(f"{path.stem}: stopped after repeated errors during {kind}")

    def finish(i):
        r = date_drop(rows[i], rows, size) or retry("check", lambda chat: checked(rows[i], chat), lambda exc: {
            **rows[i], "status": "dropped", "note": f"{rows[i]['note']} | check failed: {exc}"})
        rows[i] = r
        save(r)
        if r["status"] == "passed" and not bank.publication_problems(r, published_ids):
            published_ids.add(r["id"])
            history.append(r)
            passed[r["category"]] += 1
            if FALLBACK in counts:
                update_vacancies(counts, max(0, size - passed.total()), rows)
                save_counts()
        log(f"{r['status']} {r['category']}: {r['question']}")
        stop_if_needed("check")

    if FALLBACK in counts:
        update_vacancies(counts, max(0, size - passed.total()), rows)
    save_counts()
    if not path.exists():
        bank.write_batch(path, rows)

    for i, r in enumerate(rows):
        if r["status"] == "draft" and passed.total() < size:
            finish(i)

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
        cat = cats[cid]
        decade = draft.choose_decade(cat, history)
        ids = cat.get("opentdb")
        item = None

        def next_record(chat):
            nonlocal token, item
            if not ids or cat.get("needs_page") or attempt % 2:
                return next(draft.generate(cid, 1, used, chat, decade=decade), None)
            if item is None:
                if token is None:
                    token = opentdb.new_token()
                items = opentdb.fetch(ids[(attempt // 2) % len(ids)], 1, token)
                if not items or bank.make_id(items[0]["question"]) in seen:
                    return None
                item = items[0]
            return draft.refine(item, cid, chat, decade=decade)

        def failed(exc):
            if item is not None:
                return draft.dropped_item(item, cid, decade, f"refinement failed: {exc}")

        r = retry("draft", next_record, failed)
        counts[key][slot] += 1
        if r:
            if item is not None:
                r["original_id"] = bank.make_id(item["question"])
            r["try_number"] = attempt + 1
            if key == FALLBACK:
                r["fill_gap"] = True
        added = r and append_new(r)
        save_counts()
        stop_if_needed("draft")
        if added and r["status"] == "draft":
            finish(len(rows) - 1)
        elif not added and rows:
            save(rows[-1])

    for cid, n in places.items():
        while passed[cid] < n and passed.total() < size and sum(counts[cid]) < 20:
            turn(cid, cid, passed[cid])
    gap = size - passed.total()
    if gap > 0:
        if "general" not in cats:
            raise ValueError("category general is missing for gap filling")
        slots = counts.setdefault(FALLBACK, [0] * gap)
        update_vacancies(counts, gap, rows)
        while passed.total() < size and sum(slots) < counts[VACANCIES]["limit"]:
            turn("general", FALLBACK, max(0, len(slots) - (size - passed.total())))
    log(f"{path.stem}: {passed.total()}/{size} passed")

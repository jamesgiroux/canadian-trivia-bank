"""Command line: python3 -m triviabank run | import | check | build | decide."""

import argparse
import json
import sys
import time
from pathlib import Path

from . import bank, run


def log(msg):
    print(msg, flush=True)


def candidate(row):
    if not isinstance(row, dict):
        raise ValueError("expected an object")
    for key in ("category", "difficulty", "decade"):
        if key not in row:
            raise ValueError(f"missing {key}")
    for key in ("question", "answer", "fact"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"{key} needs text")
    for key, minimum in (("wrong", 3), ("titles", 1)):
        values = row.get(key)
        if not (isinstance(values, list) and minimum <= len(values) <= 3
                and all(isinstance(v, str) and v.strip() for v in values)):
            raise ValueError(f"{key} needs {'three' if minimum == 3 else 'one to three'} non-empty strings")
    rec = bank.new_record(row["question"], row["answer"], row["wrong"], row["category"],
                          row["difficulty"], False, "original", "candidate: " + row["fact"], row["decade"])
    problems = bank.validate(rec)
    if problems:
        raise ValueError("; ".join(problems))
    rec["titles"] = [title.strip() for title in row["titles"]]
    category = bank.category_info(rec["category"])
    if category.get("needs_page"):
        if not bank.topic_pages(category, row.get("topic")):
            raise ValueError("topic must name a listed topic for the category")
        rec["topic"] = row["topic"]
    return rec


def import_candidates(path, file):
    candidates = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(candidates, list):
        raise ValueError("expected a list of candidates")
    added = 0
    with bank.locked_batch(path) as rows, bank.file_lock(path.parent / ".ids.lock"):
        seen = run.record_ids(r for _, r in bank.all_records(path.parent))
        for number, row in enumerate(candidates, 1):
            try:
                rec = candidate(row)
            except ValueError as exc:
                label = row.get("question", "") if isinstance(row, dict) else ""
                log(f"Invalid row {number} {label}: {exc}")
                continue
            if rec["id"] in seen:
                log(f"Skipped {rec['question']}: duplicate id {rec['id']}")
                continue
            rows.append(rec)
            seen.add(rec["id"])
            added += 1
        if added or not path.exists():
            bank.write_batch(path, rows)
    log(f"Added {added} drafts")


def run_check(path):
    records = bank.read_batch(path)
    todo = [r for r in records if r["status"] == "draft"]
    size = min(60, len(todo) + sum(r["status"] == "passed" for r in records))
    log(f"Checking {len(todo)} drafts in {path.name}")
    start = time.monotonic()
    counts = {"passed": 0, "review": 0, "dropped": 0}
    errors = 0
    for n, draft_rec in enumerate(todo, 1):
        records = bank.read_batch(path)
        if run.batch_full(path, records):
            break
        t = time.monotonic()
        try:
            result = run.date_drop(draft_rec, records, size) or run.checked(draft_rec)
        except Exception as e:  # leave it as a draft so the next run retries it
            errors += 1
            log(f"  error on {draft_rec['id']}: {e}")
            continue
        with bank.locked_batch(path) as records:
            if run.batch_full(path, records):
                break
            if draft_rec not in records:
                continue
            if result["status"] == "passed":
                result = run.date_drop(draft_rec, records, size) or result
            result["seconds"] = result.get("seconds", 0) + time.monotonic() - t
            records[records.index(draft_rec)] = result
            bank.write_batch(path, records)
            run.save_vacancies(path, records)
        counts[result["status"]] += 1
        log(f"  [{n}/{len(todo)}] {result['status']:6} {time.monotonic() - t:5.1f} s  {result['question'][:60]}")
    checked = sum(counts.values())
    elapsed = time.monotonic() - start
    rate = f"{100 * counts['passed'] / checked:.0f}%" if checked else "n/a"
    per_draft = f"{elapsed / checked:.1f}" if checked else "n/a"
    per_pass = f"{elapsed / counts['passed']:.1f}" if counts["passed"] else "n/a"
    log(f"Drafts checked: {checked}, passed: {counts['passed']}, review: {counts['review']}, "
        f"dropped: {counts['dropped']}, errors: {errors}, pass rate: {rate}. "
        f"Seconds per draft: {per_draft}. Seconds per passed question: {per_pass}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m triviabank")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("run", help="fill and check a batch")
    b.add_argument("name", help="batch name, for example 001")
    b.add_argument("--size", type=int, help="places in a new batch (default 60)")
    c = sub.add_parser("check", help="check the drafts in a batch")
    c.add_argument("name")
    imp = sub.add_parser("import", help="add candidate questions to a batch as drafts")
    imp.add_argument("name")
    imp.add_argument("file", type=Path)
    sub.add_parser("build", help="write bank/questions.json and review.md")
    d = sub.add_parser("decide", help="pass or drop a question from the review list")
    d.add_argument("id")
    d.add_argument("verdict", choices=["pass", "drop"])
    d.add_argument("--source", action="append", default=[], help="a link you checked (up to two)")
    args = p.parse_args(argv)

    if args.cmd in ("run", "check", "import") and (not args.name or "/" in args.name or args.name in (".", "..")):
        p.error("batch name must be one filename component")
    if args.cmd == "run":
        try:
            run.run(bank.BATCH_DIR / f"{args.name}.jsonl", args.size, log)
        except (RuntimeError, ValueError) as exc:
            sys.exit(str(exc))
    elif args.cmd == "import":
        try:
            import_candidates(bank.BATCH_DIR / f"{args.name}.jsonl", args.file)
        except (OSError, ValueError) as exc:
            sys.exit(str(exc))
    elif args.cmd == "check":
        run_check(bank.BATCH_DIR / f"{args.name}.jsonl")
    elif args.cmd == "build":
        log(f"Built {bank.BANK_FILE.relative_to(bank.ROOT)}: {bank.build()}")
    elif args.cmd == "decide":
        try:
            rec = bank.decide(args.id, args.verdict, args.source)
        except (KeyError, ValueError) as e:
            sys.exit(f"error: {e}")
        log(f"{rec['id']} is now {rec['status']}")


if __name__ == "__main__":
    main()

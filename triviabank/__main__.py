"""Command line: python3 -m triviabank batch | check | build | decide."""

import argparse
import math
import sys
import time

from . import bank, check, draft, llm, opentdb

DEFAULT_OTDB = "9,11,12,17,21,22,23,27"
DEFAULT_NEW = "geography,history,sport,nature,arts,food,science,language"


def log(msg):
    print(msg, flush=True)


def cmd_batch(args):
    path = bank.BATCH_DIR / f"{args.name}.jsonl"
    records = [r for _, r in bank.all_records(bank.BATCH_DIR)]
    seen = {r["id"] for r in records}
    added = 0
    start = time.time()

    def add(rec):
        nonlocal added
        with bank.locked_batch(path) as batch:
            if rec["id"] in seen or any(r["id"] == rec["id"] for r in batch):
                log(f"  skip duplicate {rec['id']}")
                return
            bank.write_batch(path, [*batch, rec])
        seen.add(rec["id"])
        added += 1
        log(f"  {rec['status']:8} {rec['category']:10} {rec['question'][:70]}")

    cats = [int(c) for c in args.otdb_categories.split(",")] if args.otdb else []
    if cats:
        token = opentdb.new_token()
        per = math.ceil(args.otdb / len(cats))
        for cat in cats:
            log(f"Open Trivia DB category {cat}")
            for item in opentdb.fetch(cat, per, token):
                try:
                    add(draft.refine(item, opentdb.CATEGORY_MAP[cat], llm.chat))
                except Exception as e:  # one bad reply must not stop the batch
                    log(f"  error: {e}")
    new_cats = args.new_categories.split(",") if args.new else []
    if new_cats:
        per = math.ceil(args.new / len(new_cats))
        used = {r["note"].split("generated from ")[1].split(" ")[0]
                for r in records
                if "generated from https://" in r.get("note", "")}
        for cat in new_cats:
            log(f"New Canadian questions: {cat}")
            try:
                for rec in draft.generate(cat, per, used, llm.chat):
                    add(rec)
            except Exception as e:
                log(f"  error: {e}")
    log(f"Drafted {added} records in {time.time() - start:.0f} s")
    if not args.no_check:
        run_check(path)


def run_check(path):
    todo = [r for r in bank.read_batch(path) if r["status"] == "draft"]
    log(f"Checking {len(todo)} drafts in {path.name}")
    start = time.monotonic()
    counts = {"passed": 0, "review": 0, "dropped": 0}
    errors = 0
    for n, draft_rec in enumerate(todo, 1):
        t = time.monotonic()
        problems = bank.validate(draft_rec)
        if problems:  # rules can tighten after a draft was written
            result = {**draft_rec, "status": "dropped",
                      "note": draft_rec.get("note", "") + " | invalid: " + "; ".join(problems)}
        else:
            try:
                result = check.check(draft_rec, llm.chat)
            except Exception as e:  # leave it as a draft so the next run retries it
                errors += 1
                log(f"  error on {draft_rec['id']}: {e}")
                continue
        with bank.locked_batch(path) as records:
            if draft_rec not in records:
                continue
            records[records.index(draft_rec)] = result
            bank.write_batch(path, records)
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
    b = sub.add_parser("batch", help="draft a batch, then check it")
    b.add_argument("name", help="batch name, for example 001")
    b.add_argument("--otdb", type=int, default=30, help="Open Trivia DB questions to refine")
    b.add_argument("--otdb-categories", default=DEFAULT_OTDB)
    b.add_argument("--new", type=int, default=20, help="new Canadian questions to write")
    b.add_argument("--new-categories", default=DEFAULT_NEW)
    b.add_argument("--no-check", action="store_true")
    c = sub.add_parser("check", help="check the drafts in a batch")
    c.add_argument("name")
    sub.add_parser("build", help="write bank/questions.json and review.md")
    d = sub.add_parser("decide", help="pass or drop a question from the review list")
    d.add_argument("id")
    d.add_argument("verdict", choices=["pass", "drop"])
    d.add_argument("--source", action="append", default=[], help="a link you checked (up to two)")
    args = p.parse_args(argv)

    if args.cmd == "batch":
        cmd_batch(args)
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

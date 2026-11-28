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
    records = bank.read_batch(path) if path.exists() else []
    seen = {r["id"] for _, r in bank.all_records()} | {r["id"] for r in records}
    start = time.time()

    def add(rec):
        if rec["id"] in seen:
            log(f"  skip duplicate {rec['id']}")
            return
        seen.add(rec["id"])
        records.append(rec)
        bank.write_batch(path, records)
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
                for r in records + [r for _, r in bank.all_records()]
                if "generated from https://" in r.get("note", "")}
        for cat in new_cats:
            log(f"New Canadian questions: {cat}")
            try:
                for rec in draft.generate(cat, per, used, llm.chat):
                    add(rec)
            except Exception as e:
                log(f"  error: {e}")
    log(f"Drafted {len(records)} records in {time.time() - start:.0f} s")
    if not args.no_check:
        run_check(path)


def run_check(path):
    records = bank.read_batch(path)
    todo = [i for i, r in enumerate(records) if r["status"] == "draft"]
    log(f"Checking {len(todo)} drafts in {path.name}")
    start = time.time()
    for n, i in enumerate(todo, 1):
        t = time.time()
        problems = bank.validate(records[i])
        if problems:  # rules can tighten after a draft was written
            records[i] = {**records[i], "status": "dropped",
                          "note": records[i]["note"] + " | invalid: " + "; ".join(problems)}
            bank.write_batch(path, records)
            log(f"  [{n}/{len(todo)}] dropped (invalid) {records[i]['question'][:60]}")
            continue
        try:
            records[i] = check.check(records[i], llm.chat)
        except Exception as e:  # leave it as a draft so the next run retries it
            log(f"  error on {records[i]['id']}: {e}")
            continue
        bank.write_batch(path, records)
        r = records[i]
        log(f"  [{n}/{len(todo)}] {r['status']:6} {time.time() - t:5.1f} s  {r['question'][:60]}")
    log(f"Checked {len(todo)} in {time.time() - start:.0f} s")
    summary(records)


def summary(records):
    counts = {s: sum(r["status"] == s for r in records) for s in bank.STATUSES}
    checked = counts["passed"] + counts["review"]
    rate = f"{100 * counts['passed'] / checked:.0f}%" if checked else "n/a"
    log(f"Status: {counts}. Pass rate of checked questions: {rate}")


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

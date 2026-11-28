"""Command line: python3 -m triviabank run | check | build | decide."""

import argparse
import sys
import time

from . import bank, run



def log(msg):
    print(msg, flush=True)


def run_check(path):
    todo = [r for r in bank.read_batch(path) if r["status"] == "draft"]
    log(f"Checking {len(todo)} drafts in {path.name}")
    start = time.monotonic()
    counts = {"passed": 0, "review": 0, "dropped": 0}
    errors = 0
    for n, draft_rec in enumerate(todo, 1):
        if run.batch_full(path, bank.read_batch(path)):
            break
        t = time.monotonic()
        try:
            result = run.checked(draft_rec)
        except Exception as e:  # leave it as a draft so the next run retries it
            errors += 1
            log(f"  error on {draft_rec['id']}: {e}")
            continue
        with bank.locked_batch(path) as records:
            if run.batch_full(path, records):
                break
            if draft_rec not in records:
                continue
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
    sub.add_parser("build", help="write bank/questions.json and review.md")
    d = sub.add_parser("decide", help="pass or drop a question from the review list")
    d.add_argument("id")
    d.add_argument("verdict", choices=["pass", "drop"])
    d.add_argument("--source", action="append", default=[], help="a link you checked (up to two)")
    args = p.parse_args(argv)

    if args.cmd in ("run", "check") and (not args.name or "/" in args.name or args.name in (".", "..")):
        p.error("batch name must be one filename component")
    if args.cmd == "run":
        try:
            run.run(bank.BATCH_DIR / f"{args.name}.jsonl", args.size, log)
        except (RuntimeError, ValueError) as exc:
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

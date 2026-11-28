"""Question records: ids, validation, batch files, and the published bank."""

import datetime
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH_DIR = ROOT / "data" / "batches"
BANK_FILE = ROOT / "bank" / "questions.json"
REVIEW_FILE = ROOT / "review.md"

CATEGORIES = ("geography", "history", "science", "nature", "sport", "arts",
              "music", "screen", "food", "language", "general")
DIFFICULTIES = ("easy", "medium", "hard")
STATUSES = ("draft", "passed", "review", "dropped")
ORIGINS = ("opentdb", "original")
OPENTDB_CREDIT = "Open Trivia DB (https://opentdb.com), CC BY-SA 4.0"
PUBLIC_FIELDS = ("id", "question", "answer", "wrong", "category", "difficulty",
                 "canadian", "origin", "checked_by", "sources")
SCHEMA_VERSION = 1
# Patterns that do not work read out loud, or that invite trick questions.
BANNED = re.compile(r"(?-i:\bNOT\b)|\bwhich\b[^?]*\b(is|was|are|were|does|did) not\b"
                    r"|\b(all|none) of (the above|these)\b|\bof the following\b", re.I)


def normalize(text):
    """Lower case, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def make_id(question):
    return "q-" + hashlib.sha1(normalize(question).encode()).hexdigest()[:10]


def clean(text):
    """Plain hyphens and single spaces. Models like non-breaking hyphens."""
    text = re.sub("[\u2010\u2011\u2012]", "-", text).replace("*", "")
    return " ".join(text.split())


def new_record(question, answer, wrong, category, difficulty, canadian, origin,
               note=""):
    question, answer, wrong = clean(question), clean(answer), [clean(w) for w in wrong]
    return {
        "id": make_id(question),
        "question": question.strip(),
        "answer": answer.strip(),
        "wrong": [w.strip() for w in wrong],
        "category": category,
        "difficulty": difficulty,
        "canadian": bool(canadian),
        "origin": {"kind": origin,
                   "credit": OPENTDB_CREDIT if origin == "opentdb" else None},
        "status": "draft",
        "sources": [],
        "note": note,
    }


def validate(rec, published=False):
    """Return a list of problems. An empty list means the record is valid."""
    problems = []
    for field in ("question", "answer"):
        if not isinstance(rec.get(field), str) or not rec[field].strip():
            problems.append(f"{field} is empty")
    wrong = rec.get("wrong")
    if not (isinstance(wrong, list) and len(wrong) == 3
            and all(isinstance(w, str) and w.strip() for w in wrong)):
        problems.append("wrong must be three non-empty strings")
    elif isinstance(rec.get("answer"), str):
        options = [normalize(o) for o in [rec["answer"], *wrong]]
        if len(set(options)) != 4:
            problems.append("the four options are not all different")
    if rec.get("id") != make_id(rec.get("question") or ""):
        problems.append("id does not match the question")
    if rec.get("category") not in CATEGORIES:
        problems.append(f"unknown category {rec.get('category')!r}")
    if rec.get("difficulty") not in DIFFICULTIES:
        problems.append(f"unknown difficulty {rec.get('difficulty')!r}")
    if not isinstance(rec.get("canadian"), bool):
        problems.append("canadian must be true or false")
    origin = rec.get("origin") or {}
    if origin.get("kind") not in ORIGINS:
        problems.append("unknown origin")
    elif origin["kind"] == "opentdb" and origin.get("credit") != OPENTDB_CREDIT:
        problems.append("an Open Trivia DB question must credit Open Trivia DB")
    text = " ".join([str(rec.get("question")), str(rec.get("answer")), *map(str, wrong or [])])
    if "\u2014" in text:
        problems.append("text holds an em dash")
    if not str(rec.get("question")).rstrip().endswith("?"):
        problems.append("question does not end with a question mark")
    if BANNED.search(str(rec.get("question"))):
        problems.append("question uses a banned pattern (NOT, all/none of the above, of the following)")
    sources = rec.get("sources")
    if not isinstance(sources, list) or len(sources) > 2 or not all(
            isinstance(s, dict) and str(s.get("url", "")).startswith("https://")
            for s in sources):
        problems.append("sources must be at most two https links")
    if published:
        # The model needs two agreeing sources. A person can pass a question with one.
        needed = {"model": 2, "person": 1}.get(rec.get("checked_by"))
        if needed is None:
            problems.append("a published question needs checked_by: model or person")
        elif len(sources or []) < needed:
            problems.append(f"a question passed by {rec['checked_by']} needs {needed} source(s)")
    elif rec.get("status") not in STATUSES:
        problems.append(f"unknown status {rec.get('status')!r}")
    return problems


def read_batch(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_batch(path, records):
    """Write atomically, so a crash mid-write never loses a batch."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def all_records(batch_dir=BATCH_DIR):
    """Every record in every batch, as (path, record) pairs."""
    return [(p, r) for p in sorted(Path(batch_dir).glob("*.jsonl"))
            for r in read_batch(p)]


def build(batch_dir=BATCH_DIR, bank_file=BANK_FILE, review_file=REVIEW_FILE,
          today=None):
    """Write the bank (passed records only) and the review list. Return counts."""
    seen, passed, review, counts = set(), [], [], {s: 0 for s in STATUSES}
    for _, rec in all_records(batch_dir):
        counts[rec["status"]] += 1
        if rec["id"] in seen:
            continue
        seen.add(rec["id"])
        if rec["status"] == "passed" and not validate(rec, published=True):
            passed.append({k: rec[k] for k in PUBLIC_FIELDS})
        elif rec["status"] == "review" and not validate(rec):
            review.append(rec)
    passed.sort(key=lambda r: (r["category"], r["id"]))
    bank = {
        "schema_version": SCHEMA_VERSION,
        "generated": (today or datetime.date.today()).isoformat(),
        "license": "CC BY-SA 4.0",
        "credit": "Includes questions adapted from " + OPENTDB_CREDIT,
        "count": len(passed),
        "questions": passed,
    }
    Path(bank_file).parent.mkdir(parents=True, exist_ok=True)
    Path(bank_file).write_text(json.dumps(bank, ensure_ascii=False, indent=1) + "\n",
                               encoding="utf-8")
    Path(review_file).write_text(review_markdown(review), encoding="utf-8")
    return counts


def review_markdown(records):
    lines = ["# Review list", "",
             "These questions did not pass the automatic check. For each one, run",
             "`python3 -m triviabank decide <id> pass` or `python3 -m triviabank decide <id> drop`.",
             "A question you pass needs at least one source link. If it has none, add one:",
             "`python3 -m triviabank decide <id> pass --source https://...`", ""]
    if not records:
        lines.append("Nothing to review.")
    for r in records:
        lines += [f"## {r['id']} ({r['category']}, {r['difficulty']})", "",
                  r["question"], "",
                  f"- Answer: {r['answer']}",
                  f"- Wrong: {'; '.join(r['wrong'])}",
                  f"- Checker: {r.get('note') or 'no note'}"]
        lines += [f"- [{e['title']}]({e['url']}) says {e['says']}: “{e['quote']}”"
                  for e in r.get("evidence", [])]
        lines.append("")
    return "\n".join(lines) + "\n"


def decide(record_id, verdict, sources=(), batch_dir=BATCH_DIR):
    """Set a record to passed or dropped by hand. Return the record.

    `sources` are extra links that the person checked.
    """
    if verdict not in ("pass", "drop"):
        raise ValueError("verdict must be pass or drop")
    for path in sorted(Path(batch_dir).glob("*.jsonl")):
        records = read_batch(path)
        for rec in records:
            if rec["id"] == record_id:
                if verdict == "pass":
                    links = [{"url": u, "title": u} for u in sources]
                    new = {**rec, "status": "passed", "checked_by": "person",
                           "sources": (links + rec.get("sources", []))[:2]}
                    problems = validate(new, published=True)
                    if problems:
                        raise ValueError(f"{record_id} cannot pass: {'; '.join(problems)}")
                    rec.update(new)
                else:
                    rec["status"] = "dropped"
                rec["note"] = (rec.get("note", "") + " | decided by hand").strip(" |")
                write_batch(path, records)
                return rec
    raise KeyError(record_id)

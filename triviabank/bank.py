"""Question records: ids, validation, batch files, and the published bank."""

import datetime
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import unicodedata
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
BATCH_DIR = ROOT / "data" / "batches"
BANK_FILE = ROOT / "bank" / "questions.json"
REVIEW_FILE = ROOT / "review.md"

CATEGORY_FILE = ROOT / "categories.json"
WORDING_FILE = ROOT / "data" / "wording.json"
DIFFICULTIES = ("easy", "medium", "hard")
STATUSES = ("draft", "passed", "review", "dropped")
ORIGINS = ("opentdb", "original")
NOT_STATED = "not stated"
ANOTHER_ANSWER = "another answer"
RULED_OUT = "ruled out"
OPENTDB_CREDIT = "Open Trivia DB (https://opentdb.com), CC BY-SA 4.0"
PUBLIC_FIELDS = ("id", "question", "answer", "wrong", "category", "decade", "difficulty",
                 "canadian", "origin", "checked_by", "sources")
SCHEMA_VERSION = 1
# Patterns that do not work read out loud, or that invite trick questions.
BANNED = re.compile(r"(?-i:\bNOT\b)|\bwhich\b[^?]*\b(is|was|are|were|does|did) not\b"
                    r"|\b(all|none) of (the above|these)\b|\bof the following\b", re.I)


def categories(path=None):
    rows = json.loads(Path(path or CATEGORY_FILE).read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("categories.json needs a non-empty list")
    result = {}

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"category {index} needs an object")
        cid = row.get("id")
        if not text(cid) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", cid) or cid in result:
            raise ValueError(f"category {row.get('name', index)} has invalid or duplicate id {cid!r}")
        for field in ("name", "brief", "core"):
            valid = type(row.get(field)) is bool if field == "core" else text(row.get(field))
            if not valid:
                raise ValueError(f"category {cid}: missing or invalid {field}")
        for field, valid in (("decades", text), ("opentdb", lambda x: type(x) is int and x > 0)):
            if field in row:
                values = row[field]
                if not isinstance(values, list) or not values or not all(map(valid, values)) or len(set(values)) != len(values):
                    raise ValueError(f"category {cid}: invalid {field}")
        if "extra" in row and row["extra"] not in ("wiktionary", "wikiquote", "bible"):
            raise ValueError(f"category {cid}: invalid extra")
        if "topics" in row:
            topics = row["topics"]
            if not isinstance(topics, list) or not topics or not all(
                    isinstance(t, dict) and text(t.get("title")) and isinstance(t.get("pages"), list)
                    and t["pages"] and all(map(valid_link, t["pages"])) for t in topics):
                raise ValueError(f"category {cid}: invalid topics (each needs title and pages)")
        if type(row.get("needs_page", False)) is not bool or row.get("needs_page") and not row.get("topics"):
            raise ValueError(f"category {cid}: needs_page requires topics with pages")
        result[cid] = row
    return result


def category_info(cid):
    try:
        return categories()[cid]
    except KeyError:
        raise ValueError(f"unknown category {cid!r}") from None


def topic_pages(category, title):
    return next((t["pages"] for t in category.get("topics", []) if t["title"] == title), [])


def normalize(text):
    """Lower case, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def make_id(question):
    return "q-" + hashlib.sha1(normalize(question).encode()).hexdigest()[:10]


def revised_questions():
    """Read wording changes made after an ID was published."""
    return json.loads(WORDING_FILE.read_text(encoding="utf-8"))


def clean(text):
    """Use curly quotes, plain hyphens and single spaces."""
    text = re.sub("[\u2010\u2011\u2012]", "-", text)
    text = re.sub(r"'(?=\d{2}s\b)", "’", text)
    text = re.sub(r"""(^|[\s(\["“])'(?=\w)""", r"\1‘", text).replace("'", "’")
    text = re.sub(r'(^|[\s(\[‘])"(?=\S)', r"\1“", text).replace('"', '”')
    return " ".join(text.split())


PARTICLES = set("al bin da de del della der di du el ibn la le ten ter van von".split())
# shortcut: a short list of names that start with a small letter. Add a name when a batch shows one.
SMALL_NAMES = {"bell hooks", "girl in red"}


def capitalized(option):
    """Start with a capital letter, except in names, such as iPhone, and unit symbols, such as kg."""
    # shortcut: a unit symbol has 1 or 2 letters, or a slash. Add a list when a batch has another one, such as mol.
    first, _, rest = option.partition(" ")
    name = option.lower() in SMALL_NAMES or first in PARTICLES and rest[:1].isupper()
    plain = (first[:1].isalpha() and first.islower() and not re.search(r"[\d./]", first)
             and len(option) > 2)
    return option[:1].upper() + option[1:] if plain and not name else option


def new_record(question, answer, wrong, category, difficulty, canadian, origin,
               note="", decade=None):
    question = clean(question)
    answer, *wrong = [capitalized(clean(o)) for o in [answer, *wrong]]
    return {
        "id": make_id(question),
        "question": question.strip(),
        "answer": answer.strip(),
        "wrong": [w.strip() for w in wrong],
        "category": category,
        "decade": decade,
        "difficulty": difficulty,
        "canadian": bool(canadian),
        "origin": {"kind": origin,
                   "credit": OPENTDB_CREDIT if origin == "opentdb" else None},
        "status": "draft",
        "sources": [],
        "note": note,
    }


def source_group(url):
    parts = urlsplit(url)
    host = parts.hostname.rstrip(".")
    if host == "bible-api.com":
        return "bible"
    if ":" in host:
        host = f"[{host}]"
    if parts.port not in (None, 443):
        host += f":{parts.port}"
    return parts._replace(netloc=host, fragment="", path=parts.path or "/").geturl()


def listed(source, pages):
    return source["url"] in pages or source.get("listed_url") in pages


def valid_group(source):
    group = source_group(source["url"])
    saved = source.get("group", group)
    # Older non-Bible sources stored the unnormalized final URL as their group.
    return saved == group or group != "bible" and saved == source["url"]


def select_sources(sources, pages=()):
    selected = {}
    for source in sorted(sources, key=lambda s: not listed(s, pages)):
        group = source_group(source["url"])
        selected.setdefault(group, {**source, "group": group})
    return list(selected.values())[:2]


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
        if {NOT_STATED, ANOTHER_ANSWER, RULED_OUT}.intersection(options):
            problems.append("an option is a reserved reader choice")
    question = rec.get("question")
    if not isinstance(question, str) or (rec.get("id") != make_id(question)
            and not (published and isinstance(rec.get("id"), str)
                     and revised_questions().get(rec["id"]) == question)):
        problems.append("id does not match the question")
    cid = rec.get("category")
    category = categories().get(cid) if isinstance(cid, str) else None
    if not category:
        problems.append(f"unknown category {rec.get('category')!r}")
    elif "decade" not in rec or rec["decade"] not in category.get("decades", [None]):
        problems.append("decade must match the category")
    if rec.get("difficulty") not in DIFFICULTIES:
        problems.append(f"unknown difficulty {rec.get('difficulty')!r}")
    if not isinstance(rec.get("canadian"), bool):
        problems.append("canadian must be true or false")
    origin = rec.get("origin")
    if not isinstance(origin, dict) or set(origin) != {"kind", "credit"}:
        problems.append("origin must have kind and credit")
    elif origin["kind"] not in ORIGINS:
        problems.append("unknown origin")
    elif origin["credit"] is not None and not isinstance(origin["credit"], str):
        problems.append("credit must be text or null")
    elif origin["kind"] == "opentdb" and origin.get("credit") != OPENTDB_CREDIT:
        problems.append("an Open Trivia DB question must credit Open Trivia DB")
    text = " ".join([str(rec.get("question")), str(rec.get("answer")),
                     *map(str, wrong if isinstance(wrong, list) else [])])
    if "\u2014" in text:
        problems.append("text holds an em dash")
    if not str(rec.get("question")).rstrip().endswith("?"):
        problems.append("question does not end with a question mark")
    if BANNED.search(re.sub(r"“[^”]*”", "", str(rec.get("question")))):  # a quoted title can say "not"
        problems.append("question uses a banned pattern (NOT, all/none of the above, of the following)")
    sources = rec.get("sources")
    if not isinstance(sources, list) or len(sources) > 2 or not all(
            isinstance(s, dict) and set(s) <= {"url", "title", "group", "listed_url"}
            and isinstance(s.get("title"), str) and valid_link(s.get("url"))
            and valid_group(s)
            and ("listed_url" not in s or valid_link(s["listed_url"]))
            for s in sources):
        problems.append("sources must be at most two titled HTTPS links")
    elif published:
        if len({source_group(s["url"]) for s in sources}) != len(sources):
            problems.append("published sources must have distinct groups")
        if (category and category.get("needs_page") and rec.get("method") != "blind"
                and ("status" in rec or "topic" in rec)):
            pages = topic_pages(category, rec.get("topic"))
            if not any(listed(s, pages) for s in sources):
                problems.append("a listed page of this topic must agree")
    if published:
        if rec.get("checked_by") not in ("model", "person"):
            problems.append("a published question needs checked_by: model or person")
        elif isinstance(sources, list):
            needed = 1 if rec["checked_by"] == "person" else 0
            if rec["checked_by"] == "model" and "status" in rec and rec.get("method") != "blind":
                needed = 2  # Source-based batches keep their original publication rule.
            if (rec.get("method") == "blind" and isinstance(origin, dict)
                    and origin.get("kind") == "original"
                    and cid in ("tiktok", "youtube", "k-pop", "famous-quotes", "movie-quotes")):
                needed = 1
            if len(sources) < needed:
                problems.append(f"a question passed by {rec['checked_by']} needs {needed} source(s)")
    elif rec.get("status") not in STATUSES:
        problems.append(f"unknown status {rec.get('status')!r}")
    return problems


def valid_link(url):
    if not isinstance(url, str) or not url.startswith("https://") or re.search(r"[\s\x00-\x1f\\]", url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if not host or parts.port is not None and not 0 < parts.port <= 65535:
            return False
        if ":" in host:
            return bool(ipaddress.IPv6Address(host))
        host = host.encode("idna").decode().removesuffix(".")
        return len(host) <= 253 and all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in host.split("."))
    except (ValueError, UnicodeError):
        return False


def publication_problems(rec, published_ids):
    if rec["id"] in published_ids:
        return ["duplicate of an already published question"]
    return validate(rec, published=True)


def published_records(records, earlier_ids=()):
    seen = set(earlier_ids)
    for rec in records:
        if rec["status"] == "passed" and not publication_problems(rec, seen):
            seen.add(rec["id"])
            yield rec


def batch_pass_count(path, rows):
    ids = {r["id"] for r in rows if r["status"] == "passed"}
    earlier = (r for p in path.parent.glob("*.jsonl") if p < path
               for r in read_batch(p) if r["id"] in ids)
    earlier_ids = {r["id"] for r in published_records(earlier)}
    return sum(1 for _ in published_records(rows, earlier_ids))


def read_batch(path):
    with open(path, encoding="utf-8") as f:
        return [{"decade": None, **json.loads(line)} for line in f if line.strip()]


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    output = tmp.open("x", encoding="utf-8")
    try:
        with output:
            if path.exists():
                tmp.chmod(path.stat().st_mode & 0o777)
            output.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_batch(path, records):
    atomic_write(path, "".join(json.dumps(rec, ensure_ascii=False) + "\n" for rec in records))


@contextmanager
def file_lock(path, *, blocking=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise RuntimeError(f"batch {path.stem} is already locked by another command") from None
        yield


@contextmanager
def locked_batch(path, *, blocking=True):
    # Replacing the batch changes its inode, so lock a stable sibling.
    with file_lock(path.with_suffix(".lock"), blocking=blocking):
        yield read_batch(path) if path.exists() else []


def all_records(batch_dir=BATCH_DIR):
    """Every record in every batch, as (path, record) pairs."""
    return [(p, r) for p in sorted(Path(batch_dir).glob("*.jsonl"))
            for r in read_batch(p)]


def build(batch_dir=BATCH_DIR, bank_file=BANK_FILE, review_file=REVIEW_FILE,
          today=None, reports_dir=None):
    """Write the bank (passed records only) and the review list. Return counts."""
    from . import report, run

    batches = {p: read_batch(p) for p in sorted(Path(batch_dir).glob("*.jsonl"))}
    cats = categories()
    wording = revised_questions()
    exported = {p: [] for p in batches}
    seen, passed, review, invalid = set(), [], [], []
    counts = {s: 0 for s in STATUSES}
    for path, rec in ((p, r) for p, rows in batches.items() for r in rows):
        status = rec["status"]
        if status == "passed":
            if rec["id"] in wording:
                rec = {**rec, "question": wording[rec["id"]]}
            problems = publication_problems(rec, seen)
            if problems:
                counts["review"] += 1
                invalid.append((path.stem, rec["id"], "; ".join(problems)))
                continue
            seen.add(rec["id"])
            question = {k: rec[k] for k in PUBLIC_FIELDS}
            question["sources"] = [{k: s[k] for k in ("url", "title")} for s in rec["sources"]]
            passed.append(question)
            exported[path].append(question)
        elif status == "review" and not validate(rec):
            review.append(rec)
        counts[status] += 1
    passed.sort(key=lambda r: (r["category"], r["id"]))
    in_use = {r["category"] for r in passed}
    bank = {
        "schema_version": SCHEMA_VERSION,
        "generated": (today or datetime.date.today()).isoformat(),
        "license": "CC BY-SA 4.0",
        "credit": "Includes questions adapted from " + OPENTDB_CREDIT,
        "count": len(passed),
        "categories": [{"id": c["id"], "name": c["name"]} for c in cats.values() if c["id"] in in_use],
        "questions": passed,
    }
    atomic_write(bank_file, json.dumps(bank, ensure_ascii=False, indent=1) + "\n")
    atomic_write(review_file, review_markdown(review, invalid))
    directory = Path(reports_dir) if reports_dir else Path(review_file).parent / "reports"
    for path, rows in batches.items():
        if rows and all(r.get("method") == "blind" for r in rows):
            continue  # The legacy reports describe source readings and category slots.
        others = (r for p, batch in batches.items() if p != path for r in batch)
        tries = run.try_counts(path, rows, cats, others)
        tries.pop(run.VACANCIES, None)
        atomic_write(directory / (path.stem + ".md"), report.markdown(path, rows, exported[path], cats, tries))
        ids = {q["id"] for q in exported[path]}
        atomic_write(directory / "weak" / (path.stem + ".md"),
                     report.weak_markdown(path, [r for r in rows if r["status"] == "passed" and r["id"] in ids]))
    return counts


def review_markdown(records, invalid=()):
    from .check import reading_verdict
    from .report import escape, link

    lines = ["# Review list", "", f"Questions to review: {len(records) + len(invalid)}", "",
             "These questions did not pass the automatic check. For each one, run",
             "`python3 -m triviabank decide <id> pass` or `python3 -m triviabank decide <id> drop`.",
             "A question you pass needs at least one source link. If it has none, add one:",
             "`python3 -m triviabank decide <id> pass --source https://...`", ""]
    if not records and not invalid:
        lines.append("Nothing to review.")
    for r in records:
        lines += [f"## {escape(r['id'])} ({escape(r['category'])}, {escape(r['difficulty'])})", "",
                  escape(r["question"]), "",
                  f"- Answer: {escape(r['answer'])}",
                  f"- Wrong: {', '.join(map(escape, r['wrong']))}",
                  f"- Checker: {escape(r.get('note') or 'no note')}"]
        lines += [f"- {link(e)} {escape(reading_verdict(e))}: “{escape(e['quote'])}”"
                  for e in r.get("evidence", [])]
        lines.append("")
    if invalid:
        lines += [f"## Saved passes excluded from the bank ({len(invalid)})", "",
                  "Use `python3 -m triviabank decide <id> drop` to drop a listed record.", ""]
        lines += [f"- {escape(rid)} (batch {escape(batch)}): {escape(reason)}"
                  for batch, rid, reason in invalid]
    return "\n".join(lines) + "\n"


def decision_target(batch_dir, record_id, verdict):
    first = None
    published_ids = set()
    for path in sorted(Path(batch_dir).glob("*.jsonl")):
        for i, rec in enumerate(read_batch(path)):
            if rec["id"] != record_id:
                continue
            if first is None:
                first = path, i
            if verdict != "drop":
                return first
            if rec["status"] == "passed":
                if publication_problems(rec, published_ids):
                    return path, i
                published_ids.add(record_id)
    if first is None:
        raise KeyError(record_id)
    return first


def decide(record_id, verdict, sources=(), batch_dir=BATCH_DIR):
    """Set a record to passed or dropped by hand. Return the record.

    `sources` are extra links that the person checked.
    """
    from .run import save_vacancies

    if verdict not in ("pass", "drop"):
        raise ValueError("verdict must be pass or drop")
    if not all(valid_link(url) for url in sources):
        raise ValueError("each source needs an HTTPS URL with a valid host")
    path, i = decision_target(batch_dir, record_id, verdict)
    with locked_batch(path) as records:
        if i >= len(records) or records[i]["id"] != record_id:
            raise ValueError(f"{record_id} changed during the decision")
        rec = records[i]
        if rec["status"] != "review" and (verdict, rec["status"]) != ("drop", "passed"):
            raise ValueError(f"{record_id} is {rec['status']}, so it cannot {verdict}")
        if verdict == "pass":
            links = [{"url": u, "title": u} for u in sources]
            pages = topic_pages(category_info(rec["category"]), rec.get("topic"))
            new = {**rec, "status": "passed", "checked_by": "person",
                   "sources": select_sources(links + rec.get("sources", []), pages)}
            problems = validate(new, published=True)
            if problems:
                raise ValueError(f"{record_id} cannot pass: {'; '.join(problems)}")
        else:
            new = {**rec, "status": "dropped", "checked_by": None}
        save_vacancies(path, records)
        new["note"] = (rec.get("note", "") + " | decided by hand").strip(" |")
        records[i] = new
        write_batch(path, records)
        save_vacancies(path, records)
        return new

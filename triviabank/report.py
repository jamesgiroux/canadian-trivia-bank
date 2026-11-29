"""Render a batch and its review evidence for GitHub."""

import hashlib
import html
import re
from collections import Counter
from urllib.parse import quote

from . import bank, check, run, wiki


def escape(value):
    text = " ".join(str(value).replace("\u2014", "-").split())
    text = re.sub(r"([\\`*_\[\]|~#$])", r"\\\1", html.escape(text, quote=False))
    return re.sub(r"^(\d+)([.)])(?= )|^([-+])(?= )",
                  lambda m: (m[1] or "") + "\\" + (m[2] or m[3]), text)


def link(source):
    title = escape(source["title"])
    if not bank.valid_link(source["url"]):
        return title
    url = quote(source["url"], safe=":/?&=#%+@,;~!$*-._")
    return f"[{title}]({html.escape(url, quote=False)})"


def weak_sources(rec):
    """What each counted source says, if fewer than two share enough words with the question. Otherwise None."""
    question = wiki.terms(rec["question"]) - {bank.normalize(w) for w in check.key_words(rec["answer"])}
    counted = {s["url"] for s in rec["sources"]}
    agree = [e for e in rec.get("evidence", []) if e["says"] == rec["answer"] and e["url"] in counted]
    strong = {bank.source_group(e["url"]) for e in agree if len(question & wiki.terms(
        e["title"].removeprefix("Wikidata: "), e["quote"])) >= 0.34 * max(1, len(question))}
    return agree if len(strong) < 2 else None


def weak_markdown(path, passed):
    """Questions for a person to read. This list does not pass or drop any."""
    weak = [(r, weak_sources(r)) for r in passed]
    weak = [(r, agree) for r, agree in weak if agree is not None]
    lines = [f"# Batch {escape(path.stem)}: sources to read", "", f"Questions to read: {len(weak)}", "",
             "Each of these questions passed, but fewer than two of its sources share many words with it.",
             "A person must read them and decide if both sources support the answer. This list does not pass or drop any."]
    for rec, agree in weak:
        lines += ["", f"## {escape(rec['question'])}", "", f"Answer: {escape(rec['answer'])} · ID: {escape(rec['id'])}", ""]
        lines += [f"- {link(e)}: {escape(e['quote'])}" for e in agree] or ["No saved text from its sources."]
    return "\n".join(lines) + "\n"


def duration(seconds):
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def markdown(path, records, passed, cats, counts):
    places = {c: len(slots) for c, slots in counts.items() if c != run.FALLBACK}
    tries = Counter({c: sum(slots) for c, slots in counts.items()})
    tries["general"] += tries.pop(run.FALLBACK, 0)
    tries |= Counter(r["category"] for r in records)
    by_category = Counter(r["category"] for r in passed)
    total, tried = len(passed), tries.total()
    seconds = sum(r.get("seconds", 0) for r in records)
    rate = f"{100 * total / tried:.1f}%" if tried else "n/a"
    per = f"{seconds / total:.1f} s" if total else "n/a"
    hours = f"{seconds / total * 1000 / 3600:.1f} h" if total else "n/a"
    lines = [f"# Batch {escape(path.stem)}", "", f"- Passed: {total}", f"- Tried: {tried}",
             f"- Pass rate: {rate}", f"- Run time: {duration(seconds)}",
             f"- Time per passed question: {per}", f"- Estimated time for 1,000 passed questions: {hours}",
             "", "| Category | Chosen by | Places | Tried | Passed |", "|---|---|---:|---:|---:|"]
    short, added = [], []
    for cid, cat in cats.items():
        name = escape(cat["name"])
        owner = "James" if cat["core"] else "added"
        n = places.get(cid, 0)
        lines.append(f"| {name} | {owner} | {n} | {tries[cid]} | {by_category[cid]} |")
        if by_category[cid] < n:
            short.append(f"{name} ({by_category[cid]} of {n})")
        if not cat["core"]:
            added.append(name)
    lines += ["", "Short of places: " + (", ".join(short) or "none"),
              "", "Added categories: " + (", ".join(added) or "none")]
    number = 0
    for cid, cat in cats.items():
        questions = [r for r in passed if r["category"] == cid]
        if questions:
            lines += ["", "## " + escape(cat["name"])]
        for r in questions:
            number += 1
            indent = " " * len(f"{number}. ")
            lines += ["", f"{number}. {escape(r['question'])}", ""]
            options = [r["answer"], *r["wrong"]]
            options.sort(key=lambda o: hashlib.sha256((r["id"] + o).encode()).digest())
            for option in options:
                label = escape(option)
                if option == r["answer"]:
                    label = f"**{label} (correct)**"
                lines.append(indent + "- " + label)
            details = ["Difficulty: " + escape(r["difficulty"])]
            if r["decade"]:
                details.append("Decade: " + escape(r["decade"]))
            details.append("Sources: " + ", ".join(map(link, r["sources"])))
            if r["origin"]["credit"]:
                details.append("Credit: " + escape(r["origin"]["credit"]))
            details.append("ID: " + escape(r["id"]))
            lines.extend(["", indent + " · ".join(details)])
    return "\n".join(lines) + "\n"

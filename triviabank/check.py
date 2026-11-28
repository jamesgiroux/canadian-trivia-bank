"""Checks one question against Wikipedia and Wikidata with the local model."""

import json

from . import bank, web, wiki

JUDGE_SYSTEM = """You check one multiple-choice quiz question against numbered evidence \
from Wikipedia and Wikidata. Judge from the evidence only, not from memory.

- answer_correct: true only if the evidence shows the given answer is correct.
- supporting_sources: the ids (like "S2") of every source that states the fact \
plainly. A source that only mentions the answer, without the fact, does not count.
- wrong_options_wrong: true only if none of the three wrong options is also a correct \
answer, as far as the evidence and plain common knowledge show.
- current: true if the fact is still true today and will not change soon.
- note: one short sentence. Say what is wrong if anything is."""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "answer_correct": {"type": "boolean"},
        "supporting_sources": {"type": "array", "items": {"type": "string"}},
        "wrong_options_wrong": {"type": "boolean"},
        "current": {"type": "boolean"},
        "note": {"type": "string"},
    },
    "required": ["answer_correct", "supporting_sources", "wrong_options_wrong", "current", "note"],
}


def gather(rec, get=web.get_json, max_articles=4):
    """Return numbered sources: [{id, title, url, text}].

    Calls: two searches that return intros, the full text of the best article,
    and its Wikidata item (plus labels not seen before).
    """
    wanted, key = _words(rec)
    # The answer alone finds the wrong page ("Eight" finds "8"), so pair it with
    # the question's key words. Take hits from both searches in turn.
    hits = [wiki.search(f'{rec["answer"]} {key}', 3, get=get),
            wiki.search(rec["question"], 3, get=get)]
    pages = []
    for page in [p for pair in zip(*hits) for p in pair] + hits[0] + hits[1]:
        if page["url"] not in {p["url"] for p in pages}:
            pages.append(page)
    pages = pages[:max_articles]
    if not pages:
        return []
    return _number(_sources(pages, wanted, get))


def more_sources(rec, sources, get=web.get_json):
    """A second search, for a question where only one source agreed.

    It searches the answer as an exact phrase with the question's key words,
    and returns new sources numbered after `sources`.
    """
    wanted, key = _words(rec)
    seen = {s["url"] for s in sources}
    pages = [p for p in wiki.search(f'"{rec["answer"]}" {key}', 3, get=get) if p["url"] not in seen]
    extra = [s for s in _sources(pages, wanted, get) if s["url"] not in seen]
    return _number(extra, start=len(sources) + 1)


def _words(rec):
    wanted = wiki.terms(rec["question"], rec["answer"])
    key = [w for w in bank.normalize(rec["question"]).split() if w in wanted][:6]
    return wanted, " ".join(key)


def _sources(pages, wanted, get):
    """Full text for the first page, intros for the rest, and the first page's Wikidata."""
    if not pages:
        return []
    pages = [wiki.article(pages[0]["title"], get=get) or pages[0], *pages[1:]]
    sources = [{"title": p["title"], "url": p["url"], "text": wiki.passages(p["text"], wanted)}
               for p in pages]
    if pages[0]["qid"]:
        sources.append(wiki.wikidata(pages[0]["qid"], wanted, get=get))
    return sources


def _number(sources, start=1):
    for i, s in enumerate(sources, start):
        s["id"] = f"S{i}"
    return sources


def judge(rec, sources, verdict):
    """Apply the pass rule to the model's verdict. Return (status, cited sources, note)."""
    by_id = {s["id"]: s for s in sources}
    cited = []
    for sid in verdict.get("supporting_sources", []):
        s = by_id.get(sid.strip())
        if s and s["url"] not in {c["url"] for c in cited}:
            cited.append(s)
    answer = bank.normalize(rec["answer"])
    answer_in_text = any(answer and answer in bank.normalize(s["text"]) for s in cited)
    failed = [reason for ok, reason in (
        (verdict.get("answer_correct"), "evidence does not show the answer is correct"),
        (verdict.get("wrong_options_wrong"), "a wrong option may also be correct"),
        (verdict.get("current"), "the fact may be out of date"),
        (len(cited) >= 2, f"only {len(cited)} source(s) agree"),
        (answer_in_text, "no cited source names the answer"),
    ) if not ok]
    note = verdict.get("note", "").strip()
    if failed:
        note = "; ".join(failed) + (f". Model: {note}" if note else "")
    status = "review" if failed else "passed"
    keep = (cited or sources)[:2]
    return status, [{"url": s["url"], "title": s["title"]} for s in keep], note


def check(rec, chat, get=web.get_json):
    """Return a copy of `rec` with status passed or review, sources and a note."""
    sources = gather(rec, get=get)
    if not sources:
        return {**rec, "status": "review", "sources": [], "note": "no evidence found"}
    verdict = ask(rec, sources, chat)
    status, kept, note = judge(rec, sources, verdict)
    if status == "review" and short_of_sources(sources, verdict):
        extra = more_sources(rec, sources, get=get)
        if extra:
            sources += extra
            verdict = ask(rec, sources, chat)
            status, kept, note = judge(rec, sources, verdict)
    note = (rec.get("note", "") + " | check: " + note).strip(" |")
    return {**rec, "status": status, "sources": kept, "note": note}


def ask(rec, sources, chat):
    user = json.dumps({"question": rec["question"], "answer": rec["answer"],
                       "wrong_options": rec["wrong"]}, ensure_ascii=False)
    user += "\n\nEvidence:\n" + "\n\n".join(
        f"[{s['id']}] {s['title']} ({s['url']})\n{s['text']}" for s in sources)
    return chat(JUDGE_SYSTEM, user, JUDGE_SCHEMA, temperature=0)


def short_of_sources(sources, verdict):
    """True when the model accepts the answer but fewer than two sources state it."""
    urls = {s["id"]: s["url"] for s in sources}
    cited = {urls[i.strip()] for i in verdict.get("supporting_sources", []) if i.strip() in urls}
    return bool(verdict.get("answer_correct") and verdict.get("wrong_options_wrong")
                and verdict.get("current") and len(cited) < 2)

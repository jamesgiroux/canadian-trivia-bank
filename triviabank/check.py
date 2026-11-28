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


def gather(rec, get=web.get_json, max_articles=4, max_wikidata=1):
    """Return numbered sources: [{id, title, url, text}]."""
    wanted = wiki.terms(rec["question"], rec["answer"])
    # The answer alone finds the wrong page ("Eight" finds "8"), so pair it with
    # the question's key words. Take hits from both searches in turn.
    key = [w for w in bank.normalize(rec["question"]).split() if w in wanted][:6]
    hits = [wiki.search(f'{rec["answer"]} {" ".join(key)}', 3, get=get),
            wiki.search(rec["question"], 3, get=get)]
    titles = []
    for pair in zip(*hits, strict=False):
        titles += [t for t in pair if t not in titles]
    titles += [t for h in hits for t in h if t not in titles]
    sources, qids = [], []
    for t in titles:
        if len(sources) >= max_articles:
            break
        art = wiki.article(t, get=get)
        if not art or any(s["url"] == art["url"] for s in sources):
            continue
        sources.append({"title": art["title"], "url": art["url"],
                        "text": wiki.passages(art["text"], wanted)})
        if art["qid"] and len(qids) < max_wikidata:
            qids.append(art["qid"])
    sources += [wiki.wikidata(q, wanted, get=get) for q in qids]
    for i, s in enumerate(sources, 1):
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
    user = json.dumps({"question": rec["question"], "answer": rec["answer"],
                       "wrong_options": rec["wrong"]}, ensure_ascii=False)
    user += "\n\nEvidence:\n" + "\n\n".join(
        f"[{s['id']}] {s['title']} ({s['url']})\n{s['text']}" for s in sources)
    verdict = chat(JUDGE_SYSTEM, user, JUDGE_SCHEMA, temperature=0)
    status, kept, note = judge(rec, sources, verdict)
    note = (rec.get("note", "") + " | check: " + note).strip(" |")
    return {**rec, "status": status, "sources": kept, "note": note}

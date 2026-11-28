"""Checks one question against Wikipedia and Wikidata with the local model.

1. Wording: the model sees only the question and its options, like a player. A
   question that does not make sense on its own is dropped.
2. Sources: the model reads each source on its own and does not know which option
   is marked correct. It picks the option the source states and copies the exact
   sentence. Code confirms that the sentence is in the source and names the
   option. A second call checks that the sentence alone proves the option.
3. Two sources must agree with the answer, and none may disagree.
4. A last call checks the wrong options and whether the fact is current.
"""

import json

from . import bank, web, wiki

NOT_STATED = "not stated"

READ_SYSTEM = """You get one quiz question, four options and one text. Use only the \
text, never your own knowledge.

- option: the option that the text states is the answer. Use "not stated" when the \
text does not plainly state the fact that the question asks for. A text that only \
mentions an option, or says something related, is "not stated".
- quote: the sentence or line from the text that states the fact, copied exactly, \
word for word. It must name the option. Leave it empty for "not stated"."""

PROVE_SYSTEM = """You get a quiz question, an answer, and a quote from a page with its \
title. Decide if the quote alone proves the answer. Use the title only to know what \
words like "it" or "the club" mean. Do not use your own knowledge.

- missing: each part of the fact that the question asks for and the quote does not \
state, such as a name, date, place or link between two things. Write "nothing" if \
the quote states all of it. Example: for "Which city hosted the 1988 Winter Olympics?", \
the quote "Calgary is a city in Alberta" misses the link to the Olympics.
- proves: true only if nothing is missing."""

PROVE_SCHEMA = {"type": "object", "required": ["missing", "proves"], "properties": {
    "missing": {"type": "string"}, "proves": {"type": "boolean"}}}

WORDING_SYSTEM = """You are a player in a family pub quiz. You hear only this question and \
its four options. You have no article or other context.

- missing: what the question leaves out, so that you cannot tell which show, film, \
event, team, person or place it is about. Write "nothing" if nothing is missing. \
Example: "Who scored the winning goal in the final?" leaves out which final.
- mistakes: mistakes in grammar or sense, or "none". Example: "What is the tallest \
building, the CN Tower, in metres?" should be "How tall is the CN Tower?".
- clear: true only if nothing is missing and there are no mistakes."""

WORDING_SCHEMA = {"type": "object", "required": ["missing", "mistakes", "clear"], "properties": {
    "missing": {"type": "string"}, "mistakes": {"type": "string"}, "clear": {"type": "boolean"}}}

REVIEW_SYSTEM = """You review one multiple-choice quiz question for a family pub quiz. \
The answer was checked already. Use the evidence and well-established knowledge.

- options: for each of the three wrong options, say if it could also be a correct \
answer to the question as it is worded. Think about older names, shared records, \
other meanings and loose wording. If in doubt, set also_correct to true.
- current: true if the fact is still true today and will not change soon. Records \
that can be broken are not current.
- about_canada: true if the question is about a Canadian place, person, event, \
animal, food or thing.
- note: one short sentence. Say what is wrong if anything is."""

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "options": {"type": "array", "minItems": 3, "maxItems": 3, "items": {
            "type": "object",
            "properties": {"option": {"type": "string"}, "why": {"type": "string"},
                           "also_correct": {"type": "boolean"}},
            "required": ["option", "why", "also_correct"]}},
        "current": {"type": "boolean"},
        "about_canada": {"type": "boolean"},
        "note": {"type": "string"},
    },
    "required": ["options", "current", "about_canada", "note"],
}

# Words in an answer that a source may write another way ("86 metres", "86 m").
LOOSE = set("""sir dr the metre metres kilometre kilometres kilogram kilograms m km kg
year years percent a an of and""".split())
NUMBERS = {w: str(n) for n, w in enumerate("""zero one two three four five six seven
eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen
nineteen twenty""".split())}


def key_words(text):
    """Words that must match, with number words as digits."""
    words = [NUMBERS.get(w, w) for w in bank.normalize(text).split()]
    return {w for w in words if w not in LOOSE} or set(words)


def read_source(rec, source, chat):
    """Return {url, title, says, quote}: what one source says, read blind.

    `says` is an option, or NOT_STATED when the quote cannot be confirmed.
    """
    options = sorted([rec["answer"], *rec["wrong"]])
    schema = {"type": "object", "required": ["option", "quote"], "properties": {
        "option": {"type": "string", "enum": [*options, NOT_STATED]},
        "quote": {"type": "string"}}}
    out = chat(READ_SYSTEM, json.dumps({"question": rec["question"], "options": options},
                                       ensure_ascii=False)
               + f"\n\nText: {source['title']}\n{source['text']}", schema, temperature=0)
    says, quote = out.get("option", NOT_STATED), out.get("quote", "").strip()
    real = (quote and bank.normalize(quote) in bank.normalize(source["text"])
            and key_words(says) <= key_words(quote))
    if says not in options or not real or not proves(rec, says, quote, source, chat):
        says, quote = NOT_STATED, ""
    return {"url": source["url"], "title": source["title"], "says": says, "quote": quote}


def proves(rec, option, quote, source, chat):
    out = chat(PROVE_SYSTEM, json.dumps({"question": rec["question"], "answer": option,
                                         "page_title": source["title"], "quote": quote},
                                        ensure_ascii=False), PROVE_SCHEMA, temperature=0)
    return out.get("proves") is True


def wording_problem(rec, chat):
    """Why a player could not understand the question, or None."""
    options = sorted([rec["answer"], *rec["wrong"]])
    out = chat(WORDING_SYSTEM, json.dumps({"question": rec["question"], "options": options},
                                          ensure_ascii=False), WORDING_SCHEMA, temperature=0)
    if out.get("clear") is True:
        return None
    return f"missing: {out.get('missing')}; mistakes: {out.get('mistakes')}"


def check(rec, chat, get=web.get_json):
    """Return a copy of `rec` with status passed, review or dropped, sources and a note."""
    unclear = wording_problem(rec, chat)
    if unclear:
        return {**rec, "status": "dropped",
                "note": (rec.get("note", "") + " | unclear wording, " + unclear).strip(" |")}
    sources = gather(rec, get=get)
    readings = [read_source(rec, s, chat) for s in sources]
    if sum(r["says"] == rec["answer"] for r in readings) == 1:
        extra = more_sources(rec, sources, get=get)
        sources += extra
        readings += [read_source(rec, s, chat) for s in extra]
    agree = [r for r in readings if r["says"] == rec["answer"]]
    conflict = [r for r in readings if r["says"] not in (rec["answer"], NOT_STATED)]
    failed = []
    if len(agree) < 2:
        failed.append(f"only {len(agree)} source(s) agree")
    failed += [f"{r['title']} says {r['says']}" for r in conflict]

    canadian, note = rec["canadian"], ""
    if not failed:  # the last check only matters when the sources agree
        review = chat(REVIEW_SYSTEM, review_prompt(rec, agree), REVIEW_SCHEMA,
                      temperature=0, think="medium")
        canadian, note = bool(review.get("about_canada")), review.get("note", "").strip()
        failed += review_problems(rec, review)
    text = "; ".join(failed) or "passed"
    if note:
        text += f". Model: {note}"
    return {**rec, "status": "review" if failed else "passed", "canadian": canadian,
            "checked_by": None if failed else "model",
            "sources": [{"url": r["url"], "title": r["title"]} for r in agree[:2]],
            "evidence": [r for r in readings if r["says"] != NOT_STATED],
            "note": (rec.get("note", "") + " | check: " + text).strip(" |")}


def review_prompt(rec, agree):
    return json.dumps({"question": rec["question"], "answer": rec["answer"],
                       "wrong_options": rec["wrong"],
                       "evidence": [f"{r['title']}: {r['quote']}" for r in agree]},
                      ensure_ascii=False)


def review_problems(rec, review):
    """Reasons the last check rejects the question. Missing fields count as problems."""
    verdicts = {bank.normalize(o.get("option", "")): o for o in review.get("options", [])}
    problems = []
    for wrong in rec["wrong"]:
        verdict = verdicts.get(bank.normalize(wrong))
        if verdict is None or verdict.get("also_correct") is not False:
            problems.append(f"wrong option may also be correct: {wrong}")
    if not review.get("current"):
        problems.append("the fact may be out of date")
    return problems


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

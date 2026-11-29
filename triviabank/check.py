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
import re
import unicodedata
from urllib.error import HTTPError
from urllib.parse import quote as urlquote

from . import bank, web, wiki

TITLES_SYSTEM = """Suggest one to three exact English Wikipedia article titles that \
state the answer to this question. Put the main person, place or thing named in the \
question first, and the answer second. Example: for "What is the capital of Peru?" \
and "Lima", suggest "Peru" and "Lima"."""
TITLES_SCHEMA = {"type": "object", "required": ["titles"], "properties": {
    "titles": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3}}}

MAIN_FACT = """The main fact is the link between the answer and the main thing that the \
question asks about. Other details in the question, such as a year, a place, a setting \
or a description, only help people to recognize it. The text does not need to state \
them, because they are checked later. But if the text contradicts one of them, it does \
not count."""

READ_SYSTEM = """You get one quiz question, four options and one text. Use only the \
text, never your own knowledge.

""" + MAIN_FACT + """

- option: the option that the text states is the answer for the main fact. Use "not \
stated" when the text does not plainly state the main fact. A text that only \
mentions an option, or says something related, is "not stated".
- If the text plainly states a different answer from all four options, choose \
"another answer" and put that answer in other_answer. If the text explicitly denies
that one of the options answers the question, choose "ruled out" and copy that
option into other_answer. Otherwise leave other_answer empty.
- quote: the sentence or line from the text that states the fact, copied exactly, \
word for word. The page title may identify the subject of the sentence. Leave the \
quote empty for "not stated"."""

PROVE_SYSTEM = """You get a quiz question, an answer, and a quote from a page with its \
title. Decide if the quote alone proves the answer. Use the title only to know what \
words like "it" or "the club" mean. Do not use your own knowledge.

""" + MAIN_FACT + """

- missing: each part of the main fact that the quote omits, and any detail that it \
contradicts. Leave out other details. Write "nothing" if there is nothing to list. Examples: for "Which city hosted the 1988 Winter Olympics?", \
the quote "Calgary is a city in Alberta" misses the link to the Olympics. For "Which \
Toronto tower, 553 metres tall, opened in 1976?", the quote "The CN Tower opened in \
1976" misses nothing.
- proves: true only if nothing is missing and nothing is contradicted."""

PROVE_SCHEMA = {"type": "object", "required": ["missing", "proves"], "properties": {
    "missing": {"type": "string"}, "proves": {"type": "boolean"}}}

DENIAL_SYSTEM = """Does the quote explicitly deny that the supplied answer answers
the question? Use the title only to identify the subject. In missing, give what
is missing or contradicted, or "nothing" for an explicit denial. Set proves to
true only if the quote proves the denial."""

WORDING_SYSTEM = """You are a player in a family pub quiz. You hear only this question and \
its four options. You have no article or other context. Judge only if you can \
understand the question. Do not judge if it is true, and do not try to answer it.

- missing: a name that the question refers to but does not give, such as "the show" \
or "the final" with no name. Write "nothing" if there is none. The thing that the \
question asks for is never missing. Examples: "Who scored the winning goal in the \
final?" does not say which final. "In which year did the band Rush form?" and \
"Which singer won the first Juno Award?" miss nothing.
- mistakes: mistakes in grammar, sense or Canadian spelling (US "center" should be \
"centre"), or "none". The spelling of a proper name or a title is not a mistake. Example: "What is the tallest \
building, the CN Tower, in metres?" should be "How tall is the CN Tower?".
- clear: true only if nothing is missing and there are no mistakes."""

WORDING_SCHEMA = {"type": "object", "required": ["missing", "mistakes", "clear"], "properties": {
    "missing": {"type": "string"}, "mistakes": {"type": "string"}, "clear": {"type": "boolean"}}}

REVIEW_SYSTEM = """You review one multiple-choice quiz question for a family pub quiz. \
The answer was checked already. Use the evidence and well-established knowledge.

- options: copy each wrong option exactly and say if it could also be a correct \
answer to the question as it is worded. Think about older names, shared records, \
other meanings and loose wording. If in doubt, set also_correct to true.
- details_true: true only if every detail in the question is true, such as names, \
ages, dates and places. If you are not sure, set it to false.
- current: true if the fact is still true today and will not change soon. Records \
that can be broken are not current.
- about_canada: true if the question is about a Canadian place, person, event, \
animal, food or thing.
- fits_category: true only when the question is mainly about the category itself, as its brief says, and not only about something related to it. If a decade is given, the question must also be about something from that decade.
- options_good: true only if each wrong option is the same kind of thing as the answer, fits every limit in the question (such as place, period or type), and is believable to someone who does not know the answer. False if an option is silly or gives the answer away, or if an option is a person who is not a public figure.
- arguable: true if a well-informed person could fairly give another answer, or if the answer depends on a definition or can change and the question has no date for it.
- fun: true only if a Canadian family with teens would enjoy knowing, guessing or talking about the fact. False for a dull date, number, definition or school formula, for a question that gives away its own answer, or for a detail that only experts know.
- difficulty: easy, medium or hard for a Canadian family with teens. Easy: most of them know it. Medium: some know it or can work it out. Hard: few know it.
- family_safe: suitable for a family with teens of 13 and up.
- private_person: about a private person, including someone known only from a meme
  or a viral video, or any child.
- note: one short sentence. Say what is wrong if anything is."""

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "options": {"type": "array", "minItems": 3, "maxItems": 3, "items": {
            "type": "object",
            "properties": {"option": {"type": "string"}, "why": {"type": "string"},
                           "also_correct": {"type": "boolean"}},
            "required": ["option", "why", "also_correct"]}},
        "details_true": {"type": "boolean"},
        "current": {"type": "boolean"},
        "about_canada": {"type": "boolean"},
        "fits_category": {"type": "boolean"},
        "options_good": {"type": "boolean"},
        "arguable": {"type": "boolean"},
        "fun": {"type": "boolean"},
        "difficulty": {"type": "string", "enum": list(bank.DIFFICULTIES)},
        "family_safe": {"type": "boolean"},
        "private_person": {"type": "boolean"},
        "note": {"type": "string"},
    },
    "required": ["options", "details_true", "current", "about_canada", "fits_category",
                 "options_good", "arguable", "fun", "difficulty", "family_safe", "private_person", "note"],
}

# Words in an answer that a source may write another way ("86 metres", "86 m").
LOOSE = set("sir dr the a an of and".split())
UNITS = {"metre": "m", "metres": "m", "kilometre": "km", "kilometres": "km",
         "kilogram": "kg", "kilograms": "kg", "years": "year", "percent": "%"}
NUMBERS = {w: str(n) for n, w in enumerate("""zero one two three four five six seven
eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen
nineteen twenty""".split())}
QUOTES = str.maketrans({**dict.fromkeys("‘’‚‛", "'"), **dict.fromkeys("“”„‟", '"')})
PUNCTUATION = QUOTES | str.maketrans(dict.fromkeys("‐‑‒–\u2014―−", "-"))


def key_words(text, keep_units=False):
    """Words that must match, with number words as digits."""
    text = unicodedata.normalize("NFKD", text.translate(PUNCTUATION).casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = {NUMBERS.get(w, UNITS.get(w, w))
             for w in re.findall(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)|[^\W\d_]+|%", text)}
    ignored = LOOSE if keep_units else LOOSE.union(UNITS.values())
    return words - ignored or words


def matched_quote(text, quote):
    """The whole paragraph that holds the quote. A fact can need two sentences, and a denial can be next to the quote."""
    parts = quote.translate(PUNCTUATION).split()
    if not parts:
        return ""
    pattern = r"\s+".join(map(re.escape, parts))
    if re.match(r"\w", parts[0][0]):
        pattern = r"(?<!\w)" + pattern
    if re.match(r"\w", parts[-1][-1]):
        pattern += r"(?!\w)"
    source = text.translate(PUNCTUATION)
    # A substring of a signed number or decimal can assert a different fact.
    numbers = re.finditer(r"(?:[+-]\s*)?(?:\d+(?:[.,]\d+)*|[.,]\d+)", source)
    inside_number = {i for n in numbers for i in range(n.start() + 1, n.end())}
    for match in re.finditer(pattern, source, re.I):
        start, end = match.span()
        if start in inside_number or end in inside_number:
            continue
        if "\n" in text[start:end]:
            continue
        left, right = text.rfind("\n", 0, start) + 1, text.find("\n", end)
        return text[left:right if right >= 0 else len(text)]
    return ""


def missing_line(question, sources):
    """The first quoted line of 4 or more words that no source has, or None.

    A title of 4 or more words counts too, because code cannot tell it from a line.
    """
    texts = [f" {bank.normalize(text)} " for s in sources for text in (s["title"], s["quote"])]
    for double, single in re.findall(r"“([^”]*)|‘([^‘]+)’(?!\w)", question):
        line = bank.normalize(double or single)
        if len(line.split()) >= 4 and not any(f" {line} " in text for text in texts):
            return line
    return None


def context(rec):
    cat = bank.category_info(rec["category"])
    return {"category": cat["name"], "brief": cat["brief"], "decade": rec.get("decade")}


def read_source(rec, source, chat):
    """Return {url, title, says, quote}: what one source says, read blind.

    An abstention has no answer or quote.
    """
    options = sorted([rec["answer"], *rec["wrong"]])
    schema = {"type": "object", "required": ["option", "other_answer", "quote"], "properties": {
        "option": {"type": "string", "enum": [*options, bank.NOT_STATED, bank.ANOTHER_ANSWER, bank.RULED_OUT]},
        "other_answer": {"type": "string"},
        "quote": {"type": "string"}}}
    out = chat(READ_SYSTEM, json.dumps({"question": rec["question"], "options": options},
                                       ensure_ascii=False)
               + f"\n\nText: {source['title']}\n{source['text']}", schema, temperature=0)
    quote = matched_quote(source["text"], out["quote"])
    link = {k: source[k] for k in ("url", "title", "listed_url") if k in source}
    choices = {o.translate(QUOTES): o for o in options}
    if out["option"] == bank.RULED_OUT:
        option = choices.get(out["other_answer"].translate(QUOTES))
        says = None
        if quote and option and proves(rec, option, quote, source, chat, DENIAL_SYSTEM):
            if option == rec["answer"]:
                link["denies"] = option
    else:
        choice = choices.get(out["option"].translate(QUOTES), out["option"])
        says = proven_answer(rec, source, {**out, "option": choice}, quote, chat)
    return {**link, "group": bank.source_group(link["url"]), "says": says,
            "quote": quote if says or "denies" in link else ""}


def proven_answer(rec, source, reply, quote, chat):
    choice = reply["option"]
    if not quote or choice == bank.NOT_STATED:
        return None
    named = key_words(source["title"] + "\n" + quote)
    if choice == bank.ANOTHER_ANSWER:
        choice = reply["other_answer"].strip()
        if not key_words(choice) or not key_words(choice) <= key_words(quote):
            return None
        answer = rec["answer"]
        words, correct = key_words(choice, keep_units=True), key_words(answer, keep_units=True)
        if choice != answer and (words <= correct or correct <= words) and key_words(answer) <= named:
            if proves(rec, answer, quote, source, chat):
                return answer
    if choice not in (bank.NOT_STATED, bank.ANOTHER_ANSWER, bank.RULED_OUT) and key_words(choice) <= named:
        if proves(rec, choice, quote, source, chat):
            return choice
    return None


def proves(rec, option, quote, source, chat, system=PROVE_SYSTEM):
    prompt = json.dumps({"question": rec["question"], "answer": option,
                         "page_title": source["title"], "quote": quote}, ensure_ascii=False)
    for temperature in (0, 0.3):
        out = chat(system, prompt, PROVE_SCHEMA, temperature=temperature)
        missing = out["missing"].strip().casefold()
        complete = missing == "nothing"
        if missing and out["proves"] is complete:
            return complete
    return False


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
    sources = gather(rec, chat, get=get)
    readings = [read_source(rec, s, chat) for s in sources]
    if len({r["group"] for r in readings if r["says"] == rec["answer"]}) == 1:
        extra = more_sources(rec, sources, get=get)
        readings += [read_source(rec, s, chat) for s in extra]
    evidence = [r for r in readings if r["quote"]]
    agree = [r for r in evidence if r["says"] == rec["answer"]]
    conflict = [r for r in evidence if r["says"] != rec["answer"]]
    failed = []
    cat = bank.category_info(rec["category"])
    pages = bank.topic_pages(cat, rec.get("topic"))
    selected = bank.select_sources(agree, pages)
    if len(selected) < 2:
        failed.append(f"only {len(selected)} source(s) agree")
    if cat.get("needs_page") and not any(bank.listed(r, pages) for r in selected):
        failed.append("no listed page of this topic agrees")
    line = missing_line(rec["question"], selected)
    if line:
        failed.append(f"no counted source has the quoted line: {line}")

    canadian, note = rec["canadian"], ""
    difficulty = rec["difficulty"]
    if not failed:
        try:
            review = chat(REVIEW_SYSTEM, review_prompt(rec, evidence), REVIEW_SCHEMA,
                          temperature=0, think="medium")
        except RuntimeError as exc:
            failed.append(f"invalid final check: {exc}")
        else:
            canadian, note = review.get("about_canada") is True, review["note"].strip()
            if review.get("difficulty") in bank.DIFFICULTIES:
                difficulty = review["difficulty"]
            else:
                failed.append("invalid final difficulty")
            failed += review_problems(rec, review)
    status = "dropped" if failed else "review" if conflict else "passed"
    failed += [f"{r['title']} {reading_verdict(r)}" for r in conflict]
    text = "; ".join(failed) or "passed"
    if note:
        text += f". Model: {note}"
    return {**rec, "status": status, "canadian": canadian, "difficulty": difficulty,
            "checked_by": "model" if status == "passed" else None,
            "sources": [{k: v for k, v in r.items() if k not in ("says", "quote")} for r in selected],
            "evidence": evidence,
            "note": (rec.get("note", "") + " | check: " + text).strip(" |")}


def reading_verdict(reading):
    return "rules out " + reading["denies"] if "denies" in reading else "says " + reading["says"]


def review_prompt(rec, evidence):
    return json.dumps({**context(rec), "question": rec["question"], "answer": rec["answer"],
                       "wrong_options": rec["wrong"],
                       "evidence": [f"{r['title']}: {r['quote']}" for r in evidence]},
                      ensure_ascii=False)


def review_problems(rec, review):
    """Reasons the final verdicts reject the question."""
    verdicts = review["options"]
    problems = []
    for key, expected in (("details_true", True), ("fits_category", True), ("family_safe", True),
                          ("private_person", False), ("options_good", True), ("arguable", False), ("fun", True)):
        if review.get(key) is not expected:
            problems.append(f"failed final check: {key}")
    if type(review.get("about_canada")) is not bool:
        problems.append("missing Canadian verdict")
    for wrong in rec["wrong"]:
        matches = [v for v in verdicts if v["option"].translate(QUOTES) == wrong.translate(QUOTES)]
        if len(matches) != 1:
            problems.append(f"expected one exact verdict for {wrong}")
        elif matches[0]["also_correct"] is not False:
            problems.append(f"wrong option may also be correct: {wrong}")
    if len(verdicts) != len(rec["wrong"]):
        problems.append("expected one verdict per wrong option")
    if review["current"] is not True:
        problems.append("the fact may be out of date")
    return problems


def gather(rec, chat, get=web.get_json, max_articles=5):
    """Read likely articles in full, then fill the remaining places with search intros."""
    wanted, key = _words(rec)
    prompt = json.dumps({**context(rec), "question": rec["question"], "answer": rec["answer"]}, ensure_ascii=False)
    titles = rec.get("titles") or chat(TITLES_SYSTEM, prompt, TITLES_SCHEMA, temperature=0)["titles"]
    pages = []
    for title in dict.fromkeys(titles):
        page = wiki.article(title, get=get)
        if page:
            pages.append(page)
    hits = wiki.search(f'{rec["answer"].translate(QUOTES)} {key}', max_articles, get=get)
    if not pages and hits:
        hits[0] = wiki.article(hits[0]["title"], get=get) or hits[0]
    pages = distinct_pages(pages + hits)[:max_articles]
    sources = page_sources(pages, wanted)
    sources += [wiki.wikidata(p["qid"], wanted, get=get) for p in pages[:2] if p["qid"]]
    cat = bank.category_info(rec["category"])
    if cat.get("extra") == "wiktionary":
        words = [rec["answer"], *re.findall(r"“([^”\s]+)”", rec["question"]),
                 *(w for w in rec["wrong"] if len(w.split()) == 1)]
        for word in dict.fromkeys(w.translate(QUOTES) for w in words):
            # Wiktionary titles are case-sensitive: the word page is "asterisk", not "Asterisk".
            page = (wiki.article(word[:1].lower() + word[1:], get=get, api=wiki.WIKTIONARY_API)
                    or word[:1].isupper() and wiki.article(word, get=get, api=wiki.WIKTIONARY_API))
            if page:
                sources.append({**page, "text": wiki.passages(page["text"], wanted, min_length=0)})
    if cat.get("extra") == "wikiquote":
        # The answer can be the speaker or the work. The titles usually name the other one.
        for title in dict.fromkeys([rec["answer"], *titles]):
            page = wiki.article(title.translate(QUOTES), get=get, api=wiki.WIKIQUOTE_API)
            if page:
                sources.append({**page, "text": wiki.passages(page["text"], wanted, min_length=0)})
    if cat.get("extra") == "bible":
        sources.extend(bible_sources(prompt, chat, get))
    for url in bank.topic_pages(cat, rec.get("topic")):
        page = web.page(url)
        if page:
            sources.insert(0, {**page, "listed_url": url,
                               "text": wiki.passages(page["text"], wanted, min_length=0)})
    return _number(distinct_pages(sources))


def bible_sources(prompt, chat, get):
    refs = chat("Suggest one to three relevant Bible verse references, such as Genesis 6:14-16.",
                prompt, {"type": "object", "required": ["references"], "properties": {
                    "references": {"type": "array", "items": {"type": "string"},
                                   "minItems": 1, "maxItems": 3}}}, temperature=0)
    for ref in dict.fromkeys(refs["references"][:3]):
        url = "https://bible-api.com/" + urlquote(ref, safe="")
        try:
            verse = get(url, {"translation": "web"})
        except HTTPError as exc:
            if exc.code != 404:
                raise
            exc.close()
            continue
        if verse.get("text"):
            yield {"url": url + "?translation=web", "group": "bible", "text": verse["text"],
                   "title": verse.get("reference", ref) + " (World English Bible)"}


def more_sources(rec, sources, get=web.get_json):
    """A second search, for a question where only one source agreed.

    It searches the answer as an exact phrase with the question's key words,
    and returns new sources numbered after `sources`.
    """
    wanted, key = _words(rec)
    seen = {s["url"] for s in sources}
    pages = [p for p in wiki.search(f'"{rec["answer"].translate(QUOTES)}" {key}', 3, get=get) if p["url"] not in seen]
    if pages:
        pages[0] = wiki.article(pages[0]["title"], get=get) or pages[0]
    extra = page_sources(distinct_pages(pages, seen), wanted)
    return _number(extra, start=len(sources) + 1)


def _words(rec):
    wanted = wiki.terms(rec["question"], rec["answer"])
    key = [w for w in bank.normalize(rec["question"]).split() if w in wanted][:6]
    return wanted, " ".join(key)


def distinct_pages(pages, seen=()):
    urls = set(seen)
    result = []
    for page in pages:
        if page["url"] not in urls:
            urls.add(page["url"])
            result.append(page)
    return result


def page_sources(pages, wanted):
    return [{"title": p["title"], "url": p["url"], "text": wiki.passages(p["text"], wanted)}
            for p in pages]


def _number(sources, start=1):
    for i, s in enumerate(sources, start):
        s["id"] = f"S{i}"
        s["group"] = bank.source_group(s["url"])
    return sources

"""Refine Open Trivia DB questions and write original ones from sources."""

import json
import re
import sys
from collections import Counter

from . import bank, llm, web, wiki

STYLE = """The questions are for a Canadian family pub quiz. Players are 13 or older, \
so pitch them at teens and adults. One person reads each question out loud, then \
each player picks one of four options on a phone.

Rules for every question:
- The question is mainly about its category, not only something related to it.
- The fact is fun to know, guess or talk about. Avoid dates. Ask for one only when the date itself is surprising.
- Nobody could fairly argue for another answer. Give a date or place if the answer needs one.
- Each wrong option fits every limit in the question and would fool someone who does not know the answer. Never use a person who is not a public figure.
- Suitable for a family with teens of 13 and up. Never ask about a private person,
  someone known only from a meme or a viral video, or any child.
- Canadian spelling: colour, centre, metre, favourite, defence, travelled.
- Metric units: kilometres, kilograms, degrees Celsius. Never miles, feet, pounds or Fahrenheit.
- The fact is settled and will not change. No current office holders, records that \
can be broken, "currently", "latest", "as of" or counts that grow.
- Each question asks for one fact. Cut details that are not needed to answer it: \
ask "What is the official language of Peru?", not "What is the official, most common \
language of Peru?".
- Exactly one option is correct. The three wrong options are clearly wrong, but \
plausible, and the same kind of thing as the answer.
- The question makes sense read out loud with no other context: name the film, \
event, team or person it asks about. Do not list the options in the question. \
No "all of the above", "none of these" or "which is NOT".
- Plain words. The question has at most 25 words. Each option has at most 6 words.
- Never use an em dash. Use a comma or a full stop.
- Nothing cruel, sexual or about drugs."""

QUESTION_PROPS = {
    "question": {"type": "string"},
    "answer": {"type": "string"},
    "wrong": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3},
    "difficulty": {"type": "string", "enum": list(bank.DIFFICULTIES)},
}

REFINE_SCHEMA = {
    "type": "object",
    "properties": {"action": {"type": "string", "enum": ["keep", "rewrite", "drop"]},
                   "reason": {"type": "string"}, **QUESTION_PROPS},
    "required": ["action", "reason", *QUESTION_PROPS],
}

GENERATE_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object", "properties": QUESTION_PROPS, "required": list(QUESTION_PROPS)}}},
    "required": ["questions"],
}

REFINE_SYSTEM = STYLE + """

You get one question from Open Trivia DB. Most good quiz questions are about the \
world, not Canada. Keep world facts that people in Canada know or would enjoy guessing.

Choose one action:
- keep: only when the question already follows every rule, with no spelling \
mistakes, odd capital letters or awkward words.
- rewrite: the fact is good, but something breaks a rule: a spelling mistake, US \
spelling, imperial units, "NOT", "which of the following", awkward wording, odd \
capitals, two facts in one question, extra details, or weak wrong options. Fix it \
and keep the same fact.
- drop: it does not fit the supplied category or decade, it is niche (track lists, featured \
artists, minor film trivia, video games), it is out of date, it is ambiguous, or you \
are not sure it is true.

Examples:
- "Who wrote Rhapsody in Blue?": keep, a world-famous piece.
- "Gannymede is the largest moon of which planet?": rewrite, fix the spelling to Ganymede.
- "Which of these songs did Men at Work NOT make?": rewrite to ask which song they did make.
- "What is the opening track on Lorde's Pure Heroine?": drop, too niche.

Give a short reason. Always fill every field; for drop, copy the original."""


TOPICS_SYSTEM = """You suggest exact English Wikipedia article titles for a Canadian \
family quiz. Each title is one specific, well-known subject in the requested category \
that teens and adults in Canada have heard of: a place, person, event, animal, thing, \
word or work. Mix famous subjects with some that people can work out. Never suggest \
a broad subject or the category name itself.

Good: "Bay of Fundy", "Terry Fox", "Canadarm", "Great Barrier Reef", "Rosetta Stone".
Bad: "Geography", "History of Canada", "Sport", "Art", "Australia"."""

TOPICS_SCHEMA = {"type": "object", "required": ["topics"],
                 "properties": {"topics": {"type": "array", "items": {"type": "string"}}}}

GENERATE_SYSTEM = STYLE + """

You get source text. Write questions about the article's main subject whose answer \
the text states plainly. Ask about its best-known facts. Use only facts from the \
text, not from memory. Write your own wording, do not copy sentences. Pick facts a \
Canadian family would find interesting, not minor details or definitions. Do not \
put the answer, or most of it, in the question. The wrong options are the same kind \
of thing as the answer: if the answer is a city, the wrong options are cities. Make \
sure the text does not show any wrong option to be correct. Mix the difficulty. Follow the supplied category and decade."""


SPELLING = dict(pair.split(":") for pair in """center:centre centers:centres centered:centred
color:colour colors:colours colored:coloured colorful:colourful favorite:favourite favorites:favourites
flavor:flavour flavors:flavours gray:grey harbor:harbour harbors:harbours honor:honour honors:honours
honored:honoured humor:humour labor:labour neighbor:neighbour neighbors:neighbours
neighborhood:neighbourhood rumor:rumour rumors:rumours theater:theatre theaters:theatres
kilometer:kilometre kilometers:kilometres centimeter:centimetre centimeters:centimetres
millimeter:millimetre millimeters:millimetres meters:metres liter:litre liters:litres
traveled:travelled traveling:travelling traveler:traveller travelers:travellers
defense:defence offense:offence jewelry:jewellery""".split())


def canadian_spelling(text):
    # Only lower-case words change, so names such as "Pearl Harbor" stay as they are.
    return re.sub(r"\b[a-z]+\b", lambda m: SPELLING.get(m[0], m[0]), text)


def choose_decade(cat, records):
    counts = Counter(r.get("decade") for r in records
                     if r["status"] == "passed" and r["category"] == cat["id"])
    return min(cat.get("decades", []), key=lambda d: counts[d], default=None)


def instructions(cat, decade):
    text = f"Category: {cat['name']}. {cat['brief']}"
    if decade:
        text += f" Decade: {decade}."
    if cat["id"] != "american-pop-culture":
        text += " Exclude facts known only in the United States."
    return text


def dropped_item(item, category, decade, note):
    return {**_record(item, category, decade, "opentdb", note), "status": "dropped"}


def refine(item, category, chat, decade=None):
    """Turn one Open Trivia DB item into a record. Dropped items keep the original text."""
    user = instructions(bank.category_info(category), decade) + "\n" + json.dumps(item, ensure_ascii=False)

    try:
        out = chat(REFINE_SYSTEM, user, REFINE_SCHEMA)
    except RuntimeError as exc:
        return dropped_item(item, category, decade, f"refinement failed: {exc}")
    try:
        action = out["action"]
        if action == "drop":
            return dropped_item(item, category, decade, "refine: " + out["reason"])
        if action not in ("keep", "rewrite"):
            raise ValueError(f"unknown action {action!r}")
        rec = _record(out, category, decade, "opentdb", f"refine {action}: {out['reason']}")
    except (KeyError, ValueError, TypeError) as exc:
        return dropped_item(item, category, decade, f"refinement failed: {exc}")
    rec = validated(rec)
    if rec["status"] == "dropped":
        return dropped_item(item, category, decade, rec["note"])
    return rec


def topic_titles(cat, count, used, prompt, chat):
    chosen = [t["title"] for t in cat.get("topics", [])]
    unused = [title for title in chosen if title not in used]
    yield from unused
    if cat.get("needs_page"):
        yield from (title for title in chosen if title in used)
        return
    prior = ", ".join(sorted(used.union(chosen))[-80:]) or "none"
    try:
        # Ask for spare titles: some have no article, or were used before.
        reply = chat(TOPICS_SYSTEM, f"{prompt} Suggest {count + 9} titles. Already used: {prior}",
                     TOPICS_SCHEMA, temperature=0.8)
        suggestions = list(reply["topics"])
    except (RuntimeError, KeyError, TypeError, ValueError) as exc:
        print(f"  skipping topic suggestions: {exc}", file=sys.stderr)
        return
    yield from suggestions


def generate(category, count, used_urls, chat, get=web.get_json, per_article=2, decade=None):
    cat = bank.category_info(category)
    prompt = instructions(cat, decade)
    used = {wiki.title_of(u) for u in used_urls}
    titles = topic_titles(cat, count, used, prompt, chat)
    for title in titles:
        art = wiki.article(title, get=get)
        if not art or art["url"] in used_urls and not cat.get("needs_page"):
            continue
        text = art["text"][:6000]
        for url in bank.topic_pages(cat, title):
            page = web.page(url)
            if page:
                text += "\n\n" + page["text"][:3000]
        if len(text) < 1500:
            continue
        amount = min(count, per_article)
        try:
            out = chat(GENERATE_SYSTEM, f"{prompt} Write {amount} questions.\n"
                       f"Article: {art['title']}\n\n{text}", GENERATE_SCHEMA, temperature=0.5)
            questions = out["questions"][:amount]
        except llm.BadReply:
            raise
        except (RuntimeError, KeyError, TypeError, ValueError) as exc:
            print(f"  skipping {art['title']}: {exc}", file=sys.stderr)
            continue
        for q in questions:
            try:
                rec = _record(q, category, decade, "original", "generated from " + art["url"])
            except (KeyError, TypeError, ValueError) as exc:
                print(f"  skipping malformed question from {title}: {exc}", file=sys.stderr)
                continue
            rec = validated(rec)
            rec["topic"] = title
            used_urls.add(art["url"])
            count -= 1
            yield rec
            if count == 0:
                return


def _record(q, category, decade, origin, note):
    spell = canadian_spelling
    if bank.category_info(category).get("extra") == "wiktionary":
        spell = str  # a spelling question can be about the US spelling
    return bank.new_record(spell(q["question"]), spell(q["answer"]), [spell(w) for w in q["wrong"]],
                           category, q["difficulty"], False, origin, note, decade)


def validated(rec):
    problems = bank.validate(rec)
    if problems:
        rec["status"] = "dropped"
        rec["note"] += " | invalid: " + "; ".join(problems)
    return rec

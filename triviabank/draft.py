"""Drafts questions: refines Open Trivia DB questions and writes new Canadian ones."""

import json
import sys

from . import bank, web, wiki

STYLE = """The questions are for a Canadian family pub quiz. Players are 13 or older, \
so pitch them at teens and adults. One person reads each question out loud, then \
each player picks one of four options on a phone.

Rules for every question:
- Canadian spelling: colour, centre, metre, favourite, defence, travelled.
- Metric units: kilometres, kilograms, degrees Celsius. Never miles, feet, pounds or Fahrenheit.
- The fact is settled and will not change. No current office holders, records that \
can be broken, "currently", "latest", "as of" or counts that grow.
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
    "category": {"type": "string", "enum": list(bank.CATEGORIES)},
    "difficulty": {"type": "string", "enum": list(bank.DIFFICULTIES)},
    "canadian": {"type": "boolean"},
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
capitals, or weak wrong options. Fix it and keep the same fact.
- drop: the fact is mainly known in the United States (US states, US politicians, \
US radio and TV, American football, US brands), it is niche (track lists, featured \
artists, minor film trivia, video games), it is out of date, it is ambiguous, or you \
are not sure it is true.

Examples:
- "Who wrote Rhapsody in Blue?": keep, a world-famous piece.
- "Gannymede is the largest moon of which planet?": rewrite, fix the spelling to Ganymede.
- "Which of these songs did Men at Work NOT make?": rewrite to ask which song they did make.
- "What is the opening track on Lorde's Pure Heroine?": drop, too niche.
- "Which NFL team won Super Bowl XX?": drop, only known in the United States.

Give a short reason. Always fill every field; for drop, copy the original."""


TOPICS_SYSTEM = """You suggest English Wikipedia article titles for a Canadian family \
quiz. Each title is one specific, well-known Canadian subject that teens and adults in \
Canada have heard of: a place, person, event, animal, food, invention, team, book, \
film or song. Never suggest a broad subject or the category name itself.

Good: "Bay of Fundy", "Terry Fox", "Nanaimo bar", "Canadarm", "Anne of Green Gables", \
"Battle of Vimy Ridge", "Common loon", "Insulin", "Rideau Canal".
Bad: "Geography", "History of Canada", "Sport", "Canadian cuisine", "Canada"."""

TOPICS_SCHEMA = {"type": "object", "required": ["topics"],
                 "properties": {"topics": {"type": "array", "items": {"type": "string"}}}}

GENERATE_SYSTEM = STYLE + """

You get the text of one Wikipedia article. Write questions about the article's main \
subject whose answer the text states plainly. Ask about its best-known facts. Use only facts from the text, not from memory. Write your \
own wording, do not copy sentences. Pick facts a Canadian family would find \
interesting, not minor details or definitions. The wrong options are the same kind \
of thing as the answer: if the answer is a city, the wrong options are cities. Make sure the text does not show any wrong option to \
be correct. Mix the difficulty. Set the category that fits the question best. Set canadian to true only when the \
question is about a Canadian place, person, event, animal, food or thing."""


def refine(item, category, chat):
    """Turn one Open Trivia DB item into a record. Dropped items keep the original text."""
    user = json.dumps({**{k: item[k] for k in ("question", "answer", "wrong", "difficulty")},
                       "category": category}, ensure_ascii=False)
    try:
        out = chat(REFINE_SYSTEM, user, REFINE_SCHEMA)
        if out["action"] != "drop":
            return _record(out, "opentdb", f"refine {out['action']}: {out['reason']}")
        note = "refine: " + out["reason"]
    except (RuntimeError, OSError, KeyError, ValueError, TypeError) as exc:
        note = f"refinement failed: {exc}"
    rec = bank.new_record(item["question"], item["answer"], item["wrong"], category,
                          item["difficulty"], False, "opentdb", note)
    rec["status"] = "dropped"
    return rec


def generate(category, count, used_urls, chat, get=web.get_json, per_article=2):
    """Write up to `count` new Canadian questions in one category.

    The model picks well-known topics, then writes each question from the text of
    one Wikipedia article, so the facts come from the article and not from memory.
    `used_urls` holds articles already used; new ones are added to it.
    """
    used = ", ".join(sorted(wiki.title_of(u) for u in used_urls)[-80:]) or "none"
    topics = chat(TOPICS_SYSTEM, f"Category: {category}. Suggest {count} titles. "
                  f"Do not suggest these, they are used already: {used}",
                  TOPICS_SCHEMA, temperature=0.8)["topics"]
    for topic in topics:
        if count <= 0:
            break
        # No search here: for an unknown title it finds an unrelated article.
        art = wiki.article(topic, get=get)
        if not art or art["url"] in used_urls or len(art["text"]) < 1500:
            continue
        used_urls.add(art["url"])
        try:
            out = chat(GENERATE_SYSTEM, f"Category: {category}. Write {per_article} questions.\n"
                       f"Article: {art['title']}\n\n{art['text'][:6000]}",
                       GENERATE_SCHEMA, temperature=0.5)
            for q in out["questions"][:min(count, per_article)]:
                cat = q["category"] if q["category"] in bank.CATEGORIES else category
                rec = _record({**q, "category": cat}, "original", "generated from " + art["url"])
                if not rec["canadian"]:
                    rec["status"] = "dropped"
                    rec["note"] += " | not about Canada"
                count -= 1
                yield rec
        except (RuntimeError, KeyError, TypeError, ValueError) as exc:
            print(f"  skipping {art['title']}: {exc}", file=sys.stderr)


def _record(q, origin, note):
    rec = bank.new_record(q["question"], q["answer"], q["wrong"], q["category"],
                          q["difficulty"], q.get("canadian", False), origin, note)
    problems = bank.validate(rec)
    if problems:
        rec["status"] = "dropped"
        rec["note"] = note + " | invalid: " + "; ".join(problems)
    return rec

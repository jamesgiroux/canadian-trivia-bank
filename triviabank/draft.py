"""Drafts questions: refines Open Trivia DB questions and writes new Canadian ones."""

import json

from . import bank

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
- The question makes sense read out loud. Do not list the options in the question. \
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


GENERATE_SYSTEM = STYLE + """

Write new questions about Canada: its places, history, people, nature, science, \
sport, arts, food and language. Use only facts you are sure of and that a Wikipedia \
article states plainly. Write your own wording. Do not copy questions from quiz \
sites, books or games. Mix the difficulty: about a third easy, a third medium and a \
third hard. Set canadian to true."""


def refine(item, category, chat):
    """Turn one Open Trivia DB item into a record. Dropped items keep the original text."""
    user = json.dumps({**{k: item[k] for k in ("question", "answer", "wrong", "difficulty")},
                       "category": category}, ensure_ascii=False)
    out = chat(REFINE_SYSTEM, user, REFINE_SCHEMA)
    if out.get("action") == "drop":
        rec = bank.new_record(item["question"], item["answer"], item["wrong"], category,
                              item["difficulty"], False, "opentdb", "refine: " + out.get("reason", ""))
        rec["status"] = "dropped"
        return rec
    return _record(out, "opentdb", f"refine {out.get('action')}: {out.get('reason', '')}")


def generate(category, count, existing, chat):
    """Write up to `count` new Canadian questions in one category."""
    user = (f"Category: {category}. Write {count} questions.\n"
            "Do not repeat any of these existing questions:\n"
            + "\n".join("- " + q for q in existing[-60:]))
    out = chat(GENERATE_SYSTEM, user, GENERATE_SCHEMA, temperature=0.7)
    recs = []
    for q in out.get("questions", [])[:count]:
        q["category"] = category
        q["canadian"] = True
        recs.append(_record(q, "original", "generated"))
    return recs


def _record(q, origin, note):
    rec = bank.new_record(q["question"], q["answer"], q["wrong"], q["category"],
                          q["difficulty"], q.get("canadian", False), origin, note)
    problems = bank.validate(rec)
    if problems:
        rec["status"] = "dropped"
        rec["note"] = note + " | invalid: " + "; ".join(problems)
    return rec

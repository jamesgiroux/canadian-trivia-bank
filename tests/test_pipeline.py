import unittest

from triviabank import bank, check, draft, opentdb, wiki


class OpenTdbTest(unittest.TestCase):
    def test_decodes_url3986(self):
        item = {"question": "Who%20wrote%20%22Anne%22%3F", "correct_answer": "L.%20M.%20Montgomery",
                "incorrect_answers": ["A", "B", "C"], "difficulty": "easy", "category": "Books"}
        self.assertEqual(opentdb.decode(item)["question"], 'Who wrote "Anne"?')

    def test_waits_on_rate_limit_then_returns(self):
        replies = iter([{"response_code": 5}, {"response_code": 0, "results": []}])
        sleeps = []
        out = opentdb.fetch(22, 3, "t", get=lambda *a, **k: next(replies), sleep=sleeps.append)
        self.assertEqual(out, [])
        self.assertEqual(len(sleeps), 2)

    def test_empty_category_returns_nothing(self):
        self.assertEqual(opentdb.fetch(22, 3, "t", get=lambda *a, **k: {"response_code": 4},
                                       sleep=lambda s: None), [])


ITEM = {"question": "How many miles is a marathon?", "answer": "26.2",
        "wrong": ["20", "30", "13.1"], "difficulty": "medium"}


def fake_chat(reply):
    return lambda system, user, schema, **kw: reply


class DraftTest(unittest.TestCase):
    def test_drop_keeps_original_text_and_credit(self):
        r = draft.refine(ITEM, "sport", fake_chat({"action": "drop", "reason": "miles"}))
        self.assertEqual(r["status"], "dropped")
        self.assertEqual(r["question"], ITEM["question"])
        self.assertEqual(r["origin"]["credit"], bank.OPENTDB_CREDIT)

    def test_rewrite_becomes_a_credited_draft(self):
        reply = {"action": "rewrite", "reason": "metric", "question": "How long is a marathon?",
                 "answer": "42.195 km", "wrong": ["40 km", "45 km", "21.1 km"],
                 "category": "sport", "difficulty": "medium", "canadian": False}
        r = draft.refine(ITEM, "sport", fake_chat(reply))
        self.assertEqual(r["status"], "draft")
        self.assertEqual(r["origin"], {"kind": "opentdb", "credit": bank.OPENTDB_CREDIT})
        self.assertEqual(bank.validate(r), [])

    def test_invalid_reply_is_dropped(self):
        reply = {"action": "keep", "reason": "", "question": "Q?", "answer": "A",
                 "wrong": ["A", "B", "C"], "category": "sport", "difficulty": "easy", "canadian": False}
        r = draft.refine(ITEM, "sport", fake_chat(reply))
        self.assertEqual(r["status"], "dropped")
        self.assertIn("invalid", r["note"])

    def test_generate_writes_from_wikipedia_articles(self):
        q = {"question": "What is Canada's national winter sport?", "answer": "Ice hockey",
             "wrong": ["Curling", "Skiing", "Lacrosse"], "category": "food",
             "difficulty": "easy", "canadian": False}
        prompts = []

        def chat(system, user, schema, **kw):
            prompts.append(user)
            if "topics" in schema["properties"]:
                return {"topics": ["Hockey", "Used", "Stub", "Missing"]}
            return {"questions": [q, q, q]}

        def get(url, params):
            if params.get("generator") == "search":  # only reached for titles that are missing
                return {"query": {"pages": [{"title": "Hockey", "index": 1}]}}
            if params["titles"] == "Missing":
                return {"query": {"pages": [{"title": "Missing", "missing": True}]}}
            text = "Ice hockey is the national winter sport of Canada. " * (5 if params["titles"] == "Stub" else 50)
            return {"query": {"pages": [{"title": params["titles"], "extract": text}]}}

        used = {"https://en.wikipedia.org/wiki/Used"}
        recs = draft.generate("sport", 5, used, chat, get=get)
        # Two per article. Used is skipped, Stub is too short, Missing finds Hockey again.
        self.assertEqual(len(recs), 2)
        r = recs[0]
        # The model said "food", a valid category, so it is kept over the requested "sport".
        self.assertEqual((r["category"], r["canadian"], r["origin"]["kind"]), ("food", True, "original"))
        self.assertIsNone(r["origin"]["credit"])
        self.assertEqual(r["note"], "generated from https://en.wikipedia.org/wiki/Hockey")
        self.assertIn("Used", prompts[0])
        self.assertIn("national winter sport", prompts[1])
        self.assertIn("https://en.wikipedia.org/wiki/Hockey", used)


class WikidataValueTest(unittest.TestCase):
    def test_time_is_cut_to_its_precision(self):
        snak = {"datatype": "time", "datavalue": {"type": "time", "value": {
            "time": "+1867-07-01T00:00:00Z", "precision": 9}}}
        self.assertEqual(wiki.snak_value(snak), ("1867", False))

    def test_external_ids_are_skipped(self):
        self.assertIsNone(wiki.snak_value({"datatype": "external-id",
                                           "datavalue": {"type": "string", "value": "x"}}))

    def test_quantity_keeps_unit_id_for_labelling(self):
        snak = {"datatype": "quantity", "datavalue": {"type": "quantity", "value": {
            "amount": "+42.195", "unit": "http://www.wikidata.org/entity/Q828224"}}}
        self.assertEqual(wiki.snak_value(snak), ("42.195 Q828224", False))


REC = bank.new_record("What is the capital of Canada?", "Ottawa",
                      ["Toronto", "Montreal", "Vancouver"], "geography", "easy", True, "original")
SOURCES = [
    {"id": "S1", "title": "Ottawa", "url": "https://en.wikipedia.org/wiki/Ottawa",
     "text": "Ottawa is the capital city of Canada."},
    {"id": "S2", "title": "Wikidata: Canada", "url": "https://www.wikidata.org/wiki/Q16",
     "text": "capital: Ottawa"},
    {"id": "S3", "title": "Toronto", "url": "https://en.wikipedia.org/wiki/Toronto",
     "text": "Toronto is the largest city."},
]
GOOD = {"answer_correct": True, "supporting_sources": ["S1", "S2"],
        "wrong_options_wrong": True, "current": True, "note": "ok"}


class JudgeTest(unittest.TestCase):
    def test_two_agreeing_sources_pass(self):
        status, kept, _ = check.judge(REC, SOURCES, GOOD)
        self.assertEqual(status, "passed")
        self.assertEqual([s["url"] for s in kept], [SOURCES[0]["url"], SOURCES[1]["url"]])

    def test_each_failed_condition_sends_to_review(self):
        for change in ({"supporting_sources": ["S1"]}, {"supporting_sources": ["S1", "S1"]},
                       {"supporting_sources": ["S3", "S9"]}, {"answer_correct": False},
                       {"wrong_options_wrong": False}, {"current": False}):
            status, _, note = check.judge(REC, SOURCES, {**GOOD, **change})
            self.assertEqual(status, "review", change)
            self.assertTrue(note)

    def test_cited_sources_must_name_the_answer(self):
        status, _, note = check.judge(REC, SOURCES, {**GOOD, "supporting_sources": ["S3", "S2"]})
        self.assertEqual(status, "passed")  # S2 names Ottawa
        quiet = [dict(s, text="A city.") for s in SOURCES]
        status, _, note = check.judge(REC, quiet, GOOD)
        self.assertEqual(status, "review")
        self.assertIn("names the answer", note)


class SecondSearchTest(unittest.TestCase):
    def test_one_agreeing_source_triggers_a_second_search(self):
        calls = []

        def get(url, params):
            calls.append(params.get("gsrsearch") or params.get("titles") or params.get("ids"))
            if params.get("generator") == "search":
                title = "Hull City" if params["gsrsearch"].startswith('"') else "Tigers"
                return {"query": {"pages": [{"title": title, "index": 1, "extract": "x"}]}}
            text = {"Tigers": "The Tigers is a nickname used by many sports teams around the world.",
                    "Hull City": "Hull City is an English football club nicknamed the Tigers."}[params["titles"]]
            return {"query": {"pages": [{"title": params["titles"], "extract": text}]}}

        verdicts = iter([{**GOOD, "supporting_sources": ["S1"]},
                         {**GOOD, "supporting_sources": ["S1", "S2"]}])
        rec = bank.new_record("Which English football club is nicknamed the Tigers?", "Hull City",
                              ["Cardiff City", "Bristol City", "Stoke City"], "sport", "medium",
                              False, "original")
        out = check.check(rec, lambda *a, **k: next(verdicts), get=get)
        self.assertEqual(out["status"], "passed")
        self.assertEqual([s["title"] for s in out["sources"]], ["Tigers", "Hull City"])
        self.assertTrue(any(c.startswith('"Hull City"') for c in calls))

    def test_no_second_search_when_the_answer_is_disputed(self):
        self.assertFalse(check.short_of_sources(SOURCES, {**GOOD, "answer_correct": False,
                                                          "supporting_sources": ["S1"]}))
        self.assertTrue(check.short_of_sources(SOURCES, {**GOOD, "supporting_sources": ["S1", "S1"]}))
        self.assertFalse(check.short_of_sources(SOURCES, GOOD))


class CheckEndToEndTest(unittest.TestCase):
    def fake_get(self, url, params):
        if params.get("generator") == "search":
            return {"query": {"pages": [{"title": "Ottawa", "index": 1, "extract": "Ottawa is a city.",
                                         "pageprops": {"wikibase_item": "Q1930"}},
                                        {"title": "Fork", "index": 2, "pageprops": {"disambiguation": ""}}]}}
        if params.get("prop"):
            return {"query": {"pages": [{"title": "Ottawa", "pageprops": {"wikibase_item": "Q1930"},
                                         "extract": "Ottawa is the capital city of Canada, in Ontario."}]}}
        if params.get("props") == "labels|descriptions|claims":
            return {"entities": {"Q1930": {
                "labels": {"en": {"value": "Ottawa"}}, "descriptions": {"en": {"value": "capital city of Canada"}},
                "claims": {"P1376": [{"rank": "normal", "mainsnak": {"datatype": "wikibase-item",
                           "datavalue": {"type": "wikibase-entityid", "value": {"id": "Q16"}}}}]}}}}
        return {"entities": {"P1376": {"labels": {"en": {"value": "capital of"}}},
                             "Q16": {"labels": {"en": {"value": "Canada"}}}}}

    def test_check_saves_two_sources(self):
        seen = {}

        def chat(system, user, schema, **kw):
            seen["user"] = user
            return GOOD

        out = check.check(REC, chat, get=self.fake_get)
        self.assertEqual(out["status"], "passed")
        self.assertEqual(len(out["sources"]), 2)
        self.assertIn("capital of: Canada", seen["user"])
        self.assertNotIn("Fork", seen["user"])  # disambiguation pages are skipped
        self.assertEqual(bank.validate(out, published=True), [])


if __name__ == "__main__":
    unittest.main()

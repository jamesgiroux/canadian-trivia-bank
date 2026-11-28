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
             "difficulty": "easy", "canadian": True}
        foreign = {**q, "question": "Who painted the Mona Lisa?", "canadian": False}
        prompts = []

        def chat(system, user, schema, **kw):
            prompts.append(user)
            if "topics" in schema["properties"]:
                return {"topics": ["Hockey", "Used", "Stub", "Missing"]}
            return {"questions": [q, foreign, q]}

        def get(url, params):
            if params["titles"] == "Missing":
                return {"query": {"pages": [{"title": "Missing", "missing": True}]}}
            text = "Ice hockey is the national winter sport of Canada. " * (5 if params["titles"] == "Stub" else 50)
            return {"query": {"pages": [{"title": params["titles"], "extract": text}]}}

        used = {"https://en.wikipedia.org/wiki/Used"}
        recs = draft.generate("sport", 5, used, chat, get=get)
        # Two per article. Used is skipped, Stub is too short, Missing has no article.
        self.assertEqual([r["status"] for r in recs], ["draft", "dropped"])
        self.assertIn("not about Canada", recs[1]["note"])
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


class WikiTest(unittest.TestCase):
    def test_statements_read_as_property_and_value(self):
        def get(url, params):
            if params["props"] == "labels":
                names = {"P1376": "capital of", "Q16": "Canada"}
                return {"entities": {i: {"labels": {"en": {"value": names[i]}}}
                                     for i in params["ids"].split("|")}}
            claim = {"mainsnak": {"datatype": "wikibase-item", "datavalue": {
                "type": "wikibase-entityid", "value": {"id": "Q16"}}}}
            return {"entities": {"Q1930": {"labels": {"en": {"value": "Ottawa"}},
                                           "claims": {"P1376": [claim, {**claim, "rank": "deprecated"}]}}}}

        self.assertEqual(wiki.wikidata("Q1930", set(), get=get)["text"], "Ottawa: \ncapital of: Canada")

    def test_search_skips_disambiguation_pages(self):
        pages = [{"title": "Fork", "index": 1, "pageprops": {"disambiguation": ""}},
                 {"title": "Ottawa", "index": 2}]
        hits = wiki.search("x", get=lambda url, params: {"query": {"pages": pages}})
        self.assertEqual([h["title"] for h in hits], ["Ottawa"])


REC = bank.new_record("What is the capital of Canada?", "Ottawa",
                      ["Toronto", "Montreal", "Vancouver"], "geography", "easy", False, "original")


def source(title, text):
    return {"id": "S1", "title": title, "url": "https://en.wikipedia.org/wiki/" + title, "text": text}


def reader(option, quote, proves=True):
    def chat(system, user, schema, **kw):
        if system == check.PROVE_SYSTEM:
            return {"missing": "", "proves": proves}
        return {"option": option, "quote": quote}
    return chat


class ReadSourceTest(unittest.TestCase):
    TEXT = "Ottawa is the capital city of Canada. Toronto is larger."

    def read(self, option, quote, rec=REC, text=TEXT):
        return check.read_source(rec, source("X", text), reader(option, quote))["says"]

    def test_real_quote_that_names_the_option_counts(self):
        self.assertEqual(self.read("Ottawa", "Ottawa is the capital city of Canada."), "Ottawa")

    def test_invented_quote_does_not_count(self):
        self.assertEqual(self.read("Ottawa", "Ottawa has been the capital since 1857."), "not stated")

    def test_quote_must_name_the_option(self):
        self.assertEqual(self.read("Ottawa", "Toronto is larger."), "not stated")
        self.assertEqual(self.read("Ottawa", ""), "not stated")

    def test_quote_must_prove_the_answer(self):
        quote = "Ottawa is the capital city of Canada."
        out = check.read_source(REC, source("X", self.TEXT), reader("Ottawa", quote, proves=False))
        self.assertEqual((out["says"], out["quote"]), ("not stated", ""))

    def test_model_never_learns_which_option_is_right(self):
        prompts = []

        def chat(system, user, schema, **kw):
            prompts.append(user)
            return {"option": "not stated", "quote": ""}

        check.read_source(REC, source("X", self.TEXT), chat)
        self.assertIn('"options": ["Montreal", "Ottawa", "Toronto", "Vancouver"]', prompts[0])
        self.assertNotIn("answer", prompts[0])

    def test_units_and_number_words_match(self):
        depth = bank.new_record("How deep is it?", "86 metres", ["1 metre", "2 metres", "3 metres"],
                                "geography", "easy", False, "original")
        text = "The basin is 282 feet (86 m) below sea level, the lowest point."
        self.assertEqual(self.read("86 metres", text, depth, text), "86 metres")
        planets = bank.new_record("How many planets?", "Eight", ["Seven", "Nine", "Ten"],
                                  "science", "easy", False, "original")
        text = "There are 8 planets in the Solar System."
        self.assertEqual(self.read("Eight", text, planets, text), "Eight")


GOOD_REVIEW = {"options": [{"option": w, "why": "", "also_correct": False} for w in REC["wrong"]],
               "current": True, "about_canada": True, "note": "ok"}


class CheckTest(unittest.TestCase):
    """Runs check() with a fake model and fake Wikipedia. Each page says one city."""

    def run_check(self, says, review=GOOD_REVIEW, extra=(), clear=True):
        """`says` and `extra` list the city named by each page of the two searches."""
        pages, searches = {}, []

        def page(i, city):
            pages[f"P{i}"] = f"{city} is the capital city of Canada, says page number {i}."
            return {"title": f"P{i}", "index": i, "extract": pages[f"P{i}"]}

        first = [page(i, c) for i, c in enumerate(says)]
        second = [page(i, c) for i, c in enumerate(extra, 10)]

        def get(url, params):
            if params.get("generator") == "search":
                searches.append(params["gsrsearch"])
                hits = second if params["gsrsearch"].startswith('"') else first
                return {"query": {"pages": hits}}
            return {"query": {"pages": [{"title": params["titles"], "extract": pages[params["titles"]]}]}}

        def chat(system, user, schema, **kw):
            if system == check.REVIEW_SYSTEM:
                return review
            if system == check.WORDING_SYSTEM:
                return {"missing": "the show", "mistakes": "none", "clear": clear}
            if system == check.PROVE_SYSTEM:
                return {"missing": "nothing", "proves": True}
            text = user.split("\n\nText: ")[1].split("\n", 1)[1]
            return {"option": text.split(" is the")[0], "quote": text}

        return check.check(REC, chat, get=get), searches

    def test_two_agreeing_sources_pass(self):
        out, searches = self.run_check(["Ottawa", "Ottawa"])
        self.assertEqual((out["status"], out["checked_by"], out["canadian"]), ("passed", "model", True))
        self.assertEqual(len(out["sources"]), 2)
        self.assertEqual(len(searches), 2)  # no second search needed
        self.assertEqual(bank.validate(out, published=True), [])

    def test_one_agreeing_source_triggers_a_second_search(self):
        out, searches = self.run_check(["Ottawa"], extra=["Ottawa"])
        self.assertEqual(out["status"], "passed")
        self.assertTrue(searches[-1].startswith('"Ottawa"'))
        out, _ = self.run_check(["Ottawa"])
        self.assertEqual(out["status"], "review")
        self.assertIn("only 1 source(s) agree", out["note"])

    def test_a_source_that_disagrees_sends_it_to_review(self):
        out, _ = self.run_check(["Ottawa", "Ottawa", "Toronto"])
        self.assertEqual((out["status"], out["checked_by"]), ("review", None))
        self.assertIn("says Toronto", out["note"])
        self.assertEqual(len(out["evidence"]), 3)

    def test_last_check_can_reject(self):
        also = [{**o, "also_correct": o["option"] == "Toronto"} for o in GOOD_REVIEW["options"]]
        for change, reason in (({"options": also}, "Toronto"), ({"options": []}, "Vancouver"),
                               ({"current": False}, "out of date")):
            out, _ = self.run_check(["Ottawa", "Ottawa"], {**GOOD_REVIEW, **change})
            self.assertEqual(out["status"], "review", change)
            self.assertIn(reason, out["note"])

    def test_unclear_question_is_dropped_before_any_search(self):
        out, searches = self.run_check(["Ottawa", "Ottawa"], clear=False)
        self.assertEqual((out["status"], searches), ("dropped", []))
        self.assertIn("the show", out["note"])

    def test_no_sources_goes_to_review(self):
        out, _ = self.run_check([])
        self.assertEqual((out["status"], out["sources"]), ("review", []))


if __name__ == "__main__":
    unittest.main()

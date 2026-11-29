import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from triviabank import bank, check, draft, opentdb, wiki


class OpenTdbTest(unittest.TestCase):
    def test_decodes_url3986(self):
        item = {"question": "Who%20wrote%20%22Anne%22%3F", "correct_answer": "L.%20M.%20Montgomery",
                "incorrect_answers": ["A", "B", "C"], "difficulty": "easy", "category": "Books"}
        self.assertEqual(opentdb.decode(item)["question"], 'Who wrote "Anne"?')

    def test_waits_on_rate_limit_then_returns(self):
        replies = iter([{"response_code": 5}, {"response_code": 0, "results": []}])
        out = opentdb.fetch(22, 3, "t", get=lambda *a, **k: next(replies))
        self.assertEqual(out, [])

    def test_empty_category_returns_nothing(self):
        self.assertEqual(opentdb.fetch(22, 3, "t", get=lambda *a, **k: {"response_code": 4}), [])


ITEM = {"question": "How many miles is a marathon?", "answer": "26.2",
        "wrong": ["20", "30", "13.1"], "difficulty": "medium"}


def fake_chat(reply):
    return lambda system, user, schema, **kw: reply


class DraftTest(unittest.TestCase):
    def test_generation_and_refinement_include_the_new_style_rules(self):
        for prompt in (draft.GENERATE_SYSTEM, draft.REFINE_SYSTEM):
            for rule in ("mainly about its category", "fun to know, guess or talk about",
                         "only when the date itself is surprising", "Nobody could fairly argue",
                         "fits every limit", "Never use a person who is not a public figure"):
                self.assertIn(rule, prompt)

    def test_us_spelling_becomes_canadian_except_in_names_and_spelling_questions(self):
        reply = {"action": "keep", "reason": "", "question": "What color is the theater at Pearl Harbor?",
                 "answer": "gray", "wrong": ["red", "blue", "green"], "difficulty": "easy"}
        r = draft.refine(ITEM, "general", fake_chat(reply))
        self.assertEqual((r["question"], r["answer"]),
                         ("What colour is the theatre at Pearl Harbor?", "Grey"))
        self.assertEqual(r["status"], "draft")
        r = draft.refine(ITEM, "english", fake_chat(reply))
        self.assertEqual(r["question"], reply["question"])

    def test_validation_failure_is_not_a_bad_model_reply(self):
        chat = fake_chat({**REC, "action": "keep", "reason": "fits"})
        with mock.patch.object(bank, "validate", side_effect=ValueError("invalid category data")), \
                self.assertRaisesRegex(ValueError, "invalid category data"):
            draft.refine(ITEM, "sports", chat)
        art = {"title": "One", "url": "https://example.org/one", "text": "article " * 300}
        with mock.patch.object(wiki, "article", return_value=art), \
                mock.patch.object(bank, "validate", side_effect=RuntimeError("validation failed")), \
                self.assertRaisesRegex(RuntimeError, "validation failed"):
            list(draft.generate("sports", 1, set(), mock.Mock(side_effect=[
                {"topics": ["One"]}, {"questions": [REC]}])))
    def test_invalid_topic_reply_yields_no_draft_but_offline_propagates(self):
        for reply in (RuntimeError("bad JSON"), {}):
            chat = mock.Mock(side_effect=[reply])
            self.assertEqual(list(draft.generate("sports", 1, set(), chat)), [])
        with self.assertRaises(OSError):
            list(draft.generate("sports", 1, set(), mock.Mock(side_effect=OSError("offline"))))
    def test_configured_topics_decades_and_family_prompts(self):
        cat = dict(id="art", name="Public art", brief="Sculpture outdoors.", core=True,
                   decades=["80s", "90s"], needs_page=True, topics=[
                       {"title": t, "pages": ["https://example.org/" + t]} for t in ("One", "Two")])
        config = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cats.json"
        config.write_text(json.dumps([cat]))
        self.enterContext(mock.patch.object(bank, "CATEGORY_FILE", config, create=True))
        art = {"title": "Two", "url": "https://en.wikipedia.org/wiki/Two", "text": "article " * 300}
        self.enterContext(mock.patch.object(wiki, "article", return_value=art))
        self.enterContext(mock.patch.object(draft.web, "page", create=True,
                                          return_value={"text": "Listed page passage"}))
        chat = mock.Mock(return_value={"questions": [REC]})
        used = {"https://en.wikipedia.org/wiki/One"}
        history = [dict(category="art", decade="80s", status="passed")]
        self.assertEqual(draft.choose_decade(cat, history), "90s")
        r, = draft.generate("art", 1, used, chat, decade="90s")
        self.assertEqual((r["category"], r["topic"], r["decade"]), ("art", "Two", "90s"))
        self.assertIn("Listed page passage", chat.call_args.args[1])
        self.assertIn("Write 1", chat.call_args.args[1])
        chat.return_value = {"action": "rewrite", "reason": "fit", **REC}
        self.assertEqual(draft.refine(ITEM, "art", chat, decade="90s")["category"], "art")
        for call in chat.call_args_list:
            prompt = " ".join(call.args[:2])
            for term in ("Public art", "Sculpture outdoors.", "90s", "13", "private person",
                         "meme", "viral video", "child"):
                self.assertIn(term, prompt)

    def test_refine_connection_failure_can_be_retried(self):
        with self.assertRaises(OSError):
            draft.refine(ITEM, "sports", mock.Mock(side_effect=OSError("offline")))

    def test_generate_connection_failure_can_retry_the_same_article(self):
        used = set()
        chat = mock.Mock(side_effect=[{"topics": ["One"]}, OSError("offline")])
        article = {"title": "One", "url": "https://example.org/one", "text": "fact " * 400}
        with mock.patch.object(wiki, "article", return_value=article), self.assertRaises(OSError):
            list(draft.generate("sports", 1, used, chat))
        self.assertEqual(used, set())

    def test_refinement_error_keeps_credited_original(self):
        r = draft.refine(ITEM, "sports", mock.Mock(side_effect=RuntimeError("bad reply")))
        self.assertEqual((r["question"], r["answer"], r["wrong"]),
                         (ITEM["question"], ITEM["answer"], ITEM["wrong"]))
        self.assertEqual((r["status"], r["origin"]["credit"]), ("dropped", bank.OPENTDB_CREDIT))
        self.assertIn("bad reply", r["note"])

    def test_generation_yields_before_later_article_and_continues_after_bad_reply(self):
        seen = []

        def chat(system, user, schema, **kw):
            if "topics" in schema["properties"]:
                return {"topics": ["One", "Two", "Three"]}
            if "Article: Two\n" in user:
                raise RuntimeError("bad reply")
            return {"questions": [{**REC, "question": seen[-1] + "?", "canadian": True}]}

        def get(url, params):
            seen.append(params["titles"])
            return {"query": {"pages": [{"title": seen[-1], "extract": "article " * 300}]}}

        records = draft.generate("world-history", 2, set(), chat, get=get)
        self.assertEqual(next(records)["question"], "One?")
        self.assertEqual(seen, ["One"])
        self.assertEqual([r["question"] for r in records], ["Three?"])

    def test_drop_keeps_original_text_and_credit(self):
        r = draft.refine(ITEM, "sports", fake_chat({"action": "drop", "reason": "miles"}))
        self.assertEqual(r["status"], "dropped")
        self.assertEqual(r["question"], ITEM["question"])
        self.assertEqual(r["origin"]["credit"], bank.OPENTDB_CREDIT)

    def test_rewrite_becomes_a_credited_draft(self):
        reply = {"action": "rewrite", "reason": "metric", "question": "How long is a marathon?",
                 "answer": "42.195 km", "wrong": ["40 km", "45 km", "21.1 km"],
                 "category": "sports", "difficulty": "medium", "canadian": False}
        r = draft.refine(ITEM, "sports", fake_chat(reply))
        self.assertEqual(r["status"], "draft")
        self.assertEqual(r["origin"], {"kind": "opentdb", "credit": bank.OPENTDB_CREDIT})
        self.assertEqual(bank.validate(r), [])

    def test_invalid_reply_is_dropped(self):
        reply = {"action": "keep", "reason": "", "question": "Q?", "answer": "A",
                 "wrong": ["A", "B", "C"], "category": "sports", "difficulty": "easy", "canadian": False}
        r = draft.refine(ITEM, "sports", fake_chat(reply))
        self.assertEqual(r["status"], "dropped")
        self.assertIn("invalid", r["note"])
        self.assertEqual((r["question"], r["answer"], r["origin"]["credit"]),
                         (ITEM["question"], ITEM["answer"], bank.OPENTDB_CREDIT))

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
        recs = list(draft.generate("sports", 5, used, chat, get=get))
        # Two per article. Used is skipped, Stub is too short, Missing has no article.
        self.assertEqual([r["status"] for r in recs], ["draft", "draft"])
        r = recs[0]
        self.assertEqual((r["category"], r["origin"]["kind"]), ("sports", "original"))
        self.assertIsNone(r["origin"]["credit"])
        self.assertEqual(r["note"], "generated from https://en.wikipedia.org/wiki/Hockey")
        self.assertIn("Used", prompts[0])
        self.assertIn("national winter sport", prompts[1])
        self.assertIn("https://en.wikipedia.org/wiki/Hockey", used)


class WikidataValueTest(unittest.TestCase):
    def test_unsupported_or_missing_precision_cannot_supply_a_day(self):
        for precision in (8, 12, None):
            value = {"time": "+1980-01-01T00:00:00Z", "precision": precision}
            self.assertIsNone(wiki.snak_value({"datavalue": {"type": "time", "value": value}}))

    def test_bce_dates_keep_sign_and_full_year(self):
        for precision, expected in ((9, "-44"), (10, "-44-03"), (11, "-44-03-15")):
            snak = {"datavalue": {"type": "time", "value": {
                "time": "-0044-03-15T00:00:00Z", "precision": precision}}}
            self.assertEqual(wiki.snak_value(snak), (expected, False))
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
    def test_qualifiers_keep_dates_and_labelled_roles(self):
        def item(qid):
            return {"datavalue": {"type": "wikibase-entityid", "value": {"id": qid}}}

        def get(url, params):
            if params["props"] == "labels":
                names = {"P1": "capital", "Q2": "Oldtown", "P3": "end time",
                         "P4": "cast member", "Q5": "Tom Cruise", "P6": "character role",
                         "Q7": "Ethan Hunt"}
                return {"entities": {i: {"labels": {"en": {"value": names[i]}}}
                                     for i in params["ids"].split("|")}}
            end = {"datavalue": {"type": "time", "value": {
                "time": "+1900-01-01T00:00:00Z", "precision": 9}}}
            return {"entities": {"Q1": {"claims": {
                "P1": [{"mainsnak": item("Q2"), "qualifiers": {"P3": [end]}}],
                "P4": [{"mainsnak": item("Q5"), "qualifiers": {"P6": [item("Q7")]}}]}}}}

        text = wiki.wikidata("Q1", set(), get=get)["text"]
        self.assertIn("capital: Oldtown (end time: 1900)", text)
        self.assertIn("cast member: Tom Cruise (character role: Ethan Hunt)", text)

    def test_labels_prefer_english_then_mul_and_refresh_cached_ids(self):
        calls = []

        def get(url, params):
            calls.append((params["ids"], params["languages"]))
            ids = params["ids"].split("|")
            ents = {i: {"labels": {"mul": {"value": "Shared " + i}}} for i in ids}
            if params["props"] != "labels":
                ents["Q1"]["claims"] = {"P1": [{"mainsnak": {"datavalue": {
                    "type": "wikibase-entityid", "value": {"id": "Q2"}}}}]}
            else:
                if "P1" in ents:
                    ents["P1"]["labels"]["en"] = {"value": "English property"}
            return {"entities": ents}

        with tempfile.TemporaryDirectory() as tmp:
            labels = Path(tmp) / "labels.json"
            labels.write_text('{"Q2": "Q2"}')
            with mock.patch.object(wiki, "LABELS_FILE", labels), mock.patch.object(wiki, "_labels", {}), \
                    mock.patch.object(wiki.web, "get_json", get):
                out = wiki.wikidata("Q1", set(), get=get)
            self.assertEqual(out["text"], "Shared Q1: \nEnglish property: Shared Q2")
            self.assertEqual(json.loads(labels.read_text())["Q2"], "Shared Q2")
        self.assertEqual(calls, [("Q1", "en|mul"), ("P1", "en|mul"), ("Q2", "en|mul")])

    def test_big_item_keeps_the_claims_about_the_question(self):
        def get(url, params):
            if params["props"] == "labels":
                names = {"P999": "official language", "Q9": "Spanish"}
                return {"entities": {i: {"labels": {"en": {"value": names.get(i, "other " + i)}}}
                                     for i in params["ids"].split("|")}}
            def claim(qid):
                return {"mainsnak": {"datavalue": {"type": "wikibase-entityid", "value": {"id": qid}}}}
            claims = {f"P{n}": [claim("Q1")] for n in range(1, 301)}
            return {"entities": {"Q5": {"claims": {**claims, "P999": [claim("Q9")]}}}}

        text = wiki.wikidata("Q5", {"official", "language"}, get=get)["text"]
        self.assertIn("official language: Spanish", text)

    def test_ranked_passage_keeps_its_sentence_complete(self):
        paragraph = "Earlier events are recounted here. " * 20 + "The role went to Dr. Smith in Cuba."
        text = "This unrelated paragraph has enough words to make the cutoff.\n" + paragraph
        self.assertEqual(wiki.passages(text, {"cuba"}, k=1), paragraph)

    def test_character_name_string_qualifier_is_preserved(self):
        claim = {"mainsnak": {"datavalue": {"type": "wikibase-entityid", "value": {"id": "Q2"}}},
                 "qualifiers": {"P3": [{"datatype": "string", "datavalue": {
                     "type": "string", "value": "Ethan Hunt"}}]}}

        def get(url, params):
            if params["props"] == "labels":
                names = {"P1": "cast member", "Q2": "Tom Cruise", "P3": "character name"}
                return {"entities": {i: {"labels": {"en": {"value": names[i]}}}
                                     for i in params["ids"].split("|")}}
            return {"entities": {"Q1": {"claims": {"P1": [claim]}}}}

        self.assertIn("cast member: Tom Cruise (character name: Ethan Hunt)",
                      wiki.wikidata("Q1", set(), get=get)["text"])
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
                      ["Toronto", "Montreal", "Vancouver"], "canadian-geography", "easy", False, "original")


def source(title, text):
    return {"id": "S1", "title": title, "url": "https://en.wikipedia.org/wiki/" + title, "text": text}


def reader(option, quote, proves=True, other_answer=""):
    def chat(system, user, schema, **kw):
        if system == check.PROVE_SYSTEM:
            return {"missing": "nothing" if proves else "main fact", "proves": proves}
        return {"option": option, "quote": quote, "other_answer": other_answer}
    return chat


class ReadSourceTest(unittest.TestCase):
    TEXT = "Ottawa is the capital city of Canada. Toronto is larger."

    def test_straight_and_curly_source_quotes_match_in_either_direction(self):
        for answer, printed in (("St. John’s", "St. John's"), ("St. John's", "St. John’s")):
            quote = f"The city is {answer}."
            text = f"The city is {printed}."
            self.assertEqual(self.read(printed, quote, {**REC, "answer": answer}, text), answer)

    def test_proof_evidence_and_last_check_get_the_whole_paragraph(self):
        # One sentence can hold half of the fact, and the one before it can deny it.
        paragraph = "The symbol was called “and per se and”. This was slurred to “ampersand”."
        page = source("X", "An earlier line.\n" + paragraph + "\nA later line.")
        chat = mock.Mock(side_effect=[{"option": "Ampersand", "quote": "The symbol was called “and per se and”."},
                                      {"missing": "nothing", "proves": True}])
        rec = {**REC, "answer": "Ampersand"}
        evidence = check.read_source(rec, page, chat)
        self.assertEqual(json.loads(chat.call_args.args[1])["quote"], paragraph)
        self.assertEqual((evidence["says"], evidence["quote"]), ("Ampersand", paragraph))
        self.assertIn(paragraph, json.loads(check.review_prompt(rec, [evidence]))["evidence"][0])

    def test_reading_and_proof_use_the_same_main_fact_rule(self):
        for system in (check.READ_SYSTEM, check.PROVE_SYSTEM):
            self.assertIn(check.MAIN_FACT, system)

    def test_reordered_answer_gets_its_own_proof(self):
        page = source("River", "The river flows from west to east.")
        chat = mock.Mock(side_effect=[
            {"option": "another answer", "other_answer": "west to east", "quote": page["text"]},
            {"proves": False, "missing": "wrong direction"}, {"proves": True, "missing": "nothing"}])
        out = check.read_source({**REC, "answer": "east to west"}, page, chat)
        self.assertEqual(out["says"], "west to east")
        self.assertEqual([json.loads(c.args[1])["answer"] for c in chat.call_args_list[1:]],
                         ["east to west", "west to east"])

    def test_inconsistent_proof_is_retried_then_fails_closed(self):
        page = source("X", "Ottawa is a city.")
        for verdict, missing in ((True, "capital status"), (False, "nothing"), (False, " ")):
            for recovered in (False, True):
                bad = {"proves": verdict, "missing": missing}
                last = {"proves": True, "missing": "nothing"} if recovered else bad
                chat = mock.Mock(side_effect=[{"option": "Ottawa", "quote": page["text"]}, bad, last])
                with self.subTest(verdict=verdict, recovered=recovered):
                    out = check.read_source(REC, page, chat)
                    self.assertEqual((chat.call_count, out["says"]), (3, "Ottawa" if recovered else None))

    def read(self, option, quote, rec=REC, text=TEXT):
        return check.read_source(rec, source("X", text), reader(option, quote))["says"]

    def test_proof_receives_original_typography_case_and_sign(self):
        original = 'The “sample” froze\tat −2.5 °C.'
        quote = 'the "sample" froze at -2.5 °c.'
        rec = {**REC, "answer": "-2.5 °C"}
        chat = mock.Mock(side_effect=[{"option": rec["answer"], "quote": quote, "other_answer": ""},
                                      {"proves": True, "missing": "nothing"}])
        out = check.read_source(rec, source("X", original), chat)
        self.assertEqual(out["quote"], original)
        self.assertEqual(json.loads(chat.call_args.args[1])["quote"], original)

    def test_quote_cannot_drop_sign_digit_decimal_or_word_boundary(self):
        for quote, text in (("It froze at 2.", "It froze at −2."), ("2 °C", "−2 °C"),
                            ("2 °C", "+2 °C"), ("2 °C", "12 °C"), ("2 °C", "0.2 °C"),
                            ("2", "2.5"), ("Ottawa", "Ottawans"), ("Ottawa", "NotOttawa")):
            with self.subTest(quote=quote, text=text):
                answer = "Ottawa" if "Ottawa" in quote else "2"
                self.assertIsNone(self.read(answer, quote, {**REC, "answer": answer}, text))

    def test_fraction_cannot_be_detached_from_signed_number(self):
        quote = ".5 degrees"
        self.assertIsNone(self.read(".5 degrees", quote, {**REC, "answer": quote}, "It was −12.5 degrees."))

    def test_proof_receives_qualifiers_when_reader_copies_only_main_claim(self):
        page = {"title": "Wikidata: Country", "url": "https://www.wikidata.org/wiki/Q1",
                "text": "Country: \ncapital: Ottawa (end time: 1900)"}
        chat = mock.Mock(side_effect=[{"option": "Ottawa", "quote": "capital: Ottawa", "other_answer": ""},
                                      {"proves": False, "missing": "present-day capital"}])
        self.assertIsNone(check.read_source(REC, page, chat)["says"])
        self.assertEqual(json.loads(chat.call_args.args[1])["quote"], page["text"].splitlines()[1])

    def test_page_title_can_supply_name_but_proof_is_required(self):
        quote = "He played Ethan Hunt."
        for proven in (True, False):
            out = check.read_source({**REC, "answer": "Tom Cruise"}, source("Tom Cruise", quote),
                                    reader("Tom Cruise", quote, proves=proven))
            self.assertEqual(out["says"], "Tom Cruise" if proven else None)

    def test_unlisted_answer_must_be_named_and_proven(self):
        quote = "Winnipeg is the capital city of Canada."
        for text, other, proof, expected in ((quote, "Winnipeg", True, "Winnipeg"),
                (quote, "Halifax", True, None), (quote, "Winnipeg", False, None),
                ("A different sentence.", "Winnipeg", True, None)):
            out = check.read_source(REC, source("X", text), reader("another answer", quote, proof, other))
            self.assertEqual(out["says"], expected)

    def test_other_wording_of_correct_option_is_not_a_conflict(self):
        quote = "There are eight planets."
        out = check.read_source({**REC, "answer": "8"}, source("Planets", quote),
                                reader("another answer", quote, other_answer="eight"))
        self.assertIn(out["says"], (None, "8"))

    def test_longer_name_is_an_agreement_only_if_it_proves_the_correct_option(self):
        quote = "The city of Ottawa is the capital of Canada."
        answers = []

        def chat(system, user, schema, **kw):
            if system == check.PROVE_SYSTEM:
                answers.append(json.loads(user)["answer"])
                return {"missing": "nothing", "proves": True}
            return {"option": "another answer", "other_answer": "city of Ottawa", "quote": quote}

        self.assertEqual(check.read_source(REC, source("Capital", quote), chat)["says"], "Ottawa")
        self.assertEqual(answers, ["Ottawa"])

    def test_a_different_unit_can_be_a_proven_unlisted_answer(self):
        quote = "It covers 86 kilometres."

        def chat(system, user, schema, **kw):
            if system == check.PROVE_SYSTEM:
                correct_unit = json.loads(user)["answer"] == "86 kilometres"
                return {"proves": correct_unit, "missing": "nothing" if correct_unit else "unit"}
            return {"option": "another answer", "other_answer": "86 kilometres", "quote": quote}

        out = check.read_source({**REC, "answer": "86 metres"}, source("X", quote), chat)
        self.assertEqual(out["says"], "86 kilometres")

    def test_real_quote_that_names_the_option_counts(self):
        self.assertEqual(self.read("Ottawa", "Ottawa is the capital city of Canada."), "Ottawa")

    def test_invented_quote_does_not_count(self):
        self.assertIsNone(self.read("Ottawa", "Ottawa has been the capital since 1857."))

    def test_quote_must_name_the_option(self):
        text = "Ottawa is the capital city of Canada.\nToronto is larger."
        self.assertIsNone(self.read("Ottawa", "Toronto is larger.", text=text))
        self.assertIsNone(self.read("Ottawa", ""))

    def test_quote_must_prove_the_answer(self):
        quote = "Ottawa is the capital city of Canada."
        out = check.read_source(REC, source("X", self.TEXT), reader("Ottawa", quote, proves=False))
        self.assertEqual((out["says"], out["quote"]), (None, ""))

    def test_model_never_learns_which_option_is_right(self):
        prompts = []

        def chat(system, user, schema, **kw):
            prompts.append(user)
            return {"option": "not stated", "quote": "", "other_answer": ""}

        check.read_source(REC, source("X", self.TEXT), chat)
        self.assertIn('"options": ["Montreal", "Ottawa", "Toronto", "Vancouver"]', prompts[0])
        self.assertNotIn("answer", prompts[0])

    def test_units_and_number_words_match(self):
        depth = bank.new_record("How deep is it?", "86 metres", ["1 metre", "2 metres", "3 metres"],
                                "canadian-geography", "easy", False, "original")
        text = "The basin is 282 feet (86 m) below sea level, the lowest point."
        self.assertEqual(self.read("86 metres", text, depth, text), "86 metres")
        planets = bank.new_record("How many planets?", "Eight", ["Seven", "Nine", "Ten"],
                                  "science", "easy", False, "original")
        text = "There are 8 planets in the Solar System."
        self.assertEqual(self.read("Eight", text, planets, text), "Eight")


GOOD_REVIEW = {"options": [{"option": w, "why": "", "also_correct": False} for w in REC["wrong"]],
               "options_good": True, "arguable": False, "fun": True, "difficulty": "medium",
               "fits_category": True, "family_safe": True, "private_person": False,
               "details_true": True, "current": True, "about_canada": True, "note": "ok"}


class GatherTest(unittest.TestCase):
    def test_supplied_titles_are_read_and_search_still_runs(self):
        rec = {**REC, "titles": ["Ottawa", "Canada"]}
        pages = [{**source(t, "Page text"), "qid": None} for t in [*rec["titles"], "Search hit"]]
        chat = mock.Mock()
        with mock.patch.object(wiki, "article", side_effect=pages[:2]) as article, \
                mock.patch.object(wiki, "search", return_value=pages[2:]) as search:
            found = check.gather(rec, chat)
        chat.assert_not_called()
        self.assertEqual([c.args[0] for c in article.call_args_list], rec["titles"])
        search.assert_called_once()
        self.assertEqual([p["title"] for p in found], ["Ottawa", "Canada", "Search hit"])

    def test_suggested_full_articles_precede_one_search_and_first_item(self):
        rec = {**REC, "question": "What is Cuba's official language?", "answer": "Spanish"}
        calls = []

        def page(title, text):
            return {**source(title, text), "qid": "Q" + title}

        def chat(system, user, schema, **kw):
            calls.append("suggest")
            self.assertIn(rec["question"], user)
            self.assertIn("Spanish", user)
            titles = schema["properties"]["titles"]
            self.assertEqual((titles["minItems"], titles["maxItems"]), (1, 3))
            return {"titles": ["Cuba", "Missing", "Cuban Spanish"]}

        def article(title, **kw):
            calls.append(title)
            if title != "Missing":
                return page(title, "The full article states that the official language is Spanish.")

        def search(query, limit, **kw):
            calls.append("search")
            self.assertIn("Spanish", query)
            self.assertIn("language", query)
            return [page(t, "Search intro") for t in ("Cuba", "A", "B", "C", "D")][:limit]

        with mock.patch.object(wiki, "article", article), mock.patch.object(wiki, "search", search), \
                mock.patch.object(wiki, "wikidata", return_value=source("WD", "facts")) as item:
            found = check.gather(rec, chat)
        self.assertEqual(calls, ["suggest", "Cuba", "Missing", "Cuban Spanish", "search"])
        self.assertEqual([p["title"] for p in found], ["Cuba", "Cuban Spanish", "A", "B", "C", "WD"])
        self.assertIn("full article", found[1]["text"])
        self.assertEqual(item.call_count, 2)
        self.assertEqual([c.args[0] for c in item.call_args_list], ["QCuba", "QCuban Spanish"])

    def test_redirected_fallback_and_intro_count_once(self):
        old, new = [{**source(t, "Intro"), "qid": None} for t in ("Old", "New")]
        article = mock.Mock(side_effect=[None, {**new, "text": "The full article has enough text to be a passage."}])
        with mock.patch.object(wiki, "article", article), mock.patch.object(wiki, "search", return_value=[old, new]):
            pages = check.gather(REC, fake_chat({"titles": ["Missing"]}))
        self.assertEqual([p["url"] for p in pages], [new["url"]])
        self.assertIn("full article", pages[0]["text"])


class CheckTest(unittest.TestCase):
    """Runs check() with a fake model and fake Wikipedia. Each page says one city."""

    def test_last_check_is_asked_about_the_decade(self):
        rec = bank.new_record("Which 1997 film features Jack and Rose?", "Titanic", ["Jaws", "Heat", "Speed"],
                              "decades", "easy", False, "original", decade="80s")
        self.assertIn('"80s"', check.review_prompt(rec, []))
        self.assertIn("decade", check.REVIEW_SYSTEM)

    def test_a_quoted_line_must_be_in_a_counted_source(self):
        line = "I think, therefore I am"
        question = f"Which philosopher wrote the line “{line}”?"
        has = {"title": "A", "quote": "He wrote “I think — therefore I am.”"}
        lacks = {"title": "B", "quote": "Cogito, ergo sum is a statement by Descartes."}
        self.assertIsNone(check.missing_line(question, [lacks, has]))
        self.assertIsNone(check.missing_line(question, [lacks, {"title": line, "quote": "A song."}]))
        near = {"title": "C", "quote": "I think that, therefore, I am."}
        split = {"title": "I think", "quote": "therefore I am."}
        for sources in ([lacks, lacks], [lacks, near], [split, split]):
            self.assertEqual(check.missing_line(question, sources), "i think therefore i am")
        self.assertIsNotNone(check.missing_line(question.replace("“", "‘").replace("”", "’"), [lacks]))
        two = question[:-1] + " and “here is another one”?"
        self.assertEqual(check.missing_line(two, [lacks, has]), "here is another one")
        self.assertEqual(check.missing_line("Who directed ‘All the Presidents’ Men’?", [lacks]), "all the presidents men")
        self.assertIsNone(check.missing_line("Who sang ‘Hey Jude’ and ‘Let It Be’?", [lacks]))
        self.assertIsNone(check.missing_line("Who sang “Life Goes On” in Canada’s Juno show?", [lacks]))

    def test_check_drops_a_question_when_no_counted_source_has_its_line(self):
        page = "Ottawa is the capital of Canada."
        quoted = {**REC, "question": "Which city is called “the coldest capital of all”?"}
        for text, status in ((page, "dropped"), ("Ottawa is the coldest capital of all.", "passed")):
            def chat(system, user, schema, **kw):
                if system == check.WORDING_SYSTEM:
                    return {"clear": True}
                if system == check.READ_SYSTEM:
                    return {"option": "Ottawa", "other_answer": "", "quote": user.rsplit("\n", 1)[1]}
                return {"proves": True, "missing": "nothing"} if system == check.PROVE_SYSTEM else GOOD_REVIEW

            line = "Ottawa is the coldest capital of all." if status == "passed" else page
            with mock.patch.object(check, "gather", return_value=[source("A", page), source("B", line)]):
                out = check.check(quoted, chat)
            self.assertEqual(out["status"], status)
            self.assertEqual("quoted line" in out["note"], status == "dropped")

    def test_quality_verdicts_require_strict_booleans(self):
        for field in ("options_good", "arguable", "fun"):
            for value in (not GOOD_REVIEW[field], int(GOOD_REVIEW[field]), None):
                with self.subTest(field=field, value=value):
                    out, _ = self.run_check(["Ottawa", "Ottawa"], {**GOOD_REVIEW, field: value})
                    self.assertEqual(out["status"], "dropped")
                    self.assertIn(field, out["note"])

    def test_last_check_sets_difficulty_and_drops_an_invalid_rating(self):
        for rating, status in (("medium", "passed"), ("hard", "passed"), ("expert", "dropped")):
            out, _ = self.run_check(["Ottawa", "Ottawa"], {**GOOD_REVIEW, "difficulty": rating})
            self.assertEqual(out["status"], status)
            if status == "passed":
                self.assertEqual(out["difficulty"], rating)

    def test_only_a_verified_denial_of_the_marked_option_conflicts(self):
        for option, quote, verdicts, status in (
                ("Ottawa", "Ottawa is not the capital.", [True], "review"),
                ("Toronto", "Toronto is not the capital.", [True], "passed"),
                ("Ottawa", "Invented Ottawa quote.", [], "passed"),
                ("Ottawa", "Ottawa is not the capital.", [False], "passed"),
                ("Ottawa", "Ottawa is not the capital.", [None, None], "passed"),
                ("Ottawa", "Ottawa is not the capital.", [None, True], "review")):
            with self.subTest(option=option, quote=quote, verdicts=verdicts):
                remaining = list(verdicts)
                yes = "Ottawa is the capital of Canada."
                pages = [source("A", yes), source("B", yes),
                         source("C", f"{option} is not the capital.")]

                def chat(system, user, schema, **kw):
                    if system == check.WORDING_SYSTEM:
                        return {"clear": True}
                    if system == check.READ_SYSTEM:
                        self.assertNotIn('"answer":', user)
                        choices = schema["properties"]["option"]["enum"]
                        self.assertIn("ruled out", choices)
                        if "\nText: C\n" in user:
                            return {"option": "ruled out", "other_answer": option, "quote": quote}
                        return {"option": "Ottawa", "other_answer": "", "quote": yes}
                    if system == check.PROVE_SYSTEM:
                        return {"proves": True, "missing": "nothing"}
                    if system == check.REVIEW_SYSTEM:
                        return GOOD_REVIEW
                    self.assertIn("den", system.lower())
                    self.assertEqual(json.loads(user)["answer"], option)
                    verdict = remaining.pop(0)
                    return {"proves": verdict is not False,
                            "missing": "nothing" if verdict is True else "explicit denial"}

                with mock.patch.object(check, "gather", return_value=pages):
                    out = check.check(REC, chat)
                self.assertEqual(remaining, [])
                self.assertEqual(out["status"], status)
                if status == "review":
                    self.assertIn(quote, [e["quote"] for e in out["evidence"]])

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
            if params["titles"] == "Missing":
                return {"query": {"pages": [{"title": "Missing", "missing": True}]}}
            return {"query": {"pages": [{"title": params["titles"], "extract": pages[params["titles"]]}]}}

        def chat(system, user, schema, **kw):
            if "titles" in schema["properties"]:
                return {"titles": ["Missing"]}
            if system == check.REVIEW_SYSTEM:
                return review
            if system == check.WORDING_SYSTEM:
                return {"missing": "the show", "mistakes": "none", "clear": clear}
            if system == check.PROVE_SYSTEM:
                return {"missing": "nothing", "proves": True}
            text = user.split("\n\nText: ")[1].split("\n", 1)[1]
            city = text.split(" is the")[0]
            return {"option": city if city in [REC["answer"], *REC["wrong"]] else "another answer",
                    "other_answer": city, "quote": text}

        return check.check(REC, chat, get=get), searches

    def test_two_agreeing_sources_pass(self):
        out, searches = self.run_check(["Ottawa", "Ottawa"])
        self.assertEqual((out["status"], out["checked_by"], out["canadian"]), ("passed", "model", True))
        self.assertEqual(len(out["sources"]), 2)
        self.assertEqual(len(searches), 1)
        self.assertEqual(bank.validate(out, published=True), [])

    def test_last_check_requires_strict_family_privacy_category_and_canada_flags(self):
        for field in ("fits_category", "family_safe", "private_person", "about_canada"):
            for value in (None, 1, "false"):
                review = {**GOOD_REVIEW, field: value}
                if value is None:
                    del review[field]
                with self.subTest(field=field, value=value):
                    out, _ = self.run_check(["Ottawa", "Ottawa"], review)
                    self.assertEqual(out["status"], "dropped")
        for field in ("fits_category", "family_safe", "private_person"):
            out, _ = self.run_check(["Ottawa", "Ottawa"], {**GOOD_REVIEW, field: not GOOD_REVIEW[field]})
            self.assertEqual(out["status"], "dropped")

    def test_one_agreeing_source_triggers_a_second_search(self):
        out, searches = self.run_check(["Ottawa"], extra=["Ottawa"])
        self.assertEqual(out["status"], "passed")
        self.assertTrue(searches[-1].startswith('"Ottawa"'))
        out, _ = self.run_check(["Ottawa"])
        self.assertEqual(out["status"], "dropped")
        self.assertEqual(len(out["evidence"]), 1)
        self.assertIn("only 1 source(s) agree", out["note"])

    def test_a_source_that_disagrees_sends_it_to_review(self):
        out, _ = self.run_check(["Ottawa", "Ottawa", "Toronto"])
        self.assertEqual((out["status"], out["checked_by"]), ("review", None))
        self.assertIn("says Toronto", out["note"])
        self.assertEqual(len(out["evidence"]), 3)

    def test_proven_unlisted_conflict_needs_final_checks_before_review(self):
        cities = ["Ottawa", "Ottawa", "Winnipeg"]
        for current, expected in ((True, "review"), (False, "dropped")):
            out, _ = self.run_check(cities, {**GOOD_REVIEW, "current": current})
            self.assertEqual(out["status"], expected)
            self.assertIn("says Winnipeg", out["note"])
            self.assertEqual(len(out["evidence"]), 3)
            if not current:
                self.assertIn("out of date", out["note"])

    def test_final_check_sees_conflicting_evidence_too(self):
        with mock.patch.object(check, "review_prompt", wraps=check.review_prompt) as prompt:
            self.run_check(["Ottawa", "Ottawa", "Winnipeg"])
        evidence = json.loads(check.review_prompt(*prompt.call_args.args))["evidence"]
        self.assertTrue(any("Winnipeg" in quote for quote in evidence))

    def test_final_check_needs_each_exact_option_once_and_boolean_date(self):
        rec = {**REC, "wrong": ["−2 °C", "5 °C", "10 °C"]}
        options = [{"option": w, "also_correct": False} for w in rec["wrong"]]
        for verdicts in ([{**options[0], "option": "2 °C"}, *options[1:]],
                         [*options, options[0]], [options[0], options[0], options[2]]):
            self.assertTrue(check.review_problems(rec, {**GOOD_REVIEW, "options": verdicts}))
        self.assertTrue(check.review_problems(rec, {"options": options, "current": "false"}))

    def test_last_check_can_reject(self):
        also = [{**o, "also_correct": o["option"] == "Toronto"} for o in GOOD_REVIEW["options"]]
        for change, reason in (({"options": also}, "Toronto"), ({"options": []}, "Vancouver"),
                               ({"current": False}, "out of date")):
            out, _ = self.run_check(["Ottawa", "Ottawa"], {**GOOD_REVIEW, **change})
            self.assertEqual(out["status"], "dropped", change)
            self.assertIn(reason, out["note"])

    def test_unclear_question_is_dropped_before_any_search(self):
        out, searches = self.run_check(["Ottawa", "Ottawa"], clear=False)
        self.assertEqual((out["status"], searches), ("dropped", []))
        self.assertIn("the show", out["note"])

    def test_no_sources_is_dropped(self):
        out, _ = self.run_check([])
        self.assertEqual((out["status"], out["sources"]), ("dropped", []))


if __name__ == "__main__":
    unittest.main()

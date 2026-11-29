import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from triviabank import bank


def rec(question="What is the capital of Canada?", answer="Ottawa",
        wrong=("Toronto", "Montreal", "Vancouver"), status="draft", origin="original",
        sources=()):
    r = bank.new_record(question, answer, list(wrong), "canadian-geography", "easy", True, origin)
    r["status"] = status
    r["sources"] = list(sources)
    r["checked_by"] = "model" if status == "passed" else None
    return r


TWO = [{"url": "https://en.wikipedia.org/wiki/Ottawa", "title": "Ottawa"},
       {"url": "https://www.wikidata.org/wiki/Q1930", "title": "Wikidata: Ottawa"}]


class IdTest(unittest.TestCase):
    def test_id_ignores_case_accents_and_punctuation(self):
        self.assertEqual(bank.make_id("Où est Montréal?"), bank.make_id("ou est montreal"))

    def test_id_differs_for_different_questions(self):
        self.assertNotEqual(bank.make_id("A?"), bank.make_id("B?"))


class ValidateTest(unittest.TestCase):
    def test_category_file_drives_validation_and_names_bad_fields(self):
        cat = dict(id="new-game", name="New game", core=False, brief="New games.")
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "categories.json"
        self.enterContext(mock.patch.object(bank, "CATEGORY_FILE", path, create=True))
        path.write_text(json.dumps([cat]))
        self.assertEqual(bank.validate({**rec(), "category": "new-game"}), [])
        for key, value in (("brief", None), ("core", 1), ("decades", []),
                           ("extra", "unknown"), ("topics", [{"title": "Game"}]),
                           ("opentdb", [True]), ("needs_page", True)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, f"new-game.*{key}"):
                invalid = {**cat, key: value}
                if value is None:
                    del invalid[key]
                path.write_text(json.dumps([invalid]))
                bank.categories()

    def test_options_cannot_use_reader_choices(self):
        for choice in ("not stated", "another answer", "ruled out"):
            self.assertTrue(bank.validate(rec(answer=choice)))
            self.assertTrue(bank.validate(rec(wrong=(choice, "A", "B"))))

    def test_duplicate_urls_are_one_source_even_with_different_titles(self):
        links = [TWO[0], {**TWO[0], "title": "Redirect"}]
        self.assertTrue(bank.validate(rec(status="passed", sources=links), published=True))

    def test_source_groups_use_final_document_and_accept_saved_group_keys(self):
        alias = "https://EXAMPLE.org:443/fact#history"
        url = "https://example.org/fact"
        old = {"title": "Old", "url": alias, "group": alias}
        plain = {"title": "Plain", "url": url}
        self.assertFalse(bank.validate(rec(status="passed", sources=[old, TWO[0]]), published=True))
        self.assertTrue(bank.validate(rec(status="passed", sources=[old, plain]), published=True))
        self.assertEqual([s["url"] for s in bank.select_sources([old, plain], [url])], [url])
        for distinct in ("https://example.org:444/fact", url + "?page=2"):
            self.assertNotEqual(bank.source_group(alias), bank.source_group(distinct))
        verse = {**old, "url": "https://bible-api.com/Genesis", "group": "https://bible-api.com/Genesis"}
        self.assertTrue(bank.validate(rec(status="passed", sources=[verse, plain]), published=True))

    def test_nested_fields_match_the_public_schema(self):
        good = rec(status="passed", sources=TWO)
        for origin in ({"kind": "original"}, {**good["origin"], "extra": 1},
                       {"kind": "original", "credit": 123}, "original"):
            with self.subTest(origin=origin):
                self.assertTrue(bank.validate({**good, "origin": origin}, published=True))
        for source in ({"url": TWO[0]["url"]}, {**TWO[0], "extra": 1},
                       {**TWO[0], "title": 123}, {**TWO[0], "url": True}):
            with self.subTest(source=source):
                self.assertTrue(bank.validate({**good, "sources": [source, TWO[1]]}, published=True))

    def test_good_record_is_valid(self):
        self.assertEqual(bank.validate(rec()), [])

    def test_invalid_category_types_are_validation_errors(self):
        for category in ([], {}, None):
            self.assertIn("unknown category", " ".join(bank.validate({**rec(), "category": category})))

    def test_needs_three_distinct_wrong_options(self):
        self.assertTrue(bank.validate(rec(wrong=("Toronto", "Montreal"))))
        self.assertTrue(bank.validate(rec(wrong=("Toronto", "toronto!", "Vancouver"))))
        self.assertTrue(bank.validate(rec(wrong=("Ottawa", "Montreal", "Vancouver"))))

    def test_rejects_bad_enums_and_em_dash(self):
        r = rec(question="Capital \u2014 of Canada?")
        r["category"] = "politics"
        r["difficulty"] = "extreme"
        problems = " ".join(bank.validate(r))
        for word in ("category", "difficulty", "em dash"):
            self.assertIn(word, problems)

    def test_rejects_patterns_that_fail_out_loud(self):
        for q in ("Which of these is NOT a province?", "Which city is not in Ontario?",
                  "Which of the following is a lake?", "Pick one: all of the above?"):
            self.assertIn("banned", " ".join(bank.validate(rec(question=q))), q)
        self.assertEqual(bank.validate(rec(question="Which film has the “One does not simply” line?")), [])
        self.assertEqual(bank.validate(rec(question="Which bird is nothing like a crow?")), [])
        self.assertIn("question mark", " ".join(bank.validate(rec(question="Ben Shapiro is not on NPR."))))

    def test_options_start_with_a_capital_except_in_names(self):
        r = rec(answer="beach volleyball", wrong=("iPhone", "k.d. lang", "van Gogh"))
        self.assertEqual([r["answer"], *r["wrong"]], ["Beach volleyball", "iPhone", "k.d. lang", "van Gogh"])
        r = rec(answer="jack-o’-lantern", wrong=("girl in red", "-s", "élan"))
        self.assertEqual([r["answer"], *r["wrong"]], ["Jack-o’-lantern", "girl in red", "-s", "Élan"])
        r = rec(answer="kg", wrong=("mg", "g", "km/h"))
        self.assertEqual([r["answer"], *r["wrong"]], ["kg", "mg", "g", "km/h"])

    def test_new_record_cleans_hyphens_and_spaces(self):
        r = rec(question="Which  fast\u2011food chain began in Canada?")
        self.assertEqual(r["question"], "Which fast-food chain began in Canada?")

    def test_curly_quotes_in_questions_and_options_preserve_the_original_id(self):
        question = """Who sang "Don't" in the '80s?"""
        r = rec(question, "'Hey Jude'", ['"Help!"', "It's My Life", "Girls' Night"])
        self.assertEqual(r["question"], "Who sang “Don’t” in the ’80s?")
        self.assertEqual([r["answer"], *r["wrong"]], ["‘Hey Jude’", "“Help!”", "It’s My Life", "Girls’ Night"])
        self.assertEqual(r["id"], bank.make_id(question))

    def test_opentdb_question_must_credit_opentdb(self):
        r = rec(origin="opentdb")
        self.assertEqual(bank.validate(r), [])
        r["origin"]["credit"] = None
        self.assertIn("credit", " ".join(bank.validate(r)))

    def test_model_needs_two_sources_and_a_person_needs_one(self):
        for who, links, ok in (("model", TWO, True), ("model", TWO[:1], False),
                               ("person", TWO[:1], True), ("person", [], False), (None, TWO, False)):
            r = {**rec(sources=links), "checked_by": who}
            self.assertEqual(bank.validate(r, published=True) == [], ok, (who, len(links)))

    def test_blind_model_pass_allows_zero_or_one_source(self):
        for links in ([], TWO[:1]):
            row = {**rec(status="passed", sources=links), "method": "blind"}
            self.assertEqual(bank.validate(row, published=True), [])
            public = {key: row[key] for key in bank.PUBLIC_FIELDS}
            self.assertEqual(bank.validate(public, published=True), [])
        required = {**row, "category": "tiktok", "sources": []}
        self.assertTrue(bank.validate(required, published=True))
        self.assertEqual(bank.validate({**required, "sources": TWO[:1]}, published=True), [])


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.batches = self.dir / "batches"

    def build(self, *records):
        bank.write_batch(self.batches / "001.jsonl", records)
        counts = bank.build(self.batches, self.dir / "q.json", self.dir / "review.md")
        return counts, json.loads((self.dir / "q.json").read_text())

    def test_bank_holds_only_passed_questions_with_two_sources(self):
        good = rec(status="passed", sources=TWO)
        thin = rec(question="Largest province by area?", answer="Quebec",
                   wrong=("Ontario", "Alberta", "Manitoba"), status="passed", sources=TWO[:1])
        held = rec(question="Smallest province?", answer="Prince Edward Island",
                   wrong=("Nova Scotia", "New Brunswick", "Manitoba"), status="review")
        counts, out = self.build(good, thin, held, rec(question="Dropped?", status="dropped"))
        self.assertEqual([q["id"] for q in out["questions"]], [good["id"]])
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["categories"], [{"id": "canadian-geography", "name": "Geography of Canada"}])
        self.assertIsNone(out["questions"][0]["decade"])
        self.assertNotIn("status", out["questions"][0])
        self.assertEqual((counts["passed"], counts["review"]), (1, 2))
        review = (self.dir / "review.md").read_text()
        for text in (held["question"], thin["id"], "needs 2 source", "Questions to review: 2"):
            self.assertIn(text, review)
        self.assertEqual(bank.decide(thin["id"], "drop", (), self.batches)["status"], "dropped")

    def test_duplicates_appear_once(self):
        good = rec(status="passed", sources=TWO)
        counts, out = self.build(good, good.copy())
        self.assertEqual(out["count"], 1)
        self.assertEqual((counts["passed"], counts["review"]), (1, 1))
        self.assertIn("duplicate", (self.dir / "review.md").read_text().lower())
        bank.decide(good["id"], "drop", (), self.batches)
        self.assertEqual([r["status"] for r in bank.read_batch(self.batches / "001.jsonl")],
                         ["passed", "dropped"])

    def test_published_wording_retains_the_original_id(self):
        good = rec(status="passed", sources=TWO)
        wording = {good["id"]: "Which city is Canada’s capital?"}
        with mock.patch.object(bank, "revised_questions", return_value=wording):
            _, out = self.build(good)
            q = out["questions"][0]
            self.assertEqual((q["id"], q["question"]), (good["id"], wording[good["id"]]))
            self.assertEqual(bank.validate(q, published=True), [])

    def test_build_replaces_each_output_atomically(self):
        self.build(rec(status="passed", sources=TWO))
        for name in ("q.json", "review.md"):
            target = self.dir / name
            target.write_text("previous contents")
            replace = bank.os.replace

            def interrupt(src, dst):
                if Path(dst) == target:
                    self.assertEqual(Path(src).parent, target.parent)
                    self.assertTrue(Path(src).read_text())
                    raise OSError("interrupted")
                replace(src, dst)

            with self.subTest(name=name), mock.patch.object(bank.os, "replace", interrupt):
                with self.assertRaises(OSError):
                    bank.build(self.batches, self.dir / "q.json", self.dir / "review.md")
                self.assertEqual(target.read_text(), "previous contents")

    def test_atomic_publication_preserves_reader_permissions(self):
        self.build(rec(status="passed", sources=TWO))
        target = self.dir / "q.json"
        target.chmod(0o644)
        bank.build(self.batches, target, self.dir / "review.md")
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_a_passed_question_can_be_dropped(self):
        r = rec(status="passed", sources=TWO)
        bank.write_batch(self.batches / "001.jsonl", [r])
        out = bank.decide(r["id"], "drop", (), self.batches)
        self.assertEqual((out["status"], out["checked_by"]), ("dropped", None))

    def test_decide_rejects_every_other_status(self):
        path = self.batches / "001.jsonl"
        for status in ("draft", "passed", "dropped"):
            for verdict in ("pass", "drop"):
                if (status, verdict) == ("passed", "drop"):
                    continue
                r = rec(status=status, sources=TWO)
                bank.write_batch(path, [r])
                with self.subTest(status=status, verdict=verdict), self.assertRaises(ValueError):
                    bank.decide(r["id"], verdict, (), self.batches)
                self.assertEqual(bank.read_batch(path), [r])

    def test_decide_checks_every_link_before_truncating(self):
        r = rec(status="review")
        for url in ("https://", "http://example.org", "https://bad host/a",
                    "https://.example.org", "https://example.org:bad"):
            bank.write_batch(self.batches / "001.jsonl", [r])
            with self.subTest(url=url), self.assertRaises(ValueError):
                bank.decide(r["id"], "pass", [s["url"] for s in TWO] + [url], self.batches)

    def test_decide(self):
        r = rec(status="review", sources=TWO)
        bank.write_batch(self.batches / "001.jsonl", [r, rec(question="No sources?", status="review")])
        self.assertEqual(bank.decide(r["id"], "pass", (), self.batches)["checked_by"], "person")
        bare = bank.make_id("No sources?")
        with self.assertRaises(ValueError):
            bank.decide(bare, "pass", (), self.batches)
        link = "https://en.wikipedia.org/wiki/Canada"
        self.assertEqual(bank.decide(bare, "pass", [link], self.batches)["sources"][0]["url"], link)
        with self.assertRaises(KeyError):
            bank.decide("q-0000000000", "drop", (), self.batches)


class PublishedBankTest(unittest.TestCase):
    def test_exported_bank_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bank.write_batch(root / "001.jsonl", [rec(status="passed", sources=TWO)])
            bank.build(root, root / "questions.json", root / "review.md")
            data = json.loads((root / "questions.json").read_text())
        self.assertEqual(data["count"], len(data["questions"]))
        for q in data["questions"]:
            self.assertEqual(bank.validate({**q, "status": "passed"}, published=True), [], q["id"])

    def test_schema_file_matches_the_code(self):
        schema = json.loads((bank.ROOT / "schema" / "bank.schema.json").read_text())
        q = schema["$defs"]["question"]
        self.assertIn("pattern", q["properties"]["category"])
        self.assertIn("categories", schema["required"])
        self.assertEqual(set(q["properties"]["decade"]["type"]), {"string", "null"})
        self.assertEqual(tuple(q["properties"]["difficulty"]["enum"]), bank.DIFFICULTIES)
        self.assertEqual(set(q["required"]), set(bank.PUBLIC_FIELDS))
        self.assertEqual(schema["properties"]["schema_version"]["const"], bank.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()

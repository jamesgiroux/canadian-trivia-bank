import json
import tempfile
import unittest
from pathlib import Path

from triviabank import bank


def rec(question="What is the capital of Canada?", answer="Ottawa",
        wrong=("Toronto", "Montreal", "Vancouver"), status="draft", origin="original",
        sources=()):
    r = bank.new_record(question, answer, list(wrong), "geography", "easy", True, origin)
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
    def test_good_record_is_valid(self):
        self.assertEqual(bank.validate(rec()), [])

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
        self.assertEqual(bank.validate(rec(question="Which bird is nothing like a crow?")), [])
        self.assertIn("question mark", " ".join(bank.validate(rec(question="Ben Shapiro is not on NPR."))))

    def test_new_record_cleans_hyphens_and_spaces(self):
        r = rec(question="Which  fast\u2011food chain began in Canada?")
        self.assertEqual(r["question"], "Which fast-food chain began in Canada?")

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


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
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
        self.assertNotIn("status", out["questions"][0])
        self.assertEqual(counts["review"], 1)
        self.assertIn(held["question"], (self.dir / "review.md").read_text())

    def test_duplicates_appear_once(self):
        _, out = self.build(rec(status="passed", sources=TWO), rec(status="passed", sources=TWO))
        self.assertEqual(out["count"], 1)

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
    def test_committed_bank_is_valid(self):
        if not bank.BANK_FILE.exists():
            self.skipTest("no bank built yet")
        data = json.loads(bank.BANK_FILE.read_text())
        self.assertEqual(data["count"], len(data["questions"]))
        for q in data["questions"]:
            self.assertEqual(bank.validate({**q, "status": "passed"}, published=True), [], q["id"])

    def test_schema_file_matches_the_code(self):
        schema = json.loads((bank.ROOT / "schema" / "bank.schema.json").read_text())
        q = schema["$defs"]["question"]
        self.assertEqual(tuple(q["properties"]["category"]["enum"]), bank.CATEGORIES)
        self.assertEqual(tuple(q["properties"]["difficulty"]["enum"]), bank.DIFFICULTIES)
        self.assertEqual(set(q["required"]), set(bank.PUBLIC_FIELDS))
        self.assertEqual(schema["properties"]["schema_version"]["const"], bank.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()

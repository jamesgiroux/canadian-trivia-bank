import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from triviabank import bank
from tests.test_bank import rec, TWO


class ReportTest(unittest.TestCase):
    def test_report_and_review_show_literal_exclamation_marks(self):
        rows = [{**rec(f"Who sang hit {i}?", answer="Help!", status=status, sources=TWO),
                 "category": "art"} for i, status in enumerate(("passed", "review"))]
        bank.write_batch(self.batches / "tiny.jsonl", rows)
        self.build()
        for path in (self.report, self.review):
            self.assertIn("Help!", path.read_text())

    def test_report_and_review_escape_literal_dollars(self):
        rows = [{**rec(f"What does $x^{i}$ mean?", answer="$a$", status=status, sources=TWO),
                 "category": "art"} for i, status in enumerate(("passed", "review"))]
        bank.write_batch(self.batches / "tiny.jsonl", rows)
        self.build()
        for i, path in enumerate((self.report, self.review)):
            text = path.read_text()
            self.assertIn(rf"\$x^{i}\$", text)
            self.assertIn(r"\$a\$", text)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.batches = self.root / "batches"
        config = self.root / "cats.json"
        cats = [dict(id=c, name=c.title(), brief=c, core=c == "general") for c in ("general", "art")]
        config.write_text(json.dumps(cats))
        self.enterContext(mock.patch.object(bank, "CATEGORY_FILE", config))
        self.review = self.root / "review.md"
        self.report = self.root / "reports" / "tiny.md"

    def build(self):
        bank.build(self.batches, self.root / "bank.json", self.review)

    def test_build_reports_persisted_places_attempts_elapsed_time_and_questions(self):
        question = "Which *name* _has_ [brackets] | <tag>?"
        r = {**rec(question, status="passed", sources=TWO, origin="opentdb"),
             "category": "general", "seconds": 90}
        held = {**rec("A review?", status="review"), "category": "art", "seconds": 30}
        bank.write_batch(self.batches / "tiny.jsonl", [r, held])
        (self.batches / "tiny.tries.json").write_text(json.dumps({"general": [1, 0], "art": [2]}))
        self.build()
        report = self.report.read_text()
        for value in ("Passed: 1", "Tried: 3", "33.3%", "120.0 s", "33.3 h",
                      "| General | James | 2 | 1 | 1 |", "| Art | added | 1 | 2 | 0 |",
                      "Short of places", "Added categories", "1. Which", "Open Trivia DB",
                      "**Ottawa (correct)**", "easy", r["id"], TWO[0]["url"]):
            self.assertIn(value, report)
        self.assertIn(r"Which \*name\* \_has\_ \[brackets\] \| &lt;tag&gt;?", report)
        for wrong in r["wrong"]:
            self.assertEqual(report.count(wrong), 1)
        self.build()
        self.assertEqual(report, self.report.read_text())

    def test_build_lists_weak_sources_to_read_and_changes_no_status(self):
        def question(text, *quotes):
            evidence = [{"url": s["url"], "title": f"Page {i}", "says": "Ottawa", "quote": q}
                        for i, (s, q) in enumerate(zip(TWO, quotes))]
            return {**rec(text, status="passed", sources=TWO), "category": "art", "evidence": evidence}

        strong = question("Which river city hosts Parliament Hill?", *["Parliament Hill is in the river city Ottawa."] * 2)
        weak = question("Which canal city hosts Winterlude every year?",
                        "The canal city Ottawa hosts Winterlude every year.", "Ottawa has *many* parks.")
        # A third page that agrees but is not shown as a source must not hide a weak one.
        weak["evidence"].append({**weak["evidence"][0], "url": "https://example.org/third"})
        dropped = {**question("Which dropped city has weak sources?", "Ottawa.", "Ottawa."), "status": "dropped"}
        empty = {**strong, **rec("Which city has no saved text?", status="passed", sources=TWO),
                 "category": "art", "evidence": []}
        bank.write_batch(self.batches / "tiny.jsonl", [strong, weak, dropped, empty])
        self.build()
        text = (self.root / "reports" / "weak" / "tiny.md").read_text()
        self.assertIn("Questions to read: 2", text)
        for flagged in (weak, empty):
            self.assertIn(flagged["id"], text)
        self.assertIn(r"Ottawa has \*many\* parks.", text)
        for other in (strong, dropped):
            self.assertNotIn(other["id"], text)
        self.assertIn("Passed: 3", self.report.read_text())

    def test_review_quotes_and_link_destinations_cannot_change_markup(self):
        text = "*hi* _x_ [x] | <img>"
        r = {**rec(text + "?", status="review"), "category": "art", "note": text,
             "evidence": [{"title": text, "quote": text, "says": text,
                           "url": "https://example.org/a)b"}]}
        bank.write_batch(self.batches / "tiny.jsonl", [r])
        self.build()
        review = self.review.read_text()
        self.assertGreaterEqual(review.count(r"\*hi\* \_x\_ \[x\] \| &lt;img&gt;"), 5)
        self.assertIn("https://example.org/a%29b", review)
        self.assertNotIn("<img>", review)
        self.assertIn("n/a", self.report.read_text())

    def test_empty_batch_gets_report_and_passed_decade_is_shown(self):
        config = bank.CATEGORY_FILE
        cats = json.loads(config.read_text())
        cats[1]["decades"] = ["80s"]
        config.write_text(json.dumps(cats))
        bank.write_batch(self.batches / "empty.jsonl", [])
        bank.write_batch(self.batches / "tiny.jsonl", [
            {**rec(status="passed", sources=TWO), "category": "art", "decade": "80s"}])
        self.build()
        self.assertIn("80s", self.report.read_text())
        self.assertIn("Passed: 0", (self.root / "reports" / "empty.md").read_text())

    def test_records_in_unallocated_categories_still_count_as_tries(self):
        bank.write_batch(self.batches / "tiny.jsonl", [
            {**rec(status="passed", sources=TWO), "category": "art"}])
        (self.batches / "tiny.tries.json").write_text('{"general":[0,0],"art":[]}')
        self.build()
        self.assertIn("| Art | added | 0 | 1 | 1 |", self.report.read_text())

    def test_options_stay_nested_under_double_digit_question_numbers(self):
        rows = [{**rec(f"Question {i}?", status="passed", sources=TWO), "category": "art"}
                for i in range(1, 11)]
        bank.write_batch(self.batches / "tiny.jsonl", rows)
        self.build()
        tenth = self.report.read_text().split("10. Question 10?")[1]
        self.assertEqual(tenth.count("\n    - "), 4)

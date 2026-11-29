import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from triviabank import __main__ as cli, bank, check as checker
from tests.test_bank import rec, TWO


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(bank, "BATCH_DIR", self.root))
        self.file = self.root / "candidates.json"
        self.row = {**rec(), "fact": "Ottawa is the capital.", "titles": ["Ottawa", "Canada"]}

    def load(self, rows):
        self.file.write_text(json.dumps(rows))
        with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            cli.main(["import", "new", str(self.file)])
        return output.getvalue()

    def test_import_skips_duplicates_and_bad_rows_then_adds_a_draft(self):
        old = rec("Already tried?", status="dropped")
        bank.write_batch(self.root / "old.jsonl", [old])
        output = self.load([{**self.row, "question": old["question"]}, None,
                            {**self.row, "question": "Wrong options?", "wrong": "ABC"},
                            {**self.row, "question": "Bad titles?", "titles": []},
                            {**self.row, "question": "Bad fact?", "fact": " "},
                            {**self.row, "question": "Bad difficulty?", "difficulty": "expert"},
                            self.row, self.row])
        for message in ("Already tried?: duplicate", "Invalid row 2", "Wrong options?: wrong",
                        "Bad titles?: titles", "Bad fact?: fact", "Bad difficulty?: unknown difficulty",
                        self.row["question"] + ": duplicate", "Added 1"):
            self.assertIn(message, output)
        draft, = bank.read_batch(self.root / "new.jsonl")
        self.assertEqual((draft["status"], draft["origin"], draft["note"], draft["titles"]),
                         ("draft", {"kind": "original", "credit": None},
                          "candidate: Ottawa is the capital.", ["Ottawa", "Canada"]))

    def test_check_works_after_an_import_of_only_duplicates(self):
        self.load([self.row])
        with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            cli.main(["import", "other", str(self.file)])
            cli.main(["check", "other"])
        self.assertIn("Checking 0 drafts", output.getvalue())

    def test_import_requires_a_configured_topic_for_a_listed_page(self):
        row = {**self.row, "category": "indigenous-peoples"}
        output = self.load([row, {**row, "topic": "Unknown"}, {**row, "topic": "Bill Reid"}])
        self.assertEqual(output.count("topic must name a listed topic"), 2)
        draft, = bank.read_batch(self.root / "new.jsonl")
        self.assertEqual(draft["topic"], "Bill Reid")


class RunCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "batch.jsonl"
        self.log = self.enterContext(mock.patch.object(cli, "log"))

    def test_concurrent_decision_and_newer_result_survive(self):
        held = rec("Held?", status="review", sources=TWO)
        drafts = [rec("First?"), rec("Second?")]
        bank.write_batch(self.path, [held, *drafts])

        def check(draft, chat):
            if draft["id"] == drafts[0]["id"]:
                bank.decide(held["id"], "pass", (), self.path.parent)
                rows = bank.read_batch(self.path)
                rows[1]["status"] = "review"
                bank.write_batch(self.path, rows)
            return {**draft, "status": "dropped"}

        with mock.patch.object(checker, "check", check):
            cli.run_check(self.path)
        rows = bank.read_batch(self.path)
        self.assertEqual([r["status"] for r in rows], ["passed", "review", "dropped"])
        self.assertEqual(rows[0]["checked_by"], "person")

    def test_statistics_count_only_completed_drafts_from_this_run(self):
        rows = [rec("Earlier?", status="passed"), rec("Pass?"), rec("Review?"),
                rec("Invalid"), rec("Retry?")]
        bank.write_batch(self.path, rows)
        replies = [{**rows[1], "status": "passed"}, {**rows[2], "status": "review"},
                   RuntimeError("no valid JSON")]
        clock = [0]

        def check(*args):
            clock[0] += 4
            result = replies.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        with mock.patch.object(checker, "check", check), \
                mock.patch.object(cli.time, "monotonic", side_effect=lambda: clock[0]):
            cli.run_check(self.path)
        self.assertEqual(bank.read_batch(self.path)[-1], rows[-1])
        summary = self.log.call_args.args[0].lower()
        for field in ("drafts checked: 3", "passed: 1", "review: 1", "dropped: 1",
                      "errors: 1", "pass rate: 33%", "seconds per draft: 4.0",
                      "seconds per passed question: 12.0"):
            self.assertIn(field, summary)

    def test_empty_run_has_no_rates(self):
        bank.write_batch(self.path, [])
        cli.run_check(self.path)
        self.assertIn("Seconds per passed question: n/a", self.log.call_args.args[0])

    def test_check_date_limit_uses_passes_plus_remaining_drafts_up_to_sixty(self):
        for total, limit in ((9, 0), (10, 1), (70, 6)):
            with self.subTest(total=total):
                rows = [rec(f"When was event {i}?", answer="July 1") for i in range(limit)]
                for row in rows:
                    row.update(status="passed", checked_by="model", sources=TWO)
                rows += [rec("What is the anniversary?", answer="1 July 1867"),
                         rec("How tall was the tower?", answer="1234")]
                rows += [rec(f"How many seats in section {i}?", answer="1867") for i in range(total - len(rows))]
                bank.write_batch(self.path, rows)
                with mock.patch.object(checker, "check", side_effect=lambda r, chat: {**r, "status": "dropped"}) as check:
                    cli.run_check(self.path)
                saved = bank.read_batch(self.path)
                self.assertIn("enough date questions", saved[limit]["note"])
                self.assertEqual(check.call_count, total - limit - 1)

    def test_malformed_third_reader_leaves_draft_for_next_run(self):
        draft = rec()
        bank.write_batch(self.path, [draft])
        quote = "Ottawa is the capital of Canada."
        pages = [{"url": f"https://example.org/{i}", "title": str(i), "text": quote} for i in range(3)]
        wording = {"missing": "nothing", "mistakes": "none", "clear": True}
        reading = {"option": "Ottawa", "quote": quote, "other_answer": ""}
        proof = {"proves": True, "missing": "nothing"}
        review = {"fits_category": True, "family_safe": True, "private_person": False,
                  "options_good": True, "arguable": False, "fun": True, "difficulty": "easy",
                  "details_true": True, "current": True, "about_canada": True, "note": "", "options": [
            {"option": w, "also_correct": False, "why": ""} for w in draft["wrong"]]}
        common = [wording, reading, proof, reading, proof]
        replies = iter([*common, {}, {}, {}, *common,
                        {"option": "not stated", "quote": "", "other_answer": ""}, review])

        def reply(req, timeout):
            return io.BytesIO(json.dumps({"message": {"content": json.dumps(next(replies))}}).encode())

        with mock.patch.object(checker, "gather", return_value=pages), \
                mock.patch.object(checker, "more_sources", return_value=[]), \
                mock.patch("urllib.request.urlopen", reply):
            cli.run_check(self.path)
            self.assertEqual(bank.read_batch(self.path), [draft])
            self.assertIn("errors: 1", self.log.call_args.args[0])
            cli.run_check(self.path)
        self.assertEqual(bank.read_batch(self.path)[0]["status"], "passed")

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from triviabank import __main__ as cli, bank
from tests.test_bank import rec, TWO


class RunCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "batch.jsonl"
        self.log = self.enterContext(mock.patch.object(cli, "log"))

    def test_adding_a_draft_preserves_decisions_made_during_generation(self):
        held = rec("Held?", status="review", sources=TWO)
        bank.write_batch(self.path, [held])

        def generate(*args):
            bank.decide(held["id"], "pass", (), self.path.parent)
            yield rec("New?")

        args = SimpleNamespace(name="batch", otdb=0, new=1, new_categories="sport", no_check=True)
        with mock.patch.object(bank, "BATCH_DIR", self.path.parent), \
                mock.patch.object(cli.draft, "generate", generate):
            cli.cmd_batch(args)
        self.assertEqual([r["status"] for r in bank.read_batch(self.path)], ["passed", "draft"])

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

        with mock.patch.object(cli.check, "check", check):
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

        with mock.patch.object(cli.check, "check", check), \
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

    def test_malformed_third_reader_leaves_draft_for_next_run(self):
        draft = rec()
        bank.write_batch(self.path, [draft])
        quote = "Ottawa is the capital of Canada."
        pages = [{"url": f"https://example.org/{i}", "title": str(i), "text": quote} for i in range(3)]
        wording = {"missing": "nothing", "mistakes": "none", "clear": True}
        reading = {"option": "Ottawa", "quote": quote, "other_answer": ""}
        proof = {"proves": True, "missing": "nothing"}
        review = {"current": True, "about_canada": True, "note": "", "options": [
            {"option": w, "also_correct": False, "why": ""} for w in draft["wrong"]]}
        common = [wording, reading, proof, reading, proof]
        replies = iter([*common, {}, {}, {}, *common,
                        {"option": "not stated", "quote": "", "other_answer": ""}, review])

        def reply(req, timeout):
            return io.BytesIO(json.dumps({"message": {"content": json.dumps(next(replies))}}).encode())

        with mock.patch.object(cli.check, "gather", return_value=pages), \
                mock.patch.object(cli.check, "more_sources", return_value=[]), \
                mock.patch("urllib.request.urlopen", reply):
            cli.run_check(self.path)
            self.assertEqual(bank.read_batch(self.path), [draft])
            self.assertIn("errors: 1", self.log.call_args.args[0])
            cli.run_check(self.path)
        self.assertEqual(bank.read_batch(self.path)[0]["status"], "passed")

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from triviabank import __main__ as cli, bank, check, draft, llm, opentdb, run
from tests.test_bank import rec, TWO


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "batches" / "one.jsonl"
        self.config = self.root / "categories.json"
        self.enterContext(mock.patch.object(bank, "BATCH_DIR", self.path.parent))
        self.enterContext(mock.patch.object(bank, "CATEGORY_FILE", self.config, create=True))
        self.cats("general", "alpha", "beta")
        self.generated = self.enterContext(mock.patch.object(draft, "generate", side_effect=self.generate))
        self.checked = self.enterContext(mock.patch.object(check, "check", side_effect=self.check))
        self.token = self.enterContext(mock.patch.object(opentdb, "new_token", return_value="token"))
        self.fetch = self.enterContext(mock.patch.object(opentdb, "fetch", return_value=[]))
        self.enterContext(mock.patch.object(cli, "log"))
        self.n = 0

    def cats(self, *ids, otdb=False):
        cats = [dict(id=c, name=c.title(), brief=c + " facts.", core=c == "general") for c in ids]
        if otdb:
            cats[0]["opentdb"] = [9]
        self.config.write_text(json.dumps(cats))

    def question(self, text, cat="general", **fields):
        return {**rec(text), "category": cat, **fields}

    def generate(self, category, count, used, chat, **kwargs):
        self.assertEqual(count, 1)
        self.n += 1
        yield self.question(f"Question {self.n}?", category)

    def check(self, r, chat):
        return {**r, "status": "passed", "checked_by": "model", "sources": TWO}

    def run_batch(self, size):
        cli.main(["run", "one", "--size", str(size)])

    def test_places_rotate_by_other_batches_and_fill_only_remaining_seats(self):
        bank.write_batch(self.path.parent / "old.jsonl", [
            self.question("Old?", "alpha", status="passed"), self.question("Question 1?", status="dropped")])
        bank.write_batch(self.path, [self.question("Saved?")])
        self.run_batch(5)
        rows = bank.read_batch(self.path)
        self.assertEqual([r["category"] for r in rows], ["general", "general", "alpha", "beta", "beta"])
        self.assertTrue(all(r["status"] == "passed" for r in rows))
        self.assertNotIn(bank.make_id("Question 1?"), [r["id"] for r in rows])
        self.assertEqual(self.checked.call_args_list[0].args[0]["question"], "Saved?")
        self.assertTrue(all(r["seconds"] >= 0 for r in rows))
        self.run_batch(5)
        self.assertEqual(bank.read_batch(self.path), rows)

    def test_short_category_stops_at_twenty_and_general_fills_gap(self):
        def generate(category, *args, **kw):
            if category == "alpha":
                return iter([])
            return self.generate(category, *args, **kw)
        self.generated.side_effect = generate
        self.run_batch(3)
        self.assertEqual(sum(c.args[0] == "alpha" for c in self.generated.call_args_list), 20)
        self.assertEqual([r["category"] for r in bank.read_batch(self.path)], ["general"] * 3)
        self.assertTrue(self.path.with_suffix(".tries.json").exists())
        self.generated.reset_mock()
        self.run_batch(3)
        self.generated.assert_not_called()

    def test_new_category_can_fill_its_batch_without_a_fallback(self):
        self.cats("new-category")
        self.run_batch(1)
        row, = bank.read_batch(self.path)
        self.assertEqual((row["category"], row["status"]), ("new-category", "passed"))

    def test_empty_run_uses_finite_fallback_budget_across_restarts(self):
        self.cats("general")
        self.generated.side_effect = lambda *a, **k: iter([])
        self.run_batch(2)
        self.assertEqual(self.generated.call_count, 40)
        self.run_batch(2)
        self.assertEqual(self.generated.call_count, 40)

    def test_five_errors_keep_failed_draft_and_restart_checks_it_first(self):
        self.checked.side_effect = OSError("offline")
        with self.assertRaisesRegex(SystemExit, "repeated errors: offline"):
            self.run_batch(2)
        draft, = bank.read_batch(self.path)
        self.assertEqual((draft["status"], self.checked.call_count), ("draft", 5))
        self.checked.side_effect = self.check
        self.run_batch(2)
        self.assertEqual(len(bank.read_batch(self.path)), 2)
        self.assertEqual(self.checked.call_args_list[5].args[0]["id"], draft["id"])

    def test_question_the_model_cannot_judge_is_dropped_and_the_run_goes_on(self):
        self.cats("general")
        self.checked.side_effect = lambda r, chat: (self.check(r, chat) if r["question"] != "Question 1?"
                                                    else (_ for _ in ()).throw(llm.BadReply("no JSON")))
        self.run_batch(2)
        rows = bank.read_batch(self.path)
        self.assertEqual([r["status"] for r in rows], ["dropped", "passed", "passed"])
        self.assertIn("check failed: no JSON", rows[0]["note"])
        self.assertEqual(self.checked.call_count, 3)  # llm.chat has its own tries

    def test_five_bad_questions_in_a_row_stop_the_run(self):
        self.checked.side_effect = llm.BadReply("no JSON")
        with self.assertRaisesRegex(SystemExit, "repeated errors"):
            self.run_batch(2)
        self.assertEqual([r["status"] for r in bank.read_batch(self.path)], ["dropped"] * 4 + ["draft"])

    def test_outage_is_not_blamed_on_the_question(self):
        def http(code):
            error = HTTPError("https://example.org", code, "", {}, None)
            self.addCleanup(error.close)
            return error

        for exc, outage in ((OSError(), True), (http(429), True), (http(503), True),
                            (http(404), False), (llm.BadReply(), False), (KeyError(), False)):
            self.assertEqual(run.is_outage(exc), outage, exc)

    def test_exclusive_run_and_minimum_size(self):
        with self.assertRaisesRegex(SystemExit, "at least 2"):
            self.run_batch(1)
        with bank.locked_batch(self.path), self.assertRaisesRegex(SystemExit, "already.*one|one.*already"):
            self.run_batch(2)
        self.generated.assert_not_called()

    def test_default_run_resumes_a_custom_size_and_new_batches_default_to_sixty(self):
        self.run_batch(2)
        cli.main(["run", "one"])
        self.assertEqual(len(bank.read_batch(self.path)), 2)
        cli.main(["run", "sixty"])
        rows = bank.read_batch(self.path.with_name("sixty.jsonl"))
        self.assertEqual(sum(r["status"] == "passed" for r in rows), 60)
        self.assertEqual(len(set(r["id"] for r in rows)), 60)

    def test_first_fallback_draft_survives_interrupted_counter_replace(self):
        self.cats("general", "alpha", "beta")
        def generate(category, *args, **kw):
            return self.generate(category, *args, **kw) if category == "general" else iter([])
        self.generated.side_effect = generate
        replace = bank.os.replace
        def interrupt(src, dst):
            if dst == self.path.with_suffix(".tries.json") and "+general" in json.loads(src.read_text()):
                raise OSError("counter interrupted")
            replace(src, dst)
        with mock.patch.object(bank.os, "replace", interrupt), self.assertRaisesRegex(OSError, "interrupted"):
            self.run_batch(4)
        self.run_batch(4)
        self.assertEqual([r["status"] for r in bank.read_batch(self.path)], ["passed"] * 4)

    def test_alternates_origins_credits_drops_and_ignores_surplus_items(self):
        self.cats("general", otdb=True)
        items = [self.question(x) for x in ("Already?", "Drop?", "Keep?", "Excess?")]
        bank.write_batch(self.path.parent / "prior.jsonl", [items[0]])
        self.fetch.side_effect = [[items[0]], [items[1]], [items[2], items[3]]]
        self.generated.side_effect = [iter([]), iter([self.question("Original?")])]
        def refine(item, *args, **kw):
            return {**item, "status": "dropped" if item["question"] == "Drop?" else "draft",
                    "origin": {"kind": "opentdb", "credit": bank.OPENTDB_CREDIT}}
        with mock.patch.object(draft, "refine", side_effect=refine):
            self.run_batch(2)
        self.assertEqual([r["question"] for r in bank.read_batch(self.path)], ["Drop?", "Original?", "Keep?"])
        self.assertTrue(all(c.args[1] == 1 for c in self.fetch.call_args_list))

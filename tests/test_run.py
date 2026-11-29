import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from triviabank import __main__ as cli, bank, check, draft, llm, opentdb, run
from tests.test_bank import rec, TWO

generate_questions = draft.generate
check_question = check.check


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

    def test_run_checks_only_one_date_in_ten_planned_places(self):
        questions = [("When did the festival begin?", "Last spring"),
                     ("In what year did the club form?", "Last year"),
                     ("On what date was the park opened?", "Opening day"),
                     ("In which month did the tour end?", "Last month"),
                     ("What was the anniversary?", "July 1, 1867"),
                     ("Which inscription gives the founding year?", "1867"),
                     ("How old was the singer when she won?", "19"),
                     ("How many seats were there?", "1999")]
        bank.write_batch(self.path, [self.question(q, answer=a) for q, a in questions])
        self.run_batch(10)
        rows = bank.read_batch(self.path)
        self.assertEqual([r["status"] for r in rows[:8]], ["passed", *(["dropped"] * 5), "passed", "passed"])
        checked = [c.args[0]["question"] for c in self.checked.call_args_list]
        for r in rows[1:6]:
            self.assertIn("enough date questions", r["note"])
            self.assertNotIn(r["question"], checked)

    def test_places_rotate_by_other_batches_and_fill_only_remaining_seats(self):
        bank.write_batch(self.path.parent / "old.jsonl", [
            self.question("Old?", "alpha", status="passed", checked_by="model", sources=TWO),
            self.question("Question 1?", status="dropped")])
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
        self.assertEqual([r["status"] for r in bank.read_batch(self.path)], ["dropped"] * 5)

    def test_fifth_final_model_failure_saves_the_evidence_and_stops(self):
        self.checked.side_effect = check_question
        def chat(system, *args, **kwargs):
            if system == check.WORDING_SYSTEM:
                return {"clear": True}
            raise llm.BadReply("bad final verdict")
        def reading(r, source, chat):
            return {**source, "says": r["answer"], "quote": "a fact", "group": source["url"]}
        with mock.patch.object(check, "gather", return_value=TWO), \
                mock.patch.object(check, "read_source", side_effect=reading), \
                mock.patch.object(llm, "chat", side_effect=chat), self.assertRaisesRegex(SystemExit, "repeated errors"):
            self.run_batch(2)
        rows = bank.read_batch(self.path)
        self.assertEqual([r["status"] for r in rows], ["dropped"] * 5)
        self.assertTrue(all(len(r["evidence"]) == 2 and "bad final verdict" in r["note"] for r in rows))

    def test_drafting_errors_span_topic_selection_generation_and_refinement(self):
        self.cats("general", otdb=True)
        self.generated.side_effect = generate_questions
        self.fetch.side_effect = lambda *a: [self.question(f"Fetched {self.fetch.call_count}?")]
        article = {"title": "One", "url": "https://example.org/one", "text": "word " * 400}
        attempts = []
        def chat(system, *args, **kwargs):
            if system == draft.TOPICS_SYSTEM and self.fetch.call_count == 2:
                return {"topics": ["One"]}
            attempts.append(system)
            raise llm.BadReply("bad model reply")
        with mock.patch.object(llm, "chat", side_effect=chat), \
                mock.patch.object(draft.wiki, "article", return_value=article), \
                self.assertRaisesRegex(SystemExit, "repeated errors"):
            self.run_batch(2)
        self.assertEqual(attempts, [draft.REFINE_SYSTEM, draft.TOPICS_SYSTEM, draft.REFINE_SYSTEM,
                                    draft.GENERATE_SYSTEM, draft.REFINE_SYSTEM])
        rows = bank.read_batch(self.path)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["status"] == "dropped" and r["origin"]["credit"] == bank.OPENTDB_CREDIT
                            for r in rows))

    def test_model_drop_resets_drafting_strikes_and_empty_fetch_does_not(self):
        self.cats("general", otdb=True)
        self.fetch.side_effect = [[], [], [], [], [self.question("Dropped by model?")]] + [[]] * 6
        self.generated.side_effect = generate_questions
        def chat(system, *args, **kw):
            if system == draft.REFINE_SYSTEM:
                return {"action": "drop", "reason": "too niche"}
            raise llm.BadReply("no topics")
        with mock.patch.object(llm, "chat", side_effect=chat), self.assertRaisesRegex(SystemExit, "repeated errors"):
            self.run_batch(2)
        self.assertEqual(self.generated.call_count, 9)
        row, = bank.read_batch(self.path)
        self.assertIn("too niche", row["note"])

    def test_five_exhausted_generation_calls_stop_before_a_sixth_article(self):
        self.generated.side_effect = generate_questions
        def article(title, **kw):
            return {"title": title, "url": f"https://example.org/{title}", "text": "word " * 400}
        attempts = []
        def chat(system, *args, **kw):
            if system == draft.TOPICS_SYSTEM:
                return {"topics": [str(n) for n in range(8)]}
            attempts.append(system)
            raise llm.BadReply("no questions")
        with mock.patch.object(llm, "chat", side_effect=chat), \
                mock.patch.object(draft.wiki, "article", side_effect=article), \
                self.assertRaisesRegex(SystemExit, "repeated errors"):
            self.run_batch(2)
        self.assertEqual(attempts, [draft.GENERATE_SYSTEM] * 5)

    def test_refinement_retries_one_item_and_preserves_credit_on_item_failure(self):
        self.cats("general", otdb=True)
        first = self.question("Question A?")
        later = self.question("Question B?")
        self.fetch.side_effect = [[first]] + [[later]] * 6
        error = HTTPError("https://example.org", 404, "missing", {}, None)
        self.addCleanup(error.close)
        def refine(item, *args, **kw):
            if item == first:
                raise error
            return item
        with mock.patch.object(draft, "refine", side_effect=refine) as model:
            self.run_batch(2)
        rows = bank.read_batch(self.path)
        self.assertEqual([c.args[0] for c in model.call_args_list], [first] * 5 + [later])
        self.assertEqual(self.fetch.call_count, 2)
        row = rows[0]
        self.assertEqual((row["question"], row["original_id"], row["origin"]["credit"], row["status"]),
                         (first["question"], first["id"], bank.OPENTDB_CREDIT, "dropped"))
        self.assertIn("404", row["note"])

    def test_refinement_outage_retries_without_refetch_or_save(self):
        self.cats("general", otdb=True)
        self.fetch.return_value = [self.question("Unavailable?")]
        with mock.patch.object(draft, "refine", side_effect=OSError("offline")) as model, \
                self.assertRaisesRegex(SystemExit, "offline"):
            self.run_batch(2)
        self.assertEqual((self.fetch.call_count, model.call_count), (1, 5))
        self.assertEqual(bank.read_batch(self.path), [])

    def test_needs_page_uses_the_topic_generator_every_turn(self):
        self.cats("general", otdb=True)
        cat = bank.categories()["general"]
        cat.update(needs_page=True, topics=[{"title": "One", "pages": [TWO[0]["url"]]}])
        self.config.write_text(json.dumps([cat]))
        self.checked.side_effect = lambda r, chat: {**self.check(r, chat), "topic": "One"}
        self.run_batch(2)
        self.token.assert_not_called()
        self.fetch.assert_not_called()
        self.assertEqual(self.generated.call_count, 2)

    def test_run_fills_place_of_saved_unpublishable_pass(self):
        bank.write_batch(self.path, [self.question("Thin?", status="passed", sources=TWO[:1],
                                                   checked_by="model")])
        self.run_batch(2)
        rows = bank.read_batch(self.path)
        self.assertEqual(len([r for r in rows if not bank.validate(r, published=True)]), 2)
        self.assertEqual(rows[0]["status"], "passed")

    def test_repeated_saved_id_cannot_fill_two_places(self):
        good = self.question("Already passed?", status="passed", sources=TWO, checked_by="model")
        bank.write_batch(self.path, [good, good.copy()])
        self.run_batch(2)
        self.assertEqual(len(set(r["id"] for r in bank.read_batch(self.path))), 2)

    def test_rotation_and_current_batch_use_only_exportable_passes(self):
        good = self.question("Already passed?", status="passed", sources=TWO, checked_by="model")
        thin = self.question("Unpublishable?", "alpha", status="passed", sources=TWO[:1], checked_by="model")
        bank.write_batch(self.path.with_name("earlier.jsonl"), [thin, good])
        bank.write_batch(self.path, [good.copy()])
        self.run_batch(3)
        self.assertEqual([r["category"] for r in bank.read_batch(self.path)[1:]],
                         ["general", "general", "alpha"])

    def test_legacy_fallback_after_two_drops_grants_twenty_tries_once(self):
        rows = [self.question(f"Old {i}?", status="passed", sources=TWO, checked_by="model")
                for i in range(4)]
        rows[-1].update(fill_gap=True, try_number=10)
        bank.write_batch(self.path, rows)
        self.path.with_suffix(".tries.json").write_text(json.dumps(
            {"general": [10, 10], "alpha": [20], "beta": [20], "+general": [10]}))
        for row in rows[:2]:
            bank.decide(row["id"], "drop", (), self.path.parent)
        self.generated.side_effect = lambda *args, **kw: iter([])
        self.run_batch(4)
        self.assertEqual(self.generated.call_count, 20)
        self.run_batch(4)
        self.assertEqual(self.generated.call_count, 20)
        bank.decide(rows[-1]["id"], "drop", (), self.path.parent)
        self.run_batch(4)
        self.assertEqual(self.generated.call_count, 30)

    def test_reopened_vacancy_cannot_spend_a_filled_vacancys_unused_tries(self):
        self.cats("general")
        regular = self.question("Full?", status="passed", sources=TWO, checked_by="model")
        replacement = {**regular, "id": bank.make_id("Replacement?"), "question": "Replacement?",
                       "fill_gap": True, "try_number": 1}
        bank.write_batch(self.path, [regular, replacement])
        self.path.with_suffix(".tries.json").write_text('{"general":[20,0],"+general":[1]}')
        bank.decide(replacement["id"], "drop", (), self.path.parent)
        self.generated.side_effect = lambda *args, **kw: iter([])
        self.run_batch(2)
        self.run_batch(2)
        self.assertEqual(self.generated.call_count, 10)

    def test_full_batch_and_concurrent_decision_leave_draft_available(self):
        self.run_batch(2)
        rows = bank.read_batch(self.path)
        held = self.question("Held?", status="review", sources=TWO)
        bank.write_batch(self.path, [*rows, held, self.question("Remaining?")])
        self.checked.reset_mock()
        cli.run_check(self.path)
        self.checked.assert_not_called()
        bank.decide(rows[0]["id"], "drop", (), self.path.parent)
        def fill_place(r, chat):
            bank.decide(held["id"], "pass", (), self.path.parent)
            return self.check(r, chat)
        self.checked.side_effect = fill_place
        cli.run_check(self.path)
        self.assertEqual(bank.read_batch(self.path)[-1]["status"], "draft")
        bank.write_batch(self.path, [*bank.read_batch(self.path), self.question("Extra?", status="review", sources=TWO)])
        bank.decide(bank.make_id("Extra?"), "pass", (), self.path.parent)
        self.run_batch(2)
        self.assertEqual(self.checked.call_count, 1)
        self.assertEqual(sum(r["status"] == "passed" for r in bank.read_batch(self.path)), 3)

    def test_batch_name_is_one_filename_component(self):
        with mock.patch.object(run, "run") as start, mock.patch.object(cli, "run_check") as check_batch:
            for command in ("run", "check"):
                with self.subTest(command=command), self.assertRaises(SystemExit):
                    cli.main([command, "2026/001"])
            start.assert_not_called()
            check_batch.assert_not_called()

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

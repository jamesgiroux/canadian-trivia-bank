import io
import json
import unittest
from unittest import mock

from triviabank import llm


class PromptTest(unittest.TestCase):
    def test_prompt_asks_for_json_with_the_fields_in_order(self):
        sent = []

        def urlopen(req, timeout):
            sent.append(json.loads(req.data))
            return io.BytesIO(json.dumps({"message": {"content": '{"option": "A", "quote": ""}'}}).encode())

        schema = {"type": "object", "properties": {"option": {"type": "string"}, "quote": {"type": "string"}}}
        with mock.patch("urllib.request.urlopen", urlopen):
            llm.chat("Rules.", "q", schema)
        system = sent[0]["messages"][0]["content"]
        self.assertTrue(system.startswith("Rules."))
        self.assertIn("one JSON object", system)
        self.assertTrue(system.endswith("option, quote."))


class ChatRetryTest(unittest.TestCase):
    def run_chat(self, *contents, schema=None):
        replies, heats = list(contents), []

        def urlopen(req, timeout):
            heats.append(json.loads(req.data)["options"]["temperature"])
            return io.BytesIO(json.dumps({"message": {"content": replies.pop(0)}}).encode())

        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                return llm.chat("s", "u", schema or {}, temperature=0), heats
            except RuntimeError as e:
                return str(e), heats

    def test_empty_reply_is_tried_again_with_more_randomness(self):
        self.assertEqual(self.run_chat("", '{"a": 1}'), ({"a": 1}, [0, 0.3]))

    def test_gives_up_after_three_tries(self):
        out, heats = self.run_chat("", "", "")
        self.assertIn("no valid JSON", out)
        self.assertEqual(len(heats), 3)

    def test_schema_mismatches_are_retried(self):
        schema = {"type": "object", "required": ["current", "options"], "properties": {
            "current": {"type": "boolean"}, "options": {"type": "array", "minItems": 1,
                "maxItems": 1, "items": {"type": "string", "enum": ["A", "B"]}}}}
        good = {"current": True, "options": ["A"]}
        for bad in ([], {}, {**good, "current": "false"}, {**good, "current": 1},
                    *({**good, "options": x} for x in ("A", [], ["A", "B"], [1], ["C"]))):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_chat(json.dumps(bad), json.dumps(good), schema=schema),
                                 (good, [0, 0.3]))
        result, heats = self.run_chat("{}", "{}", "{}", schema=schema)
        self.assertIn("no valid JSON", result)
        self.assertEqual(len(heats), 3)

    def test_boolean_enum_does_not_accept_integer_one(self):
        result, heats = self.run_chat("1", "true", schema={"enum": [True]})
        self.assertIs(result, True)
        self.assertEqual(heats, [0, 0.3])


if __name__ == "__main__":
    unittest.main()

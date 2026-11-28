import io
import json
import unittest
from unittest import mock

from triviabank import llm


class ChatRetryTest(unittest.TestCase):
    def run_chat(self, *contents):
        replies, heats = list(contents), []

        def urlopen(req, timeout):
            heats.append(json.loads(req.data)["options"]["temperature"])
            return io.BytesIO(json.dumps({"message": {"content": replies.pop(0)}}).encode())

        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                return llm.chat("s", "u", {}, temperature=0), heats
            except RuntimeError as e:
                return str(e), heats

    def test_empty_reply_is_tried_again_with_more_randomness(self):
        self.assertEqual(self.run_chat("", '{"a": 1}'), ({"a": 1}, [0, 0.3]))

    def test_gives_up_after_three_tries(self):
        out, heats = self.run_chat("", "", "")
        self.assertIn("no valid JSON", out)
        self.assertEqual(len(heats), 3)


if __name__ == "__main__":
    unittest.main()

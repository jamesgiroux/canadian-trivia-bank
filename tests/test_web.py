import io
import json
import unittest
from unittest import mock

from triviabank import web


class Reply(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(json.dumps(data).encode())
        self.headers = headers or {}


class MaxlagTest(unittest.TestCase):
    def test_waits_on_maxlag_then_returns_and_sends_maxlag(self):
        replies = [Reply({"error": {"code": "maxlag"}}, {"Retry-After": "3"}), Reply({"ok": 1})]
        urls = []

        def urlopen(req, timeout):
            urls.append(req.full_url)
            return replies.pop(0)

        with mock.patch("urllib.request.urlopen", urlopen), \
                mock.patch("time.sleep") as sleep, mock.patch.object(web, "MIN_INTERVAL", 0):
            self.assertEqual(web.get_json("https://en.wikipedia.org/w/api.php", {"a": 1}, cache=False), {"ok": 1})
        self.assertIn(mock.call(3.0), sleep.call_args_list)
        self.assertTrue(all("maxlag=5" in u for u in urls))

    def test_other_api_errors_raise(self):
        with mock.patch("urllib.request.urlopen", lambda req, timeout: Reply({"error": {"code": "badid"}})), \
                mock.patch.object(web, "MIN_INTERVAL", 0):
            with self.assertRaises(RuntimeError):
                web.get_json("https://www.wikidata.org/w/api.php", {"a": 1}, cache=False)


if __name__ == "__main__":
    unittest.main()

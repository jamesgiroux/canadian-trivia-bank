import io
import json
import hashlib
import tempfile
from pathlib import Path
import unittest
from email.utils import formatdate
from unittest import mock
from urllib.error import HTTPError

from triviabank import web, wiki


class Reply(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(json.dumps(data).encode())
        self.headers = headers or {}


class MaxlagTest(unittest.TestCase):
    def test_unreadable_caches_are_replaced_with_temporary_siblings(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        url = "https://test.example/api"
        key = root / (hashlib.sha1(url.encode()).hexdigest() + ".json")
        labels = root / "labels.json"
        self.enterContext(mock.patch.object(web, "CACHE_DIR", root))
        self.enterContext(mock.patch.object(wiki, "LABELS_FILE", labels))
        self.enterContext(mock.patch.object(wiki, "_labels", {}))
        get = mock.Mock(return_value={"entities": {"Q1": {"labels": {"en": {"value": "One"}}}}})
        for path in (key, labels):
            path.write_bytes(b"\xff")
            def interrupt(src, dst):
                self.assertEqual(Path(src).parent, root)
                self.assertEqual(Path(dst), path)
                raise OSError("interrupt")
            with self.subTest(path=path.name), mock.patch("os.replace", interrupt), self.assertRaises(OSError):
                if path == key:
                    with mock.patch.object(web, "_open", return_value=Reply({})):
                        web.get_json(url)
                else:
                    with mock.patch.object(web, "get_json", get):
                        wiki.labels_for(["Q1"], get)
            self.assertEqual(path.read_bytes(), b"\xff")

    def test_last_retry_sets_deadline_only_for_the_responding_host(self):
        for code in ("maxlag", 429):
            for header in ("120", formatdate(1120, usegmt=True)):
                host = f"https://host-{code}-{len(header)}.example/api"
                response = (Reply({"error": {"code": code}}, {"Retry-After": header})
                            if code == "maxlag" else HTTPError(host, code, "", {"Retry-After": header}, io.BytesIO()))
                self.addCleanup(response.close)
                with self.subTest(code=code, header=header), \
                        mock.patch("time.time", return_value=1000), \
                        mock.patch("time.monotonic", return_value=500), \
                        mock.patch("time.sleep") as sleep, \
                        mock.patch.object(web, "MIN_INTERVAL", 0), \
                        mock.patch.object(web, "_open", side_effect=[response, Reply({}), Reply({})]):
                    with self.assertRaises((RuntimeError, HTTPError)):
                        web.get_json(host, retries=1, cache=False)
                    web.get_json("https://another.example", cache=False)
                    sleep.assert_not_called()
                    web.get_json(host.replace("host-", "HOST-"), cache=False)
                    sleep.assert_called_once_with(120.0)

    def test_waits_on_maxlag_then_returns_and_sends_maxlag(self):
        replies = [Reply({"error": {"code": "maxlag"}}, {"Retry-After": "3"}), Reply({"ok": 1})]
        urls = []

        def urlopen(req, timeout):
            urls.append(req.full_url)
            return replies.pop(0)

        with mock.patch.object(web, "_open", urlopen), \
                mock.patch("time.sleep") as sleep, mock.patch("time.monotonic", return_value=500), \
                mock.patch.object(web, "MIN_INTERVAL", 0):
            self.assertEqual(web.get_json("https://en.wikipedia.org/w/api.php", {"a": 1}, cache=False), {"ok": 1})
        self.assertIn(mock.call(3.0), sleep.call_args_list)
        self.assertTrue(all("maxlag=5" in u for u in urls))

    def test_other_api_errors_raise(self):
        with mock.patch.object(web, "_open", lambda req, timeout: Reply({"error": {"code": "badid"}})), \
                mock.patch.object(web, "MIN_INTERVAL", 0):
            with self.assertRaises(RuntimeError):
                web.get_json("https://www.wikidata.org/w/api.php", {"a": 1}, cache=False)


if __name__ == "__main__":
    unittest.main()

import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from http.client import IncompleteRead
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from triviabank import bank, check, web, wiki
from tests.test_pipeline import REC, GOOD_REVIEW, fake_chat
from tests.test_web import Reply


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(wiki, "search", return_value=[]))

    def test_wiktionary_fetches_answer_and_one_word_distractors_with_short_definitions(self):
        calls = []
        def get(url, params):
            calls.append(params["titles"])
            return {"query": {"pages": [{"title": params["titles"], "extract": "A small cat."}]}}
        r = {**REC, "category": "english", "answer": "house cat", "wrong": ["dog", "fox", "red deer"]}
        found = check.gather(r, fake_chat({"titles": []}), get)
        self.assertEqual(calls, ["house cat", "dog", "fox"])
        for s in found:
            self.assertIn("en.wiktionary.org/wiki/", s["url"])
            self.assertEqual((s["text"], s["group"]), ("A small cat.", s["url"]))

    def test_wiktionary_tries_a_small_first_letter_and_the_quoted_word(self):
        calls = []

        def get(url, params):
            calls.append(params["titles"])
            missing = {"missing": True} if params["titles"] == "french" else {"extract": "A word."}
            return {"query": {"pages": [{"title": params["titles"], **missing}]}}

        r = {**REC, "category": "english", "question": "Before it was a hint, what was a “clue”?",
             "answer": "Asterisk", "wrong": ["French", "two words", "other words"]}
        check.gather(r, fake_chat({"titles": []}), get)
        self.assertEqual(calls, ["asterisk", "clue", "french", "French"])

    def test_wikiquote_reads_the_answer_and_the_suggested_titles(self):
        calls = []

        def get(url, params):
            if params.get("generator") == "search":
                return {"query": {"pages": []}}
            calls.append((url, params["titles"]))
            if "wikipedia" in url or params["titles"] == "Missing":
                return {"query": {"pages": [{"title": params["titles"], "missing": True}]}}
            return {"query": {"pages": [{"title": params["titles"], "extract": "Buzz: To infinity and beyond!"}]}}

        quotes = {"id": "quotes", "name": "Quotes", "brief": "Film lines.", "core": True, "extra": "wikiquote"}
        r = {**REC, "category": "quotes", "answer": "Buzz Lightyear"}
        with mock.patch.object(bank, "category_info", return_value=quotes):
            found = check.gather(r, fake_chat({"titles": ["Toy Story", "Missing"]}), get)
        self.assertEqual([t for url, t in calls if url == wiki.WIKIQUOTE_API],
                         ["Buzz Lightyear", "Toy Story", "Missing"])
        self.assertEqual([s["url"] for s in found], ["https://en.wikiquote.org/wiki/Buzz_Lightyear",
                                                     "https://en.wikiquote.org/wiki/Toy_Story"])
        self.assertIn("To infinity", found[0]["text"])

    def test_bible_references_skip_missing_and_share_a_group(self):
        def get(url, params):
            self.assertEqual(params, {"translation": "web"})
            if "Missing" in url:
                raise HTTPError(url, 404, "", {}, None)
            return {"text": "It was so.", "reference": "Genesis 1:1"}
        replies = mock.Mock(side_effect=[{"titles": []}, {"references": ["Genesis 1:1", "Missing 1:1"]}])
        found = check.gather({**REC, "category": "bible"}, replies, get)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "Genesis 1:1 (World English Bible)")
        self.assertTrue(found[0]["url"].endswith("?translation=web"))
        self.assertEqual(found[0]["group"], "bible")
        links = [{"title": "verse", "url": "https://bible-api.com/" + str(n)} for n in (1, 2)]
        self.assertTrue(bank.validate({**REC, "sources": links, "checked_by": "model"}, published=True))

    def checked(self, r, urls):
        pages = [dict(url=u, title=u, text="Ottawa is the capital.") for u in urls]
        def chat(system, user, schema, **kw):
            if system == check.WORDING_SYSTEM:
                return {"clear": True}
            if system == check.REVIEW_SYSTEM:
                return GOOD_REVIEW
            if system == check.PROVE_SYSTEM:
                return {"proves": True, "missing": "nothing"}
            return {"option": "Ottawa", "quote": "Ottawa is the capital."}
        with mock.patch.object(check, "gather", return_value=pages):
            return check.check(r, chat)

    def test_two_verses_cannot_pass_or_hide_a_later_independent_source(self):
        urls = ["https://bible-api.com/1", "https://bible-api.com/2"]
        self.assertEqual(self.checked(REC, urls)["status"], "dropped")
        out = self.checked(REC, urls + ["https://example.org/one"])
        self.assertEqual([s["group"] for s in out["sources"]], ["bible", "https://example.org/one"])
        self.assertEqual(out["status"], "passed")

    def test_required_page_belongs_to_the_records_topic_even_after_decide(self):
        r = {**REC, "category": "indigenous-peoples", "topic": "Bill Reid"}
        urls = ["https://example.org/1", "https://example.org/2", "https://www.itk.ca/about-canadian-inuit/"]
        self.assertEqual(self.checked(r, urls)["status"], "dropped")
        listed = "https://www.billreidgallery.ca/pages/about-bill-reid"
        out = self.checked(r, [*urls, listed])
        self.assertEqual(out["status"], "passed")
        self.assertIn(listed, [s["group"] for s in out["sources"]])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bank.write_batch(root / "one.jsonl", [{**out, "status": "review", "sources": []}])
        with self.assertRaises(ValueError):
            bank.decide(r["id"], "pass", urls[:1], root)
        decided = bank.decide(r["id"], "pass", [listed], root)
        self.assertEqual(decided["sources"][0]["group"], listed)


class PageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(web, "CACHE_DIR", self.root))
        self.enterContext(mock.patch.object(web, "_next_allowed", {}))
        self.enterContext(mock.patch("time.monotonic", return_value=100))
        self.sleep = self.enterContext(mock.patch("time.sleep"))
        self.url = "https://example.org/fact"
        self.robots = "https://example.org/robots.txt"

    def reply(self, text, mime):
        resp = io.BytesIO(text.encode())
        resp.headers = {"Content-Type": mime}
        return resp

    def test_cached_robots_and_visible_html_use_same_host_deadline(self):
        hidden = "".join(f"<{tag}>bad</{tag}>" for tag in ("nav", "header", "footer", "form", "script", "style"))
        html = hidden + "<div hidden><b>bad</b></div><span style='display: none'>bad</span>" + (
            "<p>One <b>word</b></p><div aria-hidden='true'>bad</div><section>Two</section>")
        replies = [self.reply("User-agent: *\nAllow: /", "text/plain"), self.reply(html, "text/html")]
        with mock.patch.object(web, "_open", create=True, side_effect=replies) as transport:
            first = web.page(self.url)
            self.assertEqual(first["text"], "One word\nTwo")
            self.assertEqual(web.page(self.url), first)
            self.assertEqual(transport.call_count, 2)
            self.sleep.assert_called_once_with(1.0)

    def test_redirect_checks_robots_before_reading_destination(self):
        redirect = HTTPError(self.url, 302, "", {"Location": "https://other.example/private"}, None)
        replies = [HTTPError(self.robots, 404, "", {}, None), redirect,
                   self.reply("User-agent: *\nDisallow: /private", "text/plain")]
        with mock.patch.object(web, "_open", create=True, side_effect=replies) as fetch:
            self.assertIsNone(web.page(self.url))
            self.assertEqual(fetch.call_count, 3)

    def test_rejects_insecure_redirect_bad_robots_mime_and_size(self):
        for replies in ([HTTPError(self.robots, 403, "", {}, None)],
                        [HTTPError(self.robots, 404, "", {}, None),
                         HTTPError(self.url, 301, "", {"Location": "http://other.org"}, None)],
                        [self.reply("", "text/plain"), self.reply("{}", "application/json")],
                        [self.reply("", "text/plain"), self.reply("a" * (2*1024*1024+1), "text/html")]):
            with self.subTest(), tempfile.TemporaryDirectory() as tmp, mock.patch.object(web, "CACHE_DIR", Path(tmp)), \
                    mock.patch.object(web, "_open", create=True, side_effect=replies):
                self.assertIsNone(web.page(self.url))

    def test_bible_interval_and_wiktionary_maxlag(self):
        with mock.patch.object(web, "_open", side_effect=lambda *a, **kw: Reply({})) as fetch:
            for _ in range(2):
                web.get_json("https://bible-api.com/ref", cache=False)
            web.get_json("https://en.wiktionary.org/w/api.php", cache=False)
        self.sleep.assert_called_once_with(2.5)
        self.assertTrue(fetch.call_args.args[0].full_url.endswith("?maxlag=5"))

    def test_page_and_robots_retry_outages_five_times_then_propagate(self):
        for target in (self.url, self.robots):
            for code in (None, 408, 429, 503, 507):
                def fetch(req, timeout):
                    if req.full_url != target:
                        return self.reply("", "text/plain")
                    if code is None:
                        raise OSError("offline")
                    raise HTTPError(target, code, "", {}, None)
                with self.subTest(target=target, code=code), tempfile.TemporaryDirectory() as tmp, \
                        mock.patch.object(web, "CACHE_DIR", Path(tmp)), \
                        mock.patch.object(web, "_open", side_effect=fetch) as transport:
                    with self.assertRaises(OSError):
                        web.page(self.url)
                    urls = [call.args[0].full_url for call in transport.call_args_list]
                    self.assertEqual(urls.count(target), 5)

    def test_robots_strips_bom_and_skips_unsupported_patterns_for_any_agent(self):
        rules = ["\ufeffUser-agent: *\nDisallow: /"]
        for pattern in ("/*/private/", "/fact$"):
            rules.append("User-agent: Other\nDisallow: " + pattern)
        rules.append("User-agent: Other\rAllow: /*")
        for rule in rules:
            with self.subTest(rule=rule), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(web, "CACHE_DIR", Path(tmp)), \
                    mock.patch.object(web, "_open", side_effect=[
                        self.reply(rule, "text/plain"), self.reply("page", "text/html")]) as fetch:
                # Simulate a parser that accepts every URL when given a wildcard path.
                with mock.patch.object(web.urllib.robotparser.RobotFileParser, "can_fetch",
                                       return_value=True) if "Other" in rule else nullcontext():
                    self.assertIsNone(web.page(self.url))
                self.assertEqual(fetch.call_count, 1)

    def test_incomplete_page_body_is_a_retriable_connection_failure(self):
        with mock.patch.object(web, "robots_allows", return_value=True), \
                mock.patch.object(web, "_open", side_effect=lambda *a, **kw: self.reply("", "text/html")), \
                mock.patch.object(web, "read_text", side_effect=IncompleteRead(b"partial")) as read:
            with self.assertRaises(IncompleteRead):
                web.page(self.url)
        self.assertEqual(read.call_count, 5)

    def test_unreadable_robots_and_retry_after_fail_closed(self):
        resp = self.reply("", "text/plain")
        resp.write(b"\xff")
        resp.seek(0)
        with mock.patch.object(web, "_open", side_effect=[resp]) as fetch:
            self.assertIsNone(web.page(self.url))
            self.assertEqual(fetch.call_count, 1)
        busy = HTTPError(self.robots, 429, "", {"Retry-After": "30"}, io.BytesIO())
        with mock.patch.object(web, "_open", side_effect=[busy, self.reply("User-agent: *\nDisallow: /", "text/plain")]):
            self.assertIsNone(web.page(self.url))
            self.assertIsNone(web.page(self.url))
        self.assertEqual(self.sleep.call_args.args, (30,))

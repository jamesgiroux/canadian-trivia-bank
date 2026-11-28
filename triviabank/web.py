"""Fetches JSON from public APIs, politely, with a disk cache so reruns are fast."""

import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import IncompleteRead
from pathlib import Path

from . import bank

USER_AGENT = "trivia-bank-builder/0.1 (open-source fact checker; Python urllib)"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "web"
MIN_INTERVAL = 1.0  # seconds between calls to the same host
_next_allowed = {}
MAX_PAGE = 2 * 1024 * 1024
RETRIES = 5


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(NoRedirect()).open


def is_outage(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 429) or 500 <= exc.code < 600
    return isinstance(exc, (OSError, IncompleteRead))


def open_url(url):
    host = urllib.parse.urlsplit(url).hostname
    wait = _next_allowed.get(host, 0) - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    interval = {"bible-api.com": 2.5, "opentdb.com": 5.5}.get(host, MIN_INTERVAL)
    _next_allowed[host] = time.monotonic() + interval
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        return _open(req, timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.headers.get("Retry-After"):
            backoff(host, exc.headers["Retry-After"], 5)
        raise


def request(url, allowed=None, read=None):
    for _ in range(6):
        if not bank.valid_link(url) or allowed and not allowed(url):
            raise ValueError("URL is insecure or disallowed by robots.txt")
        try:
            if read is None:
                return open_url(url), url
            for attempt in range(1, RETRIES + 1):
                try:
                    with open_url(url) as resp:
                        return read(resp), url
                except (OSError, IncompleteRead) as exc:
                    if not is_outage(exc):
                        raise
                    retry_delay(exc, attempt, RETRIES)
        except urllib.error.HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308) or not exc.headers.get("Location"):
                raise
            with exc:
                url = urllib.parse.urljoin(url, exc.headers["Location"])
    raise ValueError("too many redirects")


def backoff(host, header, default):
    pause = default
    if header:
        try:
            pause = int(header)
        except ValueError:
            try:
                pause = parsedate_to_datetime(header).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                pass
    _next_allowed[host] = max(_next_allowed[host], time.monotonic() + max(0, pause))
    print(f"  web: {host} asked to wait {max(0, pause):.0f} s", file=sys.stderr, flush=True)


def retry_delay(exc, attempt, limit):
    if isinstance(exc, urllib.error.HTTPError):
        if not exc.headers.get("Retry-After"):
            backoff(urllib.parse.urlsplit(exc.url).hostname, None, 5 * attempt)
        exc.close()
    if attempt == limit:
        raise exc
    if not isinstance(exc, urllib.error.HTTPError):
        time.sleep(2 * attempt)


def read_cache(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def cache_key(url):
    return CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def get_json(url, params=None, cache=True, retries=RETRIES):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    key = cache_key(url)
    if cache:
        cached = read_cache(key)
        if cached is not None:
            return cached
    host = urllib.parse.urlsplit(url).hostname
    if not host:
        raise ValueError("request URL needs a host")
    if host.endswith((".wikipedia.org", ".wikidata.org", ".wiktionary.org", ".wikiquote.org")):
        url += ("&" if "?" in url else "?") + "maxlag=5"
    for attempt in range(1, retries + 1):
        try:
            resp, final = request(url)
            with resp:
                data = json.load(resp)
                retry_after = resp.headers.get("Retry-After")
            if isinstance(data, dict) and data.get("error", {}).get("code") == "maxlag":
                backoff(urllib.parse.urlsplit(final).hostname, retry_after, 5)
                if attempt == retries:
                    raise RuntimeError(f"{host} kept lagging")
                continue
            break
        except (OSError, ValueError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (429, 500, 502, 503, 504):
                raise
            retry_delay(exc, attempt, retries)
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"{host} returned an error: {data['error']}")
    if cache:
        bank.atomic_write(key, json.dumps(data))
    return data


def read_text(resp, errors="replace"):
    raw = resp.read(MAX_PAGE + 1)
    if len(raw) > MAX_PAGE:
        raise ValueError("page exceeds 2 MB")
    charset = re.search(r"charset=[\"']?([\w.-]+)", resp.headers.get("Content-Type", ""), re.I)
    return raw.decode(charset[1] if charset else "utf-8", errors=errors)


def robots_allows(url):
    origin = urllib.parse.urlsplit(url)
    robots_url = origin._replace(path="/robots.txt", query="", fragment="").geturl()
    key = cache_key("robots " + robots_url)
    rules = read_cache(key)
    if not isinstance(rules, str):
        try:
            rules, _ = request(robots_url, read=lambda resp: read_text(resp, errors="strict"))
        except urllib.error.HTTPError as exc:
            if is_outage(exc):
                raise
            exc.close()
            if exc.code != 404:
                return False
            rules = ""
        bank.atomic_write(key, json.dumps(rules))
    lines = rules.lstrip("\ufeff").splitlines()
    robots = urllib.robotparser.RobotFileParser()
    if any(re.match(r"\s*(?:allow|disallow)\s*:[^#]*[*$]", line, re.I) for line in lines):
        robots.parse(["User-agent: *", "Disallow: /*/private$"])
        if robots.can_fetch(USER_AGENT, "/a/private") or not robots.can_fetch(USER_AGENT, "/a/private/x"):
            return False
        robots = urllib.robotparser.RobotFileParser()
    robots.parse(lines)
    return robots.can_fetch(USER_AGENT, url)


class VisibleText(HTMLParser):
    blocks = set("address article aside blockquote br caption dd div dl dt figcaption figure h1 h2 h3 h4 h5 h6 hr li main ol p pre section table td th tr ul".split())
    void = set("area base br col embed hr img input link meta param source track wbr".split())
    omit = set("head script style nav header footer form template noscript".split())

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = (tag in self.omit or "hidden" in attrs or "inert" in attrs
                  or (attrs.get("aria-hidden") or "").lower() == "true"
                  or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)\b",
                               attrs.get("style") or "", re.I))
        if self.hidden or hidden:
            if tag not in self.void:
                self.hidden.append(tag)
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            while self.hidden.pop() != tag:
                pass
        elif not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r"\s+", " ", data))

    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def page(url):
    if not bank.valid_link(url):
        return None
    key = cache_key("page " + url)
    cached = read_cache(key)
    if isinstance(cached, dict):
        return cached

    def html(resp):
        if resp.headers.get("Content-Type", "").partition(";")[0].strip().lower() != "text/html":
            raise ValueError("not HTML")
        return read_text(resp)

    try:
        text, final = request(url, robots_allows, read=html)
        parser = VisibleText()
        parser.feed(text)
        parser.close()
    except (ValueError, OSError, LookupError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        if is_outage(exc):
            raise
        return None
    result = {"url": final, "group": bank.source_group(final), "title": final, "text": parser.text(),
              "listed_url": url}
    bank.atomic_write(key, json.dumps(result))
    return result

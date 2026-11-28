"""Fetches JSON from public APIs, politely, with a disk cache so reruns are fast."""

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "trivia-bank-builder/0.1 (open-source fact checker; Python urllib)"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "web"
MIN_INTERVAL = 1.0  # seconds between calls to the same host
_last_call = {}


def get_json(url, params=None, cache=True, retries=5):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    key = CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".json")
    if cache and key.exists():
        return json.loads(key.read_text(encoding="utf-8"))
    host = urllib.parse.urlsplit(url).netloc
    if host.endswith(("wikipedia.org", "wikidata.org")):
        url += "&maxlag=5"  # Wikimedia asks bots to back off when its servers lag.
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        wait = _last_call.get(host, 0) + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
                retry_after = resp.headers.get("Retry-After")
            if isinstance(data, dict) and data.get("error", {}).get("code") == "maxlag":
                if attempt == retries:
                    raise RuntimeError(f"{host} kept lagging")
                pause = float(retry_after or 5)
                print(f"  web: {host} is lagging, waiting {pause:.0f} s", file=sys.stderr, flush=True)
                time.sleep(pause)
                continue
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise
            pause = float(e.headers.get("Retry-After") or 5 * attempt)
            print(f"  web: {host} said {e.code}, waiting {pause:.0f} s", file=sys.stderr, flush=True)
            time.sleep(pause)
        except (OSError, ValueError):
            if attempt == retries:
                raise
            time.sleep(2 * attempt)
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"{host} returned an error: {data['error']}")
    if cache:
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text(json.dumps(data), encoding="utf-8")
    return data

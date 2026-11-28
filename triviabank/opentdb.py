"""Fetches multiple-choice questions from Open Trivia DB (CC BY-SA 4.0)."""

import time
import urllib.parse

from . import web

API = "https://opentdb.com/api.php"
TOKEN_API = "https://opentdb.com/api_token.php"

# Open Trivia DB category id -> bank category. Others (video games, anime,
# gadgets and so on) are left out: they skew to niche or US content.
CATEGORY_MAP = {9: "general", 10: "arts", 11: "screen", 12: "music",
                14: "screen", 17: "science", 21: "sport", 22: "geography",
                23: "history", 25: "arts", 27: "nature"}

RATE_LIMIT_SECONDS = 5.5  # Open Trivia DB allows one call per 5 seconds per IP.


def new_token(get=web.get_json):
    return get(TOKEN_API, {"command": "request"}, cache=False)["token"]


def fetch(category_id, amount, token, get=web.get_json, sleep=time.sleep):
    """Return up to `amount` questions from one category, decoded."""
    for _ in range(4):
        data = get(API, {"amount": amount, "category": category_id,
                         "type": "multiple", "encode": "url3986", "token": token},
                   cache=False)
        code = data.get("response_code")
        if code == 5:  # rate limited
            sleep(RATE_LIMIT_SECONDS)
            continue
        if code in (1, 4):  # not enough questions left in this category
            return []
        if code != 0:
            raise RuntimeError(f"Open Trivia DB returned response_code {code}")
        sleep(RATE_LIMIT_SECONDS)
        return [decode(item) for item in data["results"]]
    raise RuntimeError("Open Trivia DB kept rate limiting")


def decode(item):
    u = urllib.parse.unquote
    return {
        "question": u(item["question"]),
        "answer": u(item["correct_answer"]),
        "wrong": [u(w) for w in item["incorrect_answers"]],
        "difficulty": u(item["difficulty"]),
        "otdb_category": u(item["category"]),
    }

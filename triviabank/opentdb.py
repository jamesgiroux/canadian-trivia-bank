"""Fetches multiple-choice questions from Open Trivia DB (CC BY-SA 4.0)."""

import urllib.parse

from . import web

API = "https://opentdb.com/api.php"
TOKEN_API = "https://opentdb.com/api_token.php"

def new_token(get=web.get_json):
    return get(TOKEN_API, {"command": "request"}, cache=False)["token"]


def fetch(category_id, amount, token, get=web.get_json):
    """Return up to `amount` questions from one category, decoded."""
    for _ in range(4):
        params = {"amount": amount, "type": "multiple", "encode": "url3986", "token": token}
        if category_id is not None:
            params["category"] = category_id
        data = get(API, params, cache=False)
        code = data.get("response_code")
        if code == 5:  # rate limited
            continue
        if code in (1, 4):  # not enough questions left in this category
            return []
        if code != 0:
            raise RuntimeError(f"Open Trivia DB returned response_code {code}")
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

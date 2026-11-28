"""Calls the local model through Ollama."""

import json
import os
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
MODEL = os.environ.get("TRIVIA_MODEL", "gpt-oss:20b")


def chat(system, user, schema, think="low", temperature=0.3, timeout=600):
    """Send one prompt and return the JSON object the model gives back.

    `schema` is a JSON schema. Ollama uses it to force the shape of the reply.
    """
    body = {
        "model": MODEL,
        "stream": False,
        "think": think,
        "format": schema,
        "options": {"temperature": temperature, "num_ctx": 16384},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
    }
    req = urllib.request.Request(OLLAMA_URL + "/api/chat",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        reply = json.load(resp)
    return json.loads(reply["message"]["content"])

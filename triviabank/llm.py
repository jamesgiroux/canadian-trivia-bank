"""Calls the local model through Ollama."""

import json
import os
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
MODEL = os.environ.get("TRIVIA_MODEL", "gpt-oss:20b")


class BadReply(RuntimeError):
    """The model answered, but not with usable JSON."""


def matches(value, schema):
    types = {"object": dict, "array": list, "string": str, "boolean": bool}
    if "type" in schema and type(value) is not types[schema["type"]]:
        return False
    if "enum" in schema and not any(type(value) is type(v) and value == v for v in schema["enum"]):
        return False
    if isinstance(value, dict):
        return (all(key in value for key in schema.get("required", []))
                and all(matches(value[key], field) for key, field in schema.get("properties", {}).items()
                        if key in value))
    if isinstance(value, list):
        return (schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value))
                and all(matches(item, schema.get("items", {})) for item in value))
    return True


def chat(system, user, schema, think="low", temperature=0.3, timeout=600, tries=3):
    """Send one prompt and return the JSON object the model gives back.

    `schema` is a JSON schema. Ollama uses it to force the shape of the reply.
    The model sometimes replies with nothing. At temperature 0 it would do so
    again, so each new try is a little more random. It can also copy the layout
    of the prompt, so the prompt ends by asking for JSON.
    """
    system += ("\n\nReply with one JSON object and nothing else. Its fields, in order: "
               + ", ".join(schema.get("properties", {})) + ".")
    for attempt in range(tries):
        body = {
            "model": MODEL,
            "stream": False,
            "think": think,
            "format": schema,
            "options": {"temperature": temperature + 0.3 * attempt, "num_ctx": 16384},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        req = urllib.request.Request(OLLAMA_URL + "/api/chat",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                reply = json.load(resp)
            value = json.loads(reply["message"]["content"])
        except (ValueError, KeyError, TypeError):
            continue
        if matches(value, schema):
            return value
    raise BadReply(f"{MODEL} gave no valid JSON in {tries} tries")

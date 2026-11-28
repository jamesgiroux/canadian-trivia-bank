"""Reads evidence from Wikipedia and Wikidata through their free public APIs."""

import json
import re
import urllib.parse

from . import bank, web

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKTIONARY_API = "https://en.wiktionary.org/w/api.php"
WIKIQUOTE_API = "https://en.wikiquote.org/w/api.php"
STOPWORDS = set("""a an the of in on at to for by with from and or is are was were be
been which what who whom whose where when how why this that these those it its as
into than then there their they them his her he she you your our we i do does did
has have had not no can could would should may might will shall one first called
known name named most many much""".split())


def terms(*texts):
    words = bank.normalize(" ".join(texts)).split()
    return {w for w in words if w not in STOPWORDS and len(w) > 1}


def title_of(url):
    return urllib.parse.unquote(url.rsplit("/", 1)[-1]).replace("_", " ")


def search(query, limit=3, get=web.get_json):
    """Top search hits as pages with their intro text, in one call.

    Each page is {title, url, text, qid}. Disambiguation pages are left out.
    """
    data = get(WIKIPEDIA_API, {"action": "query", "generator": "search", "gsrsearch": query,
                               "gsrlimit": limit, "prop": "extracts|pageprops",
                               "exintro": 1, "explaintext": 1, "exlimit": "max",
                               "ppprop": "wikibase_item|disambiguation", "redirects": 1,
                               "format": "json", "formatversion": 2})
    pages = sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0))
    return [pg for pg in map(_page, pages) if pg]


def article(title, get=web.get_json, api=WIKIPEDIA_API):
    """Return {title, url, text, qid} for one article with its full text, or None."""
    data = get(api, {"action": "query", "prop": "extracts|pageprops",
                               "explaintext": 1, "redirects": 1, "titles": title,
                               "ppprop": "wikibase_item|disambiguation",
                               "format": "json", "formatversion": 2})
    return _page(data["query"]["pages"][0], api)


def _page(page, api=WIKIPEDIA_API):
    if page.get("missing") or "disambiguation" in page.get("pageprops", {}):
        return None
    name = page["title"]
    url = api.split("/w/")[0] + "/wiki/" + urllib.parse.quote(name.replace(" ", "_"))
    return {"title": name, "url": url, "group": url,
            "text": page.get("extract", ""),
            "qid": page.get("pageprops", {}).get("wikibase_item")}


def passages(text, wanted, k=5, min_length=40):
    """The `k` paragraphs that share the most words with `wanted`, in page order."""
    paras = [p.strip() for p in re.split(r"\n+", text) if len(p.strip()) > min_length]
    scored = sorted(range(len(paras)), key=lambda i: -len(terms(paras[i]) & wanted))[:k]
    # Keep whole paragraphs: initials and abbreviations also end in full stops.
    return "\n".join(paras[i] for i in sorted(scored))


def label_of(entity, fallback):
    labels = entity.get("labels", {})
    return (labels.get("en", {}).get("value") or labels.get("mul", {}).get("value") or fallback)


def claim_fields(pid, claim):
    value = snak_value(claim.get("mainsnak", {}))
    if not value or claim.get("rank") == "deprecated":
        return []
    fields = [(pid, value[0])]
    for prop, snaks in claim.get("qualifiers", {}).items():
        for snak in snaks:
            value = snak_value(snak, qualifier=True)
            if not value:
                # Omitting an unreadable qualifier could change the meaning of the claim.
                return []
            fields.append((prop, value[0]))
    return fields


def wikidata(qid, wanted, max_chars=1500, get=web.get_json):
    """Return {title, url, text} with the item's statements as 'property: value' lines."""
    data = get(WIKIDATA_API, {"action": "wbgetentities", "ids": qid, "format": "json",
                              "props": "labels|descriptions|claims", "languages": "en|mul"})
    entity = data["entities"][qid]
    label = label_of(entity, qid)
    desc = entity.get("descriptions", {}).get("en", {}).get("value", "")
    raw = []
    for pid, claims in entity.get("claims", {}).items():
        for claim in claims:
            fields = claim_fields(pid, claim)
            if fields:
                raw.append(fields)
    # Big items, such as a country, have thousands of claims. Read the ones about the question first.
    props = labels_for(sorted({fields[0][0] for fields in raw}), get)
    raw.sort(key=lambda fields: -len(terms(props[fields[0][0]]) & wanted))
    raw = raw[:150]
    ids = set()
    for fields in raw:
        for pid, value in fields:
            ids.add(pid)
            ids.update(re.findall(r"\b[QP]\d+\b", value))
    labels = labels_for(sorted(ids), get)
    lines = []
    for fields in raw:
        parts = []
        for pid, value in fields:
            value = re.sub(r"\b[QP]\d+\b", lambda m: labels.get(m[0], m[0]), value)
            parts.append(f"{labels[pid]}: {value}")
        line = parts[0]
        if parts[1:]:
            line += " (" + ", ".join(parts[1:]) + ")"
        lines.append(line)
    # Lines that share words with the question come first.
    lines.sort(key=lambda line: -len(terms(line) & wanted))
    text, used = f"{label}: {desc}", 0
    for line in lines:
        if used + len(line) > max_chars:
            break
        text += "\n" + line
        used += len(line)
    url = f"https://www.wikidata.org/wiki/{qid}"
    return {"title": f"Wikidata: {label}", "url": url, "group": url,
            "text": text}


LABELS_FILE = web.CACHE_DIR.parent / "labels.json"
_labels = {}


def labels_for(ids, get=web.get_json):
    """English or multilingual labels for Wikidata ids, 50 per call.

    The same properties (P31, P17 and so on) appear on every item, so a shared
    label store saves most label calls. It is saved to disk only for real calls.
    """
    real = get is web.get_json
    if real and not _labels:
        cached = web.read_cache(LABELS_FILE)
        if isinstance(cached, dict):
            _labels.update(cached)
    store = _labels if real else {}
    missing = [i for i in ids if store.get(i, i) == i]
    for i in range(0, len(missing), 50):
        part = get(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(missing[i:i + 50]),
                                  "props": "labels", "languages": "en|mul", "format": "json"})
        for eid in missing[i:i + 50]:
            ent = part.get("entities", {}).get(eid, {})
            store[eid] = label_of(ent, eid)
    if real and missing:
        bank.atomic_write(LABELS_FILE, json.dumps(_labels, ensure_ascii=False))
    return {i: store[i] for i in ids}


def snak_value(snak, qualifier=False):
    """Return (value, is_entity) for the value types a quiz fact can use, else None."""
    dv = snak.get("datavalue", {})
    kind, v = dv.get("type"), dv.get("value")
    if snak.get("datatype") == "string" and not qualifier:
        return None
    if snak.get("datatype") in ("external-id", "commonsMedia", "url", "geo-shape",
                                "tabular-data", "math"):
        return None
    if kind == "wikibase-entityid":
        return v.get("id"), True
    if kind == "string":
        return v, False
    if kind == "monolingualtext":
        return (v["text"], False) if v.get("language") == "en" else None
    if kind == "time":
        # Precision 9 is a year, 10 a month, 11 a day.
        precision = v.get("precision")
        if precision not in (9, 10, 11):
            return None
        year, month, day = v["time"].split("T")[0].lstrip("+-").split("-")
        year = ("-" if v["time"].startswith("-") else "") + str(int(year))
        parts = [year, month, day]
        return "-".join(parts[:precision - 8]), False
    if kind == "quantity":
        amount = v["amount"].lstrip("+")
        unit = v.get("unit", "1").rsplit("/", 1)[-1]
        return (f"{amount} {unit}" if unit != "1" else amount), False
    return None

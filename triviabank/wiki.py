"""Reads evidence from Wikipedia and Wikidata through their free public APIs."""

import json
import re
import urllib.parse

from . import bank, web

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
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


def article(title, get=web.get_json):
    """Return {title, url, text, qid} for one article with its full text, or None."""
    data = get(WIKIPEDIA_API, {"action": "query", "prop": "extracts|pageprops",
                               "explaintext": 1, "redirects": 1, "titles": title,
                               "ppprop": "wikibase_item|disambiguation",
                               "format": "json", "formatversion": 2})
    return _page(data["query"]["pages"][0])


def _page(page):
    if page.get("missing") or "disambiguation" in page.get("pageprops", {}):
        return None
    name = page["title"]
    return {"title": name,
            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(name.replace(" ", "_")),
            "text": page.get("extract", ""),
            "qid": page.get("pageprops", {}).get("wikibase_item")}


def passages(text, wanted, k=3, size=700):
    """The `k` paragraphs that share the most words with `wanted`, in page order."""
    paras = [p.strip() for p in re.split(r"\n+", text) if len(p.strip()) > 40]
    scored = sorted(range(len(paras)), key=lambda i: -len(terms(paras[i]) & wanted))[:k]
    return "\n".join(paras[i][:size] for i in sorted(scored))


def wikidata(qid, wanted, max_chars=1500, get=web.get_json):
    """Return {title, url, text} with the item's statements as 'property: value' lines."""
    data = get(WIKIDATA_API, {"action": "wbgetentities", "ids": qid, "format": "json",
                              "props": "labels|descriptions|claims", "languages": "en"})
    entity = data["entities"][qid]
    label = entity.get("labels", {}).get("en", {}).get("value", qid)
    desc = entity.get("descriptions", {}).get("en", {}).get("value", "")
    raw = []  # (property id, value or entity id, is_entity)
    for pid, claims in entity.get("claims", {}).items():
        for claim in claims:
            if claim.get("rank") == "deprecated":
                continue
            value = snak_value(claim.get("mainsnak", {}))
            if value:
                raw.append((pid, *value))
    raw = raw[:150]  # shortcut: big items (a country) have thousands of claims; raise if facts are missed.
    ids = sorted({pid for pid, _, _ in raw} | {v for _, v, is_ent in raw if is_ent}
                 | {u for _, v, is_ent in raw if not is_ent for u in re.findall(r"\bQ\d+\b", v)})
    labels = labels_for(ids, get)
    def name(v, is_ent):
        return labels.get(v, v) if is_ent else re.sub(r"\bQ\d+\b", lambda m: labels.get(m[0], m[0]), v)
    lines = [f"{labels.get(pid, pid)}: {name(v, is_ent)}" for pid, v, is_ent in raw]
    # Lines that share words with the question come first.
    lines.sort(key=lambda line: -len(terms(line) & wanted))
    text, used = f"{label}: {desc}", 0
    for line in lines:
        if used + len(line) > max_chars:
            break
        text += "\n" + line
        used += len(line)
    return {"title": f"Wikidata: {label}", "url": f"https://www.wikidata.org/wiki/{qid}",
            "text": text}


LABELS_FILE = web.CACHE_DIR.parent / "labels.json"
_labels = {}


def labels_for(ids, get=web.get_json):
    """English labels for Wikidata ids. Each id is fetched once, 50 per call.

    The same properties (P31, P17 and so on) appear on every item, so a shared
    label store saves most label calls. It is saved to disk only for real calls.
    """
    real = get is web.get_json
    if real and not _labels and LABELS_FILE.exists():
        _labels.update(json.loads(LABELS_FILE.read_text(encoding="utf-8")))
    store = _labels if real else {}
    missing = [i for i in ids if i not in store]
    for i in range(0, len(missing), 50):
        part = get(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(missing[i:i + 50]),
                                  "props": "labels", "languages": "en", "format": "json"})
        for eid in missing[i:i + 50]:
            ent = part.get("entities", {}).get(eid, {})
            store[eid] = ent.get("labels", {}).get("en", {}).get("value", eid)
    if real and missing:
        LABELS_FILE.parent.mkdir(parents=True, exist_ok=True)
        LABELS_FILE.write_text(json.dumps(_labels, ensure_ascii=False), encoding="utf-8")
    return {i: store[i] for i in ids}


def snak_value(snak):
    """Return (value, is_entity) for the value types a quiz fact can use, else None."""
    dv = snak.get("datavalue", {})
    kind, v = dv.get("type"), dv.get("value")
    if snak.get("datatype") in ("external-id", "commonsMedia", "url", "geo-shape", "string",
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
        date = v["time"].lstrip("+")
        cut = {9: 4, 10: 7}.get(v.get("precision"), 10)
        return date[:cut].lstrip("0") if date[:1] != "-" else date[:cut], False
    if kind == "quantity":
        amount = v["amount"].lstrip("+")
        unit = v.get("unit", "1").rsplit("/", 1)[-1]
        return (f"{amount} {unit}" if unit != "1" else amount), False
    return None

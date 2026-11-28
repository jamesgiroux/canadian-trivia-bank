"""Reads evidence from Wikipedia and Wikidata through their free public APIs."""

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
    data = get(WIKIPEDIA_API, {"action": "query", "list": "search", "srsearch": query,
                               "srlimit": limit, "format": "json", "formatversion": 2})
    return [hit["title"] for hit in data["query"]["search"]]


def article(title, get=web.get_json):
    """Return {title, url, text, qid} for one article, following redirects."""
    data = get(WIKIPEDIA_API, {"action": "query", "prop": "extracts|pageprops",
                               "explaintext": 1, "redirects": 1, "titles": title,
                               "format": "json", "formatversion": 2})
    page = data["query"]["pages"][0]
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
    labels = {}
    for i in range(0, len(ids), 50):
        part = get(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(ids[i:i + 50]),
                                  "props": "labels", "languages": "en", "format": "json"})
        for eid, ent in part.get("entities", {}).items():
            labels[eid] = ent.get("labels", {}).get("en", {}).get("value", eid)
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

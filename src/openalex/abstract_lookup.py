"""Look up a missing abstract by exact DOI in OpenAIRE's public metadata."""

import json
import re
from html import unescape
from urllib.parse import urlencode

from src.fulltext.http import HttpFetcher


def _items(value):
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else []


def lookup_abstract(doi: str, fetcher: HttpFetcher):
    url = "https://api.openaire.eu/search/publications?" + urlencode(
        {"doi": doi, "format": "json", "size": 3}
    )
    payload = fetcher.get(url)
    if payload is None:
        return None
    try:
        records = json.loads(payload)["response"]["results"]["result"]
        for record in _items(records):
            work = record["metadata"]["oaf:entity"]["oaf:result"]
            if not any(pid.get("@classid") == "doi" and str(pid.get("$")).strip().lower() == doi
                       for pid in _items(work.get("pid"))):
                continue
            for description in _items(work.get("description")):
                value = description.get("$")
                if isinstance(value, str):
                    abstract = " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())
                    if len(abstract) >= 100:
                        return abstract
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return None

"""Read-only archive comparison. Run with Contra on sys.path."""
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.pipeline.collect import CollectConfig, collect_track_b_from_spec
from src.pipeline.serendipity_query import SerendipityFacet, SerendipitySpec


def get(url, params=None):
    time.sleep(1.5)
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=45) as response:
        return response.read()


def compare(focused=False):
    doi = "10.5265/jcogpsy.7.39"
    terms = ("spacing effect memory", "分散効果 記憶") if focused else ("spacing effect", "分散効果")
    for term in terms:
        data = json.loads(get("https://api.openalex.org/works", {
            "filter": "title.search:" + term, "per-page": 20,
            "select": "id,doi,title", "sort": "relevance_score:desc"}))
        rows = data["results"]
        print(term, data["meta"]["count"], len(rows),
              [i for i,w in enumerate(rows,1) if (w["doi"] or "").endswith(doi)],
              [w["title"] for w in rows[:3]])
        yield rows
    root = ET.fromstring(get("https://api.jstage.jst.go.jp/searchapi/do", {
        "service":3, "article":terms[1], "count":20}))
    assert root.findtext(".//{*}status") == "0", ET.tostring(root)[:1000]
    entries = root.findall("{*}entry")
    dois = [e.findtext("{*}doi","").lower() for e in entries]
    print("J-STAGE",root.findtext("{*}totalResults"),len(entries),
          [i for i,d in enumerate(dois,1) if d == doi],
          [(e.findtext("{*}article_title/{*}ja"),d) for e,d in zip(entries,dois)])
    yield [(e.findtext("{*}article_title/{*}ja"), e.findtext("{*}article_title/{*}en"), d) for e,d in zip(entries,dois)]


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            data = dict(attrs)
            self.tags[data.get("name","").lower()] = data.get("content","")


def replay(automatic=False):
    if automatic:
        return replay_page()
    meta = Metadata()
    meta.feed(get("https://ideas.repec.org/a/spr/empeco/v53y2017i1d10.1007_s00181-017-1253-2.html").decode())
    print("RePEc fields", sorted(meta.tags))
    abstract = meta.tags.get("citation_abstract") or meta.tags.get("dc.description","")
    doi = "10.1007/s00181-017-1253-2"
    assert meta.tags.get("doi") == doi and len(abstract)>100, "RePEc DOI or abstract changed"
    replay_page(abstract)


def replay_page(abstract=None):
    doi = "10.1007/s00181-017-1253-2"
    structure = "Combine several separately learned changes while preserving each change's benefit when some changes interfere."
    facet = SerendipityFacet("Forecast combination in economics","Several predictors make correlated errors. Estimate when unequal combination weights improve on averaging and how much common error remains.")
    spec = SerendipitySpec(structure,[facet])
    page = json.loads(get("https://api.openalex.org/works", {"search.semantic":structure+" "+facet.pseudo_abstract,"per-page":50,"page":1}))
    w = next(w for w in page["results"] if w["doi"]=="https://doi.org/"+doi)
    assert not w["abstract_inverted_index"]
    for label in ("before","after"):
        if label == "after" and abstract:
            index = {}
            for i,word in enumerate(abstract.split()):
                index.setdefault(word,[]).append(i)
            w["abstract_inverted_index"] = index
        client = SimpleNamespace(get=lambda params:page)
        with patch("src.pipeline.collect.Collector",return_value=SimpleNamespace(client=client)):
            cfg = CollectConfig(recover_missing_abstracts=(label == "after" and abstract is None))
            stats = []
            out = collect_track_b_from_spec(None,spec,cfg,home_field_ids=["17"],stats_out=stats)
        print("lookups",stats[0].get("abstract_lookups",0),"recovered",stats[0].get("abstract_recovered",0))
        for item in out:
            if item.source_meta.get("abstract_source"):
                print("recovered", item.doi, item.title)
        print(label,len(out),[i for i,x in enumerate(out,1) if x.id==w["id"]])


if __name__ == "__main__":
    if not sys.argv[1:] or set(sys.argv[1:]) - {"search", "replay", "focused", "automatic"}:
        sys.exit("Usage: python scripts/archive_discovery_trial.py [search] [focused] [replay] [automatic]")
    for mode in ("search", "focused"):
        if mode not in sys.argv:
            continue
        en,ja,jst = compare(focused=mode == "focused")
        prior = {w["doi"].lower().removeprefix("https://doi.org/") for w in en+ja if w["doi"]}
        def key(title):
            return re.sub(r"[\W_]+","",(title or "").casefold())
        titles = {key(w["title"]) for w in en+ja}
        for j,e,d in jst:
            if d not in prior and not ({key(j),key(e)}-{""}) & titles:
                print("additional", d, j)
    if "replay" in sys.argv:
        replay()
    if "automatic" in sys.argv:
        replay(automatic=True)

"""F-85-F (2026-12-04): opt-in `defer_fields` for bybridge.

Caller-named OpenAlex Fields are excluded from the 2-hop queries like the home Field, so each
bridge's share is filled by other citers; one last scan without that exclusion fills only what
the others could not (deferred, not dropped). Measured before the change on seihai's scores
(30 bybridge runs, 1,980 candidates): Business, Management and Accounting 505, anomaly 98%.
"""

from __future__ import annotations

from typing import Dict, List

import pytest

from src.core.models import Work
from src.mcp_server import _defer_field_ids, _defer_fields_line
from src.pipeline.collect import CollectConfig, collect_citation_candidates


def _seed(wid: str, refs: List[str], field: str) -> Work:
    return Work(id=wid, title=wid, year=2020, venue="", doi=None, cited_by_count=0,
                abstract="a", referenced_works=refs,
                source_meta={"primary_topic_field_id": field})


def _work(wid: str, ref: str, field: str) -> Dict:
    return {"id": wid, "display_name": wid, "publication_year": 2021,
            "abstract_inverted_index": {"x": [0]}, "referenced_works": [ref],
            "primary_topic": {"id": "https://openalex.org/T1", "display_name": "t",
                              "field": {"id": f"https://openalex.org/fields/{field}",
                                        "display_name": "f"}}}


class _Client:
    """Each bridge has `biz` Business (14) citers and `math` Mathematics (26) citers.
    A filter carrying primary_topic.field.id:!14 gets no Business rows, as OpenAlex would."""

    def __init__(self, biz: int = 8, math: int = 4, or_rows: bool = False) -> None:
        self.biz, self.math, self.or_rows = biz, math, or_rows
        self.calls: List[Dict] = []

    def get(self, params: Dict) -> Dict:
        self.calls.append(params)
        flt = params.get("filter", "")
        cites = flt.split("cites:", 1)[1].split(",", 1)[0].split("|")
        no_biz = "primary_topic.field.id:!14" in flt
        if len(cites) > 1:
            if not self.or_rows or int(params.get("page", 1)) > 1:
                return {"results": []}
            rows = [] if no_biz else [_work(f"OR{i}", cites[0], "14") for i in range(30)]
            return {"results": rows}
        b = cites[0]
        rows = ([] if no_biz else [_work(f"{b}biz{i}", b, "14") for i in range(self.biz)])
        rows += [_work(f"{b}math{i}", b, "26") for i in range(self.math)]
        return {"results": rows[: int(params.get("per-page", 50))]}


def _patch(monkeypatch, client):
    import src.pipeline.collect as collect_mod

    class _C:
        def __init__(self, cfg=None):
            self.client = client

    monkeypatch.setattr(collect_mod, "Collector", _C)


def _seeds():
    return [_seed("S1", ["B0"], "20"), _seed("S2", ["B0"], "20")]   # Finance home


def _field(w: Work) -> str:
    return str(w.source_meta.get("primary_topic_field_id"))


def test_default_is_page_order(monkeypatch):
    c = _Client(biz=8, math=8)
    _patch(monkeypatch, c)
    out = collect_citation_candidates(_seeds(), CollectConfig(), max_count=60,
                                      bridges=[f"B{i}" for i in range(10)])
    assert sum(_field(w) == "14" for w in out) == 60      # 6 per bridge, all Business first
    assert all("field.id:!14" not in p["filter"] for p in c.calls)


def test_deferred_field_is_excluded_from_the_per_bridge_queries(monkeypatch):
    c = _Client(biz=8, math=8)
    _patch(monkeypatch, c)
    stats: Dict = {}
    out = collect_citation_candidates(_seeds(), CollectConfig(defer_field_ids=("14",)), max_count=60,
                                      bridges=[f"B{i}" for i in range(10)], stats=stats)
    assert len(out) == 60 and all(_field(w) == "26" for w in out)
    assert stats["defer_field_ids"] == ["14"] and stats["defer_backfilled"] == 0
    # the home Field exclusion is still there next to the deferred one
    assert all("primary_topic.field.id:!20" in p["filter"] for p in c.calls)


def test_deferred_field_fills_what_the_others_cannot(monkeypatch):
    c = _Client(biz=8, math=2, or_rows=True)
    _patch(monkeypatch, c)
    stats: Dict = {}
    out = collect_citation_candidates(_seeds(), CollectConfig(defer_field_ids=("14",)), max_count=60,
                                      bridges=[f"B{i}" for i in range(10)], stats=stats)
    assert sum(_field(w) == "26" for w in out) == 20       # 2 per bridge from the deferred-free scan
    assert stats["defer_backfilled"] == 30                  # the last scan (no exclusion) filled the rest
    assert sum(_field(w) == "14" for w in out) == 30


def test_defer_of_the_home_field_is_a_no_op(monkeypatch):
    c = _Client(biz=8, math=8)
    _patch(monkeypatch, c)
    stats: Dict = {}
    collect_citation_candidates(_seeds(), CollectConfig(defer_field_ids=("20",)), max_count=60,
                                bridges=[f"B{i}" for i in range(10)], stats=stats)
    assert stats["defer_field_ids"] == []
    assert all(p["filter"].count("primary_topic.field.id:!20") == 1 for p in c.calls)


def test_names_and_ids_resolve_and_unknown_names_fail_loudly():
    assert _defer_field_ids(None) == [] and _defer_field_ids([]) == []
    assert _defer_field_ids(["Business, Management and Accounting"]) == ["14"]
    assert _defer_field_ids("business, management and accounting") == ["14"]
    assert _defer_field_ids(["14", "https://openalex.org/fields/14"]) == ["14"]
    with pytest.raises(ValueError, match="Busines"):
        _defer_field_ids(["Busines"])


def test_diagnostics_line():
    w = Work(id="W1", title="t", year=2020, venue="", doi=None, cited_by_count=0, abstract="a",
             referenced_works=[], source_meta={"primary_topic_field_id": "14"})
    assert _defer_fields_line([w], {}) == ""
    line = _defer_fields_line([w], {"defer_field_ids": ["14"], "defer_backfilled": 0})
    assert "F-85-F" in line and "Business, Management and Accounting" in line and "1 件" in line
    line = _defer_fields_line([w], {"defer_field_ids": ["14"], "defer_backfilled": 7})
    assert "7 件だけ" in line


def test_schema_declares_the_argument():
    from src.mcp_server import StdinMcpServer
    tools = {t["name"]: t for t in StdinMcpServer().list_tools()}
    prop = tools["bybridge_collect"]["inputSchema"]["properties"]["defer_fields"]
    assert prop["default"] == [] and prop["items"]["type"] == "string"

"""F-95 (survey 2026-11-26, hAIbit): two of three output picks were paywalled and the theme can use
only papers with a free copy. The materials did not say; the caller found out after finalize by
three separate OpenAlex fetches. The parser already reads open_access on every record."""

from __future__ import annotations

import json

import src.mcp_server as srv
from src.core.models import Work
from src.mcp_server import StdinMcpServer, _open_access_line
from src.openalex.parser import normalize_results


def _w(wid: str, is_oa=None) -> Work:
    return Work(id=f"https://openalex.org/{wid}", title=wid, year=2020, venue="", doi=None,
                cited_by_count=0, abstract="a b c",
                source_meta=({} if is_oa is None else {"is_oa": is_oa}))


def test_lists_the_smaller_group_by_id():
    line = _open_access_line([_w("W1", True), _w("W2", False), _w("W3", False)])
    assert "1/3 件＝無料の 1 件: W1。" in line
    line = _open_access_line([_w("W1", True), _w("W2", True), _w("W3", False)])
    assert "2/3 件＝無料でない の 1 件" not in line and "2/3 件＝無料でないの 1 件: W3" in line


def test_all_one_side_and_unknown_are_named():
    assert "3/3 件＝全件無料" in _open_access_line([_w(f"W{i}", True) for i in range(3)])
    assert "0/2 件＝全件無料でない" in _open_access_line([_w("W1", False), _w("W2", False)])
    line = _open_access_line([_w("W1", True), _w("W2")])
    assert "1/2 件" in line and "OpenAlex に記載なし 1 件: W2" in line and "全件" not in line


def _raw(wid: str, oa: dict | None) -> dict:
    rec = {"id": f"https://openalex.org/{wid}", "display_name": f"Title {wid}", "publication_year": 2020,
           "cited_by_count": 3, "abstract_inverted_index": {"alpha": [0], "beta": [1]}, "type": "article"}
    if oa is not None:
        rec["open_access"] = oa
    return rec


def _read_works(monkeypatch, results):
    class Client:
        def get(self, params):
            return {"results": results}

    monkeypatch.setattr(srv, "OpenAlexClient", Client)
    text = StdinMcpServer().handle_tool_call("read_works", {"ids": [r["id"] for r in results]})[
        "content"][0]["text"]
    return text, json.loads(text[text.index("\n[\n") + 1:text.rindex("]") + 1])


def test_read_works_carries_oa_and_oa_url_per_material(monkeypatch):
    text, mats = _read_works(monkeypatch, [
        _raw("W1", {"is_oa": True, "oa_url": "https://europepmc.org/x.pdf", "oa_status": "diamond"}),
        _raw("W2", {"is_oa": False, "oa_status": "closed"}),
        _raw("W3", None)])
    assert mats[0]["oa"] is True and mats[0]["oa_url"] == "https://europepmc.org/x.pdf"
    assert mats[1]["oa"] is False and "oa_url" not in mats[1]
    assert "oa" not in mats[2]
    assert "本文が無料で読める候補（OpenAlex open_access.is_oa・F-95）: 1/3 件" in text


def test_the_extra_keys_do_not_change_what_finalize_rebuilds(monkeypatch):
    from src.pipeline.delegate import work_from_material
    _, mats = _read_works(monkeypatch, [_raw("W1", {"is_oa": True, "oa_url": "https://x"})])
    plain = {k: v for k, v in mats[0].items() if k not in ("oa", "oa_url")}
    assert work_from_material(mats[0]) == work_from_material(plain)


def test_parser_records_feed_the_line():
    works = normalize_results({"results": [_raw("W1", {"is_oa": True}), _raw("W2", {"is_oa": False})]})
    assert "1/2 件＝無料の 1 件: W1" in _open_access_line(works)


def test_byserendipity_raw_names_the_free_candidates(monkeypatch):
    import src.pipeline.collect as collect_mod
    from test_raw_output_legibility import _FacetPages, _long_raw, _serendipity_args

    class _OaPages(_FacetPages):
        def get(self, params):
            page = super().get(params)
            for i, rec in enumerate(page["results"]):
                rec["open_access"] = {"is_oa": i % 10 == 0}
            return page

    client = _OaPages(["N", "F", "V"])

    class _FakeCollector:
        def __init__(self, cfg=None):
            self.client = client
    monkeypatch.setattr(collect_mod, "Collector", _FakeCollector)
    text = StdinMcpServer().handle_tool_call("byserendipity_discover", _serendipity_args())[
        "content"][0]["text"]
    line = next(x for x in text.splitlines() if "F-95" in x)
    assert "/60 件＝無料の " in line and "N0" in line
    mats = json.loads(text[text.index("\n[") + 1:])
    assert all("oa" not in m for m in mats)        # per-candidate key stays out (budget)


def test_all_unknown_is_one_word_not_sixty_ids():
    line = _open_access_line([_w(f"W{i}") for i in range(60)])
    assert "0/60 件（OpenAlex に記載なし＝全件）" in line and "W59" not in line

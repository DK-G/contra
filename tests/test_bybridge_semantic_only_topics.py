"""F-93: bybridge names the semantic-leg seeds whose Topic the keyword search never retrieved.

seihai 2026-11-21: "incumbent" in the theme prose seated four U.S. House incumbency-advantage
papers through the semantic leg; F-13-L read 100% (it checks lexical -> semantic only) and about
25 of the 60 candidates were elections. Replayed offline, the 28 candidates reaching the roster
only through such seeds scored anomaly 26/28 by the caller, against 15/21 for the rest.
"""

from __future__ import annotations

from src.core.models import Work
from src.pipeline.bridge_diagnostics import render_semantic_only_topics, semantic_only_topic_seeds


def _work(wid: str, topic: str = "", refs=(), title: str = "") -> Work:
    w = Work(id=wid, title=title or wid, year=2024, venue="v", doi=None, cited_by_count=0,
             abstract="a", referenced_works=list(refs))
    if topic:
        w.source_meta = {"primary_topic_id": topic, "primary_topic_name": topic}
    return w


def _case():
    lex_pool = [_work("L1", "Backtest"), _work("L2", "Backtest"), _work("L9", "Forecasting")]
    seeds = [
        _work("L1", "Backtest", ["A1", "A2"], "backtest overfitting"),
        _work("S1", "Elections", ["E1", "E2"], "incumbency advantage"),
        _work("S2", "Voting", ["E1", "E2", "A2"], "incumbency policies"),
        _work("S3", "Forecasting", ["F1"], "forecast comparisons"),   # semantic, Topic shared
        _work("S4", "", ["F1"], "no topic"),                          # unknown Topic: not counted
    ]
    cands = [_work("c1", refs=["E1"]), _work("c2", refs=["E2", "E1"]), _work("c3", refs=["E1", "A1"]),
             _work("c4", refs=["A2"]), _work("c5", refs=["F1"]), _work("c6", refs=["ZZ"])]
    bridges = ["A1", "A2", "E1", "E2", "F1"]
    return seeds, lex_pool, cands, bridges


def test_reports_semantic_seeds_whose_topic_no_lexical_retrieval_shares():
    seeds, lex_pool, cands, bridges = _case()
    rep = semantic_only_topic_seeds(seeds, lex_pool, {"S1", "S2", "S3", "S4"}, cands, bridges)
    assert rep["semantic_in_roster"] == 4
    assert [o["title"] for o in rep["orphans"]] == ["incumbency advantage", "incumbency policies"]
    # E1/E2 are cited only by the two orphans; A2 is also cited by the lexical seed
    assert rep["orphan_only_bridges"] == 2
    # c3 also passes a lexical bridge and c4 a shared one: only c1 and c2 are orphan-only
    assert rep["candidate_ids"] == ["c1", "c2"]
    by_title = {o["title"]: o for o in rep["orphans"]}
    assert by_title["incumbency policies"]["candidates"] == 4    # c1 c2 c3 via E*, c4 via A2


def test_a_seed_the_lexical_leg_also_retrieved_is_not_an_orphan():
    seeds, lex_pool, cands, bridges = _case()
    lex_pool = lex_pool + [_work("S1", "Elections")]
    rep = semantic_only_topic_seeds(seeds, lex_pool, {"S1", "S2"}, cands, bridges)
    # S1 is in both retrievals: not counted as semantic. S2 (Voting) still has no lexical Topic.
    assert rep["semantic_in_roster"] == 1
    assert [o["id"] for o in rep["orphans"]] == ["S2"]


def test_line_names_the_seeds_and_the_counts_and_says_it_does_not_exclude():
    seeds, lex_pool, cands, bridges = _case()
    line = render_semantic_only_topics(
        semantic_only_topic_seeds(seeds, lex_pool, {"S1", "S2", "S3"}, cands, bridges))
    assert line.startswith("  ・semantic 側だけの Topic (F-93): semantic 由来 3 件中 2 件は")
    assert "「incumbency policies」（Voting・候補 4 件）" in line
    assert "bridge 2 本・それだけを通った交差候補 2 件" in line
    assert "除外も並べ替えもしていない" in line


def test_no_semantic_seed_no_line_and_all_shared_says_so():
    seeds, lex_pool, cands, bridges = _case()
    assert render_semantic_only_topics(semantic_only_topic_seeds(seeds, lex_pool, set(), cands, bridges)) == ""
    line = render_semantic_only_topics(semantic_only_topic_seeds(seeds, lex_pool, {"S3"}, cands, bridges))
    assert line == ("  ・semantic 側だけの Topic (F-93): 名簿の semantic 由来 1 件はどれも、"
                    "語彙レッグの取得 3 件のどれかと Topic が重なる")

# The end-to-end check (the line in bybridge's output) is in test_bridge_seed_routes.py, next to
# the F-66 scan-order fixture it reuses.

"""F-55 (seihai 2026-10-13): a candidate whose abstract is empty upstream is scored on its title
alone, and finalize's single hollow count could not tell "shallow structure" from "nothing to
judge". The collect tools run in the same server process, so finalize splits the count with what
they returned. Callers' payload and the gates are unchanged."""

from __future__ import annotations

import src.pipeline.delegate as dl
from src.mcp_server import StdinMcpServer, _materials_json
from src.pipeline.delegate import hollow_abstract_line, note_abstract_state, score_only_ids

def _bare(wid, ps, sd):
    return {"id": wid, "purpose_sim": ps, "mechanism_dist": 0.8, "structural_depth": sd}


def _collected(wid, abstract):
    m = {"id": f"https://openalex.org/{wid}", "title": f"T {wid}", "abstract": abstract}
    if not abstract:
        m["upstream_empty"] = ["abstract"]
    return m


def _finalize(cands):
    # no_history keeps data/history untouched (the same args as test_full_batch_submission)
    res = StdinMcpServer().handle_tool_call("delegate_finalize", {
        "theme_overview": "探索の打ち切り規則を設計する。" * 20,
        "goal": "決着しない側の打ち切り規則", "why_problem": "枠が有限であるため",
        "approach_type": "application", "assumptions": ["打ち切りは推定量を歪める", "一律は最適でない"],
        "scope_field": "statistics", "scope_scale": "small", "scope_time_range": "no_limit",
        "count": 3, "no_history": True, "grounded_only": False, "candidates": cands,
    })
    return res["content"][0]["text"]


def setup_function(_f):
    dl._ABSTRACT_STATE.clear()


def test_split_uses_what_the_collect_tools_returned():
    _materials_json([_collected("W1", None), _collected("W2", "real abstract words here"),
                     _collected("W3", "")])
    line = hollow_abstract_line([_bare("W1", .5, .3), _bare("W2", .5, .3), _bare("W3", .5, .3),
                                 _bare("W4", .5, .3)],
                                ["https://openalex.org/W1", "W2", "W3", "W4"])
    assert "hollow 4 件の抄録 (F-55): 上流で空 2 件" in line
    assert "抄録あり 1 件" in line and "不明 1 件" in line
    assert "題だけで採点: W1, W3。" in line


def test_silent_when_no_hollow_candidate_lacks_an_abstract():
    note_abstract_state([_collected("W2", "real abstract")])
    assert hollow_abstract_line([_bare("W2", .5, .3)], ["W2"]) is None
    assert hollow_abstract_line([_bare("W9", .5, .3)], ["W9"]) is None   # all unknown


def test_caller_echo_wins_and_title_only_is_named():
    note_abstract_state([_collected("W5", "abstract text")])
    echoed = {"id": "W5", "title": "x", "abstract": "", "purpose_sim": .5, "structural_depth": .3}
    tonly = {"id": "W6", "title": "x", "abstract": "x", "abstract_title_only": "title_echo"}
    line = hollow_abstract_line([echoed, tonly], ["W5", "W6"])
    assert "上流で空 1 件・題の再掲だけ 1 件" in line and "抄録あり 0 件" in line


def test_score_only_row_may_carry_the_upstream_mark():
    marked = dict(_bare("B1", .5, .3), upstream_empty=["abstract"])
    assert score_only_ids([marked]) == {"B1"}           # still a score-only submission
    assert "上流で空 1 件" in hollow_abstract_line([marked], ["B1"])
    # the existing rule stays: a marked-empty title is a faithful echo, not score-only
    assert score_only_ids([dict(_bare("B2", .5, .8), upstream_empty=["title", "abstract"])]) == set()


def test_finalize_diag_names_the_split_and_keeps_the_gates():
    _materials_json([_collected(f"W{i}", None if i < 3 else "abstract") for i in range(10)])
    cands = [_bare(f"W{i}", .6, .3 if i < 5 else .8) for i in range(10)]
    text = _finalize(cands)
    assert "/ hollow 5 /" in text
    assert "hollow 5 件の抄録 (F-55): 上流で空 3 件" in text and "抄録あり 2 件" in text
    dl._ABSTRACT_STATE.clear()
    plain = _finalize(cands)
    assert "/ hollow 5 /" in plain and "F-55" not in plain   # no memory -> silent, same gates
    # everything but the F-55 line is identical
    assert [ln for ln in text.splitlines() if "F-55" not in ln] == plain.splitlines()


def test_memory_is_bounded():
    old = dl._ABSTRACT_STATE_MAX
    dl._ABSTRACT_STATE_MAX = 3
    try:
        note_abstract_state([_collected(f"W{i}", None) for i in range(5)])
        assert len(dl._ABSTRACT_STATE) == 3 and "W4" in dl._ABSTRACT_STATE
    finally:
        dl._ABSTRACT_STATE_MAX = old

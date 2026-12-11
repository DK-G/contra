"""F-88 (2026-11-15): bybridge takes a size budget.

seihai passed ``materials_max_chars`` to bybridge six weeks running; it was not declared (F-57
named it each time) and the result went to a file at 56.9k-61.9k chars even with lean and a
250-300 char abstract cut, because ``bridge_signals`` outweighed the abstracts.
"""
import json
import re

import pytest

import src.mcp_server as mcp_mod
from src.core.models import Work


@pytest.fixture
def bridge_offline(monkeypatch):
    monkeypatch.setattr(mcp_mod, "resolve_work_labels", lambda *a, **k: {})
    monkeypatch.setattr(mcp_mod, "filter_live_bridges", lambda b, *a, **k: (set(b), []))
    monkeypatch.setattr(mcp_mod, "collect_seeds_semantic_report", lambda *a, **k: ([], None))
    from src.openalex import client as _client
    _client.reset_run_stats()


def _materials(text: str):
    i = text.index("[\n{")
    return json.loads(text[i:text.rindex("\n]") + 2])


def _run(monkeypatch, **over) -> str:
    seed = Work(id="S1", title="s", year=2024, venue="v", doi=None, cited_by_count=0,
                abstract="a", referenced_works=["B1"])
    cands = [Work(id=f"https://openalex.org/W{i:08d}", title=f"candidate title {i}", year=2024,
                  venue="Journal of Things", doi=f"https://doi.org/10.1000/{i}", cited_by_count=i,
                  abstract="Background sentence here. " * 10 + f"The result {i} is stated at the end.",
                  referenced_works=["B1"]) for i in range(60)]
    monkeypatch.setattr(mcp_mod, "collect_and_filter", lambda *a, **k: [seed])
    monkeypatch.setattr(mcp_mod, "collect_citation_candidates", lambda *a, **k: cands)
    args = {"theme_overview": "t" * 200, "goal": "g", "why_problem": "w",
            "approach_type": "application", "assumptions": ["a", "b"], "scope_field": "medicine",
            "materials": True, "materials_lean": True, "no_history": True, "min_seeds": 0,
            "seed_count": 2}
    args.update(over)
    res = mcp_mod.StdinMcpServer().handle_tool_call("bybridge_collect", args)
    return "\n".join(b.get("text", "") for b in res["content"])


def test_without_budget_the_output_is_unchanged(monkeypatch, bridge_offline):
    text = _run(monkeypatch)
    mats = _materials(text)
    assert all(isinstance(m["bridge_signals"], dict) for m in mats)
    assert all(mcp_mod.BRIDGE_SIGNAL_ROW_KEY not in m for m in mats)
    assert "F-88" not in text and "F-57" not in text


def test_budget_is_declared_and_rows_carry_the_same_values(monkeypatch, bridge_offline):
    full = _materials(_run(monkeypatch))
    text = _run(monkeypatch, materials_max_chars=200_000)
    assert "F-57" not in text                       # declared now, so not named as ignored
    mats = _materials(text)
    assert len(mats) == 60
    order = mcp_mod.BRIDGE_SIGNAL_ROW_ORDER
    for f, m in zip(full, mats):
        assert "bridge_signals" not in m
        assert m[mcp_mod.BRIDGE_SIGNAL_ROW_KEY] == [f["bridge_signals"].get(k) for k in order]
    assert "bridge_signals_row (F-88)" in text and ", ".join(order) in text
    assert "収まりました" in text and "抄録は切っていません" in text


def test_budget_fits_by_cutting_abstracts_from_the_end(monkeypatch, bridge_offline):
    uncut = len(_run(monkeypatch, materials_max_chars=200_000))
    budget = uncut - 3000
    text = _run(monkeypatch, materials_max_chars=budget)
    assert len(text) <= budget
    mats = _materials(text)
    assert all(m["abstract"].startswith("…") and m["abstract"].endswith("stated at the end.")
               for m in mats)
    assert re.search(r"抄録の末尾を \d+ 字にしました", text)


def test_budget_that_cannot_be_met_says_so(monkeypatch, bridge_offline):
    monkeypatch.setattr(mcp_mod, "_INLINE_SAFE_CHARS", 0)     # result above the inline line
    text = _run(monkeypatch, materials_max_chars=5_000)
    assert "⚠ 大きさの予算 (materials_max_chars 5,000 字) に収まりません" in text
    assert "ファイルに退避される恐れ" in text
    assert len(_materials(text)) == 60


def test_f91_over_budget_inside_the_inline_line_is_information_not_a_warning(monkeypatch, bridge_offline):
    # 2026-11-24 policy: the budget is a target; below the measured inline line, no ⚠.
    text = _run(monkeypatch, materials_max_chars=5_000)
    assert len(text) <= mcp_mod._INLINE_SAFE_CHARS
    assert "⚠ 大きさの予算" not in text and "収まりません" not in text
    m = re.search(r"大きさの予算 \(materials_max_chars 5,000 字\) を約 ([\d,]+) 字超えました（情報・F-91）", text)
    assert m and int(m.group(1).replace(",", "")) > 0
    assert "48,869 字までは届き" in text and "54,161 字以上" in text
    assert len(_materials(text)) == 60


def _run_typed(monkeypatch, ptype, **over):
    """_run with every candidate carrying publication_type ``ptype`` (F-91)."""
    orig_init = Work.__init__

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        if str(getattr(self, "id", "")).startswith("https://openalex.org/W"):
            self.publication_type = ptype
    monkeypatch.setattr(Work, "__init__", init)
    return _run(monkeypatch, **over)


def test_f91_constant_publication_type_is_named_once_under_a_budget(monkeypatch, bridge_offline):
    plain = _materials(_run_typed(monkeypatch, "article"))
    assert all(m["publication_type"] == "article" for m in plain)      # no budget: unchanged
    text = _run_typed(monkeypatch, "article", materials_max_chars=200_000)
    mats = _materials(text)
    assert len(mats) == 60 and all("publication_type" not in m for m in mats)
    assert "publication_type (F-91)" in text and '"article"' in text
    # finalize reads a missing type as None, and only the github/hf/kaggle types are special
    monkeypatch.undo()                                  # drop the Work.__init__ patch
    from src.pipeline.delegate import work_from_material
    assert work_from_material(mats[0]).publication_type is None


def test_f91_none_publication_type_is_not_hoisted(monkeypatch, bridge_offline):
    text = _run(monkeypatch, materials_max_chars=200_000)   # publication_type None on all
    assert all("publication_type" in m for m in _materials(text))
    assert "publication_type (F-91)" not in text


def test_f91_over_budget_names_the_diagnostics_size(monkeypatch, bridge_offline):
    text = _run(monkeypatch, materials_max_chars=2_000)
    assert re.search(r"診断ブロックは [\d,]+ 字", text)              # information form
    monkeypatch.setattr(mcp_mod, "_INLINE_SAFE_CHARS", 0)
    text = _run(monkeypatch, materials_max_chars=2_000)
    assert re.search(r"うち診断ブロックが [\d,]+ 字", text)          # warning form


def test_f91_second_id_and_doi_lose_their_url_prefix_only_under_a_budget(monkeypatch, bridge_offline):
    plain = _materials(_run(monkeypatch))
    assert plain[0]["id"].startswith("https://openalex.org/W") and plain[0]["doi"].startswith("https://doi.org/")
    assert "id・doi (F-91)" not in _run(monkeypatch)
    text = _run(monkeypatch, materials_max_chars=200_000)
    mats = _materials(text)
    assert all(re.fullmatch(r"W\d+", m["id"]) for m in mats)
    assert all(m["doi"].startswith("10.1000/") for m in mats)
    assert "id・doi (F-91)" in text
    # 60 candidates: 21 + 16 chars each are gone
    assert len(_run(monkeypatch, materials_max_chars=200_000)) < len(_run(monkeypatch)) - 60 * 37 + 2000


def test_f91_second_finalize_restores_the_url_forms_end_to_end(monkeypatch, bridge_offline):
    from src.core.output_spec import _link_for_work
    from src.pipeline.delegate import work_from_material
    mats = _materials(_run(monkeypatch, materials_max_chars=200_000))
    assert _link_for_work(work_from_material(mats[0])) == "https://doi.org/" + mats[0]["doi"]
    assert _link_for_work(work_from_material({"id": "W1", "doi": "https://doi.org/10.5/x"})) == "https://doi.org/10.5/x"
    assert _link_for_work(work_from_material({"id": "https://openalex.org/W1", "doi": None})) == "https://openalex.org/W1"
    # echo the bare forms into delegate_finalize: the rendered source is the DOI URL
    cands = [dict(m, purpose_sim=0.8, mechanism_dist=0.8, structural_depth=0.7, has_causal_pm=True)
             for m in mats[:6]]
    res = mcp_mod.StdinMcpServer().handle_tool_call("delegate_finalize", {"allow_unwritten_relationship": True,
        "theme_overview": "t" * 200, "goal": "g", "why_problem": "w",
        "approach_type": "application", "assumptions": ["a", "b"], "scope_field": "medicine",
        "count": 3, "no_history": True, "grounded_only": False, "candidates": cands,
    })
    out = res["content"][0]["text"]
    assert "https://doi.org/10.1000/" in out
    assert not re.search(r"(?<!doi\.org/)10\.1000/\d+", out)       # no bare DOI rendered

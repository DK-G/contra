"""F-96: byrepo names the anchors it already returned in an earlier call; opt-in exclusion.

Calibration (2026-12-06, session-log scan): 133 byrepo calls returned 586 anchors, 193 of them
(33%) a repository an earlier call had already returned; 80 of the 133 calls had at least one.
eslazarev/purged-cross-validation was returned 12 times (seihai 09-30 .. 12-04).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import src.mcp_server as mcp
from src.pipeline import repo_seen


class _W:
    def __init__(self, repo: str, score: float) -> None:
        self.id = f"https://github.com/{repo}"
        self.source_meta = {"reliability_score": int(score), "relevance": 0.5,
                            "anchor_rank_score": score, "relevance_tier": 1,
                            "theme_fit_matched": []}


def _run(monkeypatch, pool, **extra):
    monkeypatch.setattr(mcp, "collect_track_a_works", lambda *a, **k: list(pool))
    returned = []
    monkeypatch.setattr(mcp, "assemble_keyless_track_a_document",
                        lambda theme, works, count: returned.extend(works) or SimpleNamespace())
    monkeypatch.setattr(mcp, "render_markdown", lambda doc: "ANCHORS")
    args = {"theme_overview": "テーマ概要。" * 40, "goal": "g", "why_problem": "w",
            "assumptions": ["仮説1", "仮説2"], "scope_field": "quantitative finance",
            "keywords_include": ["backtesting"], "structured": True, "sources": ["github"],
            "track_a_count": 2, **extra}
    text = mcp.StdinMcpServer()._execute_byrepo(args)["content"][0]["text"]
    return text, [w.id.rsplit("/", 2)[-2] + "/" + w.id.rsplit("/", 1)[-1] for w in returned]


def _pool():
    return [_W("a/one", 90), _W("b/two", 80), _W("c/three", 70), _W("d/four", 60)]


def test_repo_key_strips_scheme_and_case():
    assert repo_seen.repo_key("https://GitHub.com/Owner/Repo/") == "github.com/owner/repo"
    assert repo_seen.repo_key("https://huggingface.co/datasets/x/y") == "huggingface.co/datasets/x/y"


def test_first_call_says_nothing_was_returned_before_and_records(monkeypatch):
    text, got = _run(monkeypatch, _pool())
    assert got == ["a/one", "b/two"]
    assert "どれも初めて返すリポジトリ" in text
    log = json.loads(repo_seen._SEEN_PATH.read_text(encoding="utf-8"))
    assert log["github.com/a/one"]["count"] == 1 and "github.com/c/three" not in log


def test_second_call_names_repeats_with_counts_and_keeps_the_ranking(monkeypatch):
    repo_seen.record_returned(["https://github.com/a/one"], today="2026-11-07")
    repo_seen.record_returned(["https://github.com/a/one"], today="2026-12-04")
    text, got = _run(monkeypatch, _pool())
    assert got == ["a/one", "b/two"]                       # default: ranking unchanged
    assert "返した 2 件のうち **1 件は前の呼び出しでも返した**" in text
    assert "a/one（3 回目・初回 2026-11-07・前回 2026-12-04）" in text
    assert "exclude_seen_repos:true" in text
    assert text.index("既出のリポジトリ") < text.index("ANCHORS")


def test_opt_in_moves_seen_behind_fresh(monkeypatch):
    repo_seen.record_returned(["https://github.com/a/one", "https://github.com/b/two"])
    text, got = _run(monkeypatch, _pool(), exclude_seen_repos=True)
    assert got == ["c/three", "d/four"]
    assert "上位から外した 2 件（a/one、b/two）" in text


def test_opt_in_backfills_from_seen_when_fresh_cannot_fill(monkeypatch):
    repo_seen.record_returned(["https://github.com/a/one", "https://github.com/b/two",
                               "https://github.com/c/three"])
    text, got = _run(monkeypatch, _pool(), exclude_seen_repos=True)
    assert got == ["a/one", "d/four"]                      # rank order kept, count kept
    assert "1 件足りず、既出から補った" in text


def test_no_history_neither_reads_nor_writes(monkeypatch):
    repo_seen.record_returned(["https://github.com/a/one"])
    text, got = _run(monkeypatch, _pool(), no_history=True, exclude_seen_repos=True)
    assert got == ["a/one", "b/two"] and "既出" not in text
    assert repo_seen.load_seen()["github.com/a/one"]["count"] == 1

"""F-100: id + title + scores rows that do not reach the output get one summary line, not one each."""

from __future__ import annotations

from src.pipeline.delegate import (
    echo_completeness_warnings, score_only_ids, score_only_summary, title_label_ids,
)
from test_full_batch_submission import _bare, _finalize, _full


def _titled(wid, purpose=0.5, mech=0.8, **extra):
    return {**_bare(wid, purpose, mech), "title": f"Paper {wid}", **extra}


def test_titled_rows_are_summarised_when_not_rendered():
    mats = [_full("F1", 0.8, 0.8), _titled("T1"), _titled("T2"), _bare("B1", 0.4, 0.8)]
    assert echo_completeness_warnings(mats, rendered_ids={"F1"}) == []
    line = score_only_summary(mats, {"F1"})
    assert "3 件" in line and "うち 2 件は題つき" in line


def test_rendered_titled_row_keeps_its_warning():
    mats = [_full("F1", 0.8, 0.8), _titled("T1")]
    [warn] = echo_completeness_warnings(mats, rendered_ids={"F1", "T1"})
    assert "T1" in warn and "材料欄が欠けたまま" in warn


def test_partial_echo_marks_and_prose_are_not_labels():
    dropped = {k: v for k, v in _full("D1", 0.5, 0.8).items() if k != "venue"}
    rows = [dropped, _titled("Y1", year=2020), _titled("M1", upstream_empty=["abstract"]),
            _titled("R1", relationship="r"), _titled("Q1", source_quote="q")]
    assert title_label_ids(rows) == set()
    assert all(any(w in line for line in echo_completeness_warnings(rows, rendered_ids=set()))
               for w in ("D1", "Y1", "R1", "Q1"))


def test_gate_side_definition_is_unchanged():
    assert score_only_ids([_titled("T1")]) == set()


def test_finalize_lists_titled_rejections_without_the_warnings():
    cands = [_full("F1", 0.85, 0.85), _full("F2", 0.8, 0.85)]
    cands += [_titled(f"T{i}", 0.4 + i / 100) for i in range(8)]
    text = _finalize(cands, count=2)
    assert "材料欄が欠けたまま" not in text and "8 件（うち 8 件は題つき）" in text
    assert "「Paper T3」" in text

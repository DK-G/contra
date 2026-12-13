"""F-98 (survey 2026-12-12 YouTube): inside a facet the F-61 stand-in (0.18) is scaled by the
pair's title+abstract word overlap relative to the batch's within-facet mean, so a near-paraphrase
of a pick weighs more than a distinct paper of the same facet. Cross-facet stays 0."""

from __future__ import annotations

import pytest

from src.pipeline import classify
from src.pipeline.classify import (
    _SAME_FACET_SIM,
    _mmr_rerank,
    _redundancy,
    _within_facet_text_mean,
)
from src.pipeline.delegate import work_from_material

LICK = "licking microstructure rat sucrose concentration food deprivation palatability burst"


def _m(wid, facet, title, abstract="", tags=None):
    m = {"id": wid, "title": title, "abstract": abstract, "facet": facet}
    if tags:
        m["concept_tags"] = [{"name": n, "level": 1, "score": 0.5} for n in tags]
    return m


def _batch():
    mats = [
        _m("P1", "lick", "Analytical issues licking microstructure", LICK + " evaluation analytical"),
        _m("Q1", "magic", "Abrupt change motion direction change blindness", "array moved observers spotted"),
        _m("P2", "lick", "Deprivation palatability microstructural changes", LICK + " ingestive meal"),
        _m("Q2", "magic", "Illusion of absence in magic tricks", "vanishing coin spectators believed empty hand"),
    ]
    works = {m["id"]: work_from_material(m) for m in mats}
    scored = [(0.458, "P1", {}), (0.446, "Q1", {}), (0.435, "P2", {}), (0.420, "Q2", {})]
    return works, scored


def test_paraphrase_in_same_facet_yields_to_other_facet(monkeypatch):
    works, scored = _batch()
    assert [i for _s, i, _d in _mmr_rerank(scored, works, lam=0.7, count=3)] == ["P1", "Q1", "Q2"]
    monkeypatch.setattr(classify, "_FACET_TEXT_REDUNDANCY", False)
    assert [i for _s, i, _d in _mmr_rerank(scored, works, lam=0.7, count=3)] == ["P1", "Q1", "P2"]


def test_within_facet_mean_stays_at_stand_in():
    mats = [
        _m("A", "f", "alpha beta gamma", "delta epsilon zeta"),
        _m("B", "f", "alpha beta theta", "iota kappa lambda"),
        _m("C", "f", "mu nu xi", "omicron rho sigma"),
    ]
    ws = [work_from_material(m) for m in mats]
    mean = _within_facet_text_mean(ws)
    vals = [_redundancy(ws[i], ws[j], mean) for i in range(3) for j in range(i + 1, 3)]
    assert max(vals) <= classify._SAME_FACET_SIM_CAP
    assert sum(vals) / len(vals) == pytest.approx(_SAME_FACET_SIM, abs=0.03)
    assert vals[0] > _SAME_FACET_SIM > vals[-1]


def test_cross_facet_and_tagged_unchanged():
    a = work_from_material(_m("A", "f", "alpha beta", "gamma"))
    b = work_from_material(_m("B", "g", "alpha beta", "gamma"))
    assert _redundancy(a, b, 0.05) == 0.0
    t1 = work_from_material(_m("T1", "f", "alpha beta", "gamma", ["x", "y"]))
    t2 = work_from_material(_m("T2", "f", "alpha beta", "gamma", ["x"]))
    assert _redundancy(t1, t2, 0.05) == pytest.approx(0.5)


def test_no_text_falls_back_to_flat_stand_in():
    a = work_from_material(_m("A", "f", "A1"))
    b = work_from_material(_m("B", "f", "B1"))
    assert _within_facet_text_mean([a, b]) is None
    assert _redundancy(a, b, None) == _SAME_FACET_SIM

"""F-99: byrepo can list the Hub's declared derivatives of a model instead of searching names.

Survey 2026-12-06..12-19 (llm-evolve): eight calls looking for full-weight derivatives of
gemma-2-2b-it got datasets, copies of the base and other generations.
"""

from __future__ import annotations

import pytest

from src.core.models import Keywords, Scope, ThemeInput
from src.mcp_server import _render_base_model_note
from src.pipeline.hf_collect import (
    HFCollectConfig, collect_track_a_hf_works, normalize_base_model,
)

BASE = "google/gemma-2-2b-it"


def _theme(include, exclude=()):
    return ThemeInput(
        theme_overview="Find fine-tunes of a small model.", goal="g", why_problem="w",
        approach_type="application", assumptions=[],
        scope=Scope(field="NLP", scale="small", time_range="recent"),
        keywords=Keywords(include=list(include), exclude=list(exclude)),
    )


def _m(mid, downloads, relation="finetune"):
    return {"id": mid, "downloads": downloads, "likes": 1, "lastModified": "2026-12-01T00:00:00Z",
            "tags": ["safetensors", f"base_model:{BASE}", f"base_model:{relation}:{BASE}"]}


class _HF:
    """Answers ``filter`` by tag, like the Hub; a name search returns the popular copies."""

    config = type("C", (), {"base_url": "https://huggingface.co"})()

    def __init__(self, models):
        self.models = models
        self.calls = []

    def get(self, path, params=None):
        self.calls.append((path, params))
        if "filter" in params:
            hits = [m for m in self.models if params["filter"] in m["tags"]]
        else:
            hits = [{"id": "copy/gemma-2-2b-it", "downloads": 9, "tags": []}]
        return hits[: params["limit"]]

    def get_text(self, path, params=None):
        return ""


_MODELS = [_m("a/ja-sft", 50), _m("b/gguf-pack", 40), _m("c/merged", 60, "merge"),
           _m("d/adapter", 99, "adapter"), _m("e/quant", 98, "quantized")]


def test_base_model_lists_finetunes_and_merges_only():
    client = _HF(_MODELS)
    works = collect_track_a_hf_works(_theme(["gemma-2-2b-it"]), HFCollectConfig(base_model=BASE), client)
    assert {w.title for w in works} == {"a/ja-sft", "b/gguf-pack", "c/merged"}
    assert [p for p, _ in client.calls] == ["/api/models"] * 2          # no dataset search
    assert all("search" not in params for _, params in client.calls)


def test_excludes_still_drop_derivatives():
    out = []
    works = collect_track_a_hf_works(_theme(["gemma-2-2b-it"], ["gguf"]),
                                     HFCollectConfig(base_model=BASE), _HF(_MODELS), excluded_out=out)
    assert {w.title for w in works} == {"a/ja-sft", "c/merged"}
    assert [e["id"] for e in out] == ["b/gguf-pack"]


def test_model_in_both_relations_is_listed_once():
    both = _m("a/both", 5)
    both["tags"].append(f"base_model:merge:{BASE}")
    works = collect_track_a_hf_works(_theme(["x"]), HFCollectConfig(base_model=BASE), _HF([both]))
    assert [w.title for w in works] == ["a/both"]


def test_without_base_model_the_name_search_is_unchanged():
    client = _HF(_MODELS)
    collect_track_a_hf_works(_theme(["gemma-2-2b-it"]), HFCollectConfig(), client)
    assert [(p, q["search"], q["limit"]) for p, q in client.calls] == [
        ("/api/models", "gemma-2-2b-it", 10), ("/api/datasets", "gemma-2-2b-it", 10)]
    assert all("filter" not in q for _, q in client.calls)


def test_normalize_base_model():
    assert normalize_base_model(f"https://huggingface.co/{BASE}/") == BASE
    assert normalize_base_model(None) == ""
    with pytest.raises(ValueError):
        normalize_base_model("gemma-2-2b-it")


def test_notes():
    theme = _theme(["gemma-2-2b"])
    theme.theme_overview = "Full-weight derivatives of gemma-2-2b-it."
    works = collect_track_a_hf_works(theme, HFCollectConfig(base_model=BASE), _HF(_MODELS))
    assert "プール 3 件" in _render_base_model_note(BASE, works, theme)
    assert "プール 0 件" in _render_base_model_note(BASE, [], theme)
    assert _render_base_model_note("", works, theme) == ""            # no pooled model is named


def test_hint_names_the_model_in_the_theme_not_its_parent():
    theme = _theme(["gemma-2-2b"])
    theme.theme_overview = "Full-weight derivatives of gemma-2-2b-it."
    pool = [{"id": "google/gemma-2-2b", "downloads": 900, "tags": []},
            {"id": "copy/gemma-2-2b-it", "downloads": 9, "tags": ["base_model:finetune:google/gemma-2-2b"]},
            {"id": BASE, "downloads": 500, "tags": ["base_model:finetune:google/gemma-2-2b"]}]
    client = _HF([])
    client.get = lambda path, params=None: pool if path == "/api/models" else []
    works = collect_track_a_hf_works(theme, HFCollectConfig(), client)
    assert f'hf_base_model: "{BASE}"' in _render_base_model_note("", works, theme)

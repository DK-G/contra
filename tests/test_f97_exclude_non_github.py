"""F-97: keywords_exclude drops Hugging Face / Kaggle hits instead of only scoring them lower.

Survey 2026-12-07 (llm-evolve): excludes ``gguf``/``gemma-4``/``lora`` and all 8 returned HF
models were gemma-4, 4 with GGUF in the name. GitHub applies excludes as ``NOT`` in its query;
the other sources only subtracted at most 14 of a 100-point reliability.
"""

from __future__ import annotations

from src.core.models import Keywords, Scope, ThemeInput
from src.mcp_server import _render_exclude_note
from src.pipeline.hf_collect import HFCollectConfig, collect_track_a_hf_works
from src.pipeline.kaggle_collect import KaggleCollectConfig, collect_track_a_kaggle_works
from src.pipeline.theme_fit import identity_exclude_hits
from src.pipeline.track_a import collect_track_a_works


def _theme(include, exclude):
    return ThemeInput(
        theme_overview="Find fine-tunes of a small model.", goal="g", why_problem="w",
        approach_type="application", assumptions=[],
        scope=Scope(field="NLP", scale="small", time_range="recent"),
        keywords=Keywords(include=include, exclude=exclude),
    )


class _HF:
    def __init__(self, models):
        self.config = type("C", (), {"base_url": "https://huggingface.co"})()
        self.models = models
        self.calls = []
        self.text_calls = []

    def get(self, path, params=None):
        self.calls.append((path, params))
        if path == "/api/models":
            return self.models[: (params or {}).get("limit", len(self.models))]
        return []

    def get_text(self, path, params=None):
        self.text_calls.append(path)
        return ""


def _m(mid, downloads, tags=(), library=""):
    return {"id": mid, "downloads": downloads, "likes": 10, "tags": list(tags),
            "library_name": library, "lastModified": "2026-12-01T00:00:00Z"}


_POPULAR = [
    _m("unsloth/gemma-4-E2B-it-GGUF", 900_000, ["gguf"], "gguf"),
    _m("google/gemma-4-E2B-it", 800_000),
    _m("acme/gemma-2-2b-it-lora", 700_000, ["peft"]),
    _m("acme/gemma-2-2b-it-sft-japanese", 50, ["safetensors"], "transformers"),
    _m("bcme/gemma-2-2b-it-dpo", 40, ["safetensors"], "transformers"),
]


def test_identity_hits_use_word_boundaries_and_skip_body():
    assert identity_exclude_hits(["gemma-4", "gguf"], "unsloth/gemma-4-E2B-it-GGUF gguf") == ["gemma-4", "gguf"]
    assert identity_exclude_hits(["gemma-3"], "unsloth/gemma-3n-E2B") == []     # 3n is not 3
    assert identity_exclude_hits(["lora"], "acme/explorations") == []          # no substring
    assert identity_exclude_hits(["", "  "], "anything") == []


def test_hf_drops_excluded_hits_and_names_them():
    client = _HF(_POPULAR)
    out = []
    works = collect_track_a_hf_works(
        _theme(["gemma-2-2b"], ["gguf", "gemma-4", "lora"]),
        HFCollectConfig(limit=5, max_works=5, include_datasets=False), client, excluded_out=out)
    assert [w.title for w in works] == ["acme/gemma-2-2b-it-sft-japanese", "bcme/gemma-2-2b-it-dpo"]
    assert [e["id"] for e in out] == ["unsloth/gemma-4-E2B-it-GGUF", "google/gemma-4-E2B-it",
                                      "acme/gemma-2-2b-it-lora"]
    assert out[0]["terms"] == ["gguf", "gemma-4"] and out[0]["source"] == "huggingface"
    # dropped hits never cost a card fetch; excludes widen the request
    assert len(client.text_calls) == 2
    assert client.calls[0][1]["limit"] == 15


def test_hf_overfetch_keeps_the_card_budget():
    many = [_m(f"x/clean-{i}", 10) for i in range(20)]
    client = _HF(many)
    works = collect_track_a_hf_works(_theme(["clean"], ["gguf"]),
                                     HFCollectConfig(limit=4, max_works=10, include_datasets=False),
                                     client)
    assert len(works) == 4 and len(client.text_calls) == 4


def test_hf_without_excludes_is_unchanged():
    client = _HF(_POPULAR)
    works = collect_track_a_hf_works(_theme(["gemma-2-2b"], []),
                                     HFCollectConfig(limit=5, max_works=5, include_datasets=False),
                                     client)
    assert len(works) == 5 and client.calls[0][1]["limit"] == 5


class _Kaggle:
    has_credentials = True
    config = type("C", (), {"base_url": "https://www.kaggle.com/api/v1"})()

    def __init__(self, datasets):
        self.datasets = datasets

    def get(self, path, params=None):
        return self.datasets if "datasets" in path else []


def _d(ref, subtitle, tags=()):
    return {"ref": ref, "title": ref.split("/")[-1], "subtitle": subtitle, "downloadCount": 10,
            "voteCount": 1, "usabilityRating": 0.5, "licenseName": "CC0-1.0",
            "lastUpdated": "2026-06-01T00:00:00Z", "tags": [{"name": t} for t in tags]}


def test_kaggle_drops_excluded_hits():
    out = []
    works = collect_track_a_kaggle_works(
        _theme(["tiles"], ["synthetic"]),
        KaggleCollectConfig(include_kernels=False),
        _Kaggle([_d("u/tiles-real", "real tiles"), _d("u/tiles-gen", "synthetic tiles"),
                 _d("u/tiles-b", "photos", ["synthetic"])]),
        excluded_out=out)
    assert [w.title for w in works] == ["u/tiles-real"]
    assert sorted(e["id"] for e in out) == ["u/tiles-b", "u/tiles-gen"]


def test_track_a_passes_excluded_out_and_note_renders():
    out = []
    collect_track_a_works(_theme(["gemma-2-2b"], ["gguf", "gemma-4"]), sources=["huggingface"],
                          hf_config=HFCollectConfig(limit=5, max_works=5, include_datasets=False),
                          hf_client=_HF(_POPULAR), excluded_out=out)
    assert len(out) == 2
    note = _render_exclude_note(out)
    assert "2 件" in note and "Hugging Face 2 件" in note and "gemma-4 2" in note and "F-97" in note
    assert _render_exclude_note([]) == ""

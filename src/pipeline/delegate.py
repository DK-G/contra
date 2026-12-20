"""Key-free (no-LLM) delegation path: contra as a material provider.

Stage (a) of the MCP-client delegation design
(``docs/research/mcp_subscription_delegation.md``): run a full ``bybridge`` loop
— collect → deterministic bridge ranking → structured 4-part assembly → markdown —
with **no LLM API key**. The LLM-dependent scoring (purpose_sim × mechanism_dist,
hollow judgement) and the polished 4-part authoring are left for the calling agent
(Max/Opus) to fill in later; here every step is deterministic so the loop completes
offline (OpenAlex collection only).

These functions are pure (they take already-collected candidates/bridges as input),
so they unit-test without network or LLM access.
"""

from __future__ import annotations

import re
from dataclasses import replace as dc_replace
from typing import Any, Dict, List, Optional, Sequence, Set

from src.core.models import (
    Concept,
    OutputDocument,
    OutputEntry,
    OutputSection,
    ThemeInput,
    Work,
)
from src.pipeline.classify import apply_post_gates
from src.pipeline.bridges import (
    annotate_bridge_signals,
    diversify_head_by_bridge,
    hybrid_bridge_rank_key,
    shared_bridge_count,
)
from src.pipeline.concept_distance import ThemeProfile, near_domain_signal
from src.pipeline.generate import TAIL_CUT_MARK, GenerationConfig, fill_track_entries


def _l01_jaccard(work: Work, profile: Optional[ThemeProfile]) -> float:
    """Deterministic L0/L1 concept overlap between a work and the theme (0..1)."""
    if profile is None or not getattr(profile, "l01", None):
        return 0.0
    work_l01 = {tag.name for tag in work.concept_tags if tag.level <= 1 and tag.name}
    union = work_l01 | profile.l01
    if not union:
        return 0.0
    return len(work_l01 & profile.l01) / len(union)


def select_bridge_candidates_raw(
    cands: Sequence[Work],
    bridges: Set[str],
    *,
    profile: Optional[ThemeProfile] = None,
    count: int = 3,
    drop_near_domain: bool = True,
) -> List[Work]:
    """Deterministic, key-free candidate selection.

    Drops same-broad-domain (myopia) candidates via the deterministic L0/L1 Jaccard
    gate, then ranks by shared citation-bridge count (more shared bridges = stronger
    structural link). No LLM. This is the code-layer pre-filter; the agent layer adds
    purpose/mechanism judgement on top.
    """
    pool = list(cands)
    if drop_near_domain and profile is not None and not profile.is_empty():
        pool = [w for w in pool if not near_domain_signal(w, profile)]
    # Hybrid-first ranking (C(ii), 2026-08-22): when the caller annotated the pool with
    # annotate_hybrid_rank (theme relevance leading, citations demoted to a tie-breaker),
    # that score sorts first; unannotated pools fall back to the legacy structural order
    # (betweenness, then co-citation strength) because every hybrid score is 0.0.
    annotate_bridge_signals(pool, bridges)
    pool.sort(key=hybrid_bridge_rank_key, reverse=True)
    pool = diversify_head_by_bridge(pool, bridges, window=max(count, 0), per_bridge_cap=2)
    return pool[: max(count, 0)]


def build_bridge_entries(
    cands: Sequence[Work],
    bridges: Set[str],
    *,
    profile: Optional[ThemeProfile] = None,
    count: int = 3,
) -> List[OutputEntry]:
    """Build deterministic Track B entries (no LLM, no 4-part prose yet).

    distance_score comes from the deterministic L0/L1 Jaccard (far = high). The
    structure/serendipity scores require LLM judgement and stay at 0.0 for the
    delegated agent to fill.
    """
    chosen = select_bridge_candidates_raw(cands, bridges, profile=profile, count=count)
    entries: List[OutputEntry] = []
    for work in chosen:
        shared = shared_bridge_count(work, bridges)
        betweenness = int((work.source_meta or {}).get("bridge_betweenness", 0) or 0)
        distance = round(1.0 - _l01_jaccard(work, profile), 2)
        entries.append(
            OutputEntry(
                work=work,
                relationship="",
                abstract_summary="",
                caution="",
                track="B",
                label=f"引用ブリッジ（共有 {shared} 本 / 異分野 {betweenness}）",
                distance_score=distance,
                structure_score=0.0,
                serendipity_score=0.0,
            )
        )
    return entries


def assemble_keyless_bridge_document(
    theme: ThemeInput,
    cands: Sequence[Work],
    bridges: Set[str],
    *,
    profile: Optional[ThemeProfile] = None,
    count: int = 3,
    config: Optional[GenerationConfig] = None,
    section_title: str = "Track B: 引用ブリッジ候補（キー無し・構造整形）",
) -> OutputDocument:
    """Full key-free assembly: deterministic selection → structured 4-part fill → document.

    ``fill_track_entries(mode="structured")`` is fully deterministic (it never calls the
    LLM), so the entire document is produced without an API key.
    """
    entries = build_bridge_entries(cands, bridges, profile=profile, count=count)
    filled = fill_track_entries(entries, config or GenerationConfig(), theme=theme, mode="structured")
    section = OutputSection(title=section_title, track="B", entries=filled)
    return OutputDocument(theme=theme, sections=[section])


# --- Stage (c): accept agent scoring and finalize through the post-gate -----
#
# Contract for one delegated candidate (the agent returns a list of these). The
# metadata fields are the material contra handed out (so the Work can be rebuilt
# without re-collecting); the scoring fields are the agent's own judgement, which
# the deterministic post-gate then re-checks against the hard floors.
#
#   {
#     # --- candidate material (echoed back from contra) ---
#     "id": str,                       # required (OpenAlex/work id; the join key)
#     "title": str, "abstract": str|null,
#     "year": int, "venue": str, "doi": str|null, "cited_by_count": int,
#     "concepts": [str], "concept_tags": [{"name": str, "level": int, "score": float}],
#     "referenced_works": [str], "publication_type": str|null,
#     # --- agent scoring (the delegated LLM judgement) ---
#     "purpose_sim": float,            # required, 0..1
#     "mechanism_dist": float,         # required, 0..1
#     "structural_depth": float|null,  # optional hollow-judge verdict, 0..1
#     "has_causal_pm": bool|null,      # optional
#     "connection_label": str,         # optional (default below)
#     "serendipity_rationale": str,    # optional -> usefulness hypothesis
#     # --- optional agent prose (else deterministic structured fill) ---
#     "relationship": str, "summary": str, "caution": str,
#   }
AGENT_SCORE_REQUIRED = ("id", "purpose_sim", "mechanism_dist")


def _as_float(value: Any) -> float:
    return float(value)


def work_from_material(material: Dict[str, Any]) -> Work:
    """Rebuild a Work from the candidate material the agent echoes back."""
    tags = [
        Concept(name=str(t.get("name", "")), level=int(t.get("level", 0)), score=float(t.get("score", 0.0)))
        for t in (material.get("concept_tags") or [])
        if t.get("name")
    ]
    return Work(
        id=str(material["id"]),
        title=str(material.get("title", "")),
        year=int(material.get("year") or 0),
        venue=str(material.get("venue", "")),
        doi=material.get("doi"),
        cited_by_count=int(material.get("cited_by_count") or 0),
        abstract=material.get("abstract"),
        concepts=[str(c) for c in (material.get("concepts") or [])],
        concept_tags=tags,
        publication_type=material.get("publication_type"),
        referenced_works=[str(r) for r in (material.get("referenced_works") or [])],
        # F-61: the facet that retrieved the candidate (byserendipity raw) stands in for the
        # concept tags that materials_lean drops, so the output picks can still be diversified.
        source_meta=({"serendipity_facet": str(material["facet"])} if material.get("facet") else {}),
    )


def material_from_work(
    work: Work,
    *,
    include_references: bool = True,
    include_concept_names: bool = True,
    include_concept_tags: bool = True,
    abstract_max_chars: Optional[int] = None,
    abstract_part: str = "head",
) -> Dict[str, Any]:
    """Serialize a Work into the candidate-material dict the agent scores and echoes back.

    The inverse of :func:`work_from_material`: contra's key-free raw collection emits these so the
    calling agent can score them and pass the scored list to :func:`finalize_delegated_document`
    (the ``delegate_finalize`` MCP tool). Carries exactly the fields ``work_from_material`` reads,
    so a round-trip preserves the Work.

    ``include_references=False`` drops ``referenced_works`` (F-38): only the bridge path reads it,
    and on the byserendipity path it was 32% of a 289k-char output nobody downstream used.

    F-50 (2026-10-11): the materials still exceeded the caller's tool-result limit (178k-282k
    chars on 2026-10-10). ``include_concept_names=False`` drops ``concepts``, which repeats the
    names in ``concept_tags`` and which ``delegate_finalize`` never reads.
    ``include_concept_tags=False`` drops the tags too; the only thing finalize does with them is
    diversify its output picks (MMR); without them the echoed ``facet`` stands in (F-61),
    and a material with neither goes by score.
    ``abstract_max_chars`` keeps the head of a longer abstract and records the original length
    under ``abstract_full_chars``; grounding is checked against the echoed (cut) text.
    ``abstract_part="tail"`` keeps the end instead (F-60, see :func:`abstract_tail`), opened by
    ``TAIL_CUT_MARK`` (F-68).
    """
    abstract = work.abstract
    full_chars = len(abstract) if isinstance(abstract, str) else 0
    cut = bool(abstract_max_chars and full_chars > abstract_max_chars)
    material = {
        "id": work.id,
        "title": work.title,
        # F-68: a kept tail opens with TAIL_CUT_MARK (inside the same length), so whoever reads
        # the echo -- the caller, and finalize's unwritten-summary label -- sees it is not the
        # paper's opening.
        "abstract": ((TAIL_CUT_MARK + abstract_tail(abstract, abstract_max_chars - 1)
                      if abstract_part == "tail"
                      else abstract[:abstract_max_chars]) if cut else abstract),
        "year": work.year,
        "venue": work.venue,
        "doi": work.doi,
        "cited_by_count": work.cited_by_count,
        "concepts": list(work.concepts or []),
        "concept_tags": [
            {"name": t.name, "level": t.level, "score": t.score}
            for t in (work.concept_tags or [])
        ],
        "referenced_works": list(work.referenced_works or []),
        "publication_type": work.publication_type,
    }
    if not include_references:
        del material["referenced_works"]
    if not include_concept_names:
        del material["concepts"]
    if not include_concept_tags:
        del material["concept_tags"]
    if cut:
        material[ABSTRACT_FULL_CHARS_KEY] = full_chars
    # F-19-R residue (2026-09-14 / 09-17): OpenAlex sometimes has no venue (or abstract) for a
    # work, contra emits "", the caller echoes it faithfully — and finalize then told the caller
    # it had dropped the field. Mark the gap at its source; the mark rides along in the echo.
    empty = _recommended_empty(material)
    if empty:
        material[UPSTREAM_EMPTY_KEY] = empty
    title_only = title_only_abstract(work.title, abstract)
    if title_only:
        material[TITLE_ONLY_ABSTRACT_KEY] = title_only
    return material


# F-87 (survey 2026-11-02 / 11-09): some OpenAlex records carry no abstract but a re-statement
# of the title in the abstract field -- "AUTHORS; Title, Journal, Volume…" (Public Opinion
# Quarterly), the tail of the title ("test empírico"), or the title in capitals in another
# language. The text is non-empty, so nothing marked it, and the caller found it only by reading
# (and re-reading through read_works: the upstream record has this shape). Mark it at the source;
# the text itself is kept, so grounding and echo are unchanged.
TITLE_ONLY_ABSTRACT_KEY = "abstract_title_only"
_WORD = re.compile(r"\w+", re.UNICODE)


def title_only_abstract(title: Optional[str], abstract: Optional[str]) -> Optional[str]:
    """Which title-only shape a non-empty abstract has, or None (F-87).

    - ``title_echo``: the title's words appear in the abstract as one contiguous run and the
      abstract has at most 25 words more than the title (room for authors / journal / volume).
    - ``title_fragment``: every word of the abstract is a word of the title.
    - ``caps_heading``: at most 40 words, 20+ letters, 90%+ of them capitals (a heading, e.g. the
      title translated into English in capitals).
    """
    a_words = [w.lower() for w in _WORD.findall(abstract or "")]
    if not a_words:
        return None
    t_words = [w.lower() for w in _WORD.findall(title or "")]
    t_set, a_set = set(t_words), set(a_words)
    # contiguous: an abstract that paraphrases its title shares the words, not the sequence
    # (2026-11-10 scan of 596 saved materials: the word-share rule alone named 4 real abstracts)
    if len(t_words) >= 3 and len(a_words) <= len(t_words) + 25 \
            and f" {' '.join(t_words)} " in f" {' '.join(a_words)} ":
        return "title_echo"
    if t_set and a_set <= t_set and len(a_words) <= len(t_words):
        return "title_fragment"
    letters = [c for c in (abstract or "") if c.isalpha()]
    if len(a_words) <= 40 and len(letters) >= 20 \
            and sum(c.isupper() for c in letters) >= 0.9 * len(letters):
        return "caps_heading"
    return None


def title_only_line(materials: Sequence[Dict[str, Any]]) -> Optional[str]:
    """One line naming the candidates whose abstract only re-states the title (F-87)."""
    ids = [str(m.get("id")).rsplit("/", 1)[-1] for m in materials if m.get(TITLE_ONLY_ABSTRACT_KEY)]
    if not ids:
        return None
    return (
        f"- 抄録が題の再掲だけの候補 {len(ids)} 件（{TITLE_ONLY_ABSTRACT_KEY} 欄・上流のレコードが"
        f"この形で、read_works でも同じ）: {', '.join(ids)}。中身は題だけなので、"
        "採点は題で行うのと同じです（F-87）。"
    )


# A sentence boundary: end punctuation, whitespace, then something that can open a sentence.
_SENTENCE_START = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


def abstract_tail(abstract: str, max_chars: int) -> str:
    """The last ``max_chars`` of an abstract, starting at a sentence when one starts early (F-60).

    Under a size budget of ~290 chars per abstract, the head is mostly the aim/background
    ("Abstract Aim ..."), and the survey re-fetched the top 6-13 abstracts five times
    (2026-10-14..10-22). Measured 2026-10-23 on 238 source_quotes that callers took from uncut
    abstracts (48 sessions): the quoted passage survives a 290-char head in 47 and a 290-char
    tail in 74 (260: 39 vs 66; 380: 71 vs 97). The window snaps forward to the first sentence
    start only within its first fifth, which costs no measured quote.
    """
    if len(abstract) <= max_chars:
        return abstract
    tail = abstract[-max_chars:]
    m = _SENTENCE_START.search(tail)
    if m and m.end() <= len(tail) // 5:
        return tail[m.end():]
    # no sentence starts early ("used.It", "offspring.6 It"): at least do not open mid-word
    space = tail.find(" ", 0, 30)
    return tail[space + 1:] if space >= 0 and not abstract[-max_chars - 1].isspace() else tail


def score_row_from_material(material: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the post-gate score row from an agent-scored candidate."""
    row: Dict[str, Any] = {
        "purpose_sim": _as_float(material["purpose_sim"]),
        "mechanism_dist": _as_float(material["mechanism_dist"]),
        "connection_label": str(material.get("connection_label") or "構造的接続"),
        "serendipity_rationale": str(material.get("serendipity_rationale") or ""),
    }
    # F-10 residue: optional fine within-band percentage — breaks ties the discrete
    # grades create. Agent-supplied floats are usually continuous already, but agents
    # that mirror contra's anchor grid (0.80 x 0.70) benefit from the same tie-breaker.
    if material.get("purpose_pct") is not None:
        try:
            pct = max(0, min(100, int(material["purpose_pct"])))
            row["purpose_pct"] = pct
            row["fine_rank"] = round((pct / 100.0) * row["mechanism_dist"], 4)
        except (TypeError, ValueError):
            pass
    if material.get("structural_depth") is not None:
        row["structural_depth"] = _as_float(material["structural_depth"])
    if material.get("has_causal_pm") is not None:
        row["has_causal_pm"] = bool(material["has_causal_pm"])
    return row


# --- A1 (2026-08-22 ruling): the grounding contract — quote-then-claim ------
#
# F-04/F-05: relational prose returned by the tools was a free generation conditioned on
# the theme, not anchored in either text — it fabricated theme-side propositions ("需要の
# 変動" on a theme that never mentions demand) and source-side summaries. The fix follows
# the delegation architecture the user chose: the CALLING AGENT is the LLM, and contra is
# the deterministic verifier. Any agent-supplied relational prose must arrive with two
# verbatim quotes — one from the submitted theme text, one from the candidate's own
# title/abstract — and code (not a model) checks the quotes actually occur in those
# texts. Prose whose quotes fail verification is dropped (the deterministic structured
# fill takes over) and the failure is named in the output, F-09 style. Scores are NOT
# touched: the agent's judgement stands, only ungrounded prose is refused.

_QUOTE_MIN_CHARS = 10   # a quote shorter than this can't anchor a claim (single-word gaming)

# F-19 (2026-09-01, seihai): verification runs against the material the CALLER echoed back,
# NOT against contra's own record of the candidate. When the caller sends only `id` + its
# score fields, the haystack is empty and every quote — including a verbatim-correct one —
# is reported as "存在しない（逐語一致が必要）". That message reads as "your quote was
# fabricated" and sends the caller to re-check its own prose; the actual cause is the
# missing echo field, reported in a SEPARATE block with no causal link between the two.
# An empty haystack is not a mismatch — it is 照合不能 — and its cause must be named in
# the same sentence.
_UNVERIFIABLE_MARK = "照合不能"
_ECHO_REMEDY = "contra が返した候補材料を全欄 echo して、同じ引用のまま再投してください"


def _empty_fields(material: Dict[str, Any], keys: Sequence[str]) -> List[str]:
    """Which of ``keys`` the caller left empty/absent in the echoed material."""
    return [k for k in keys if not str(material.get(k) or "").strip()]


def has_unverifiable_failure(reasons: Sequence[str]) -> bool:
    """True when any failure reason is a missing-material 照合不能 (not a real mismatch)."""
    return any(_UNVERIFIABLE_MARK in str(r) for r in reasons)


def _norm_quote_space(text: str) -> str:
    """Whitespace-insensitive, case-insensitive normal form for verbatim matching.

    ALL whitespace is removed (not collapsed): an agent-side line break inside a Japanese
    phrase would otherwise insert a space that spaceless Japanese text can never match.
    Both haystack and needle get the same treatment, so ordering is preserved.
    """
    import re as _re
    return _re.sub(r"\s+", "", str(text or "")).casefold()


def theme_grounding_text(theme: ThemeInput) -> str:
    """The submitted text a theme_quote may be drawn from — nothing else counts."""
    parts = [
        theme.theme_overview, theme.goal, theme.why_problem,
        " ".join(theme.assumptions or []), getattr(theme, "concern", "") or "",
    ]
    return _norm_quote_space(" ".join(p for p in parts if p))


def verify_grounding(material: Dict[str, Any], theme_text_norm: str) -> List[str]:
    """Deterministically verify a candidate's quote-then-claim block.

    Returns a list of failure reasons (empty = grounded). Rules:
    - prose fields (relationship / serendipity_rationale) REQUIRE both quotes;
    - theme_quote must occur verbatim (whitespace/case-normalised) in the submitted
      theme text; source_quote must occur in the candidate's OWN title+abstract;
    - quotes below _QUOTE_MIN_CHARS cannot anchor anything.
    """
    has_prose = bool(material.get("relationship") or material.get("serendipity_rationale"))
    if not has_prose:
        return []
    failures: List[str] = []
    theme_quote = _norm_quote_space(material.get("theme_quote") or "")
    source_quote = _norm_quote_space(material.get("source_quote") or "")
    if len(theme_quote) < _QUOTE_MIN_CHARS:
        failures.append("theme_quote 欠落または短すぎ（10字以上の逐語抜粋が必要）")
    elif not theme_text_norm:
        # F-19 theme-side twin: nothing was submitted to match against.
        failures.append(
            f"{_UNVERIFIABLE_MARK}: 提出テーマ本文が空のため theme_quote を照合できません"
            "（引用の誤りではなく theme 欄の欠落が原因です）"
        )
    elif theme_quote not in theme_text_norm:
        failures.append("theme_quote が提出テーマ本文に存在しない（逐語一致が必要）")
    source_missing = _empty_fields(material, ("title", "abstract"))
    source_text = _norm_quote_space(
        f"{material.get('title') or ''} {material.get('abstract') or ''}"
    )
    if len(source_quote) < _QUOTE_MIN_CHARS:
        failures.append("source_quote 欠落または短すぎ（10字以上の逐語抜粋が必要）")
    elif not source_text:
        # F-19: the haystack itself is absent. Distinguish 照合不能 from 不一致 and name
        # the cause in the same sentence — the caller must not be sent to audit its quotes.
        failures.append(
            f"{_UNVERIFIABLE_MARK}: 候補の {'/'.join(source_missing) or 'title/abstract'} が"
            "送られていないため source_quote を照合できません"
            f"（引用の誤りではなく材料欄の欠落が原因です。{_ECHO_REMEDY}）"
        )
    elif source_quote not in source_text:
        msg = "source_quote が候補の title/abstract に存在しない（逐語一致が必要）"
        if source_missing:
            # Partial echo: title present, abstract absent. A correct abstract quote still
            # fails here, so say so rather than letting it read as fabrication.
            msg += (
                f" ※ ただし {'/'.join(source_missing)} が送られていません"
                f"——{'/'.join(source_missing)} からの引用であればこれが原因です（{_ECHO_REMEDY}）"
            )
        failures.append(msg)
    return failures


# Material fields the agent is contractually expected to echo back (F-09). They are not
# hard-required (the join key + scores are), but when they are missing the rendered output
# silently degrades to blank headings / "abstract欠損" / "年: 0" — which reads as a low-quality
# hit instead of a caller mistake. finalize surfaces these as explicit warnings.
ECHO_RECOMMENDED = ("title", "abstract", "year", "venue", "cited_by_count")


# Marker contra puts on its OWN candidate material listing the recommended fields that were
# already empty upstream (F-19-R residue). Travels with the echo; finalize reads it back.
UPSTREAM_EMPTY_KEY = "upstream_empty"

# Original length of an abstract that contra cut to ``abstract_max_chars`` (F-50).
ABSTRACT_FULL_CHARS_KEY = "abstract_full_chars"


def _field_empty(material: Dict[str, Any], key: str) -> bool:
    value = material.get(key)
    if value is None:
        return True
    return key in ("title", "abstract", "venue") and not str(value).strip()


def _recommended_empty(material: Dict[str, Any]) -> List[str]:
    return [k for k in ECHO_RECOMMENDED if _field_empty(material, k)]


def score_only_ids(materials: Sequence[Dict[str, Any]]) -> Set[str]:
    """Ids of candidates sent as id + scores only: neither title nor abstract was echoed.

    F-15-U (2026-09-27): the percentile gate is a quantile of the submitted batch, so it is
    only meaningful when the caller submits every candidate it scored. Callers keep the
    payload small by echoing full material only for the candidates they expect to render
    and sending the rest as id + scores. A key echoed present-but-blank or marked
    ``upstream_empty`` is a faithful echo of an empty source, not a score-only submission.
    """
    ids: Set[str] = set()
    for i, material in enumerate(materials):
        marked = {str(k) for k in (material.get(UPSTREAM_EMPTY_KEY) or [])}
        # F-55 (2026-11-29): a score-only row may carry ``upstream_empty: ["abstract"]`` so the
        # hollow split can count it as title-only scoring; the mark alone is not an echo.
        # Only an echoed (or marked-empty) title makes the row a material echo.
        if material.get("title") is None and "title" not in marked \
                and material.get("abstract") is None:
            ids.add(str(material.get("id") or f"#{i}"))
    return ids


def title_label_ids(materials: Sequence[Dict[str, Any]]) -> Set[str]:
    """Ids of candidates sent as id + title + scores: the title is a label, not an echo (F-100).

    llm-evolve 2026-12-04/12-16/12-18 sent 27/42/53 such rows; each drew its own "echo every
    field" warning (16,059 of 27,926 characters on 12-18) although none reached the output.
    Every other recommended field must be absent, and no prose or quote sent: a row the caller
    wrote for the output, or one that lost a single field, is still named on its own line.
    Used for the warnings only; the gates and the rejection list still follow ``score_only_ids``.
    """
    others = [k for k in ECHO_RECOMMENDED if k != "title"]
    prose = ("relationship", "summary", "caution", "theme_quote", "source_quote")
    return {
        str(m.get("id") or f"#{i}") for i, m in enumerate(materials)
        if str(m.get("title") or "").strip()
        and not any(k in m for k in others) and not m.get(UPSTREAM_EMPTY_KEY)
        and not any(str(m.get(k) or "").strip() for k in prose)
    }


# F-55 (seihai 2026-10-13, measured 2026-11-29): a candidate whose abstract is empty upstream is
# scored on its title alone, and finalize folded "shallow structure" and "nothing to judge" into
# one hollow count. Replaying the session logs: 1,970 of 2,005 hollow rows arrived as id + scores
# only, so finalize never saw the abstract; joined to the collect results of the same session,
# 64 of 156 hollow bybridge candidates (41%) had no abstract. The collect tools run in the same
# server process as finalize, so remember the abstract state of every id they returned and split
# the hollow count with it. The callers' payload is unchanged.
_ABSTRACT_STATE: Dict[str, str] = {}
_ABSTRACT_STATE_MAX = 20000


def _short_id(value: Any) -> str:
    return str(value or "").rsplit("/", 1)[-1]


def _abstract_state_of(material: Dict[str, Any]) -> Optional[str]:
    """"empty" / "title_only" / "present" from a material's own fields, or None if not sent."""
    marked = {str(k) for k in (material.get(UPSTREAM_EMPTY_KEY) or [])}
    if "abstract" in marked:
        return "empty"
    if "abstract" not in material:
        return None
    value = material.get("abstract")
    if value is None or not str(value).strip():
        return "empty"
    return "title_only" if material.get(TITLE_ONLY_ABSTRACT_KEY) else "present"


def note_abstract_state(materials: Sequence[Dict[str, Any]]) -> None:
    """Remember the abstract state of every candidate a collect tool returned (F-55)."""
    for material in materials:
        sid = _short_id(material.get("id"))
        state = _abstract_state_of(material)
        if not sid or state is None:
            continue
        if sid not in _ABSTRACT_STATE and len(_ABSTRACT_STATE) >= _ABSTRACT_STATE_MAX:
            _ABSTRACT_STATE.pop(next(iter(_ABSTRACT_STATE)))
        _ABSTRACT_STATE[sid] = state


def hollow_abstract_line(
    materials: Sequence[Dict[str, Any]], hollow_ids: Sequence[str],
) -> Optional[str]:
    """Split the hollow count by what the score was judged on (F-55). Gates are unchanged.

    The caller's own echo wins; a score-only row falls back to what this server's collect
    tools returned. Silent when no hollow candidate is known to lack an abstract.
    """
    by_id = {_short_id(m.get("id")): m for m in materials}
    counts = {"empty": 0, "title_only": 0, "present": 0, "unknown": 0}
    no_abstract: List[str] = []
    for hid in hollow_ids:
        sid = _short_id(hid)
        state = _abstract_state_of(by_id.get(sid, {})) or _ABSTRACT_STATE.get(sid) or "unknown"
        counts[state] += 1
        if state in ("empty", "title_only"):
            no_abstract.append(sid)
    if not no_abstract:
        return None
    line = (
        f"hollow {len(hollow_ids)} 件の抄録 (F-55): 上流で空 {counts['empty']} 件"
        + (f"・題の再掲だけ {counts['title_only']} 件" if counts["title_only"] else "")
        + f"＝題だけで採点（構造が浅いのか、判断する材料が無いのかは区別できない）"
        f"／抄録あり {counts['present']} 件"
    )
    if counts["unknown"]:
        line += f"／不明 {counts['unknown']} 件（この contra の収集結果に無く、点数だけで送られた）"
    shown = no_abstract[:20]
    line += f"。題だけで採点: {', '.join(shown)}" + (" ほか" if len(no_abstract) > len(shown) else "")
    line += "。抄録が要る候補は read_works で読み直せます（上流で空なら同じ）。"
    return line


def score_only_summary(
    materials: Sequence[Dict[str, Any]], rendered_ids: Set[str],
) -> Optional[str]:
    """One line for the score-only candidates that did not reach the output (F-15-U)."""
    labelled = title_label_ids(materials) - set(rendered_ids)
    silent = (score_only_ids(materials) - set(rendered_ids)) | labelled
    if not silent:
        return None
    note = f"（うち {len(labelled)} 件は題つき）" if labelled else ""
    return (
        f"ℹ 点数だけで送られた候補 {len(silent)} 件{note}は出力に入らず、分位ゲートの母数として"
        "だけ使われました（描画と接地検証の対象外。byserendipity 手順4）。"
    )


# F-86 (survey 2026-10-24/10-29/11-05/11-07): an output entry whose caller sent no relationship
# renders 「2) テーマとの関連性: （記入なし）」, and nothing in the result said so -- the caller
# found it only by reading each entry. Name the rendered entries without one. A missing summary
# is not named: F-62-R chose the labelled excerpt as its accepted stand-in.
def unwritten_relationship_ids(
    materials: Sequence[Dict[str, Any]], rendered_ids: Set[str],
    grounding_failed_ids: Optional[Set[str]] = None,
) -> List[str]:
    """Ids of the rendered entries sent without a relationship (F-86 / F-86-S).

    Grounding failures are left out: their prose was dropped on purpose and is named
    in the grounding block.
    """
    failed = set(grounding_failed_ids or ())
    return [
        str(m.get("id")) for m in materials
        if str(m.get("id") or "") in rendered_ids and str(m.get("id")) not in failed
        and not str(m.get("relationship") or "").strip()
    ]


def unwritten_relationship_line(
    materials: Sequence[Dict[str, Any]], rendered_ids: Set[str],
    grounding_failed_ids: Optional[Set[str]] = None,
) -> Optional[str]:
    """One line naming the rendered entries sent without a relationship (F-86).

    Grounding failures are left out: their prose was dropped on purpose and is named
    in the grounding block. Rendering is unchanged.
    """
    ids = unwritten_relationship_ids(materials, rendered_ids, grounding_failed_ids)
    if not ids:
        return None
    return (
        f"⚠ 出力 {len(rendered_ids)} 本のうち {len(ids)} 本は relationship が送られず、"
        f"「2) テーマとの関連性」が（記入なし）で描画されています: {', '.join(ids)}。"
        "出力に入れる候補には relationship を theme_quote・source_quote 付きで書いて再投してください（F-86）。"
    )


def echo_completeness_warnings(
    materials: Sequence[Dict[str, Any]], rendered_ids: Optional[Set[str]] = None,
) -> List[str]:
    """One warning line per candidate whose echoed material is missing recommended fields.

    A field is attributed to the SOURCE, not the caller, when contra's own material marked it
    empty (``upstream_empty``) or when the key was echoed back present but blank — the shape of
    a faithful echo of an empty upstream value. Only an absent key/None without a mark is
    named as the caller's omission (2026-09-15: hand transcription dropped venue).

    With ``rendered_ids`` (known after the post-gate), a score-only candidate that did NOT
    reach the output is left to ``score_only_summary`` instead of one line each (F-15-U;
    F-100: also when only a title came with the scores).
    One that did reach the output keeps its warning: it renders blank (F-09).
    """
    skip = ((score_only_ids(materials) | title_label_ids(materials)) - set(rendered_ids)
            if rendered_ids is not None else set())
    warnings: List[str] = []
    for i, material in enumerate(materials):
        wid = str(material.get("id") or f"#{i}")
        if wid in skip:
            continue
        marked = {str(k) for k in (material.get(UPSTREAM_EMPTY_KEY) or [])}
        empty = [k for k in ECHO_RECOMMENDED if _field_empty(material, k)]
        upstream = [
            k for k in empty
            if k in marked or (k in material and material.get(k) is not None)
        ]
        missing = [k for k in empty if k not in upstream]
        if upstream:
            line = (
                f"ℹ 候補 {wid}: {', '.join(upstream)} は contra の取得材料の時点で空でした"
                "（呼び手の echo 漏れではありません・再投は不要）— 該当欄は空のまま描画されます。"
            )
            if any(k in ("title", "abstract") for k in upstream):
                line += (
                    " この候補の接地検証は、空でない方の欄（title/abstract）だけに対して行われます。"
                )
            warnings.append(line)
        if missing:
            line = (
                f"⚠ 候補 {wid}: 材料欄が欠けたまま送信されています（{', '.join(missing)}）"
                "— 該当欄は空のまま描画されます。contra が返した候補材料を全欄 echo してください。"
            )
            # F-19: this warning used to read as a cosmetic/rendering problem, so callers
            # ignored it and then read the grounding failure as "my quote was wrong".
            # title/abstract are also the ONLY haystack source_quote is matched against.
            if any(k in ("title", "abstract") for k in missing):
                line += (
                    " ★ この欠落は接地検証も不能にします（source_quote は送られた"
                    " title/abstract に対してのみ照合されるため、正しい引用でも失敗します）。"
                )
            # F-58 (seihai 2026-10-15): the caller dropped `abstract: null` AND contra's
            # `upstream_empty` mark from the echo, then read this warning as contra failing to
            # mark the gap. The mark was in the materials; say how to carry it.
            line += (
                f" 上流で空だった欄なら、contra の材料にある {UPSTREAM_EMPTY_KEY} 欄も一緒に echo "
                "すれば、呼び手の漏れとは扱いません（F-19-V）。"
            )
            warnings.append(line)
    return warnings


def normalize_agent_scores(
    materials: Sequence[Dict[str, Any]],
) -> "tuple[Dict[str, Work], Dict[str, dict], Dict[str, Dict[str, Any]]]":
    """Validate + split agent-scored candidates into (works, score rows, raw-by-id).

    Raises ValueError if a candidate is missing a required field.
    """
    works: Dict[str, Work] = {}
    scores: Dict[str, dict] = {}
    by_id: Dict[str, Dict[str, Any]] = {}
    for i, material in enumerate(materials):
        for key in AGENT_SCORE_REQUIRED:
            if material.get(key) is None:
                raise ValueError(f"delegated candidate #{i} missing required field '{key}'")
        wid = str(material["id"])
        works[wid] = work_from_material(material)
        scores[wid] = score_row_from_material(material)
        by_id[wid] = material
    return works, scores, by_id


# F-77: the grounding contract covers relationship and serendipity_rationale. Survey 2026-10-31: a
# caution saying "general participants, not students" reached the output though the abstract says
# only "256 participants". No quote comes with these fields, so the output says they were not checked.
UNCHECKED_PROSE_MARK = "（呼び手の記述・原文と未照合）"


def _marked_unchecked(prose: Any) -> str:
    text = str(prose or "")
    return UNCHECKED_PROSE_MARK + text if text else ""


def finalize_delegated_document(
    materials: Sequence[Dict[str, Any]],
    theme: ThemeInput,
    *,
    theme_profile: Optional[ThemeProfile] = None,
    count: int = 1,
    config: Optional[GenerationConfig] = None,
    emit_fallback: bool = True,
    grounded_only: bool = True,
    section_title: str = "Track B: 接続点フィーチャー（委譲採点 → post-gate）",
    diag: Optional[dict] = None,
    **gate_kwargs: Any,
) -> OutputDocument:
    """Stage (c): run agent-scored candidates through the deterministic post-gate.

    The agent supplies purpose_sim / mechanism_dist / (optional) structural_depth etc.;
    ``apply_post_gates`` re-applies the hard floors (anomaly / near-cap / serendipity /
    hollow / percentile / output-floor / fallback / M3) with NO LLM. Any agent-supplied
    4-part prose is honored; missing parts fall back to the deterministic structured fill.

    A1 grounding contract (``grounded_only``, default True): agent-supplied relational
    prose must carry a verbatim ``theme_quote`` (from the submitted theme text) and
    ``source_quote`` (from the candidate's own title/abstract). Code verifies the quotes;
    on failure ALL agent prose for that candidate is dropped (structured fill takes over),
    scores are untouched, and the failure is recorded in ``diag["grounding_failures"]``.
    """
    if grounded_only:
        theme_text = theme_grounding_text(theme)
        checked: List[Dict[str, Any]] = []
        failures_by_id: List[Dict[str, Any]] = []
        for material in materials:
            reasons = verify_grounding(material, theme_text)
            if reasons:
                material = dict(material)
                for field in ("relationship", "summary", "caution", "serendipity_rationale"):
                    material.pop(field, None)
                failures_by_id.append({"id": str(material.get("id") or "?"), "reasons": reasons})
            checked.append(material)
        materials = checked
        if diag is not None and failures_by_id:
            diag["grounding_failures"] = failures_by_id
    works, scores, by_id = normalize_agent_scores(materials)
    entries = apply_post_gates(
        scores, works,
        theme_profile=theme_profile, count=count, emit_fallback=emit_fallback,
        diag=diag, **gate_kwargs,
    )
    # Seed any agent-supplied prose, then deterministically fill the rest (no LLM).
    seeded: List[OutputEntry] = []
    for entry in entries:
        material = by_id.get(entry.work.id, {})
        seeded.append(dc_replace(
            entry,
            relationship=str(material.get("relationship") or "") or entry.relationship,
            abstract_summary=_marked_unchecked(material.get("summary")) or entry.abstract_summary,
            caution=_marked_unchecked(material.get("caution")) or entry.caution,
        ))
    filled = fill_track_entries(seeded, config or GenerationConfig(), theme=theme, mode="structured")
    section = OutputSection(title=section_title, track="B", entries=filled)
    return OutputDocument(theme=theme, sections=[section])


# --- Stage (d): key-free Track A (byrepo) assembly --------------------------
#
# Track A delegation is simpler than Track B: byrepo's selection is the 4-Pillar
# Reliability Score, computed deterministically in code (no LLM). There is no
# agent-supplied number for contra to re-gate -- the only LLM step is the 4-part
# prose. So the key-free path collects + scores (deterministic) and fills the
# prose with the structured mode; the agent refines the prose afterward in its
# own context. (Track B, by contrast, needs delegate_finalize because the agent
# supplies purpose_sim/mechanism_dist that the post-gate must re-check.)

_TRACK_A_LABEL = "実装アンカー"


def _reliability_level(score: int) -> str:
    """Quality band of the Reliability score. NOT the 関係度 label (F-17) — kept for callers
    that want to name the quality band explicitly."""
    if score >= 70:
        return "高"
    if score >= 40:
        return "中"
    return "低"


def build_track_a_entries(works: Sequence[Work], *, count: int = 3) -> List[OutputEntry]:
    """Deterministic Track A entries: reliability x relevance ranking (F-03), no LLM."""
    from src.pipeline.track_a import (   # local import avoids a cycle
        anchor_rank_key, anchor_relevance, relevance_level,
    )
    chosen = sorted(works, key=anchor_rank_key, reverse=True)[: max(count, 0)]
    return [
        OutputEntry(
            work=work,
            relationship="",
            abstract_summary="",
            caution="",
            track="A",
            label=_TRACK_A_LABEL,
            # F-17 (2026-09-01): 関係度 is the theme-relevance band. It used to be
            # _reliability_level(reliability_score) — a quality band with no theme in it —
            # so the one on-topic anchor read 「中」 and two off-topic ones read 「高」.
            # Reliability still renders on its own line under its own name.
            relationship_level=relevance_level(anchor_relevance(work)),
        )
        for work in chosen
    ]


def assemble_keyless_track_a_document(
    theme: ThemeInput,
    works: Sequence[Work],
    *,
    count: int = 3,
    config: Optional[GenerationConfig] = None,
    section_title: str = "Track A: Practical Anchors（キー無し・構造整形）",
) -> OutputDocument:
    """Full key-free Track A assembly: deterministic reliability ranking → structured fill."""
    entries = build_track_a_entries(works, count=count)
    filled = fill_track_entries(entries, config or GenerationConfig(), theme=theme, mode="structured")
    section = OutputSection(title=section_title, track="A", entries=filled)
    return OutputDocument(theme=theme, sections=[section])


__all__ = [
    "select_bridge_candidates_raw",
    "build_bridge_entries",
    "assemble_keyless_bridge_document",
    "AGENT_SCORE_REQUIRED",
    "work_from_material",
    "material_from_work",
    "score_row_from_material",
    "normalize_agent_scores",
    "finalize_delegated_document",
    "build_track_a_entries",
    "assemble_keyless_track_a_document",
]

"""Output markdown builder (Phase 1 minimal)."""

from __future__ import annotations

from typing import List

from src.core.models import OutputDocument, OutputEntry, OutputSection, ThemeInput, Work  # noqa: F401


def _auto_tag(section_idx: int, entry_idx: int, label: str, edge: str) -> str:
    return f"<!-- AUTO_SECTION:S{section_idx:02d}-E{entry_idx:03d}:{label}:{edge} -->"


def _lines_for_theme(theme: ThemeInput) -> List[str]:
    lines = []
    # F-54: the heading used to be "# {scope.field} contra 視座拡張レポート", which reads as
    # the report's subject. scope.field is the HOME field the candidates are kept away from.
    lines.append(f"# contra 視座拡張レポート（ホーム分野: {theme.scope.field}）")
    lines.append("")
    lines.append("## 入力サマリ")
    lines.append("")
    lines.append(f"- テーマ概要: {theme.theme_overview}")
    lines.append(f"- 目的: {theme.goal}")
    lines.append(f"- 問題意識: {theme.why_problem}")
    lines.append(f"- アプローチ: {theme.approach_type}")
    lines.append("- 前提・仮説:")
    for assumption in theme.assumptions:
        lines.append(f"  - {assumption}")
    lines.append("- スコープ:")
    lines.append(f"  - 分野: {theme.scope.field}")
    lines.append(f"  - スケール: {theme.scope.scale}")
    # F-51: the value is recorded, not applied — say so where the reader meets it.
    lines.append(f"  - 時代: {theme.scope.time_range}"
                 + ("（記録のみ。by* は出版年で絞らないので、これより古い文献も返る・F-51）"
                    if theme.scope.time_range != "no_limit" else ""))
    if theme.keywords.include:
        lines.append(f"- include: {', '.join(theme.keywords.include)}")
    if theme.keywords.exclude:
        lines.append(f"- exclude: {', '.join(theme.keywords.exclude)}")
    if theme.concern:
        lines.append(f"- 不安点: {theme.concern}")
    lines.append("")
    return lines



def _link_for_work(work: Work) -> str:
    if work.doi:
        doi = str(work.doi).strip()
        # A bare DOI (bybridge under materials_max_chars drops the URL prefix, F-91) is
        # rendered as the same link an echoed URL would give.
        return "https://doi.org/" + doi if doi.startswith("10.") else doi
    if work.id:
        return work.id
    return "TBD"


def _is_github_work(work: Work) -> bool:
    return work.publication_type == "github_repository"


def _is_hf_work(work: Work) -> bool:
    return (work.publication_type or "").startswith("huggingface_")


def _is_kaggle_work(work: Work) -> bool:
    return (work.publication_type or "").startswith("kaggle_")


def reliability_breakdown(work: Work) -> str:
    """Per-source pillar breakdown for the reliability score.

    F-03 field observation 2026-08-18: Kaggle anchors rendered with the GITHUB pillar
    labels showed "Impl/Doc 0, LMA 0, Comm 0, Sec 0" — read as "the quality axis is
    broken" when in fact Kaggle's scoring model simply has different pillars
    (adoption/activity/license/theme-fit). Each source must be labelled with the
    pillars it actually scores. Returns '' when the pillar fields are absent.
    """
    meta = work.source_meta or {}
    if _is_github_work(work):
        parts = [meta.get("impl_doc_score"), meta.get("lma_score"),
                 meta.get("community_score"), meta.get("security_score")]
        if any(p is None for p in parts):
            return ""
        return (f"Impl/Doc: {parts[0]}/30, LMA: {parts[1]}/25, "
                f"Comm: {parts[2]}/20, Sec: {parts[3]}/25")
    if _is_hf_work(work) or _is_kaggle_work(work):
        parts = [meta.get("adoption_score"), meta.get("activity_score"),
                 meta.get("license_score"), meta.get("theme_fit_score")]
        if any(p is None for p in parts):
            return ""
        return (f"Adoption: {parts[0]}/40, Activity: {parts[1]}/25, "
                f"License: {parts[2]}/15, Theme-fit: {parts[3]}/20")
    return ""


def _render_4part_body(section_idx: int, entry_idx: int, entry: OutputEntry) -> List[str]:
    """Render the shared 4-part body: 概要 / 関連性 / 役に立つ可能性の仮説 / 注意点."""
    lines = []
    lines.append(_auto_tag(section_idx, entry_idx, "SUMMARY", "START"))
    lines.append(f"1) 概要: {entry.abstract_summary}")
    lines.append(_auto_tag(section_idx, entry_idx, "SUMMARY", "END"))
    lines.append(_auto_tag(section_idx, entry_idx, "RELATIONSHIP", "START"))
    lines.append(f"2) テーマとの関連性: {entry.relationship}")
    lines.append(_auto_tag(section_idx, entry_idx, "RELATIONSHIP", "END"))
    lines.append(_auto_tag(section_idx, entry_idx, "HYPOTHESIS", "START"))
    lines.append(f"3) 役に立つ可能性の仮説: {entry.usefulness_hypothesis}")
    lines.append(_auto_tag(section_idx, entry_idx, "HYPOTHESIS", "END"))
    lines.append(_auto_tag(section_idx, entry_idx, "CAUTION", "START"))
    lines.append(f"4) 注意点: {entry.caution}")
    lines.append(_auto_tag(section_idx, entry_idx, "CAUTION", "END"))
    lines.append("")
    return lines


def _render_track_a_entry(section_idx: int, entry_idx: int, entry: OutputEntry) -> List[str]:
    from src.pipeline.theme_fit import matched_summary
    from src.pipeline.track_a import rank_tier_note

    lines = []
    lines.append(f"### {entry_idx + 1}. {entry.work.title}")
    lines.append("")
    _meta = entry.work.source_meta or {}
    # F-17: the label and the number it is derived from sit on ONE line, so a reader can
    # never again see 「高」 next to theme関連度 0.33 without noticing the contradiction.
    _rel = _meta.get("relevance")
    _rel_note = f"（theme関連度 {_rel}）" if _rel is not None else ""
    lines.append(f"- **関係度**: {entry.relationship_level or '—'}{_rel_note}")
    lines.append(f"- **関係軸**: {entry.label or '—'}")
    # F-03: show the actual sort key (reliability x relevance) so the reader can see WHY
    # this anchor sits where it does — same instrument-first principle as bybridge's F-02.
    if "anchor_rank_score" in _meta:
        lines.append(
            f"- **順位スコア**: {_meta['anchor_rank_score']} = Reliability × 関連度係数 "
            f"(theme関連度 {_meta.get('relevance', 0.0)}{rank_tier_note(_meta)})"
        )
    # F-14: the relationship/hypothesis prose was the SAME template sentence for every anchor,
    # so a subject hit and a coincidence read identically. This line is the deterministic part
    # of the answer: which of the caller's keywords matched, and on which surface.
    if "theme_fit_matched" in _meta:
        lines.append("- **" + matched_summary(_meta.get("theme_fit_matched") or [],
                                              int(_meta.get("theme_fit_keywords") or 0)) + "**")
    if _is_github_work(entry.work):
        score = entry.work.source_meta.get("reliability_score", "—")
        issue_signal = entry.work.source_meta.get("issue_signal_summary", "—")
        license_name = entry.work.source_meta.get("license_name", "—")
        impl_doc = entry.work.source_meta.get("impl_doc_score")
        lma = entry.work.source_meta.get("lma_score")
        comm = entry.work.source_meta.get("community_score")
        sec = entry.work.source_meta.get("security_score")
        has_rich = entry.work.source_meta.get("has_rich_signals")
        # Scoring mode tells the reader how Pillar 1 was computed: scores are
        # only comparable within the same mode (rich mode migrates README weight
        # onto verified time/people signals). See DECISION_LOG 2026-06-12 (A-RS2).
        mode = "rich: time+people" if has_rich else "README-only"
        lines.append(f"- 更新年: {entry.work.year or '—'}  |  種別: {entry.work.venue}  |  stars: {entry.work.cited_by_count}")
        if impl_doc is not None and lma is not None and comm is not None and sec is not None:
            lines.append(
                f"- Reliability Score: {score}/100 [{mode}] "
                f"(Impl/Doc: {impl_doc}/30, LMA: {lma}/25, Comm: {comm}/20, Sec: {sec}/25)  |  License: {license_name}"
            )
        else:
            lines.append(f"- Reliability Score: {score}/100 [{mode}]  |  License: {license_name}")
        if has_rich:
            verified = entry.work.source_meta.get("verified_maturity_score", "—")
            releases = entry.work.source_meta.get("release_count", "—")
            ci_sampled = entry.work.source_meta.get("ci_runs_sampled", "—")
            ci_ok = entry.work.source_meta.get("ci_recent_success", "—")
            lines.append(
                f"- Verified Maturity: {verified}/12 (releases: {releases}, CI: {ci_ok}/{ci_sampled} passing)"
            )
            third_party = entry.work.source_meta.get("third_party_score", "—")
            contributors = entry.work.source_meta.get("external_contributor_count", "—")
            reporters = entry.work.source_meta.get("non_owner_issue_reporters", "—")
            lines.append(
                f"- Third-Party Signal: {third_party}/6 (ext. contributors: {contributors}, non-owner reporters: {reporters})"
            )
        lines.append(f"- Issue Signal: {issue_signal}")
    elif _is_hf_work(entry.work):
        score = entry.work.source_meta.get("reliability_score", "—")
        license_name = entry.work.source_meta.get("license_name") or "—"
        downloads = entry.work.source_meta.get("downloads", "—")
        likes = entry.work.source_meta.get("likes", "—")
        kind = entry.work.source_meta.get("hf_kind", "—")
        pipeline_tag = entry.work.source_meta.get("pipeline_tag") or "—"
        adoption = entry.work.source_meta.get("adoption_score")
        activity = entry.work.source_meta.get("activity_score")
        license_pts = entry.work.source_meta.get("license_score")
        theme_fit = entry.work.source_meta.get("theme_fit_score")
        lines.append(
            f"- 更新年: {entry.work.year or '—'}  |  種別: {entry.work.venue}/{kind}  |  "
            f"DL: {downloads}  |  likes: {likes}"
        )
        if (
            adoption is not None
            and activity is not None
            and license_pts is not None
            and theme_fit is not None
        ):
            lines.append(
                f"- Reliability Score: {score}/100 "
                f"(Adoption: {adoption}/40, Activity: {activity}/25, "
                f"License: {license_pts}/15, Theme-fit: {theme_fit}/20)  |  License: {license_name}"
            )
        else:
            lines.append(f"- Reliability Score: {score}/100  |  License: {license_name}")
        lines.append(f"- Task/Pipeline: {pipeline_tag}")
    elif _is_kaggle_work(entry.work):
        # F-03 (2026-08-18): Kaggle anchors used to fall through to the generic paper
        # renderer (and the LLM path printed GitHub pillar labels as 0/0/0/0). Show the
        # pillars Kaggle actually scores.
        meta = entry.work.source_meta
        score = meta.get("reliability_score", "—")
        kind = meta.get("kaggle_kind", "—")
        votes = meta.get("votes", "—")
        downloads = meta.get("downloads")
        tail = f"  |  DL: {downloads}" if downloads is not None else ""
        lines.append(
            f"- 更新年: {entry.work.year or '—'}  |  種別: {entry.work.venue}/{kind}  |  votes: {votes}{tail}"
        )
        breakdown = reliability_breakdown(entry.work)
        if breakdown:
            lines.append(f"- Reliability Score: {score}/100 ({breakdown})")
        else:
            lines.append(f"- Reliability Score: {score}/100")
    else:
        lines.append(f"- 年: {entry.work.year}  |  掲載: {entry.work.venue}  |  被引用: {entry.work.cited_by_count}")
    lines.append(f"- リンク: {_link_for_work(entry.work)}")
    lines.append("")
    lines.extend(_render_4part_body(section_idx, entry_idx, entry))
    return lines


def _render_track_b_entry(section_idx: int, entry_idx: int, entry: OutputEntry) -> List[str]:
    lines = []
    lines.append(f"### {entry_idx + 1}. {entry.work.title}")
    lines.append("")
    lines.append(f"- **接続点**: {entry.label or '—'}")
    # F-70: the second factor is purpose_sim, not the judge's structural_depth; calling it
    # "構造" made readers take it for structural_depth (Gentner), the hollow gate's input.
    score_line = (
        f"- **セレンディピティ・スコア**: {entry.serendipity_score} "
        f"（距離 {entry.distance_score} × 目的の一致 {entry.structure_score}＝purpose_sim）"
    )
    if entry.structural_depth is not None:
        score_line += f"／構造の深さ {entry.structural_depth}（structural_depth・hollow ゲートにだけ使い、点数には入らない）"
    lines.append(score_line)
    lines.append(f"- 年: {entry.work.year}  |  掲載: {entry.work.venue}  |  被引用: {entry.work.cited_by_count}")
    lines.append(f"- リンク: {_link_for_work(entry.work)}")
    lines.append("")
    lines.extend(_render_4part_body(section_idx, entry_idx, entry))
    return lines


def render_markdown(doc: OutputDocument) -> str:
    lines = _lines_for_theme(doc.theme)

    has_track_sections = any(s.track in ("A", "B") for s in doc.sections)

    if has_track_sections:
        lines.append("## 目次")
        lines.append("")
        for section in doc.sections:
            lines.append(f"- {section.title}")
        lines.append("")

        for section_idx, section in enumerate(doc.sections):
            lines.append(f"## {section.title}")
            lines.append("")
            if not section.entries:
                lines.append("- （未収集）")
                lines.append("")
                continue
            for entry_idx, entry in enumerate(section.entries):
                if section.track == "B":
                    lines.extend(_render_track_b_entry(section_idx, entry_idx, entry))
                else:
                    lines.extend(_render_track_a_entry(section_idx, entry_idx, entry))
    else:
        # Legacy format
        lines.append("## 目次")
        lines.append("")
        for section in doc.sections:
            lines.append(f"- {section.title}")
        lines.append("")
        for section_idx, section in enumerate(doc.sections):
            lines.append(f"## {section.title}")
            lines.append("")
            if not section.entries:
                lines.append("- （未収集）")
                lines.append("")
                continue
            for entry_idx, entry in enumerate(section.entries):
                lines.append(f"- タイトル: {entry.work.title}")
                lines.append(f"- 年: {entry.work.year}")
                lines.append(f"- 掲載: {entry.work.venue}")
                lines.append(f"- 被引用: {entry.work.cited_by_count}")
                lines.append(f"- リンク: {_link_for_work(entry.work)}")
                lines.append("")
                lines.append(_auto_tag(section_idx, entry_idx, "RELATIONSHIP", "START"))
                lines.append("1) 関係性: ")
                lines.append(_auto_tag(section_idx, entry_idx, "RELATIONSHIP", "END"))
                lines.append(_auto_tag(section_idx, entry_idx, "SUMMARY", "START"))
                lines.append("2) 要約: ")
                lines.append(_auto_tag(section_idx, entry_idx, "SUMMARY", "END"))
                lines.append(_auto_tag(section_idx, entry_idx, "CAUTION", "START"))
                lines.append("3) 注意点: ")
                lines.append(_auto_tag(section_idx, entry_idx, "CAUTION", "END"))
                lines.append("")

    lines.append("## 付録")
    lines.append("")
    lines.append(f"- 取得日: {doc.collected_at or 'TBD'}")
    lines.append(f"- 検索条件: {doc.query or 'TBD'}")
    lines.append(f"- フィルタ条件: {doc.filter_policy or 'TBD'}")
    lines.append("")

    return "\n".join(lines)

"""Collection pipeline."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from src.core.models import ThemeInput, Work
from src.openalex.client import OpenAlexClient, OpenAlexConfig, OpenAlexError, refused_for_length
from src.openalex.parser import normalize_results
from src.fulltext.http import HttpFetcher
from src.openalex.abstract_lookup import lookup_abstract
from src.pipeline.filter import filter_retracted, filter_has_abstract, limit_count
from src.pipeline.bridges import annotate_bridge_signals
from src.pipeline.query import (
    ROUTE_FILTER,
    ROUTE_SEARCH,
    ROUTE_SEMANTIC,
    StructuredQuery,
    dominant_field_ids,
    dominant_topic_ids,
    keep_semantic_types,
    resolve_field_ids,
    structured_query_from_theme,
    structured_query_variants,
)
from src.pipeline.serendipity_query import (
    SEMANTIC_QUERY_RETRY_CHARS,
    SerendipitySpec,
    build_semantic_query,
    exclude_home_field,
    generate_serendipity_facets,
    keep_home_field,
    validate_semantic_results,
)


@dataclass
class CollectConfig:
    per_page: int = 50
    max_pages: int = 5
    mailto: Optional[str] = None
    relax_search: bool = True
    # F-18: give every facet a share of ``max_count`` instead of letting the first facets fill it.
    # False restores the pre-2026-08-28 behaviour (facets queried in order, loop breaks as soon as
    # the cap is reached — which structurally starved the LAST facet, i.e. the most distant one).
    facet_fair_share: bool = True
    # F-23/F-24: give every BRIDGE a share of ``max_count`` instead of ORing the whole pool into
    # one `cites:` filter (where the bridge with the most citers supplies most of the page — a
    # 71,804-citation hub swamped 85% of the pool on 2026-09-08). False restores the pre-2026-09-08
    # behaviour (one OR query, paged).
    bridge_fair_share: bool = True
    # F-32 (2026-09-22): also exclude, in the citation 2-hop scan, candidates whose primary Topic
    # is one the seed roster occupies (see query.dominant_topic_ids). The Field exclusion alone
    # let the theme's own subject through when OpenAlex files it under a sibling Field
    # ("Stock Market Forecasting Methods" -> Decision Sciences). False restores Field-only.
    home_topic_exclusion: bool = True
    # F-85-D (2026-11-16): when a bridge's page has more citers than its share, fill the share
    # with citers OUTSIDE the seeds' home Domain first (OpenAlex Domain>Field). The Field and
    # Topic exclusions leave the home's sibling Fields in, and those are the theory's users:
    # 1,680 candidates the callers scored over 28 runs, same-Domain sibling 81% anomaly
    # (Business/Accounting under a Finance home 96%, 0 useful) vs other-Domain 65%. Same-Domain
    # citers are deferred, not dropped (they fill any share the others cannot). False = page order.
    # 2026-12-01: default back to False (page order). seihai's production scores, 12 ON runs vs
    # 13 OFF runs: anomaly 78% vs 74% (lane-matched +6.3 pt, 4 of 6 lanes worse), which meets the
    # 11-16 revert condition. True stays available as an opt-in.
    home_domain_preference: bool = False
    # F-85-F (2026-12-04): OpenAlex Field ids the CALLER names as the theory's users rather than
    # its relatives. The 2-hop queries exclude them (like the home Field), so each bridge's share
    # is filled by other citers; only if the 60 slots cannot be filled that way does a last
    # backfill scan without this exclusion run. Measured on seihai's scores (30 bybridge runs,
    # 1,980 candidates): Business, Management and Accounting 505 candidates, anomaly 98%,
    # purpose_sim >= 0.35 2 of 505 -- the next-worst Field with 50+ candidates is 86%. Empty =
    # off (default). Differs from F-85-D (reverted 12-01), which deferred the whole home Domain
    # (Decision Sciences 67%, Mathematics 47% under the same Domain went back with Business).
    defer_field_ids: Tuple[str, ...] = ()
    # F-52 (2026-10-11): in the semantic Track B collection, a record whose abstract opens with
    # the same text as one already kept is the same paper under another OpenAlex id (a
    # repository copy titled "SUMMARY" or "….pdf", no DOI or a deposit DOI), which the
    # id / title / DOI checks cannot see. False restores the old behaviour.
    same_abstract_dedup: bool = True
    # F-72: in the semantic Track B collection, a record titled as a supplement of a paper
    # ("Additional file 3: of …", "Figure S1 from …") is not a candidate. False keeps them.
    supplement_title_exclusion: bool = True
    # F-89 (2026-11-17): in the semantic Track B collection, a facet's records in another
    # language than this one (OpenAlex `language`) go to the END of that facet's list, so they
    # take a slot only when the facet has no more records in this language. Callers scored 2,862
    # byserendipity candidates over 51 runs: non-English 66, anomaly 41% vs English 11%,
    # purpose_sim >= 0.35 12% vs 49%. Deferred, not dropped (8 of the 66 did reach 0.35).
    # Records without a language code count as this language.
    # OPT-IN (None = endpoint order): replaying 9 real calls on the same pages, the reorder swapped
    # 5 of ~514 candidates, none of them anomaly by the caller's own score (0.21-0.71, one the
    # 0.71 hit) -- the anomalous non-English records sit in short facets the reorder cannot touch.
    facet_language_preference: Optional[str] = None
    # F-89: the language counted as "own" for the facet breakdown's other-language count, which
    # is reported whether or not the reorder is on. None = not counted.
    facet_language_count: Optional[str] = "en"
    # F-92 (2026-11-21): a facet whose raw neighbours sit mostly in the home Field is rejected as
    # home_converged, records outside the home and all. llm-evolve 2026-11-20 aimed a facet at
    # random matrix theory (home Computer Science): 38 returned, 26 filed as CS Signal
    # Processing, so the 12 Mathematics records (optimal singular-value shrinkage, sums of
    # rectangular random matrices -- the theme's own question) were thrown away with them.
    # OPT-IN: True keeps such a facet's non-home records (the home exclusion still applies);
    # the breakdown says the facet converged. False = reject as before.
    keep_converged_facets: bool = False
    # F-33 (2026-09-25): the bybridge semantic seed leg re-sends a 504 until this many seconds
    # have passed (OpenAlexConfig.gateway_patience_sec). The endpoint's 504s come in streaks
    # that clear within minutes and are not charged to the daily budget; the leg supplied 0
    # seeds on 9/24 and 9/25 because three quick attempts all fell inside one streak. 0 = off.
    semantic_gateway_patience_sec: float = 180.0
    # F-33-S (2026-09-25): the same patience for byserendipity's semantic facet retrieval (same
    # endpoint, separate tool/stage so its effect is attributed separately). The streak is a
    # property of the endpoint, not of a facet: the first facet absorbs the warm-up, the rest
    # then pass. 0 = off (3 quick attempts, then the facet is reported as 取得失敗).
    facet_gateway_patience_sec: float = 180.0
    recover_missing_abstracts: bool = False


class Collector:
    def __init__(self, config: Optional[CollectConfig] = None) -> None:
        self.config = config or CollectConfig()
        self.client = OpenAlexClient(OpenAlexConfig(mailto=self.config.mailto))

    def collect(self, theme: ThemeInput) -> List[Work]:
        sq = structured_query_from_theme(theme)
        return _collect_with_fallback(
            self.client, sq, per_page=self.config.per_page, max_pages=self.config.max_pages
        )


def _page_through(client, sq: StructuredQuery, *, per_page: int, max_pages: int) -> List[Work]:
    """Page through one StructuredQuery, stopping at the first empty page."""
    works: List[Work] = []
    for page in range(1, max_pages + 1):
        payload = client.get(sq.to_params(per_page=per_page, page=page))
        page_works = normalize_results(payload)
        works.extend(page_works)
        if not page_works:
            break
    return works


def _collect_with_fallback(client, sq: StructuredQuery, *, per_page: int, max_pages: int) -> List[Work]:
    """Run a field-scoped query; if a ``filter`` route returns nothing, retry as generic search.

    This is the recall floor: a precise ``title_and_abstract.search`` can legitimately miss a
    thin theme, so an empty filter result transparently falls back to the legacy generic-search
    behaviour instead of returning zero candidates.
    """
    works = _page_through(client, sq, per_page=per_page, max_pages=max_pages)
    if not works and sq.route == ROUTE_FILTER:
        works = _page_through(client, sq.fallback(), per_page=per_page, max_pages=max_pages)
    return works


def collect_candidates(theme: ThemeInput, config: Optional[CollectConfig] = None) -> List[Work]:
    collector = Collector(config)
    return collector.collect(theme)


# --- Pseudo-relevance feedback (PRF) for near-field seed collection ---------
# PRF research selects feedback terms by dropping CORPUS-common terms (those in >10% of documents)
# then ranking the rest. contra has no corpus document-frequency index, so this static list of
# high-frequency, low-information English + academic-boilerplate words is the precision guard that
# keeps the mined expansion anchored to the topic's distinctive vocabulary instead of generic noise.
_PRF_STOPWORDS = frozenset("""
a an the of in on at to for from by with without within into over under between among and or not
but as is are was were be been being this that these those it its their our your we they he she his
her them us you which who whom whose what when where why how can could may might will would shall
should must do does did done has have had having than then so such both each any all some no nor
only own same other another more most much many few less least very too also however therefore thus
hence moreover furthermore using used use based via per across about above after before during while
study studies paper papers result results method methods methodology approach approaches model
models framework frameworks analysis analyses data dataset datasets propose proposed novel new
performance evaluation evaluate experiment experiments experimental research problem problems system
systems application applications technique techniques work works present presents introduce
introduced provide provides show shows shown demonstrate high low large small significant
significantly effect effects different various recent state art toward towards
""".split())

_PRF_TOKEN_RE = re.compile(r"[a-z][a-z\-]{2,}")   # >=3 alpha chars, internal hyphen ok, drop numbers
_PRF_MIN_SEEDS = 5     # need enough relevance-set docs for the seed-DF signal to be stable
_PRF_SEED_POOL = 20    # mine salient terms from at most this many top seeds
_PRF_TOP_K = 6         # expansion terms to add (kept small: reformulation, not blind expansion)


def _salient_terms(
    seeds: List[Work],
    existing_terms: Iterable[str],
    *,
    top_k: int = _PRF_TOP_K,
    min_seed_df: int = 2,
) -> List[str]:
    """Mine salient home-domain terms from the top seeds (Rocchio/RM3-style relevance feedback).

    Treats the top seeds as the relevance set: a term recurring across MANY seeds (high in-set
    document frequency) is salient to the topic. Ranks by seed-DF (then total frequency), dropping
    stopwords/boilerplate, terms already in the query, and singletons (seed_df < ``min_seed_df``),
    and returns the top ``top_k``. Pure/deterministic — no LLM, no network.
    """
    have: Set[str] = set()
    for t in existing_terms:
        have.update(_PRF_TOKEN_RE.findall((t or "").lower()))
    seed_df: Counter = Counter()
    total_tf: Counter = Counter()
    for w in seeds:
        toks = _PRF_TOKEN_RE.findall(f"{w.title or ''} {w.abstract or ''}".lower())
        for tok in toks:
            total_tf[tok] += 1
        for tok in set(toks):
            seed_df[tok] += 1
    ranked = [
        (df, total_tf[tok], tok)
        for tok, df in seed_df.items()
        if df >= min_seed_df and tok not in _PRF_STOPWORDS and tok not in have
    ]
    ranked.sort(key=lambda x: (-x[0], -x[1], x[2]))
    return [tok for _, _, tok in ranked[:top_k]]


def collect_and_filter(
    theme: ThemeInput,
    config: Optional[CollectConfig] = None,
    *,
    max_count: int = 500,
    require_abstract: bool = True,
    use_assumption_queries: bool = True,
    use_prf: bool = True,
    home_field_ids: Optional[List[str]] = None,
) -> List[Work]:
    """Near-field lexical collection (keyword ladder + assumption queries + PRF).

    ``home_field_ids`` (F-13, 2026-08-28): when given, every query in the run — ladder rungs,
    assumption queries, PRF expansions, and the generic-search fallbacks — carries a
    ``primary_topic.field.id`` scope, so a homograph collision ('trade' -> trade policy,
    'sequential' -> consumer credit) cannot pull the roster into another discipline at the
    database layer. Empty/None keeps the historical unscoped behaviour (fail-open: an
    unresolvable ``scope.field`` must not turn into zero recall).
    """
    cfg = config or CollectConfig()
    collector = Collector(cfg)
    collected: List[Work] = []
    seen_ids: Set[str] = set()
    scope_ids = [str(f) for f in (home_field_ids or []) if f]

    def _scoped(sq: StructuredQuery) -> StructuredQuery:
        if scope_ids and not sq.field_ids:
            sq.field_ids = list(scope_ids)
        return sq

    def _absorb(sq: StructuredQuery, *, fallback: bool = True) -> bool:
        """Collect one query, filter, dedup into `collected`. Returns True when max_count reached.

        ``fallback=False`` skips the generic-search recall floor: a too-narrow query then yields
        nothing instead of degrading to a loose full-text match (used for PRF, where the
        generic-search fallback on an over-constrained expansion is the source of topic drift).
        """
        runner = _collect_with_fallback if fallback else _page_through
        works = runner(collector.client, sq, per_page=cfg.per_page, max_pages=cfg.max_pages)
        works = filter_retracted(works)
        if require_abstract:
            works = filter_has_abstract(works)
        for w in works:
            if w.id in seen_ids:
                continue
            seen_ids.add(w.id)
            collected.append(w)
            if len(collected) >= max_count:
                return True
        return False

    base_variants = (
        structured_query_variants(theme) if cfg.relax_search
        else [structured_query_from_theme(theme)]
    )
    # Assumption queries are sentence-like LLM output, so they run as generic full-text
    # (route="search") rather than being squeezed into a field-scoped phrase filter.
    base_anchors = {sq.anchor_string() for sq in base_variants}
    assumption_queries = generate_assumption_queries(theme) if use_assumption_queries else []
    assumption_variants = [
        StructuredQuery(anchor_terms=[q], route=ROUTE_SEARCH)
        for q in assumption_queries
        if q and q not in base_anchors
    ]

    for sq in base_variants + assumption_variants:
        if _absorb(_scoped(sq)):
            return collected

    # Pseudo-relevance feedback (PRF): the user's keywords are an incomplete description of the
    # topic, so when the initial near-field retrieval is THIN, mine the top seeds for salient
    # home-domain vocabulary the keywords missed and run anchored expansion queries to lift recall.
    # This is the home-vocabulary expansion PRF was reassigned to — away from bybridge, whose
    # cross-domain goal it conflicts with (DECISION_LOG 2026-06-23 Phase 2). Each expansion stays
    # anchored to the primary keyword so it REFORMULATES toward the topic rather than drifting
    # (strategy §1.3: reformulation over blind expansion). It only fires below max_count, so broad
    # themes that already fill the pool pay nothing.
    if use_prf and _PRF_MIN_SEEDS <= len(collected) < max_count:
        # Anchor each expansion on the SINGLE head keyword (the topic's most precise term), not the
        # full keyword conjunction: head+salient stays on-topic and returns real field-scoped hits,
        # whereas anchoring on every keyword over-constrains the filter and forces the drift-prone
        # generic fallback (which is disabled here via fallback=False).
        head = next((t for t in theme.keywords.include if t), None)
        primary_anchor = [head] if head else [theme.scope.field]
        existing = list(theme.keywords.include) + [theme.scope.field, theme.goal]
        for term in _salient_terms(collected[:_PRF_SEED_POOL], existing):
            if _absorb(_scoped(StructuredQuery(anchor_terms=primary_anchor + [term])), fallback=False):
                return collected

    return limit_count(collected, max_count)


# F-13 semantic leg, 2026-09-11 probe (real API): a 1,575-char English query returns HTTP 400
# while 1,437 chars succeeds, so the query is cut at a sentence end below this many characters.
_SEMANTIC_SEED_MAX_CHARS = 1200
# Share of non-ASCII letters above which the theme prose is treated as non-English. The
# embedding endpoint matches LANGUAGE before meaning: Japanese seihai themes came back 48-92%
# Japanese-language records (2026-09-11 probe), which the abstract / home-Field / seed_language
# gates then remove — the leg supplied 0 seeds in 4/4 runs under the Economics home Field.
_SEMANTIC_NON_LATIN_SHARE = 0.3

SEMANTIC_SOURCE_OVERRIDE = "seed_semantic_text"
SEMANTIC_SOURCE_PROSE = "theme_prose"
SEMANTIC_SOURCE_KEYWORDS = "keywords"


def _non_latin_share(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if ord(c) > 0x24F) / len(letters)


def _cap_query_chars(text: str, limit: int = _SEMANTIC_SEED_MAX_CHARS) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    cut = max(head.rfind(". "), head.rfind("。"))
    return head[: cut + 1] if cut > limit // 2 else head


def semantic_seed_query_text(theme: ThemeInput, override: Optional[str] = None) -> Dict[str, Any]:
    """Choose what the semantic seed leg sends to ``search.semantic``, and say why.

    Order: a caller-written English pseudo-abstract (``seed_semantic_text``) > the theme prose
    when it is Latin-script > the English ``keywords.include`` when the prose is not (a
    Japanese query retrieves Japanese-language records, not the subject) > the prose anyway
    when there are no keywords. The returned ``source`` is shown in the diagnostics so a
    zero-supply leg can be traced to its query instead of read as "the theme is saturated".
    """
    prose = " ".join(t for t in (theme.theme_overview, theme.goal, theme.why_problem) if t).strip()
    share = _non_latin_share(prose)
    if override and override.strip():
        text, source = override, SEMANTIC_SOURCE_OVERRIDE
    elif share <= _SEMANTIC_NON_LATIN_SHARE:
        text, source = prose, SEMANTIC_SOURCE_PROSE
    else:
        kws = [k for k in theme.keywords.include if k and _non_latin_share(k) <= _SEMANTIC_NON_LATIN_SHARE]
        text, source = (" ".join(kws), SEMANTIC_SOURCE_KEYWORDS) if kws else (prose, SEMANTIC_SOURCE_PROSE)
    capped = _cap_query_chars(text)
    return {"text": capped, "source": source, "prose_non_latin_share": share,
            "truncated": len(capped) < len(" ".join(text.split()))}


def collect_seeds_semantic_report(
    theme: ThemeInput,
    config: Optional[CollectConfig] = None,
    *,
    max_count: int = 60,
    home_field_ids: Optional[List[str]] = None,
    text_override: Optional[str] = None,
    keep_offfield: bool = True,
) -> tuple:
    """:func:`collect_seeds_semantic` plus a per-stage account of where the leg's supply went.

    The report (``source``/``chars``/``raw``/``languages``/``dropped_no_abstract``/
    ``dropped_home_field``/``supplied``/``error``) exists because "semantic レッグ供給 0 件" was
    observed five times (8/31–9/11) with no way to tell an endpoint failure from a language
    mismatch from a Field cut — the old path only ``print``-ed failures to the server's stdout.
    """
    cfg = config or CollectConfig()
    q = semantic_seed_query_text(theme, text_override)
    report: Dict[str, Any] = {
        "source": q["source"], "chars": len(q["text"]), "truncated": q["truncated"],
        "prose_non_latin_share": q["prose_non_latin_share"], "raw": 0, "languages": {},
        "dropped_no_abstract": 0, "dropped_home_field": 0, "offfield_demoted": 0,
        "keep_offfield": keep_offfield, "supplied": 0, "error": None, "gateway_wait": None,
    }
    if not q["text"]:
        return [], report
    collector = Collector(cfg)
    client_cfg = getattr(collector.client, "config", None)
    if client_cfg is not None:
        client_cfg.gateway_patience_sec = max(0.0, cfg.semantic_gateway_patience_sec)
    sq = StructuredQuery(anchor_terms=[q["text"]], route=ROUTE_SEMANTIC, work_type="article")
    try:
        payload = collector.client.get(sq.to_params(per_page=min(cfg.per_page, 50), page=1))
    except OpenAlexError as exc:
        report["error"] = str(exc)
        report["gateway_wait"] = getattr(collector.client, "last_gateway_wait", None)
        return [], report
    report["gateway_wait"] = getattr(collector.client, "last_gateway_wait", None)
    # F-39: the type filter is applied here, not by the endpoint (it timed the endpoint out).
    raw = keep_semantic_types(filter_retracted(normalize_results(payload)), sq.work_type)
    report["raw"] = len(raw)
    report["languages"] = dict(Counter(w.language or "?" for w in raw).most_common(4))
    with_abstract = filter_has_abstract(raw)
    report["dropped_no_abstract"] = len(raw) - len(with_abstract)
    # F-27 (2026-09-12): the hard home-Field keep threw away this leg's BEST seeds. Measured
    # on three fixtures with home=Economics: rare-event simulation for heavy tails, GP bloat /
    # behavioural-diversity work, and covariance-penalty backtest-overfitting papers were all
    # dropped because OpenAlex files them under Decision Sciences / Computer Science /
    # Mathematics. This leg is selected by embedding proximity to the theme text, so subject
    # nearness is already enforced — a 26-way Field label is a coarser second filter that the
    # F-13-I instrument itself says "is not subject fit". Home-Field works are now ranked
    # FIRST and off-Field ones follow instead of being discarded; the fair-share merge still
    # caps how many of them reach the roster. `keep_offfield=False` restores the hard keep.
    kept = keep_home_field(with_abstract, home_field_ids or [])
    report["dropped_home_field"] = len(with_abstract) - len(kept)
    if keep_offfield and home_field_ids:
        kept_ids = {w.id for w in kept}
        offfield = [w for w in with_abstract if w.id not in kept_ids]
        report["offfield_demoted"] = len(offfield)
        kept = kept + offfield
    out = kept[:max_count]
    report["supplied"] = len(out)
    return out, report


def collect_seeds_semantic(
    theme: ThemeInput,
    config: Optional[CollectConfig] = None,
    *,
    max_count: int = 60,
    home_field_ids: Optional[List[str]] = None,
    text_override: Optional[str] = None,
    keep_offfield: bool = True,
) -> List[Work]:
    """Semantic near-field seed retrieval: the theme's own prose -> ``search.semantic`` (F-13).

    The lexical seed path matches a handful of keywords by surface form, so it never sees the
    theme's actual subject ("the theme's subject is diversity maintenance, but the seed search
    pulls on 'trade'"). This is the complementary leg: the full theme description (overview +
    goal + why) is one long pseudo-document query against OpenAlex's embedding endpoint — the
    same route whose 80-word facet queries land on-topic for the SAME themes where the lexical
    seed roster drifts (F-16/F-18 evidence). Home-Field keeping runs client-side (the endpoint
    400s on field filters); works without a field id are kept, and failures return [] so the
    lexical path always remains the floor (fail-open). Non-English prose is replaced by the
    English keywords (or a caller-supplied ``text_override``) — see
    :func:`semantic_seed_query_text`.
    """
    return collect_seeds_semantic_report(
        theme, config, max_count=max_count, home_field_ids=home_field_ids,
        text_override=text_override, keep_offfield=keep_offfield,
    )[0]


def merge_seed_pools(lexical: List[Work], semantic: List[Work], max_count: int) -> List[Work]:
    """Round-robin merge of the lexical and semantic seed pools, deduped by id (F-13).

    Same fair-share doctrine as ``_interleave_facet_buckets`` (F-18): both retrieval legs own a
    share of the cap, and a thin leg donates its unused slots — so the merge never yields fewer
    seeds than either leg alone, it only changes WHICH ones fill the roster.
    """
    seen: Set[str] = set()
    lex_bucket: List[Work] = []
    sem_bucket: List[Work] = []
    for w in lexical:
        if w.id not in seen:
            seen.add(w.id)
            lex_bucket.append(w)
    for w in semantic:
        if w.id not in seen:
            seen.add(w.id)
            sem_bucket.append(w)
    return _interleave_facet_buckets([lex_bucket, sem_bucket], max_count)


def filter_by_used_ids(
    works: List[Work],
    used_ids: Set[str],
    used_titles: Optional[Set[str]] = None,
    used_dois: Optional[Set[str]] = None,
) -> List[Work]:
    """Drop works already surfaced in a prior run, matching on id OR norm_title OR DOI."""
    titles = used_titles or set()
    dois = used_dois or set()
    out: List[Work] = []
    for w in works:
        if w.id in used_ids:
            continue
        nt = _norm_title(w.title)
        if nt and nt in titles:
            continue
        nd = _norm_doi(w.doi)
        if nd and nd in dois:
            continue
        out.append(w)
    return out


_TRACK_B_DOMAIN_COUNT = 5


def _theme_anchor(theme: ThemeInput) -> str:
    """The theme's core concept, used only by the LLM-failure fallback queries."""
    if theme.keywords.include:
        return theme.keywords.include[0]
    if theme.goal:
        return theme.goal
    return theme.scope.field


def _clean_query(q: str) -> str:
    """Strip quotes and the literal cross-product token ('x'/'X'/'×') the LLM may emit.

    The LLM sometimes verbalises 'combine (a) with (b)' as 'a x b'; that literal 'x'
    leaks into the OpenAlex search and skews results, so remove it (Step 9 Phase 2, B-1a).
    """
    q = q.strip().strip('"').strip("'")
    for sep in (" x ", " X ", " × "):
        q = q.replace(sep, " ")
    q = q.replace("×", " ")
    return " ".join(q.split())


def _norm_title(title: Optional[str]) -> str:
    """Normalise a title for near-duplicate detection: lowercase, take text before ':'.

    Catches conference/journal variants like 'COEVOLVE' vs 'COEVOLVE: a joint point
    process model ...' that carry different OpenAlex IDs (Step 9 Phase 2, B-2).
    """
    t = (title or "").lower().split(":")[0]
    return " ".join(t.split())


_ABSTRACT_KEY_CHARS = 200
# F-69 (survey 2026-10-21): a working-paper record opened "Preliminary and incomplete We study…"
# while its later version opened "We study…" (W7097503115/W7100969747).
_ABSTRACT_LABEL = re.compile(
    r"^(?:(?:abstract|summary|preliminary and incomplete|preliminary draft)\b[\s:.\-–—]*)+")


def _abstract_key(abstract: Optional[str]) -> str:
    """The opening of an abstract, letters and digits only, for same-paper detection (F-52).

    Empty when the abstract is too short to identify a paper (or is not in Latin script), so
    such records are never merged on this key.

    A leading "Abstract"/"Summary" label is dropped first (F-63): a repository copy that opens
    "Abstract: Under healthy conditions…" kept a key 8 letters out of step with the journal
    record that opens "Under healthy conditions…" (survey 2026-10-15, W7100622646/W1824152488).
    """
    a = _ABSTRACT_LABEL.sub("", (abstract or "").lower().lstrip())
    a = re.sub(r"[^a-z0-9]+", "", a)
    return a[:_ABSTRACT_KEY_CHARS] if len(a) >= _ABSTRACT_KEY_CHARS else ""


def _record_standing(work: Work) -> tuple:
    """Which of two records of one paper to keep: the one with a DOI, then the more cited."""
    return (bool(work.doi), int(work.cited_by_count or 0))


def language_matches(work: Work, preferred: str) -> bool:
    """True when the record is in ``preferred`` or carries no language code (F-89)."""
    lang = (work.language or "").strip().lower()
    return not lang or lang == preferred.strip().lower()


def _norm_doi(doi: Optional[str]) -> str:
    """Normalise a DOI for cross-run dedup: lowercase, strip the resolver URL prefix."""
    if not doi:
        return ""
    d = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if d.startswith(prefix):
            return d[len(prefix):]
    return d


def generate_track_b_queries(theme: ThemeInput, model: str = "gpt-4o-mini", n: int = _TRACK_B_DOMAIN_COUNT) -> List[str]:
    """Generate N Track B queries that target a STRUCTURAL analog, not the theme's topic.

    The earlier design crossed each distant domain with the theme's surface keyword
    (e.g. 'information diffusion'). But that keyword is the theme's OWN central
    phenomenon, so OpenAlex full-text search dragged results back into the home domain
    (or into generic papers sharing the polysemous word). Instead we ask the model to
    first infer the theme's ABSTRACT RELATIONAL STRUCTURE (a bifurcation/threshold/
    feedback/rate-limiting dynamic) and cross each distant domain with THAT structural
    aspect — never with the theme's surface topic words (Step 9 Phase 2, B-1b).
    Queries are plain keyword strings; any literal 'x'/'×' cross token is stripped.
    """
    from src.openai_client import OpenAIError, extract_output_text, responses_create

    payload = {
        "model": model,
        "input": [
            {
                "role": "system",
                "content": (
                    f"You generate {n} OpenAlex academic search queries for finding papers in a "
                    "DISTANT domain that share a transferable RELATIONAL STRUCTURE with a research "
                    "theme (a feedback loop, a branching/bifurcation condition, a threshold/contagion "
                    "dynamic, a rate-limiting-under-constraints mechanism) — NOT surface keywords.\n"
                    "STEP 1 (internal): infer the theme's ABSTRACT relational structure — the shape "
                    "of its problem, stripped of its topic words.\n"
                    f"STEP 2: write {n} queries, each combining (a) a concept from a DISTINCT distant "
                    f"domain with (b) a term naming that abstract structural aspect. Use {n} DIFFERENT "
                    "distant domains.\n"
                    "HARD CONSTRAINTS:\n"
                    "- NEVER put the theme's own field or surface keywords (given below) in any query.\n"
                    "- Do NOT target the theme's own phenomenon or population — that is too near.\n"
                    "- Each query is 3-5 plain keywords. Do NOT write a literal 'x', 'X', or '×' "
                    "between terms — just separate keywords with spaces.\n"
                    f"Return exactly {n} lines, one query per line, no numbering or extra text."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Research theme: {theme.theme_overview[:300]}\n"
                    f"Theme's goal: {theme.goal}\n"
                    f"Theme's own field (too near, avoid): {theme.scope.field}\n"
                    f"Theme's surface keywords (too near, NEVER put in a query): "
                    f"{', '.join(theme.keywords.include)}\n\n"
                    f"Infer the theme's abstract relational structure, then generate {n} queries "
                    "(distant domain concept + that structural aspect), each in a different distant "
                    "domain that does NOT study the theme's own phenomenon. Plain keywords only, "
                    "no 'x' token, do not repeat domains."
                ),
            },
        ],
        "temperature": 0.9,
    }
    try:
        response = responses_create(payload)
        text = extract_output_text(response).strip()
        queries = [_clean_query(q) for q in text.splitlines() if q.strip()]
        queries = [q for q in queries if q]
        if queries:
            return queries[:n]
    except OpenAIError:
        pass
    anchor = _theme_anchor(theme)
    return [
        f"{anchor} feedback loop",
        f"{anchor} habit formation",
        f"{anchor} recovery from failure",
        f"{anchor} foraging behavior",
        f"{anchor} skill acquisition curve",
    ]


def generate_track_b_query(theme: ThemeInput, model: str = "gpt-4o-mini") -> str:
    """Generate a single cross-domain query (kept for backward compatibility)."""
    queries = generate_track_b_queries(theme, model, n=1)
    return queries[0] if queries else (theme.keywords.include[0] if theme.keywords.include else theme.scope.field)


def generate_assumption_queries(theme: ThemeInput, model: str = "gpt-4o-mini") -> List[str]:
    """Generate one OpenAlex search query per assumption in the theme input."""
    from src.openai_client import OpenAIError, extract_output_text, responses_create

    if not theme.assumptions:
        return []

    assumptions_text = "\n".join(f"- {a}" for a in theme.assumptions)
    payload = {
        "model": model,
        "input": [
            {
                "role": "system",
                "content": (
                    "You convert research assumptions into concise OpenAlex academic search queries. "
                    "Return exactly one query per assumption, one per line, 3-6 keywords each. "
                    "No numbering, no extra text."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Research theme: {theme.theme_overview[:200]}\n"
                    f"Domain: {theme.scope.field}\n\n"
                    f"Assumptions:\n{assumptions_text}\n\n"
                    "Convert each assumption into a focused OpenAlex search query."
                ),
            },
        ],
        "temperature": 0.3,
    }
    try:
        response = responses_create(payload)
        text = extract_output_text(response).strip()
        queries = [q.strip().strip('"').strip("'") for q in text.splitlines() if q.strip()]
        return [q for q in queries if q][: len(theme.assumptions)]
    except OpenAIError:
        return []


def _strip_openalex_id(raw: Optional[str]) -> str:
    """Reduce a full OpenAlex id URL to its bare id ('https://openalex.org/C1' -> 'C1')."""
    if not raw:
        return ""
    return str(raw).rsplit("/", 1)[-1]


_BRIDGE_SEED_SHARE = 4          # a single seed may claim at most cap // 4 of the bridge pool
_DUP_REF_JACCARD = 0.9          # ref-set overlap above which two seed records are the same work
_DUP_REF_MIN = 10               # ...but only when both sides cite enough refs for that to mean something


# F-69 (survey 2026-10-21): a version record carries its status or citation after a period
# ("…imperfect information. Working paper" / "…information. Finance and Stochastics",
# "…stuttering chains. PLoS Comput Biol 2013"). A short tail after ". " is cut like the
# subtitle after ':' (_norm_title), unless it numbers a part ("Part II", "I. Traits…").
_TITLE_TAIL = re.compile(r"\.\s+([^.]{1,60})$")
_TITLE_TAIL_PART = re.compile(r"^(?:part|vol|volume|chapter|section|[ivx]+|\d)\b", re.I)


def _title_match_key(title: Optional[str]) -> str:
    """The key semantic collection compares titles by (F-67 punctuation, F-69 version tail)."""
    t = str(title or "")
    m = _TITLE_TAIL.search(t)
    if (m and len(m.group(1).split()) <= 6 and len(t[:m.start()].split()) >= 4
            and not _TITLE_TAIL_PART.match(m.group(1))):
        t = t[:m.start()]
    return _norm_title_key(_norm_title(t))


def _norm_title_key(title: Optional[str]) -> str:
    """Case/punctuation/entity-insensitive title key ('A&amp;B: x!' -> 'a b x')."""
    t = re.sub(r"&[a-z]+;", " ", str(title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _norm_doi_key(doi: Optional[str]) -> str:
    d = str(doi or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if d.startswith(prefix):
            return d[len(prefix):]
    return d


def _seed_group_ids(seeds: List[Work], per_seed_refs: List[List[str]]) -> List[int]:
    """Group index per seed; DUPLICATE RECORDS OF THE SAME WORK SHARE ONE INDEX.

    F-07 (``docs/field_observations_seihai.md``): the same conference proceedings entered the
    seed set twice under two DOIs, so its 150 references were "cited by 2 seeds" and swallowed
    the whole shared-reference tier. "Cited by >=2 seeds = a strong bridge" only holds when the
    seeds are distinct works, so duplicates are folded before anything is counted.

    Folded when any of: identical normalised DOI, identical normalised title, or near-identical
    reference sets (Jaccard >= 0.9 over >= 10 refs each — two records of one work list the same
    bibliography; two genuinely different papers essentially never do).
    """
    n = len(seeds)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)   # keep the earliest seed as representative

    by_doi: dict = {}
    by_title: dict = {}
    for i, seed in enumerate(seeds):
        dk = _norm_doi_key(seed.doi)
        if dk:
            if dk in by_doi:
                union(by_doi[dk], i)
            else:
                by_doi[dk] = i
        tk = _norm_title_key(seed.title)
        if tk:
            if tk in by_title:
                union(by_title[tk], i)
            else:
                by_title[tk] = i

    ref_sets = [set(refs) for refs in per_seed_refs]
    for i in range(n):
        if len(ref_sets[i]) < _DUP_REF_MIN:
            continue
        for j in range(i + 1, n):
            if len(ref_sets[j]) < _DUP_REF_MIN or find(i) == find(j):
                continue
            inter = len(ref_sets[i] & ref_sets[j])
            if not inter:
                continue
            if inter / len(ref_sets[i] | ref_sets[j]) >= _DUP_REF_JACCARD:
                union(i, j)

    roots: dict = {}
    out: List[int] = []
    for i in range(n):
        r = find(i)
        if r not in roots:
            roots[r] = len(roots)
        out.append(roots[r])
    return out


def _bridge_pool_from_seeds(
    seeds: List[Work],
    cap: int = 50,
    *,
    per_seed_share: int = _BRIDGE_SEED_SHARE,
) -> List[str]:
    """Pick up to `cap` bridge works (the referenced_works of the near-field seeds).

    Bridges are the shared references through which a 2-hop citation scan crosses field
    boundaries. References cited by MULTIPLE seeds rank first (a stronger bridge); the
    remaining refs are then taken round-robin across seeds so every seed contributes
    bridges (diversity), instead of one reference-heavy seed dominating the pool.

    Two guards keep that diversity promise honest (F-07):

    * duplicate seed records are folded into one group first (:func:`_seed_group_ids`), so a
      work that appears twice cannot manufacture a "shared" reference tier by itself;
    * each group may claim at most ``cap // per_seed_share`` slots **in both tiers**. Without
      this the shared tier could fill `cap` on its own and the round-robin — the actual
      diversity guarantee — would never run. The quota is a fairness rule, not a ceiling: when
      no other seed has refs left to offer, a final backfill fills the pool as before, so a
      single-seed (or reference-poor) input still yields a full pool.
    """
    per_seed: List[List[str]] = []
    for seed in seeds:
        refs: List[str] = []
        for r in (seed.referenced_works or []):
            if r and r not in refs:  # dedupe within a single seed, keep order
                refs.append(r)
        per_seed.append(refs)

    groups = _seed_group_ids(seeds, per_seed)
    n_groups = (max(groups) + 1) if groups else 0

    # Per-group ordered ref list + per-ref owning group (first group, in seed order, to list it).
    per_group: List[List[str]] = [[] for _ in range(n_groups)]
    owner: dict = {}
    counts: dict = {}
    first_seen: List[str] = []
    fs_set: Set[str] = set()
    for i, refs in enumerate(per_seed):
        g = groups[i]
        for r in refs:
            if r not in per_group[g]:
                per_group[g].append(r)
                counts[r] = counts.get(r, 0) + 1        # counted once per GROUP, not per record
            if r not in fs_set:
                fs_set.add(r)
                owner[r] = g
                first_seen.append(r)

    # One group has nothing to be fair to -> no quota (keeps the legacy single-seed behaviour).
    quota = cap if n_groups <= 1 else max(1, cap // max(1, per_seed_share))
    used = [0] * n_groups

    selected: List[str] = []
    seen: Set[str] = set()

    def take(ref: str, g: int) -> None:
        seen.add(ref)
        used[g] += 1
        selected.append(ref)

    # 1) shared refs first (cited by >=2 distinct seed works), most-shared first, ties by first-seen
    for r in sorted((x for x in first_seen if counts[x] >= 2), key=lambda x: -counts[x]):
        if len(selected) >= cap:
            break
        g = owner[r]
        if r not in seen and used[g] < quota:
            take(r, g)
    # 2) remaining refs round-robin across seed groups
    idxs = [0] * n_groups
    while len(selected) < cap:
        progressed = False
        for g in range(n_groups):
            if used[g] >= quota:
                continue
            while idxs[g] < len(per_group[g]):
                r = per_group[g][idxs[g]]
                idxs[g] += 1
                if r not in seen:
                    take(r, g)
                    progressed = True
                    break
            if len(selected) >= cap:
                break
        if not progressed:
            break
    # 3) backfill — the quota must not shrink the pool when nobody else can fill it
    if len(selected) < cap:
        for r in first_seen:
            if len(selected) >= cap:
                break
            if r not in seen:
                take(r, owner[r])
    return selected


def _seed_l0_concept_ids(seeds: List[Work]) -> List[str]:
    """Bare L0 (root-domain) concept ids of the seeds, deduped — the home domain to exclude."""
    out: List[str] = []
    seen: Set[str] = set()
    for seed in seeds:
        for tag in seed.concept_tags:
            if tag.level == 0:
                cid = _strip_openalex_id(tag.id)
                if cid and cid not in seen:
                    seen.add(cid)
                    out.append(cid)
    return out


_BRIDGE_QUOTA_DIVISOR = 10      # a single bridge may supply at most max_count // 10 candidates

# OpenAlex's four Domains over its 26 Fields (ids are stable: openalex.org/fields/<id>).
FIELD_DOMAIN: Dict[str, str] = {
    **{f: "1" for f in ("11", "13", "24", "28", "30")},                                # Life Sciences
    **{f: "2" for f in ("12", "14", "18", "20", "32", "33")},                          # Social Sciences
    **{f: "3" for f in ("15", "16", "17", "19", "21", "22", "23", "25", "26", "31")},  # Physical Sciences
    **{f: "4" for f in ("27", "29", "34", "35", "36")},                                # Health Sciences
}
DOMAIN_NAMES: Dict[str, str] = {"1": "Life Sciences", "2": "Social Sciences",
                                "3": "Physical Sciences", "4": "Health Sciences"}


def work_domain_id(work: Work) -> Optional[str]:
    """OpenAlex Domain id of a work's primary Topic Field, or None when it is not filed."""
    fid = (getattr(work, "source_meta", None) or {}).get("primary_topic_field_id")
    return FIELD_DOMAIN.get(str(fid)) if fid else None


def _citation_query(
    bridges: Sequence[str],
    seeds: List[Work],
    home_field_ids: List[str],
    max_refs: int,
    home_topic_ids: Optional[List[str]] = None,
    extra_field_ids: Sequence[str] = (),
) -> StructuredQuery:
    """The 2-hop candidate query for one bridge (or the whole pool), with home-domain exclusion.

    ``extra_field_ids`` (F-85-F): Fields the caller deferred, excluded alongside the home Field.

    Home-domain exclusion (Phase 2): prefer the seeds' dominant primary_topic Field — OpenAlex's
    active taxonomy and *less* aggressive than L0 concepts (it only drops papers whose PRIMARY
    field is home, keeping cross-listed cross-domain work). Fall back to L0 concepts when the
    seeds carry no primary_topic (older data) so exclusion is never silently lost.
    """
    return StructuredQuery(
        cites=list(bridges),
        exclude_field_ids=list(home_field_ids) + [f for f in extra_field_ids if f not in home_field_ids],
        exclude_concept_ids=[] if home_field_ids else _seed_l0_concept_ids(seeds),
        exclude_topic_ids=list(home_topic_ids or []),
        work_type="article",
        max_referenced_works=max_refs,
    )


def collect_citation_candidates(
    seeds: List[Work],
    config: Optional[CollectConfig] = None,
    *,
    max_count: int = 60,
    used_ids: Optional[Set[str]] = None,
    bridge_cap: int = 50,
    max_refs: int = 100,
    bridges: Optional[Iterable[str]] = None,
    per_bridge_cap: Optional[int] = None,
    stats: Optional[Dict[str, Any]] = None,
) -> List[Work]:
    """Citation 2-hop scan: papers citing the seeds' references but OUTSIDE the seeds' domain.

    seed --cites--> bridge (shared reference) <--cites-- candidate. Candidates that cite the
    same foundational works as the near-field seeds, yet carry none of the seeds' L0 root
    concepts, are structurally linked yet cross-domain — exactly what surface keyword search
    misses. `type:article` and `referenced_works_count:<max_refs` drop reviews / intro-citation
    dumps (the false-bridge traps). Seeds and `used_ids` are never returned.

    **Per-bridge fair share (F-23/F-24, 2026-09-08).** The pool used to be ORed into a single
    ``cites:`` filter and paged. An OR set is sampled in proportion to its members' sizes, so the
    bridge with the most citers supplies most of the page: measured 62% of the pool on one
    bridge (``R: A Language and Environment for Statistical Computing``, 353k cites) and 85% on
    another (``Theory of the firm``, 72k cites), with the remaining candidates split among 3-5
    bridges out of a 50-bridge pool. The 2026-08-22 head-window diversification only re-ordered
    what this stage had already collected, so it fixed the *display* and left the *pool* built by
    one hub. Here each bridge is queried on its own and may claim at most ``per_bridge_cap``
    candidates, walked in pool order (most-seed-shared bridges first). The legacy OR scan then
    backfills whatever the round-robin could not supply, so recall never drops below the old
    behaviour. ``CollectConfig(bridge_fair_share=False)`` (or ``per_bridge_cap=0``) restores it.
    """
    cfg = config or CollectConfig()
    # `bridges` lets the caller hand in a pool it has already built AND vetted (the MCP path
    # drops dangling reference ids first — see filter_live_bridges). Recomputing it here would
    # silently put the rejected bridges back into the `cites:` filter. None = build it as before.
    bridges = list(bridges) if bridges is not None else _bridge_pool_from_seeds(seeds, cap=bridge_cap)
    if not bridges:
        return []

    exclude: Set[str] = {s.id for s in seeds} | set(used_ids or set())
    home_field_ids = dominant_field_ids(seeds)
    home_topic_ids = dominant_topic_ids(seeds) if cfg.home_topic_exclusion else []
    collector = Collector(cfg)
    out: List[Work] = []
    seen: Set[str] = set()

    def absorb(payload: Dict[str, Any], limit: int) -> int:
        """Append up to `limit` fresh, non-excluded works from one response. Returns how many."""
        taken = 0
        for w in filter_retracted(normalize_results(payload)):
            if w.id in exclude or w.id in seen:
                continue
            seen.add(w.id)
            out.append(w)
            taken += 1
            if taken >= limit or len(out) >= max_count:
                break
        return taken

    quota = per_bridge_cap
    if quota is None:
        quota = max(1, max_count // _BRIDGE_QUOTA_DIVISOR) if cfg.bridge_fair_share else 0

    # F-85-D: the seeds' home Domain(s), from the same Field ids the exclusion uses.
    home_domains = ({FIELD_DOMAIN[f] for f in home_field_ids if f in FIELD_DOMAIN}
                    if cfg.home_domain_preference else set())
    if stats is not None:
        stats.update(home_domains=sorted(home_domains), deferred=0)
    # F-85-F: caller-deferred Fields are excluded from every scan below except the last backfill.
    defer_ids = [f for f in cfg.defer_field_ids if f not in home_field_ids]
    if stats is not None:
        stats.update(defer_field_ids=list(defer_ids), defer_backfilled=0)

    def absorb_preferring(payload: Dict[str, Any], limit: int) -> int:
        """F-85-D: like absorb, but citers outside the home Domain take the share first."""
        fresh = [w for w in filter_retracted(normalize_results(payload))
                 if w.id not in exclude and w.id not in seen]
        # A record OpenAlex has not filed (no primary Topic) goes last: on the first live run
        # (2026-11-16) those were "Volume 23 Index" / conference programs, not papers.
        other = [w for w in fresh if work_domain_id(w) not in home_domains and work_domain_id(w)]
        same = [w for w in fresh if work_domain_id(w) in home_domains]
        unfiled = [w for w in fresh if not work_domain_id(w)]
        taken = 0
        for w in other + same + unfiled:
            if taken >= limit or len(out) >= max_count:
                break
            seen.add(w.id)
            out.append(w)
            taken += 1
        if stats is not None:
            # same-Domain citers this page had room for in page order but lost to others
            in_page_order = fresh[:limit]
            stats["deferred"] += sum(1 for w in in_page_order
                                     if work_domain_id(w) in home_domains and w.id not in seen)
        return taken

    if quota > 0 and len(bridges) > 1:
        # One page per bridge is enough: the quota is far below OpenAlex's 50-per-page cap, and a
        # bridge whose first page cannot fill its quota (after exclusions) is not the bridge the
        # pool is collapsing onto. Ask for headroom so exclusions do not silently under-fill.
        # F-85-D asks for more (still one request) so the preference has citers to choose from.
        per_page = max(quota, min(cfg.per_page, quota * (4 if home_domains else 2)))
        for bridge in bridges:
            if len(out) >= max_count:
                break
            sq = _citation_query([bridge], seeds, home_field_ids, max_refs, home_topic_ids,
                                 extra_field_ids=defer_ids)
            try:
                payload = collector.client.get(sq.to_params(per_page=per_page, page=1))
            except OpenAlexError:
                continue        # one bridge failing must not cost the caller the other 49
            if home_domains:
                absorb_preferring(payload, quota)
            else:
                absorb(payload, quota)

    # Legacy OR scan — the backfill. It is also the whole scan when the fair share is disabled.
    if len(out) < max_count:
        sq = _citation_query(bridges, seeds, home_field_ids, max_refs, home_topic_ids,
                             extra_field_ids=defer_ids)
        for page in range(1, cfg.max_pages + 1):
            payload = collector.client.get(sq.to_params(per_page=cfg.per_page, page=page))
            if absorb(payload, max_count) == 0:
                break
            if len(out) >= max_count:
                break

    # F-85-F: deferred, not dropped -- the deferred Fields fill only what the others could not.
    if defer_ids and len(out) < max_count:
        before = len(out)
        sq = _citation_query(bridges, seeds, home_field_ids, max_refs, home_topic_ids)
        for page in range(1, cfg.max_pages + 1):
            payload = collector.client.get(sq.to_params(per_page=cfg.per_page, page=page))
            if absorb(payload, max_count) == 0:
                break
            if len(out) >= max_count:
                break
        if stats is not None:
            stats["defer_backfilled"] = len(out) - before

    # Stamp co-citation strength + cross-community betweenness (Phase 2) so every consumer
    # ranks bridge candidates off one signal (src/pipeline/bridges.py). Zero extra API cost.
    annotate_bridge_signals(out, bridges)
    return out


def collect_track_b(
    theme: ThemeInput,
    config: Optional[CollectConfig] = None,
    model: str = "gpt-4o-mini",
    *,
    max_count: int = 60,
    used_ids: Optional[Set[str]] = None,
    used_titles: Optional[Set[str]] = None,
    used_dois: Optional[Set[str]] = None,
    use_semantic: bool = True,
    home_field_ids: Optional[List[str]] = None,
) -> List[Work]:
    """Collect Track B (serendipity) candidates from multiple distinct distant domains.

    Phase 3: the PRIMARY path generates a targeted abstraction of the theme plus distant-domain
    hypothetical abstracts (HyDE/Query2doc) and retrieves them through OpenAlex's semantic/ANN
    endpoint, then validates each query (non-empty + not home-converged) before keeping it. If the
    semantic path yields nothing valid — every facet failed validation, or generation failed
    offline — it falls back to the Phase 1 lexical baseline (a Corrective-RAG quality gate), so
    downstream selection never starves. ``use_semantic=False`` forces the legacy lexical path.

    Excludes papers already surfaced in a prior run on id / norm_title / DOI (the title and DOI
    sets, seeded from history, catch the same paper recurring under a different OpenAlex id).
    """
    cfg = config or CollectConfig()
    collector = Collector(cfg)

    if use_semantic:
        # Home Fields to exclude / measure convergence against: caller-supplied (e.g. derived from
        # near-field seeds via dominant_field_ids) or resolved statically from the declared field.
        home_ids = home_field_ids if home_field_ids is not None else resolve_field_ids(theme.scope.field)
        works = _collect_track_b_semantic(
            theme, collector, model, max_count, used_ids, used_titles, used_dois, home_ids, cfg
        )
        if works:
            return works[:max_count]
        print("[info] Track B: semantic 経路が全滅 → 語彙ベースラインへフォールバック (quality-gate)")

    return _collect_track_b_lexical(
        theme, collector, model, max_count, used_ids, used_titles, used_dois, cfg
    )


def collect_track_b_from_spec(
    theme: ThemeInput,
    spec: SerendipitySpec,
    config: Optional[CollectConfig] = None,
    *,
    max_count: int = 60,
    used_ids: Optional[Set[str]] = None,
    used_titles: Optional[Set[str]] = None,
    used_dois: Optional[Set[str]] = None,
    home_field_ids: Optional[List[str]] = None,
    stats_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Work]:
    """Key-free semantic Track B collection from an agent-supplied SerendipitySpec (no LLM).

    The delegation entry point (zero metered cost): the calling agent supplies the targeted-
    abstraction structure + distant-domain HyDE pseudo-abstracts with its OWN inference, and contra
    runs only the OpenAlex ``search.semantic`` retrieval + validation + client-side home-domain
    exclusion — no LLM, no API key. Unlike :func:`collect_track_b` there is NO lexical fallback
    (that path calls the LLM); an empty result simply means the agent should revise the facets.

    ``stats_out``: when given, one dict per facet is appended (domain / status / returned / kept /
    selected) so the caller can report a per-facet breakdown. F-18: without it a facet that
    contributed nothing is invisible to the calling agent.
    """
    cfg = config or CollectConfig()
    collector = Collector(cfg)
    home_ids = home_field_ids if home_field_ids is not None else resolve_field_ids(theme.scope.field)
    return _collect_track_b_semantic(
        theme, collector, "", max_count, used_ids, used_titles, used_dois, home_ids, cfg,
        spec=spec, stats_out=stats_out,
    )


def _is_400(exc: Exception) -> bool:
    """HTTP 400 by the client's own status; the message test covers errors raised without one."""
    status = getattr(exc, "status", None)
    return status == 400 if status is not None else "400" in str(exc)


# F-71: how many home-excluded records each facet names in the breakdown (semantic order).
HOME_EXCLUDED_HEAD = 3

# F-72 (survey 10-15, 10-24, 10-26): Figshare files each supplement of a paper as its own work, with
# publication_type article, so the type filter passes them. The title says what it is: a numbered
# file, figure or table OF or FROM a paper. In 2,943 saved candidates this matches 8 records, all
# supplements, and nothing else ("Tables of critical values …" and "Data from: …" stay).
# F-72-M (survey 11-02): Springer's electronic supplement file name "MOESM5 of …" is the same kind
# of record; in 3,070 saved candidates the MOESM form matches that 1 record and nothing else.
SUPPLEMENT_TITLE = re.compile(
    r"^\s*(?:additional\s+files?|supplement(?:ary|al)\s+(?:materials?|files?|tables?|figures?|data|information)"
    r"|supporting\s+information|(?:figure|fig\.?|table|movie|video|data|appendix)(?=\s+s?\d)"
    r"|\S*moesm\d+(?:_esm)?)"
    r"(?:\s+s?\d+[a-z]?)?\s*[:.]?\s+(?:of|from|for)\s", re.I)
SUPPLEMENT_EXCLUDED_HEAD = 3


def is_supplement_title(title: Optional[str]) -> bool:
    return bool(title and SUPPLEMENT_TITLE.match(title))


def _collect_track_b_semantic(
    theme: ThemeInput,
    collector: "Collector",
    model: str,
    max_count: int,
    used_ids: Optional[Set[str]],
    used_titles: Optional[Set[str]],
    used_dois: Optional[Set[str]],
    home_field_ids: List[str],
    cfg: CollectConfig,
    *,
    spec: Optional[SerendipitySpec] = None,
    stats_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Work]:
    """HyDE/semantic Track B collection: targeted-abstraction facets -> search.semantic -> validate.

    ``spec`` lets a caller pass agent-supplied facets (key-free delegation); when None the facets
    are generated via the LLM. Returns [] (so a self-contained caller falls back to lexical) when
    no facets exist or every facet's query fails the non-empty / home-convergence gate. The
    semantic endpoint returns up to 50 works in a single page (no pagination), so each facet is one
    request.

    F-18 (2026-08-28): every facet is queried and every facet gets a share of ``max_count``.
    The previous loop appended each facet's hits in order and broke as soon as the cap was reached,
    so with the endpoint returning up to 50 per facet, facets 1+2 filled the 60 slots and facet 3
    was NEVER REQUESTED. Because the A2 distance protocol orders facets Near -> Far -> Very Far,
    the starved facet was always the most distant one — the exact thing the protocol exists to buy.
    """
    if spec is None:
        spec = generate_serendipity_facets(theme, model)
    if spec.is_empty():
        return []

    seen_ids: Set[str] = set(used_ids or set())
    # F-67: titles are compared as punctuation-free keys below, so the history titles are too.
    seen_titles: Set[str] = {_title_match_key(t) for t in (used_titles or set())}
    seen_dois: Set[str] = set(used_dois or set())
    seen_abstracts: Dict[str, Any] = {}   # abstract key -> (bucket, position) of the kept record
    seen_title_at: Dict[str, Any] = {}    # title key -> (bucket, position) of the kept record
    buckets: List[List[Work]] = []
    stats: List[Dict[str, Any]] = []
    valid_facets = 0
    abstract_cache = {}
    abstract_fetcher = HttpFetcher(timeout_sec=6, max_retries=1) if cfg.recover_missing_abstracts else None
    client_cfg = getattr(collector.client, "config", None)
    if client_cfg is not None:
        client_cfg.gateway_patience_sec = max(0.0, cfg.facet_gateway_patience_sec)
    for facet_no, facet in enumerate(spec.facets, 1):
        rec: Dict[str, Any] = {"domain": facet.domain, "status": "ok",
                               "returned": 0, "kept": 0, "selected": 0, "same_abstract": 0,
                               "same_title": 0}
        stats.append(rec)
        if not cfg.facet_fair_share and sum(len(b) for b in buckets) >= max_count:
            # Legacy behaviour kept behind the flag: stop once the cap is full (facet unqueried).
            rec["status"] = "未取得（上限到達で打ち切り）"
            continue
        sq = build_semantic_query(spec.structure, facet.pseudo_abstract)
        payload = None
        try:
            payload = collector.client.get(sq.to_params(per_page=min(cfg.per_page, 50), page=1))
        except OpenAlexError as exc:
            # F-16: a 400 here is payload-dependent — the caller's manual fix was always "same
            # domain words, shorter text", verified twice (2026-08-31 single facet, 2026-09-04
            # all three). Retry ONCE with a shorter query before reporting the facet as empty.
            # F-45: when the 400 says it is NOT about length (10/03: every facet, down to 35
            # words), a shorter query is the same refused request -- skip the retry and let the
            # status carry the server's reason. A 400 that gives no reason keeps the retry.
            if _is_400(exc) and refused_for_length(exc) is not False:
                try:
                    short = build_semantic_query(spec.structure, facet.pseudo_abstract,
                                                 max_chars=SEMANTIC_QUERY_RETRY_CHARS)
                    payload = collector.client.get(
                        short.to_params(per_page=min(cfg.per_page, 50), page=1))
                    rec["status"] = "ok（400 のためクエリを短縮して再取得・F-16）"
                    print(f"[info] Track B semantic facet '{facet.domain}' 400 → 短縮して再取得")
                except OpenAlexError as exc2:
                    exc = exc2
            if payload is None:
                gw = getattr(collector.client, "last_gateway_wait", None)
                if gw and gw.get("gateway_504"):
                    rec["gateway_wait"] = gw
                # The endpoint is experimental and intermittently 5xx; one flaky facet must not
                # abort the whole collection, so skip it and let the remaining facets contribute.
                print(f"[info] Track B semantic facet '{facet.domain}' 取得失敗 ({exc}) — スキップ")
                rec["status"] = f"取得失敗 ({exc})"
                continue
        gw = getattr(collector.client, "last_gateway_wait", None)
        if gw and gw.get("gateway_504") and gw.get("recovered"):
            rec["gateway_wait"] = gw
            if rec["status"] == "ok":
                rec["status"] = (f"ok（504 を {gw['gateway_504']} 回受け {gw['waited_sec']:g} 秒"
                                 "待って回復・F-33）")
        # F-39: the type filter is applied here, not by the endpoint (it timed the endpoint out).
        raw = keep_semantic_types(filter_retracted(normalize_results(payload)), sq.work_type)
        rec["returned"] = len(raw)
        ok, reason = validate_semantic_results(raw, home_field_ids)
        if not ok and reason == "home_converged":
            # F-92: how many records the rejection throws away that the home exclusion keeps.
            distant = len(exclude_home_field(raw, home_field_ids))
            rec["converged_distant"] = distant
            if cfg.keep_converged_facets and distant >= 1:
                ok = True
                rec["status"] = (f"ok（home_converged＝返却 {len(raw)} 件のうちホーム Field "
                                 f"{len(raw) - distant} 件。ホームの外の {distant} 件だけを残した・F-92）")
        if not ok:
            print(f"[info] Track B semantic facet '{facet.domain}' 棄却 ({reason})")
            rec["status"] = f"棄却 ({reason})"
            continue
        valid_facets += 1
        bucket: List[Work] = []
        kept_home = exclude_home_field(raw, home_field_ids)
        # F-71 (survey 2026-10-26): the far facet's two target papers sat in a Computer Science
        # journal, so the home exclusion dropped them, and the breakdown only said "kept 9".
        # Name how many the exclusion took and the first few in the endpoint's (similarity) order.
        kept_ids = {w.id for w in kept_home}
        dropped = [w for w in raw if w.id not in kept_ids]
        rec["home_excluded"] = len(dropped)
        rec["home_excluded_head"] = [
            {"id": w.id, "title": w.title or "", "field": (w.source_meta or {}).get(
                "primary_topic_field_name") or ""}
            for w in dropped[:HOME_EXCLUDED_HEAD]]
        # F-72: a supplement record does not take a slot. Named, because its title says which
        # paper it belongs to and the paper itself may not have come back.
        if cfg.supplement_title_exclusion:
            supplements = [w for w in kept_home if is_supplement_title(w.title)]
            if supplements:
                rec["supplement_excluded"] = len(supplements)
                rec["supplement_excluded_head"] = [
                    {"id": w.id, "title": w.title or ""} for w in supplements[:SUPPLEMENT_EXCLUDED_HEAD]]
                kept_home = [w for w in kept_home if not is_supplement_title(w.title)]
        lookups_left = 3
        for w in kept_home:
            # F-67 (survey 2026-10-22): a paper and its conference abstract came back as
            # "Gaze behavior as a visual cue to animacy." and the same title without the period.
            # Compared without punctuation here only; the history keys keep _norm_title as is.
            # F-69: and without a short version tail ("… . Working paper").
            norm_title = _title_match_key(w.title)
            norm_doi = _norm_doi(w.doi)
            if (abstract_fetcher and not w.abstract and norm_doi.startswith("10.")
                    and norm_doi not in seen_dois and norm_title not in seen_titles and w.id not in seen_ids):
                if norm_doi not in abstract_cache and lookups_left:
                    lookups_left -= 1
                    rec["abstract_lookups"] = rec.get("abstract_lookups", 0) + 1
                    abstract_cache[norm_doi] = lookup_abstract(norm_doi, abstract_fetcher)
                if abstract_cache.get(norm_doi):
                    w.abstract = abstract_cache[norm_doi]
                    w.source_meta = {**(w.source_meta or {}), "abstract_source": "OpenAIRE"}
                    rec["abstract_recovered"] = rec.get("abstract_recovered", 0) + 1
            held_at = seen_title_at.get(norm_title) if norm_title else None
            if held_at is not None and w.id not in seen_ids and w.abstract:
                # Same title as a kept record: one slot, held by the better record (as F-52).
                # The first-found rule let a DOI-less repository copy keep the slot.
                rec["same_title"] += 1
                held_bucket, pos = held_at
                held = held_bucket[pos]
                if _record_standing(w) > _record_standing(held):
                    seen_ids.add(w.id)
                    w.source_meta = {**(w.source_meta or {}), "serendipity_facet": (
                        held.source_meta or {}).get("serendipity_facet", f"[{facet_no}] {facet.domain}")}
                    held_bucket[pos] = w
                continue
            if (w.id not in seen_ids and w.abstract
                    and not (norm_title and norm_title in seen_titles)
                    and not (norm_doi and norm_doi in seen_dois)):
                seen_ids.add(w.id)
                if norm_title:
                    seen_titles.add(norm_title)
                if norm_doi:
                    seen_dois.add(norm_doi)
                # F-38: the raw materials name the distance band each candidate came from
                # (the 2026-09-27 caller had to infer it from the interleaved order).
                w.source_meta = {**(w.source_meta or {}),
                                 "serendipity_facet": f"[{facet_no}] {facet.domain}"}
                abs_key = _abstract_key(w.abstract) if cfg.same_abstract_dedup else ""
                if abs_key and abs_key in seen_abstracts:
                    # F-52: the same paper again. It keeps one slot, held by the better record,
                    # at the position and under the facet of the first one found.
                    rec["same_abstract"] += 1
                    held_bucket, pos = seen_abstracts[abs_key]
                    held = held_bucket[pos]
                    if _record_standing(w) > _record_standing(held):
                        w.source_meta["serendipity_facet"] = (held.source_meta or {}).get(
                            "serendipity_facet", w.source_meta["serendipity_facet"])
                        held_bucket[pos] = w
                    continue
                if abs_key:
                    seen_abstracts[abs_key] = (bucket, len(bucket))
                if norm_title:
                    seen_title_at[norm_title] = (bucket, len(bucket))
                bucket.append(w)
        rec["kept"] = len(bucket)
        # F-89: count the facet's other-language records; with the opt-in reorder, move them to
        # the end of the facet's list (stable, not dropped).
        pref = cfg.facet_language_preference or cfg.facet_language_count
        off = [w for w in bucket if not language_matches(w, pref)] if pref else []
        if off:
            rec["off_language"] = len(off)
            rec["off_language_ids"] = [w.id for w in off]
            rec["off_language_codes"] = dict(Counter(w.language for w in off))
            rec["off_language_lang"] = pref
            if cfg.facet_language_preference:
                rec["off_language_deferred"] = True
                old = list(bucket)
                bucket[:] = [w for w in old if language_matches(w, pref)] + off
                # Positions moved: re-point the dedup indexes (later facets may swap a held
                # record in place, F-52/F-67) to the reordered list.
                new_pos = {id(w): i for i, w in enumerate(bucket)}
                for index in (seen_abstracts, seen_title_at):
                    for key, (held_bucket, p) in list(index.items()):
                        if held_bucket is bucket:
                            index[key] = (bucket, new_pos[id(old[p])])
        # F-64 (survey 2026-10-17): a facet can come back from a different field than the one it
        # names (particle physics -> radio receivers, pulled by the caller's `structure` words).
        # Name the facet's most common OpenAlex Field so the caller can see it without a lookup.
        names = Counter((w.source_meta or {}).get("primary_topic_field_name") or "不明" for w in bucket)
        if names:
            top, n = names.most_common(1)[0]
            rec["top_field"] = {"name": top, "count": n}
        buckets.append(bucket)

    works = (_interleave_facet_buckets(buckets, max_count) if cfg.facet_fair_share
             else [w for b in buckets for w in b][:max_count])
    chosen = {w.id for w in works}
    bi = 0
    for rec in stats:
        # startswith: a recovered facet's status carries a note ("ok（400 …）" F-16,
        # "ok（504 …）" F-33) — an exact "ok" match left those facets' selected count at 0.
        if rec["status"].startswith("ok"):
            rec["selected"] = sum(1 for w in buckets[bi] if w.id in chosen)
            if rec.get("off_language"):
                rec["off_language_selected"] = sum(
                    1 for wid in rec["off_language_ids"] if wid in chosen)
            bi += 1
    if stats_out is not None:
        stats_out.extend(stats)
    if valid_facets:
        share = " / ".join(f"{r['domain']}:{r['selected']}" for r in stats)
        print(f"[info] Track B semantic: {valid_facets}/{len(spec.facets)} facet 採用 -> "
              f"{len(works)} 候補（facet 別 {share}）")
    return works


def _interleave_facet_buckets(buckets: List[List[Work]], max_count: int) -> List[Work]:
    """Round-robin across facets so each one owns a share of the cap (F-18).

    A facet with fewer hits simply donates its unused slots to the others, so this never returns
    fewer candidates than the old concatenate-and-truncate did — it only changes WHICH ones.
    """
    out: List[Work] = []
    depth = 0
    while len(out) < max_count and any(len(b) > depth for b in buckets):
        for b in buckets:
            if depth < len(b):
                out.append(b[depth])
                if len(out) >= max_count:
                    break
        depth += 1
    return out


def _collect_track_b_lexical(
    theme: ThemeInput,
    collector: "Collector",
    model: str,
    max_count: int,
    used_ids: Optional[Set[str]],
    used_titles: Optional[Set[str]],
    used_dois: Optional[Set[str]],
    cfg: CollectConfig,
) -> List[Work]:
    """Phase 1 lexical Track B baseline (the pre-Phase-3 behaviour, now the quality-gate fallback)."""
    queries = generate_track_b_queries(theme, model)
    works: List[Work] = []
    seen_ids: Set[str] = set(used_ids or set())
    seen_titles: Set[str] = set(used_titles or set())
    seen_dois: Set[str] = set(used_dois or set())
    per_query = max(max_count // len(queries), 5)
    for query in queries:
        count = 0
        for page in range(1, cfg.max_pages + 1):
            payload = collector.client.get(
                {"search": query, "per-page": cfg.per_page, "page": page}
            )
            for w in filter_retracted(normalize_results(payload)):
                norm_title = _norm_title(w.title)
                norm_doi = _norm_doi(w.doi)
                if (w.id not in seen_ids and w.abstract
                        and not (norm_title and norm_title in seen_titles)
                        and not (norm_doi and norm_doi in seen_dois)):
                    seen_ids.add(w.id)
                    if norm_title:
                        seen_titles.add(norm_title)
                    if norm_doi:
                        seen_dois.add(norm_doi)
                    works.append(w)
                    count += 1
            if count >= per_query:
                break
        if len(works) >= max_count:
            break
    return works[:max_count]


__all__ = [
    "Collector",
    "CollectConfig",
    "collect_candidates",
    "collect_and_filter",
    "collect_track_b",
    "collect_track_b_from_spec",
    "collect_citation_candidates",
    "filter_by_used_ids",
    "generate_track_b_query",
    "generate_track_b_queries",
    "generate_assumption_queries",
]

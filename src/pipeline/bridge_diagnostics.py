"""bybridge run diagnostics — make the seeds and the bridges VISIBLE to the caller.

Background: ``docs/field_observations_seihai.md`` F-02. Until now ``bybridge_collect``
reported only *counts* ("seeds 30 / bridge pool 50 / candidates 60"). With counts alone the
caller cannot tell a **seed-search failure** (the near-field seeds were off-topic, so every
downstream hop is off-topic) from **giant-hub absorption** (the seeds were fine but the bridge
pool collapsed onto one universally-cited work). Those two failures need opposite fixes, and
the 2026-08-02 ruling on M-16 ("adjust the seeds and it resolves") stayed unverifiable for five
weeks precisely because the seeds were never returned.

This module is the instrument, not the prescription. It adds:

* **seed rows** — every seed actually used, with title / year / venue / DOI / citation count, so
  "were the seeds on-topic?" is answerable from the output alone.
* **bridge usage** — for each bridge: how many seeds cite it and how many cross-domain
  candidates route through it, i.e. which shared reference the 2-hop scan actually travelled.
* **hub concentration** — the share of candidates that hang off the single most-used bridge.
  This is the direct meter for F-01: "top 10 all share one bridge" becomes a number that can be
  compared before/after a centrality penalty is applied.

Everything except :func:`resolve_work_labels` is pure and computed from data already in hand
(zero API cost). ``resolve_work_labels`` spends **one** OpenAlex call to name the handful of
bridges that get displayed, and fails soft to bare ids so a diagnostics failure can never take
down a run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from src.core.models import Work

_ID_RE = re.compile(r"(W\d+)")


def _as_set(bridges: Iterable[str]) -> Set[str]:
    return bridges if isinstance(bridges, set) else set(bridges)


def short_id(work_id: str) -> str:
    """'https://openalex.org/W123' -> 'W123'; anything unrecognised is returned unchanged."""
    m = _ID_RE.search(str(work_id or ""))
    return m.group(1) if m else str(work_id or "")


@dataclass
class SeedRow:
    """One near-field seed exactly as it was used to build the bridge pool."""
    id: str
    title: str
    year: Optional[int]
    venue: str
    doi: Optional[str]
    cited_by_count: int
    bridge_contribution: int = 0   # how many of its references made it into the bridge pool


@dataclass
class BridgeUsage:
    """One bridge (shared reference) and the traffic that actually went through it."""
    id: str
    seed_citers: int
    candidate_citers: int
    title: str = ""
    cited_by_count: Optional[int] = None


@dataclass
class BridgeConcentration:
    """How far the cross-domain candidates collapsed onto a single bridge (F-01's meter)."""
    candidates: int = 0
    top_bridge_id: str = ""
    top_bridge_share: float = 0.0        # fraction of ALL candidates citing the top bridge
    top_n: int = 0                       # size of the head window examined
    top_n_share: float = 0.0             # same fraction within the head window
    mean_shared_bridges: float = 0.0     # avg distinct bridges per candidate (1.0 = no redundancy)
    single_bridge_candidates: int = 0    # candidates hanging off exactly one bridge
    distinct_bridges_used: int = 0       # bridges that at least one candidate actually cites


def seed_rows(seeds: Sequence[Work], bridges: Optional[Iterable[str]] = None) -> List[SeedRow]:
    """Project the seeds onto the fields a caller needs to judge whether seed search was sane."""
    bset = _as_set(bridges) if bridges is not None else None
    rows: List[SeedRow] = []
    for s in seeds or []:
        refs = set(s.referenced_works or [])
        rows.append(SeedRow(
            id=str(s.id or ""),
            title=str(s.title or "(no title)"),
            year=getattr(s, "year", None),
            venue=str(getattr(s, "venue", "") or ""),
            doi=getattr(s, "doi", None),
            cited_by_count=int(getattr(s, "cited_by_count", 0) or 0),
            bridge_contribution=len(refs & bset) if bset is not None else 0,
        ))
    return rows


def bridge_usage(
    seeds: Sequence[Work],
    candidates: Sequence[Work],
    bridges: Iterable[str],
) -> List[BridgeUsage]:
    """Per-bridge traffic, busiest first (candidate citers, then seed citers, then id).

    Only bridges in the pool are reported. A bridge with ``candidate_citers == 0`` was in the
    pool but carried no cross-domain traffic; it is still returned so the caller can see how
    much of a 50-strong pool went unused.
    """
    bset = _as_set(bridges)
    seed_hits: Dict[str, int] = {}
    cand_hits: Dict[str, int] = {}
    for s in seeds or []:
        for b in set(s.referenced_works or []) & bset:
            seed_hits[b] = seed_hits.get(b, 0) + 1
    for c in candidates or []:
        for b in set(c.referenced_works or []) & bset:
            cand_hits[b] = cand_hits.get(b, 0) + 1
    out = [
        BridgeUsage(id=b, seed_citers=seed_hits.get(b, 0), candidate_citers=cand_hits.get(b, 0))
        for b in bset
    ]
    out.sort(key=lambda u: (-u.candidate_citers, -u.seed_citers, u.id))
    return out


def bridge_concentration(
    candidates: Sequence[Work],
    bridges: Iterable[str],
    *,
    top_n: int = 10,
    ranked: Optional[Sequence[Work]] = None,
) -> BridgeConcentration:
    """Measure collapse onto one bridge over all candidates and over the ranked head.

    ``ranked`` lets the caller pass the list in the order the user will actually see (the
    bybridge rank order); it defaults to ``candidates``. ``top_n_share`` answers exactly the
    shape seihai kept reporting — "the top 10 all shared one bridge" — as a number.
    """
    bset = _as_set(bridges)
    cands = list(candidates or [])
    conc = BridgeConcentration(candidates=len(cands))
    if not cands or not bset:
        return conc

    hits: Dict[str, Set[str]] = {}
    total_shared = 0
    for c in cands:
        hit = set(c.referenced_works or []) & bset
        total_shared += len(hit)
        if len(hit) == 1:
            conc.single_bridge_candidates += 1
        for b in hit:
            hits.setdefault(b, set()).add(str(c.id))

    conc.mean_shared_bridges = total_shared / len(cands)
    conc.distinct_bridges_used = len(hits)
    if not hits:
        return conc

    top_bridge, citers = max(hits.items(), key=lambda kv: (len(kv[1]), kv[0]))
    conc.top_bridge_id = top_bridge
    conc.top_bridge_share = len(citers) / len(cands)

    head = list(ranked if ranked is not None else cands)[:max(1, top_n)]
    conc.top_n = len(head)
    if head:
        conc.top_n_share = sum(1 for c in head if str(c.id) in citers) / len(head)
    return conc


# --- F-25-L: the head-window label is a measurement, not a claim -----------------------------
#
# The materials path said "上位窓多様化済み" and the raw path "bridge ごとの偏りを抑えて並べ替え
# 済み" on every run, whatever the re-ordering had achieved. seihai 2026-10-02: that label sat
# next to "最頻 bridge が上位 10 件の 70%" (3.47 bridges per candidate). F-25 already explains
# why — the quota defers a candidate only when EVERY bridge it cites is full — and the strict
# quota was measured and refused (it demotes on-topic candidates), so the behaviour stays and
# the label states what was measured.

def head_window_note(conc: BridgeConcentration, *, per_bridge_cap: int = 2) -> str:
    """What the head-window re-ordering achieved, from the same meter the diagnostics print."""
    if not conc.candidates or not conc.top_n or not conc.top_bridge_id:
        return "上位窓の並べ替えは対象なし"
    share = f"{conc.top_n_share * 100:.0f}%"
    quota = f"上位 {conc.top_n} 件を 1 bridge あたり {per_bridge_cap} 件までの枠で並べ替え"
    if conc.top_n_share <= per_bridge_cap / conc.top_n + 1e-9:
        return f"{quota}済み・最頻 bridge の占有 {share}"
    if conc.mean_shared_bridges > 1.0:
        why = (f"候補あたり平均 {conc.mean_shared_bridges:.2f} 本の bridge を引用しており、枠は引用する "
               "bridge がすべて満杯の候補しか後回しにしない・F-25")
    else:
        why = "候補のほとんどが同じ bridge 1 本だけを引用しており、枠の外から埋め戻した"
    return (f"{quota}たが、最頻 bridge が上位 {conc.top_n} 件の {share} を占める＝上位窓は多様化していない"
            f"（{why}。占有率は上位の質の指標ではないので、中身は候補の題で判断すること）")


def resolve_work_labels(
    work_ids: Sequence[str],
    client: Any = None,
    *,
    cap: int = 50,
) -> Dict[str, Dict[str, Any]]:
    """Name a batch of OpenAlex works in ONE call. Fails soft to ``{}`` — never raises.

    Bridges arrive as bare ids (they come from ``referenced_works``), and an unnamed id tells
    the caller nothing about whether the bridge is a giant generic hub. Keys of the returned map
    are the SHORT ids (``W123``); look them up with :func:`short_id`.
    """
    ids: List[str] = []
    seen: Set[str] = set()
    for wid in work_ids or []:
        sid = short_id(wid)
        if sid and sid not in seen:
            seen.add(sid)
            ids.append(sid)
        if len(ids) >= cap:
            break
    if not ids:
        return {}
    try:
        if client is None:
            from src.openalex.client import OpenAlexClient
            client = OpenAlexClient()
        payload = client.get({
            "filter": "ids.openalex:" + "|".join(ids),
            "per_page": len(ids),
            "select": "id,display_name,publication_year,cited_by_count",
        })
        out: Dict[str, Dict[str, Any]] = {}
        for item in (payload or {}).get("results", []) or []:
            sid = short_id(item.get("id", ""))
            if sid:
                out[sid] = {
                    "title": item.get("display_name") or "",
                    "year": item.get("publication_year"),
                    "cited_by_count": item.get("cited_by_count"),
                }
        return out
    except Exception:  # diagnostics must never break a run
        return {}


def resolve_ids_batched(
    work_ids: Sequence[str],
    client: Any = None,
    *,
    chunk: int = 50,
    cited_out: Optional[Dict[str, int]] = None,
) -> Set[str]:
    """The subset of ``work_ids`` that OpenAlex still resolves to a real work.

    One ``ids.openalex:`` call per ``chunk`` ids. Raises on transport failure so callers can
    decide — a *silent* empty answer here would look identical to "every bridge is dead".

    F-85 (2026-11-13): with ``cited_out``, the same call also selects ``cited_by_count`` and
    fills ``cited_out[short_id]`` — the bridge's size at no extra request.
    """
    ids: List[str] = []
    seen: Set[str] = set()
    for wid in work_ids or []:
        sid = short_id(wid)
        if sid and sid not in seen:
            seen.add(sid)
            ids.append(sid)
    if not ids:
        return set()
    if client is None:
        from src.openalex.client import OpenAlexClient
        client = OpenAlexClient()
    live: Set[str] = set()
    for i in range(0, len(ids), max(1, chunk)):
        batch = ids[i:i + max(1, chunk)]
        payload = client.get({
            "filter": "ids.openalex:" + "|".join(batch),
            "per_page": len(batch),
            "select": "id,cited_by_count" if cited_out is not None else "id",
        })
        for item in (payload or {}).get("results", []) or []:
            sid = short_id(item.get("id", ""))
            if sid:
                live.add(sid)
                if cited_out is not None and isinstance(item.get("cited_by_count"), int):
                    cited_out[sid] = item["cited_by_count"]
    return live


def filter_live_bridges(
    bridges: Iterable[str],
    client: Any = None,
    *,
    cited_out: Optional[Dict[str, int]] = None,
) -> "tuple[Set[str], List[str]]":
    """Split a bridge pool into (live, dead). Fails OPEN — on error everything counts as live.

    **Why this gate exists (F-01's true root cause, 2026-08-25).** ``referenced_works`` is a raw
    reference list: OpenAlex merges and deletes work records, but the *old* ids stay behind in
    every citing paper's reference list. Such a dangling id is not a shared intellectual
    ancestor — it is a bibliographic scar, and it can be an enormous one. Measured on the
    seihai theme family: the pool's most-travelled bridge ``W4285719527`` **does not exist**
    (404 / zero hits by id) yet sits in **4,906,577** reference lists — 176x the citer count of
    the largest *live* bridge in the same pool (27,948). Because the 2-hop scan ORs the whole
    pool into one ``cites:`` filter, that one phantom swallowed 59 of 60 candidates and the
    result degenerated into "the most-cited works in OpenAlex, minus the home field" — thematic
    analysis, TAM, LSTM, G*Power. That is the exact shape recorded as F-01 for seven weeks.

    Note what does **not** discriminate: size. The same pool held four other dead ids with
    4,194 / 2,749 / 554 / 59 citers, while its biggest live bridges (Fama-French 27,948; GARCH
    22,513) are legitimate domain classics. A centrality penalty would have kept the small
    phantoms and punished the real ancestors — which is why the 2026-08-18 instrument run
    rejected that prescription. Resolvability is the discriminator, not degree.

    Fail-open is deliberate: a transient OpenAlex failure must degrade to the old behaviour,
    never to an empty pool.
    """
    # Bridges travel as FULL ids ('https://openalex.org/W1') because they come straight out of
    # referenced_works, and every downstream set-intersection (seed contribution, concentration,
    # shared_bridge_count) compares against that form. Resolve on the short id, but hand back the
    # caller's original strings — returning short ids silently zeroes every bridge statistic.
    originals: Dict[str, str] = {}
    for b in bridges or []:
        sid = short_id(b)
        if sid:
            originals.setdefault(sid, str(b))
    if not originals:
        return set(), []
    ids = list(originals)
    try:
        live_ids = resolve_ids_batched(ids, client, cited_out=cited_out)
    except Exception:      # transport failure -> keep the old behaviour, drop nothing
        return {originals[i] for i in ids}, []
    if not live_ids:       # an all-dead answer is far likelier to be a bad response than truth
        return {originals[i] for i in ids}, []
    return (
        {originals[i] for i in ids if i in live_ids},
        [i for i in ids if i not in live_ids],
    )


# ---------------------------------------------------------------------------
# F-13: seed-roster provenance (the "where did the retrieval actually land?" instrument).
# A metadata-level clarity check: instead of a language-model KL divergence
# (Cronen-Townsend's Clarity score), it reads the roster's own OpenAlex Topic hierarchy
# (Domain>Field>Subfield>Topic) against what the caller declared — deterministic, key-free,
# one pass over already-fetched metadata.
#
# 2026-09-04 (this instrument's OWN failure, recorded in field_observations_seihai.md): the
# first version reported only the Field match, and a roster of NAFTA / broadband / COVID
# policy / Fox-News papers on a strategy-selection theme scored "home分野一致 20/20 = 100%".
# The Field "Economics, Econometrics and Finance" contains international trade, labour
# economics and asset pricing alike, so a Field match says almost nothing about subject fit —
# and because 100% reads as "checked, fine", the caller stops reading the roster. That is the
# exact shape contra itself named in S-68: a coarse attribute reported as a green verdict
# becomes an undetectable failure. Three changes follow from it:
#
#   (a) SUBFIELD alignment, when the caller's scope resolves to one, is the headline number.
#       Measured 2026-09-04 on live rosters, home subfield = Finance: the drifted 9/04 roster
#       is 1/20 = 5%, two deliberately on-topic controls are 13/20 = 65% and 12/17 = 71%.
#   (b) The TOPIC names are always printed. Drift is readable there and nowhere else
#       ("Healthcare Policy and Management 3 / COVID-19 Pandemic Impacts 2" on a trading
#       theme), and every recorded F-13 incident was in fact caught by a human reading titles.
#   (c) The Field number never stands alone as a verdict — it is labelled as the coarse
#       26-way bucket it is, and the semantic leg's supply is reported beside it, because a
#       roster built with zero theme-prose retrieval has not had its subject fit tested at all.
#
# Topic DISPERSION was tried as a discriminator the same day and rejected: the drifted roster
# spread over 12 topics while an on-topic one spread over 6 — but a second on-topic roster
# spread over 7 and a partly-drifted one over 4, so the ranges overlap and no threshold on it
# would be honest. Recorded (field_observations_seihai.md F-13-I) rather than shipped.
# ---------------------------------------------------------------------------

def seed_domain_alignment(
    seeds: Sequence[Work],
    home_field_ids: Iterable[str],
    *,
    home_subfield_ids: Iterable[str] = (),
    semantic_count: Optional[int] = None,
    semantic_pool: Optional[Sequence[Work]] = None,
) -> Dict[str, Any]:
    """Topic-hierarchy stats for a seed roster vs the theme's declared home domain.

    ``semantic_pool`` (F-13-L, 2026-09-15) is the semantic leg's full retrieval — the only seeds
    chosen by the theme's own prose. When given, ``legs`` compares the roster's LEXICAL-origin
    seeds against it at the Topic level, and names the Subfield the prose actually landed in, so
    a low Subfield rate can be told apart as "keywords drifted" vs "the declared scope names a
    different subfield than the subject lives in" (a methodology theme filed under Statistics).

    Returns the Field-level keys ``{total, home, fraction, unknown, top_fields}`` plus the
    finer levels ``{sub_home, sub_unknown, sub_fraction, top_subfields, top_topics,
    distinct_topics, semantic_count}``. Works with no classification at a given level count
    into that level's ``unknown`` and are excluded from its denominator (a missing
    classification is not evidence of drift — S-68: never encode "no information" as a bad
    value). ``semantic_count`` is carried through untouched for rendering.
    """
    home = {str(f) for f in home_field_ids if f}
    sub_home_ids = {str(s) for s in home_subfield_ids if s}
    total = len(seeds)
    counts: Dict[str, int] = {}
    sub_counts: Dict[str, int] = {}
    topic_counts: Dict[str, int] = {}
    in_home = 0
    unknown = 0
    sub_in_home = 0
    sub_unknown = 0
    for w in seeds:
        meta = getattr(w, "source_meta", None) or {}
        fid = str(meta.get("primary_topic_field_id") or "")
        fname = str(meta.get("primary_topic_field_name") or "") or (f"Field {fid}" if fid else "")
        if not fid:
            unknown += 1
        else:
            counts[fname] = counts.get(fname, 0) + 1
            if fid in home:
                in_home += 1
        sid = str(meta.get("primary_topic_subfield_id") or "")
        sname = str(meta.get("primary_topic_subfield_name") or "") or (f"Subfield {sid}" if sid else "")
        if not sid:
            sub_unknown += 1
        else:
            sub_counts[sname] = sub_counts.get(sname, 0) + 1
            if sid in sub_home_ids:
                sub_in_home += 1
        tname = str(meta.get("primary_topic_name") or "")
        if tname:
            topic_counts[tname] = topic_counts.get(tname, 0) + 1
    known = total - unknown
    sub_known = total - sub_unknown
    fraction = (in_home / known) if (known and home) else None
    sub_fraction = (sub_in_home / sub_known) if (sub_known and sub_home_ids) else None
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    top_sub = sorted(sub_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    top_topics = sorted(topic_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"total": total, "home": in_home, "unknown": unknown,
            "fraction": fraction, "top_fields": top,
            "sub_home_resolved": bool(sub_home_ids),
            "sub_home": sub_in_home, "sub_unknown": sub_unknown,
            "sub_fraction": sub_fraction, "top_subfields": top_sub,
            "top_topics": top_topics, "distinct_topics": len(topic_counts),
            "semantic_count": semantic_count,
            "legs": _leg_agreement(seeds, semantic_pool, sub_home_ids)}


def _topic(w: Work) -> str:
    return str((getattr(w, "source_meta", None) or {}).get("primary_topic_name") or "")


def _top_topics(works: Sequence[Work]) -> List[Any]:
    counts: Dict[str, int] = {}
    for w in works:
        if _topic(w):
            counts[_topic(w)] = counts.get(_topic(w), 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _leg_agreement(
    seeds: Sequence[Work], semantic_pool: Optional[Sequence[Work]], sub_home_ids: set,
) -> Optional[Dict[str, Any]]:
    """Cross-leg check (F-13-L): do the keyword-found seeds sit where the prose-found ones do?

    Topic, not Subfield, is the comparison level on purpose — measured 2026-09-15 on the 9/04
    drift theme, the semantic leg spans Finance / Economics and Econometrics / Management
    Science, so a Subfield reference accepted 10/11 drifted lexical seeds (broadband, lending,
    COVID policy); at Topic level the same seeds agree 0/11.
    """
    if semantic_pool is None:
        return None
    pool = list(semantic_pool)
    sem_ids = {w.id for w in pool}
    pool_topics = {_topic(w) for w in pool} - {""}
    lexical = [w for w in seeds if w.id not in sem_ids]
    known = [w for w in lexical if _topic(w)]
    agree = [w for w in known if _topic(w) in pool_topics]
    miss: Dict[str, int] = {}
    for w in known:
        if _topic(w) not in pool_topics:
            miss[_topic(w)] = miss.get(_topic(w), 0) + 1
    sub_counts: Dict[str, List[Any]] = {}
    for w in pool:
        meta = getattr(w, "source_meta", None) or {}
        sid = str(meta.get("primary_topic_subfield_id") or "")
        if sid:
            name = str(meta.get("primary_topic_subfield_name") or "") or f"Subfield {sid}"
            sub_counts.setdefault(sid, [name, 0])[1] += 1
    classified = sum(n for _, n in sub_counts.values())
    top_sub = None
    if classified:
        sid, (name, n) = max(sub_counts.items(), key=lambda kv: (kv[1][1], kv[1][0]))
        top_sub = {"id": sid, "name": name, "count": n, "classified": classified,
                   "is_home": sid in sub_home_ids}
    return {
        "semantic_pool": len(pool),
        "lexical_in_roster": len(lexical),
        "lexical_topic_known": len(known),
        "lexical_topic_agree": len(agree),
        "lexical_topic_fraction": (len(agree) / len(known)) if (known and pool_topics) else None,
        "lexical_miss_topics": sorted(miss.items(), key=lambda kv: (-kv[1], kv[0])),
        # F-47: both legs' own Topics, so the warning can show the two sides instead of
        # declaring which one is the subject.
        "lexical_top_topics": _top_topics(known),
        "semantic_top_topics": _top_topics(pool),
        "semantic_top_subfield": top_sub,
    }


# Warn thresholds, both calibrated against real rosters rather than chosen as round numbers.
#
# FIELD (26-way bucket): unscoped lexical roster = 50% home, field-scoped roster = 100%
# (2026-08-28, r05/F9 theme), and the recorded 8/27 incident roster (agriculture/medicine
# records on an economics theme) reads ~0%. Below 0.5 means the scope failed, was disabled, or
# scope.field did not resolve.
#
# SUBFIELD (252-way): measured live 2026-09-04 with the 9/04 seihai keywords plus two
# deliberately on-topic controls, home subfield = Finance:
#   drifted 9/04 roster (NAFTA / broadband / COVID / Fox News) ...   1/20 =  5%
#   control "pairs trading / statistical arbitrage / cointegration" 13/20 = 65%
#   control "backtest overfitting / deflated sharpe / CV" .......   12/17 = 71%
# 0.35 sits between the observed failure and the observed healthy band with margin on both
# sides; deliberately NOT 0.5, which would sit inside the healthy band for genuinely
# cross-subfield themes.
SEED_ALIGNMENT_WARN_BELOW = 0.5
SEED_SUBFIELD_WARN_BELOW = 0.35
#
# LEXICAL x SEMANTIC TOPIC AGREEMENT (F-13-L): measured live 2026-09-15, share of the roster's
# lexical-origin seeds whose Topic appears in the semantic leg's retrieval:
#   drifted: 9/14 IV theme 1/6 = 17% / 9/15 e-value theme 0/7 (HMMER "e-values") / 9/04 0/11
#   on-topic controls: pairs trading 6/6 = 100% / backtest overfitting 5/5 = 100%
# Nothing observed between 17% and 100%; 0.5 is the midpoint of that gap.
SEED_LEG_TOPIC_WARN_BELOW = 0.5
# The semantic leg "landed" in one Subfield when at least this share of its classified
# retrievals sit there (9/14 IV: Statistics and Probability 35/39; 9/04 drift: Finance 12/28
# = 43%, i.e. spread — no single landing, so the Subfield warning keeps its old meaning).
SEMANTIC_SUBFIELD_LANDING_SHARE = 0.5


def _prose_landed_elsewhere(stats: Dict[str, Any]) -> bool:
    """True when the theme's prose (semantic leg) concentrated in a Subfield OTHER than the
    declared one — then low Field/Subfield rates measure the scope declaration, not drift, and
    only the cross-leg line may carry a drift verdict. Requires that line to be computable."""
    legs = stats.get("legs") or {}
    top = legs.get("semantic_top_subfield")
    return bool(
        top and stats.get("sub_home_resolved") and not top["is_home"]
        and legs.get("lexical_topic_fraction") is not None
        and top["count"] / top["classified"] >= SEMANTIC_SUBFIELD_LANDING_SHARE
    )


def render_seed_alignment(
    stats: Dict[str, Any],
    *,
    home_label: str = "",
    subfield_label: str = "",
) -> str:
    """Diagnostics block naming where the seed roster actually landed (F-13).

    Deliberately multi-line and deliberately without a single green scalar: the 2026-09-04
    failure of this very instrument was that ``100%`` on one coarse attribute read as
    "checked, no problem" and stopped the caller from looking at the roster at all.
    """
    frac = stats["fraction"]
    frac_txt = f"{frac:.0%}" if frac is not None else "判定不能（home分野未解決）"
    label = f"（home={home_label}）" if home_label else ""
    known = stats["total"] - stats["unknown"]
    top_fields = " / ".join(f"{name} {n}" for name, n in stats["top_fields"][:3]) or "（分類なし）"
    lines = [
        f"- シード名簿の素性 (F-13): {stats['total']} 件を OpenAlex の Topic 階層で読む{label}",
        f"  ・分野(Field) 一致 {stats['home']}/{known} = {frac_txt}・上位分野 {top_fields}"
        "　※Field は 26 分類の最粗レベルで、主題適合ではない"
        "（『Economics, Econometrics and Finance』は国際貿易も労働経済も資産価格も含む）",
    ]
    if stats["unknown"]:
        lines[-1] += f"・分野未分類 {stats['unknown']} 件"

    sub_frac = stats.get("sub_fraction")
    sub_known = stats["total"] - stats.get("sub_unknown", 0)
    sub_top = " / ".join(f"{n} {c}" for n, c in stats.get("top_subfields", [])[:3]) or "（分類なし）"
    sub_label = f"（home サブフィールド={subfield_label}）" if subfield_label else ""
    if sub_frac is None:
        # Two different "cannot say"s, and they call for different actions: the caller can fix
        # an unresolved scope by naming an OpenAlex Subfield, but an unclassified roster is the
        # data's doing. Neither is rendered as 0% (S-68).
        why = (
            "名簿側に Subfield 分類が無い"
            if stats.get("sub_home_resolved")
            else "scope が OpenAlex のサブフィールド名に解決しない"
        )
        lines.append(
            f"  ・サブフィールド(Subfield) 一致: 判定不能（{why}）・上位 {sub_top}"
        )
    else:
        lines.append(
            f"  ・サブフィールド(Subfield) 一致 {stats['sub_home']}/{sub_known} = "
            f"{sub_frac:.0%}{sub_label}・上位 {sub_top}"
        )

    topics = stats.get("top_topics", [])
    top_txt = " / ".join(f"{n} {c}" for n, c in topics[:5]) or "（分類なし）"
    lines.append(
        f"  ・上位トピック {top_txt}"
        f"（{stats['total']} 件が {stats.get('distinct_topics', 0)} トピックに分布）"
        "　← 名簿が主題から外れているかは、この行と下のシード表で読む"
    )

    sem = stats.get("semantic_count")
    if sem is not None:
        lines.append(
            f"  ・semantic レッグ供給 {sem} 件"
            "（テーマ本文そのものを検索に入れる唯一の取得レッグ）"
        )

    prose_elsewhere = _prose_landed_elsewhere(stats)
    if frac is not None and frac < SEED_ALIGNMENT_WARN_BELOW and not prose_elsewhere:
        lines.append(
            f"  ⚠ シード名簿がテーマの分野から外れています（分野一致 {frac_txt} < "
            f"{SEED_ALIGNMENT_WARN_BELOW:.0%}）。この run の下流（bridge 構築・交差候補・採点）は"
            "外れた名簿の上で正しく動くため、診断の他の数字が健全でも収穫は主題に当たりません。"
            "キーワードの語彙衝突（F-13）を疑ってください。"
        )
    legs = stats.get("legs") or None
    if legs and legs["semantic_pool"]:
        lfrac = legs["lexical_topic_fraction"]
        if lfrac is None:
            lines.append(
                "  ・語彙レッグの主題一致 (F-13-L): 判定不能（"
                + ("名簿に語彙由来シードが無い" if not legs["lexical_in_roster"]
                   else "トピック分類が無い") + "）"
            )
        else:
            lines.append(
                f"  ・語彙レッグの主題一致 (F-13-L): 語彙由来 {legs['lexical_topic_agree']}/"
                f"{legs['lexical_topic_known']} = {lfrac:.0%} のトピックが、semantic レッグの取得"
                f" {legs['semantic_pool']} 件のトピックに含まれる"
                "（テーマ本文で選ばれた側を基準に、キーワードで選ばれた側を照合）"
            )
    top_sub = (legs or {}).get("semantic_top_subfield")
    low_field = frac is not None and frac < SEED_ALIGNMENT_WARN_BELOW
    low_sub = sub_frac is not None and sub_frac < SEED_SUBFIELD_WARN_BELOW
    if prose_elsewhere and (low_sub or low_field):
        # 2026-09-14: a causal-inference theme declared under economics/finance got the
        # "within-Field drift" warning because its on-topic seeds are filed under Statistics and
        # Probability. The low rate there measures the scope declaration, not drift — say so,
        # and leave the drift verdict to the cross-leg line.
        lines.append(
            f"  ℹ {'分野・' if low_field else ''}サブフィールド一致が低い主因は、テーマ本文の意味近傍が "
            f"{top_sub['name']}（semantic 取得 {top_sub['count']}/{top_sub['classified']}）に"
            f"着地していることです＝宣言した scope（{subfield_label or 'scope'}）は主題の下位分野と"
            "違う（方法論テーマで起きる）。この % はドリフトの尺度として読まず、"
            "ドリフトは上の『語彙レッグの主題一致』行で判定してください。"
        )
    elif low_sub:
        lines.append(
            f"  ⚠ 分野(Field)は一致していてもサブフィールドが外れています（{sub_frac:.0%} < "
            f"{SEED_SUBFIELD_WARN_BELOW:.0%}）。宣言した主題"
            f"（{subfield_label or 'scope'}）の論文が名簿にほとんど入っていません＝"
            "同一 Field 内の主題ドリフト（2026-09-04 の様式）。上位トピックを読み、"
            "キーワードが別の下位分野の主流語彙に吸われていないか確認してください。"
        )
    lfrac = legs["lexical_topic_fraction"] if (legs and legs["semantic_pool"]) else None
    if lfrac is not None and lfrac < SEED_LEG_TOPIC_WARN_BELOW:
        # F-47 (2026-10-13): this used to say "the keyword-found seeds are off the subject" and
        # call the semantic side the subject. The number only says the two legs' Topics do not
        # overlap. Replayed 2026-10-06 it read 0/11 while the SEMANTIC leg was the one that had
        # drifted (voting theory, pulled by the prose's wording) and the lexical seeds included
        # the subject itself; on seihai's 10/09 and 10/10 runs the lexical side was the one off.
        # So: name the disagreement, show both sides' Topics, give the remedy for each case.
        def _fmt(pairs: Sequence[Any]) -> str:
            return " / ".join(f"{n} {c}" for n, c in pairs[:4]) or "（分類なし）"
        lines.append(
            f"  ⚠ キーワードで選ばれたシードと、テーマ本文で選ばれたシードのトピックが重なっていません"
            f"（語彙由来のトピック一致 {lfrac:.0%} < {SEED_LEG_TOPIC_WARN_BELOW:.0%}）"
            "＝少なくとも片方のレッグが主題から外れています。どちらが外れたかは、この数字からは"
            "決まりません（基準にしている semantic 側が、テーマ本文の言い回しに引かれて外れることも"
            "あります・F-47）。下の 2 行を読んで決めてください。"
        )
        lines.append(
            f"    語彙レッグ（名簿の語彙由来 {legs['lexical_topic_known']} 件）の上位トピック: "
            f"{_fmt(legs.get('lexical_top_topics') or legs['lexical_miss_topics'])}"
        )
        lines.append(
            f"    semantic レッグ（取得 {legs['semantic_pool']} 件）の上位トピック: "
            f"{_fmt(legs.get('semantic_top_topics') or [])}"
        )
        lines.append(
            "    主題と読めるのが semantic 側なら、キーワードが別の主題の語彙に衝突しています（F-13）"
            "＝keywords_include を主題の標準語彙へ寄せる。主題と読めるのが語彙側なら、"
            "seed_semantic_text を主題の語で書き直す（比喩や言い回しを主題の用語に置き換える）。"
        )
    if sem == 0:
        lines.append(
            "  ⚠ semantic レッグの供給が 0 件です（どの段で落ちたかは下の『semantic レッグ内訳』行。"
            "その行が無ければ seed_semantic:false で無効化されている）。"
            "名簿は純語彙シードのみで構成され、テーマ本文は検索に一度も入っていません＝"
            "主題適合は『良好』でも『不良』でもなく未検証です。"
        )
    return "\n".join(lines)


_SEMANTIC_SOURCE_LABELS = {
    "seed_semantic_text": "呼び手の seed_semantic_text",
    "theme_prose": "テーマ本文（overview+goal+why）",
    "keywords": "英語 keywords_include（テーマ本文が非英語のため差し替え）",
}


def render_semantic_leg(report: Optional[Dict[str, Any]]) -> str:
    """One line accounting for the semantic seed leg's supply, stage by stage (F-13, 2026-09-11).

    "semantic レッグ供給 0 件" recurred five times (8/31–9/11) without a cause: the endpoint
    failing, a Japanese query retrieving Japanese-language records, and the home-Field cut all
    render as the same zero. This line names the query that was sent and where the results went.
    """
    if not report:
        return ""
    src = _SEMANTIC_SOURCE_LABELS.get(report.get("source"), str(report.get("source")))
    share = report.get("prose_non_latin_share") or 0.0
    head = (
        f"  ・semantic レッグ内訳: 検索文={src}・{report.get('chars', 0)} 字"
        + ("（上限で切詰め）" if report.get("truncated") else "")
        + (f"・テーマ本文の非ラテン文字率 {share:.0%}" if share > 0 else "")
    )
    gw = report.get("gateway_wait") or {}
    if report.get("error"):
        if gw.get("gateway_504") and not gw.get("recovered"):
            # F-33: the leg already waited out the streak it could; say how long, so the caller
            # neither reads the drifted lexical-only roster as the theme's neighbourhood nor
            # re-sends immediately into the same streak.
            return (
                head + f" → 取得失敗（504 を {gw['gateway_504']} 回・{gw['waited_sec']:g} 秒待って未回復・F-33）"
                "＝検索文の良否は未判定。**この回の名簿は語彙シードのみ**で主題適合は未検証です。"
                "504 はエンドポイントが冷えた状態から立ち上がるまで（実測 30〜40 秒、長い日は数分）連続し、明けると続けて通ります（課金されません）——"
                "数分おいてから同じ呼び出しを再投してください。"
            )
        return (
            head + f" → 取得失敗（{report['error']}）＝検索文の良否は未判定。"
            "504 は一過性のことが多い（同じ呼び出しの再投で通る例あり・F-16）。"
        )
    langs = report.get("languages") or {}
    lang_txt = " / ".join(f"{k} {v}" for k, v in langs.items()) or "—"
    if report.get("keep_offfield") and report.get("offfield_demoted"):
        # F-27: off-Field results are no longer discarded, so the line must not read as a cut.
        field_txt = (f" → home Field 外 {report.get('offfield_demoted', 0)}"
                     "（捨てずに後方へ・F-27）")
    else:
        field_txt = f" → home Field 外 −{report.get('dropped_home_field', 0)}"
    line = (
        head + f" → 返却 {report.get('raw', 0)}（言語 {lang_txt}）"
        f" → abstract 無し −{report.get('dropped_no_abstract', 0)}"
        + field_txt
        + f" → 供給 {report.get('supplied', 0)}"
        + (f"（504 を {gw['gateway_504']} 回受け {gw['waited_sec']:g} 秒待って回復・F-33）"
           if gw.get("gateway_504") and gw.get("recovered") else "")
    )
    if report.get("source") == "theme_prose" and share > 0.3:
        line += (
            "\n  ⚠ テーマ本文が非英語のまま semantic 検索に入りました（英語 keywords も無い）。"
            "埋め込み検索は意味より先に言語で近傍を取るため、返るのは同言語の文献です。"
            "英語の擬似アブストラクト（約80語）を seed_semantic_text に渡してください。"
        )
    elif report.get("source") == "keywords":
        line += (
            "\n  ・注: テーマ本文が非英語のため英語 keywords で代用しました。"
            "主題の文章で引きたいときは英語の擬似アブストラクト（約80語）を seed_semantic_text に渡してください。"
        )
    return line


# --- F-46: which seed leg a bridge, and a candidate, came from ---------------------------------
#
# seihai 2026-10-06: the per-bridge meter read a calm 42% / 30%, the roster line warned "lexical
# topic agreement 0/10", and about 45 of the 60 candidates were corporate finance. What tied the
# two together was missing: two off-topic lexical seeds (factor-zoo surveys) cited 27 and 26 of
# the 50 pooled bridges while the on-topic semantic seeds cited 0-5 each. Replayed the same day
# (45 live bridges, 60 candidates): 30 bridges were cited by lexical-origin seeds ONLY and 15 by
# semantic-origin seeds only, none by both; 39 candidates arrived through the first group alone
# and 21 through the second. The pool was two disjoint ancestries, and the per-bridge meter
# cannot see that because no single bridge is large.
#
# The replay also showed why this reports the split and does NOT say which side to read. Its
# theme prose ("noisy scores", "top-ranked", "seated") pulled the SEMANTIC leg into voting
# theory and rank aggregation, while the subject's own papers (Romano-Wolf, Hansen's SPA test)
# arrived through the lexical side, next to the corporate-finance ones. The F-13-L line treats
# the semantic leg as the reference; on that run the reference itself had drifted. So each side
# is shown with its largest contributing seeds and the caller judges by their titles.

ROUTE_LEXICAL = "lexical"
ROUTE_SEMANTIC = "semantic"
ROUTE_BOTH = "both"
ROUTE_NONE = "none"
_ROUTES = (ROUTE_LEXICAL, ROUTE_SEMANTIC, ROUTE_BOTH, ROUTE_NONE)
_ROUTE_TOP_SEEDS = 2


@dataclass
class SeedRoutes:
    """Bridge pool and candidates split by the seed leg whose seeds cite the bridge."""
    pool: int
    bridges: Dict[str, int]              # route -> pooled bridges
    candidates: Dict[str, int]           # route -> candidates
    bridge_route: Dict[str, str]         # bridge id -> route (bridges no seed cites are absent)
    total_contribution: int              # sum over seeds of the pooled bridges each cites
    top_seeds: Dict[str, List[SeedRow]]  # leg -> its largest contributors (contribution > 0)


def seed_routes(
    seeds: Sequence[Work],
    candidates: Sequence[Work],
    bridges: Iterable[str],
    semantic_ids: Iterable[str],
) -> SeedRoutes:
    """Split the pool by which leg's seeds cite each bridge, and the candidates by which side
    of that split they arrived through. A seed present in both retrievals counts as semantic
    (the same rule as the F-13-L cross-leg check)."""
    bset = _as_set(bridges)
    sem = {str(i) for i in semantic_ids}
    seed_list = list(seeds or [])
    seed_leg = [ROUTE_SEMANTIC if str(s.id) in sem else ROUTE_LEXICAL for s in seed_list]
    legs: Dict[str, Set[str]] = {}
    for s, leg in zip(seed_list, seed_leg):
        for b in set(s.referenced_works or []) & bset:
            legs.setdefault(b, set()).add(leg)
    bridge_route = {b: (ROUTE_BOTH if len(v) > 1 else next(iter(v))) for b, v in legs.items()}
    bridge_counts = {r: 0 for r in _ROUTES}
    for b in bset:
        bridge_counts[bridge_route.get(b, ROUTE_NONE)] += 1
    cand_counts = {r: 0 for r in _ROUTES}
    for c in candidates or []:
        cand_counts[candidate_route(c, bridge_route)] += 1
    rows = seed_rows(seed_list, bset)
    top: Dict[str, List[SeedRow]] = {}
    for leg in (ROUTE_LEXICAL, ROUTE_SEMANTIC):
        mine = [r for r, l in zip(rows, seed_leg) if l == leg and r.bridge_contribution]
        top[leg] = sorted(mine, key=lambda r: -r.bridge_contribution)[:_ROUTE_TOP_SEEDS]
    return SeedRoutes(
        pool=len(bset), bridges=bridge_counts, candidates=cand_counts, bridge_route=bridge_route,
        total_contribution=sum(r.bridge_contribution for r in rows), top_seeds=top,
    )


def candidate_route(work: Work, bridge_route: Dict[str, str]) -> str:
    """lexical / semantic: every pooled bridge the candidate cites is cited by that leg's seeds
    only. both: it cites bridges of both sides (or one that both legs cite). none: it cites no
    pooled bridge that a seed cites."""
    sides = {bridge_route[b] for b in set(work.referenced_works or []) if b in bridge_route}
    if not sides:
        return ROUTE_NONE
    return next(iter(sides)) if len(sides) == 1 else ROUTE_BOTH


def lexical_bridges_last(
    seeds: Sequence[Work], pool: Sequence[str], semantic_ids: Iterable[str],
) -> "tuple[List[str], int]":
    """The pool with the bridges that only lexical-leg seeds cite moved to the end (F-66).

    The per-bridge scan walks the pool in order until 60 candidates are in, so this spends the
    slots on bridges a semantic-leg seed also reaches first; the lexical-only ones still supply
    the rest and the OR backfill. Measured 2026-10-23 on 15 seihai runs (10-06..10-22, every
    theme family): the caller scored purpose_sim >= 0.5 on 2/166 lexical-only candidates (1%,
    none also distant) vs 14/231 semantic-only and 21/503 both. Returns (pool, moved).
    """
    route = seed_routes(seeds, [], pool, semantic_ids).bridge_route
    lexical = [b for b in pool if route.get(b) == ROUTE_LEXICAL]
    if not lexical or not any(route.get(b) in (ROUTE_SEMANTIC, ROUTE_BOTH) for b in pool):
        return list(pool), 0
    moved = set(lexical)
    return [b for b in pool if b not in moved] + lexical, len(lexical)


def small_bridges_first(
    pool: Sequence[str], cited: Dict[str, int], keep_tail: int = 0,
) -> List[str]:
    """The pool re-ordered so the per-bridge scan walks the least-cited bridges first (F-85-S).

    The pool order is "most seeds share it first", and a theme whose seeds all evaluate on the
    same benchmark suite puts the suite at the head: llm-evolve 2026-11-20 (model merging) had
    RESISC45 / CLIP / DTD / GTSRB / Cars / EuroSAT / SUN at seed-share 10-14, and their citers
    outside Computer Science (crop disease, remote sensing, chest X-ray) took 54 of the 60
    slots. Walking by size, the method bridges (Fisher merging 825, Git Re-Basin 390, mode
    connectivity 595-814) fill the slots first and the datasets / foundation models only fill
    what those could not. Same-size bridges keep the pool order (stable sort); a bridge whose
    size is unknown (liveness failed open) goes to the end of its group. ``keep_tail`` is the
    F-66 lexical-only block at the end of the pool: it stays at the end, sorted on its own.
    """
    pool = list(pool)
    split = len(pool) - max(0, min(keep_tail, len(pool)))

    def key(b: str):
        n = cited.get(short_id(b))
        return (n is None, n or 0)

    return sorted(pool[:split], key=key) + sorted(pool[split:], key=key)


def render_small_bridges_first(pool: Sequence[str], cited: Dict[str, int], keep_tail: int = 0) -> str:
    """One diagnostics line saying the scan walked the pool by size (F-85-S)."""
    sizes = [cited[short_id(b)] for b in pool if short_id(b) in cited]
    unknown = len(pool) - len(sizes)
    span = f"被引用 {min(sizes):,}〜{max(sizes):,}" if sizes else "被引用は不明"
    return (
        f"- bridge の走査順 (F-85-S): 被引用の小さい bridge から走査した（プール {len(pool)} 本・{span}"
        + (f"・不明 {unknown} 本はその群の最後" if unknown else "")
        + (f"・語彙側だけの {keep_tail} 本は後ろのまま、その中で小さい順" if keep_tail else "")
        + "）。データセットや基礎モデルのような被引用の大きい bridge は、小さい bridge の引用側で"
          "枠が埋まらなかった分だけを埋める（外してはいない）。従来の順（複数シードが共有する bridge から）は"
          " bridge_order:\"pool\"。"
    )


def seed_pool_coverage(seeds: Sequence[Work], pool: Iterable[str]) -> Dict[str, Any]:
    """How the bridge pool splits across the roster (F-73).

    seihai 2026-10-29: the seeds at the centre of the question cited 0-1 pooled bridges, two
    reference-heavy seeds off to the side cited 18 and 16. The pool takes references several
    seeds share first, so a seed whose references nobody else cites gets only what is left.
    """
    pset = set(pool or [])
    contrib: List[int] = []
    shared: Dict[str, int] = {}
    absent: List[Dict[str, Any]] = []
    for s in seeds or []:
        refs = set(s.referenced_works or [])
        hit = refs & pset
        contrib.append(len(hit))
        for b in hit:
            shared[b] = shared.get(b, 0) + 1
        if refs and not hit:
            absent.append({"title": str(s.title or "(no title)"), "refs": len(refs)})
    total = sum(contrib)
    return {"pool": len(pset), "shared": sum(1 for v in shared.values() if v >= 2),
            "top2_share": (sum(sorted(contrib, reverse=True)[:2]) / total) if total else 0.0,
            "absent": absent}


def render_seed_pool_coverage(cov: Dict[str, Any], *, head: int = 3) -> str:
    line = (f"- シード別の bridge 枠 (F-73): プール {cov['pool']} 本のうち複数シードが共有 {cov['shared']} 本"
            f"・上位 2 シードの寄与 {cov['top2_share'] * 100:.0f}%")
    absent = cov["absent"]
    if absent:
        names = " / ".join(
            f"「{a['title'][:60]}」（参照 {a['refs']} 本）" for a in sorted(absent, key=lambda a: -a["refs"])[:head])
        line += (f"。参照を持つのにプールに 0 本のシード {len(absent)} 件: {names}"
                 "＝共有の多い参照から先に枠を取るので、これらのシードからは交差候補が来ません")
    return line


def render_seed_routes(routes: SeedRoutes, *, lexical_topic_fraction: Optional[float] = None) -> str:
    """The F-46 lines. The warning has no threshold of its own: it fires when the F-13-L line
    already found the two legs' Topics apart AND candidates arrived through one leg's bridges
    alone. It names both sides and leaves the choice to the caller (see the block comment)."""
    b, c = routes.bridges, routes.candidates
    line = (
        f"- bridge の供給元 (F-46): bridge プール {routes.pool} 本＝語彙由来シードだけが引用 "
        f"{b[ROUTE_LEXICAL]} 本／semantic 由来シードだけ {b[ROUTE_SEMANTIC]} 本／両方 {b[ROUTE_BOTH]} 本"
        + (f"／どのシードも引用しない {b[ROUTE_NONE]} 本" if b[ROUTE_NONE] else "")
        + f"。交差候補 {sum(c.values())} 件＝語彙側の bridge だけを経由 {c[ROUTE_LEXICAL]} 件／"
        f"semantic 側だけ {c[ROUTE_SEMANTIC]} 件／両方 {c[ROUTE_BOTH]} 件"
        + (f"／経路不明 {c[ROUTE_NONE]} 件" if c[ROUTE_NONE] else "")
        + "（候補ごとの経路は materials の bridge_signals.seed_route）"
    )
    for leg, label in ((ROUTE_LEXICAL, "語彙側"), (ROUTE_SEMANTIC, "semantic 側")):
        top = routes.top_seeds.get(leg) or []
        if top and routes.total_contribution:
            share = sum(r.bridge_contribution for r in top) / routes.total_contribution
            line += (
                f"\n  ・{label}で bridge 寄与の大きいシード: "
                + "／".join(f"{r.title[:60]}（{r.bridge_contribution} 本）" for r in top)
                + f"＝全シードの延べ寄与 {routes.total_contribution} 本の {share * 100:.0f}%"
            )
    one_sided = c[ROUTE_LEXICAL] + c[ROUTE_SEMANTIC]
    if (lexical_topic_fraction is not None and lexical_topic_fraction < SEED_LEG_TOPIC_WARN_BELOW
            and one_sided):
        line += (
            f"\n  ⚠ 2 つのレッグのシードはトピックが重なっておらず（上の F-13-L）、交差候補のうち "
            f"{one_sided} 件は片方のレッグの祖先文献だけを経由しています（語彙側 {c[ROUTE_LEXICAL]}・"
            f"semantic 側 {c[ROUTE_SEMANTIC]}）＝交差候補は別々の系統の寄せ集めで、少なくとも片方は"
            "主題の祖先を通っていません。どちらが主題かは上の寄与の大きいシードの題で判断し、"
            "その側の候補（seed_route）から読んでください。キーワードの同形異義で語彙側が外れることも、"
            "テーマ本文の言い回しに引かれて semantic 側が外れることもあります。"
        )
    return line


# --- F-93: semantic-leg seeds whose Topic the keyword search never retrieved ---------------------
#
# seihai 2026-11-21 (weekly, champion/challenger "incumbent" re-measurement): the theme prose said
# "incumbent" four times and the semantic leg seated four U.S. House incumbency-advantage papers
# (Electoral Systems and Political Participation / Game Theory and Voting Systems). The F-13-L line
# read 13/13 = 100% because it checks the OTHER direction only — is each keyword-found seed's
# Topic among the prose-found ones — and the keyword seeds (backtest overfitting) were all there.
# The top 4 bridges were election papers and about 25 of the 60 candidates were elections, and
# F-66 had moved those bridges to the FRONT, since a semantic seed cites them. This is the same
# drift the F-46 block comment records for the 10-xx winner's-curse replay (voting theory and
# rank aggregation pulled in by "seated"), seen from the side no line measured.
#
# It is a count, not a verdict: a semantic seed with a Topic the keywords missed can be the
# subject's own neighbourhood the keywords could not name (11-21: "Forecast comparisons in
# unstable environments"). Nothing is excluded or re-ordered here.


def semantic_only_topic_seeds(
    seeds: Sequence[Work],
    lexical_pool: Sequence[Work],
    semantic_ids: Iterable[str],
    candidates: Sequence[Work],
    bridges: Iterable[str],
) -> Dict[str, Any]:
    """Roster seeds from the semantic leg whose primary Topic no lexical-leg retrieval shares,
    and the pooled bridges / candidates that reach the roster ONLY through those seeds."""
    sem = {str(i) for i in semantic_ids}
    lex_ids = {str(w.id) for w in lexical_pool or []}
    lex_topics = {_topic(w) for w in lexical_pool or []} - {""}
    bset = _as_set(bridges)
    roster = list(seeds or [])
    semantic = [s for s in roster if str(s.id) in sem and str(s.id) not in lex_ids]
    orphans = [s for s in semantic if _topic(s) and _topic(s) not in lex_topics]
    orphan_ids = {str(s.id) for s in orphans}
    citers: Dict[str, Set[str]] = {}
    for s in roster:
        for b in set(s.referenced_works or []) & bset:
            citers.setdefault(b, set()).add(str(s.id))
    only = {b for b, who in citers.items() if who <= orphan_ids}
    cand_ids: List[str] = []
    cand_refs = []
    for c in candidates or []:
        refs = set(c.referenced_works or [])
        cand_refs.append(refs)
        via = {b for b in refs if b in citers}
        if via and via <= only:
            cand_ids.append(str(c.id))
    rows = []
    for s in orphans:
        mine = set(s.referenced_works or []) & bset
        rows.append({"id": str(s.id), "title": str(s.title or "(no title)"), "topic": _topic(s),
                     "bridges": len(mine),
                     # candidates passing through at least one bridge this seed cites (not exclusive:
                     # seeds sharing a Topic usually share the bridges too)
                     "candidates": sum(1 for refs in cand_refs if refs & mine)})
    return {
        "semantic_in_roster": len(semantic),
        "lexical_pool": len(list(lexical_pool or [])),
        "lexical_topics": len(lex_topics),
        "orphans": rows,
        "orphan_only_bridges": len(only),
        "orphan_only_candidates": len(cand_ids),
        "candidate_ids": cand_ids,
    }


def render_semantic_only_topics(rep: Dict[str, Any], *, head: int = 4) -> str:
    """One diagnostics line (F-93), printed whenever the semantic leg seated a seed."""
    n_sem = rep["semantic_in_roster"]
    if not n_sem:
        return ""
    orphans = rep["orphans"]
    if not orphans:
        return (f"  ・semantic 側だけの Topic (F-93): 名簿の semantic 由来 {n_sem} 件はどれも、"
                f"語彙レッグの取得 {rep['lexical_pool']} 件のどれかと Topic が重なる")
    # Kept short: this block counts against materials_max_chars (F-91).
    names = " / ".join(
        f"「{o['title'][:40]}」（{o['topic']}・候補 {o['candidates']} 件）"
        for o in sorted(orphans, key=lambda o: (-o["candidates"], -o["bridges"]))[:head])
    more = f" ほか {len(orphans) - head} 件" if len(orphans) > head else ""
    return (
        f"  ・semantic 側だけの Topic (F-93): semantic 由来 {n_sem} 件中 {len(orphans)} 件は"
        f"語彙レッグの取得 {rep['lexical_pool']} 件と Topic が重ならない: {names}{more}"
        f"＝これらだけが引用する bridge {rep['orphan_only_bridges']} 本・それだけを通った交差候補 "
        f"{rep['orphan_only_candidates']} 件（F-13-L は逆向きの照合なので 100% でもここに出る。"
        "本文の語の別義か、語彙で引けない主題の近傍かは題で判断。除外も並べ替えもしていない）"
    )


# --- F-44: where OpenAlex files each candidate, and whether the seed side had seen that Topic --
#
# seihai 2026-10-02 and 2026-10-09: the caller classified all 60 candidates by hand to learn
# that 46 (10/02) and about 35 (10/09) were the theme's own subject filed under a sibling Field.
# The home exclusion (F-32) removes the roster's Fields and the Topics the roster holds twice or
# more; measured on 10/02, the Topic that made up 25 of the 60 candidates sat in the roster 0
# times and in the semantic leg's retrieval twice, so nothing excluded it and nothing said so.
# This reports the filing per candidate and counts the candidates whose Topic the seed side had
# already retrieved. It excludes nothing and has no threshold: whether to widen the exclusion
# (F-44) is undecided, and it needs exactly this count over more than one theme.
#
# A shared Topic does not say the candidate is the subject. Replayed on the saved 2026-10-06
# runs: on the bid-ask-spread theme 23 of 60 candidates shared a Topic with the roster, and all
# 23 were the drift (blockholders, dividends, governance). The roster seed carrying that Topic
# was on the subject ("Bid-ask spread and order size in the foreign exchange market") — OpenAlex
# files it under Corporate Finance and Governance. On the winner's-curse theme the subject's own
# papers (Romano-Wolf, Hansen's SPA test) were filed under Topics no seed had, so 0 of 60 were
# marked. Hence the roster seed that carries the Topic is named, and the line gives no verdict.

TOPIC_SEEN_ROSTER = "roster"        # a roster seed is filed under the candidate's Topic
TOPIC_SEEN_SEED_POOL = "seed_pool"  # no roster seed is, but a retrieved seed candidate is
TOPIC_SEEN_NONE = "none"
_TOPIC_SEEN = (TOPIC_SEEN_ROSTER, TOPIC_SEEN_SEED_POOL, TOPIC_SEEN_NONE)
_FILING_TOP_FIELDS = 5
_FILING_TOP_TOPICS = 5


@dataclass
class CandidateFiling:
    """The candidates' OpenAlex Field / Topic distribution, against the seed side's Topics."""
    total: int
    unfiled: int                      # candidates with no primary Topic
    fields: List[tuple]               # (Field name, candidates), most frequent first
    topics: List[tuple]               # (Topic, Field, candidates, seen, roster seed title)
    seen: Dict[str, int]              # seen level -> candidates
    roster_topic_ids: Set[str]
    seed_pool_topic_ids: Set[str]


def _topic_ids(works: Iterable[Work]) -> Set[str]:
    out: Set[str] = set()
    for w in works or []:
        tid = (getattr(w, "source_meta", None) or {}).get("primary_topic_id")
        if tid:
            out.add(str(tid))
    return out


def _topic_seen(topic_id: str, roster: Set[str], pool: Set[str]) -> str:
    if topic_id and topic_id in roster:
        return TOPIC_SEEN_ROSTER
    if topic_id and topic_id in pool:
        return TOPIC_SEEN_SEED_POOL
    return TOPIC_SEEN_NONE


def candidate_filing(
    candidates: Sequence[Work], seeds: Sequence[Work], seed_pool: Sequence[Work] = (),
) -> CandidateFiling:
    """Count the candidates by Field and Topic. ``seed_pool`` is every seed candidate the run
    retrieved (both legs, before the roster was trimmed)."""
    roster = _topic_ids(seeds)
    pool = _topic_ids(seed_pool) - roster
    roster_seed: Dict[str, str] = {}
    for w in seeds or []:
        tid = (getattr(w, "source_meta", None) or {}).get("primary_topic_id")
        if tid:
            roster_seed.setdefault(str(tid), str(w.title or ""))
    fields: Dict[str, int] = {}
    topics: Dict[str, List[Any]] = {}
    seen = {k: 0 for k in _TOPIC_SEEN}
    unfiled = 0
    for c in candidates or []:
        meta = getattr(c, "source_meta", None) or {}
        tid = str(meta.get("primary_topic_id") or "")
        fname = str(meta.get("primary_topic_field_name") or "")
        if fname:
            fields[fname] = fields.get(fname, 0) + 1
        if not tid:
            unfiled += 1
        else:
            row = topics.setdefault(tid, [str(meta.get("primary_topic_name") or tid), fname, 0])
            row[2] += 1
        seen[_topic_seen(tid, roster, pool)] += 1
    return CandidateFiling(
        total=len(candidates or []), unfiled=unfiled,
        fields=sorted(fields.items(), key=lambda kv: (-kv[1], kv[0])),
        topics=[(name, fname, n, _topic_seen(tid, roster, pool), roster_seed.get(tid, ""))
                for tid, (name, fname, n) in sorted(topics.items(), key=lambda kv: (-kv[1][2], kv[1][0]))],
        seen=seen, roster_topic_ids=roster, seed_pool_topic_ids=pool,
    )


def candidate_filing_tag(work: Work, filing: CandidateFiling) -> Dict[str, str]:
    """The per-candidate keys added to ``bridge_signals`` on the materials path."""
    meta = getattr(work, "source_meta", None) or {}
    tid = str(meta.get("primary_topic_id") or "")
    return {
        "openalex_field": str(meta.get("primary_topic_field_name") or ""),
        "openalex_topic": str(meta.get("primary_topic_name") or ""),
        "topic_seen": _topic_seen(tid, filing.roster_topic_ids, filing.seed_pool_topic_ids),
    }


_FILING_SEED_TITLE_CHARS = 50


def _seen_label(seen: str, seed_title: str) -> str:
    if seen == TOPIC_SEEN_ROSTER:
        return f"［名簿のシードと同じ Topic: {seed_title[:_FILING_SEED_TITLE_CHARS]}］"
    if seen == TOPIC_SEEN_SEED_POOL:
        return "［名簿に絞る前のシード候補と同じ Topic］"
    return ""


def render_candidate_filing(filing: CandidateFiling) -> str:
    """The F-44 lines: the candidates' Fields, their largest Topics, and how many candidates sit
    in a Topic the seed side had retrieved. No verdict and no threshold (see the block comment)."""
    if not filing.total:
        return ""
    s = filing.seen
    line = (
        f"- 交差候補の分類 (F-44): 交差候補 {filing.total} 件の OpenAlex Field＝"
        + ("／".join(f"{name} {n}" for name, n in filing.fields[:_FILING_TOP_FIELDS]) or "不明")
        + (f"／ほか {len(filing.fields) - _FILING_TOP_FIELDS} Field"
           if len(filing.fields) > _FILING_TOP_FIELDS else "")
        + (f"（Topic 未分類 {filing.unfiled} 件）" if filing.unfiled else "")
    )
    if filing.topics:
        line += "\n  ・件数の多い Topic: " + "／".join(
            f"{name}（{fname or 'Field 不明'}）{n} 件" + _seen_label(seen, seed_title)
            for name, fname, n, seen, seed_title in filing.topics[:_FILING_TOP_TOPICS]
        )
    line += (
        f"\n  ・シード側が既に引いていた Topic に属する候補: 名簿のシードと同じ Topic "
        f"{s[TOPIC_SEEN_ROSTER]} 件／名簿には無いが、取得したシード候補（名簿に絞る前・両レッグ）と"
        f"同じ Topic {s[TOPIC_SEEN_SEED_POOL]} 件／どちらにも無い Topic {s[TOPIC_SEEN_NONE]} 件。"
        "ホーム除外が外すのは名簿の主要 Field と名簿が 2 件以上占める Topic だけなので、前の 2 つは"
        "除外を通ります。同じ Topic でも主題とは限りません: 主題そのものが兄弟 Field に分類されて"
        "通った場合と、主題のシード 1 本が OpenAlex で別分野の Topic に分類されていて、その分野の"
        "候補が並んだ場合があります。逆に、主題の論文がどのシードにも無い Topic に分類されている"
        "こともあります。どれに当たるかは候補の題で確かめてください（候補ごとの値は materials の "
        "bridge_signals.openalex_field／openalex_topic／topic_seen）"
    )
    return line


def _fmt_int(n: Optional[int]) -> str:
    return f"{int(n):,}" if isinstance(n, int) else "?"


def render_diagnostics(
    seeds: Sequence[Work],
    candidates: Sequence[Work],
    bridges: Iterable[str],
    *,
    ranked: Optional[Sequence[Work]] = None,
    labels: Optional[Dict[str, Dict[str, Any]]] = None,
    seed_limit: int = 30,
    bridge_limit: int = 5,
    top_n: int = 10,
) -> str:
    """Render the seed list, the busiest bridges, and the hub-concentration meter as markdown."""
    bset = _as_set(bridges)
    rows = seed_rows(seeds, bset)
    usage = bridge_usage(seeds, candidates, bset)
    conc = bridge_concentration(candidates, bset, top_n=top_n, ranked=ranked)
    labels = labels or {}

    lines: List[str] = []
    lines.append(
        f"収集診断: シード {len(rows)} 件 / bridge プール {len(bset)} 本 / "
        f"交差候補 {len(candidates or [])} 件"
    )

    if conc.candidates and conc.top_bridge_id:
        top_lab = labels.get(short_id(conc.top_bridge_id), {})
        top_name = top_lab.get("title") or short_id(conc.top_bridge_id)
        lines.append(
            f"- bridge 集中度: 最頻 bridge が交差候補の {conc.top_bridge_share * 100:.0f}%"
            f"（上位 {conc.top_n} 件では {conc.top_n_share * 100:.0f}%）を占める"
            f" / 候補あたり平均 {conc.mean_shared_bridges:.2f} 本"
            f" / 共有 bridge 1本のみの候補 {conc.single_bridge_candidates}/{conc.candidates} 件"
            f" / 実際に使われた bridge {conc.distinct_bridges_used} 本"
        )
        lines.append(
            f"- 最頻 bridge: {top_name}"
            + (f"（被引用 {_fmt_int(top_lab.get('cited_by_count'))}）" if top_lab else "")
        )

    lines.append("")
    lines.append(f"**使用シード（{len(rows)} 件・この検索結果が全ての起点）**")
    for i, r in enumerate(rows[:seed_limit], 1):
        ref = r.doi or r.id
        lines.append(
            f"{i}. {r.title} — {r.year or '?'} | {r.venue or '(venue不明)'} | "
            f"被引用 {_fmt_int(r.cited_by_count)} | bridge 寄与 {r.bridge_contribution} 本 | {ref}"
        )
    if len(rows) > seed_limit:
        lines.append(f"…他 {len(rows) - seed_limit} 件")
    if rows:
        # F-76: a seed never reaches the materials or the output, and its row shows the DOI when
        # there is one, so a seed worth reading (seihai 10-31: 3 on-topic, 0 candidates passed)
        # had no id to read it by.
        lines.append(
            "- シードは交差候補にも最終出力にも入りません（F-76）。主題に当たるシードはここで拾ってください。"
            f"read_works に渡すと全文が読めます: {', '.join(short_id(r.id) for r in rows)}"
        )

    used = [u for u in usage if u.candidate_citers > 0]
    lines.append("")
    lines.append(
        f"**交差候補が通った bridge（上位 {min(bridge_limit, len(used))} 本 / "
        f"通行のあった bridge {len(used)} 本）**"
    )
    for i, u in enumerate(used[:bridge_limit], 1):
        lab = labels.get(short_id(u.id), {})
        name = lab.get("title") or short_id(u.id)
        cited = f" | 被引用 {_fmt_int(lab.get('cited_by_count'))}" if lab else ""
        lines.append(
            f"{i}. {name} — 交差候補 {u.candidate_citers} 件 / "
            f"シード {u.seed_citers} 件が引用{cited} | {short_id(u.id)}"
        )
    if used:
        # F-83: seihai 11-02 found the on-topic work among the bridges (Osler 2003, 2nd by traffic)
        # with 0 candidates passing. Like seeds (F-76), bridges never reach the output.
        lines.append(
            "- bridge も交差候補にも最終出力にも入りません（F-83）。主題に当たる bridge は"
            "行末の W 番号を read_works に渡すと全文が読めます。"
        )
    else:
        lines.append("（bridge 通行の記録なし＝候補の referenced_works が取得できていない可能性）")

    return "\n".join(lines)


__all__ = [
    "SeedRow",
    "BridgeUsage",
    "BridgeConcentration",
    "short_id",
    "seed_rows",
    "bridge_usage",
    "bridge_concentration",
    "resolve_work_labels",
    "resolve_ids_batched",
    "filter_live_bridges",
    "render_diagnostics",
    "seed_routes",
    "seed_pool_coverage",
    "render_seed_pool_coverage",
    "lexical_bridges_last",
    "render_semantic_only_topics",
    "semantic_only_topic_seeds",
    "candidate_route",
    "render_seed_routes",
    "head_window_note",
    "CandidateFiling",
    "candidate_filing",
    "candidate_filing_tag",
    "render_candidate_filing",
]


# ---------------------------------------------------------------------------
# F-85 instrument (2026-11-13): how big are the bridges each candidate routes through?
# F-85's open prescription (a) — cap bridges by citation count, opt-in — was never measured
# because nothing joined a candidate to the size of its bridges: materials drop
# referenced_works (F-50) and the bridge table names only the top 5. The cap would remove a
# candidate only when EVERY bridge it routes through is above the cap, so the smallest one
# (``bridge_cited_min``) is the number that decides it. Sizes come from the liveness call
# (select=id,cited_by_count), so this adds no request. Nothing is filtered here.
# ---------------------------------------------------------------------------

BRIDGE_SIZE_TIERS = ((20_000, "2万以上"), (5_000, "5千〜2万"), (1_000, "千〜5千"), (0, "千未満"))


def candidate_bridge_sizes(
    work: Work, bridges: Iterable[str], cited: Dict[str, int],
) -> Optional["tuple[int, int]"]:
    """(smallest, largest) cited_by_count among the pool bridges ``work`` cites, or None."""
    pool = {short_id(b) for b in bridges or []}
    sizes = [cited[s] for s in {short_id(r) for r in (work.referenced_works or [])}
             if s in pool and s in cited]
    return (min(sizes), max(sizes)) if sizes else None


def bridge_size_tier(n: int) -> str:
    for floor, label in BRIDGE_SIZE_TIERS:
        if n >= floor:
            return label
    return BRIDGE_SIZE_TIERS[-1][1]


def render_bridge_size_tiers(
    cands: Sequence[Work], bridges: Iterable[str], cited: Dict[str, int],
) -> str:
    """One diagnostics line: candidates split by the size of the SMALLEST bridge they use."""
    if not cited or not cands:
        return ""
    bridges = list(bridges or [])
    counts = {label: 0 for _, label in BRIDGE_SIZE_TIERS}
    unknown = 0
    for w in cands:
        sz = candidate_bridge_sizes(w, bridges, cited)
        if sz is None:
            unknown += 1
        else:
            counts[bridge_size_tier(sz[0])] += 1
    parts = " / ".join(f"{label} {counts[label]} 件" for _, label in BRIDGE_SIZE_TIERS)
    return (
        f"- bridge の大きさ (F-85): 交差候補 {len(cands)} 件を、通る bridge のうち最小の被引用で分けると "
        f"{parts}" + (f" / 不明 {unknown} 件" if unknown else "")
        + "。候補ごとの値は materials の bridge_signals.bridge_cited_min／bridge_cited_max"
          "（被引用の上限で bridge を外す処方は入れていない。被引用の小さい bridge から枠を埋めるのは "
          "bridge_order:\"small_first\"・F-85-S）"
    )

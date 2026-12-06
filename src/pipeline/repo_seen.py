"""F-96: byrepo remembers which repositories it has already returned, across every call.

seihai 2026-09-30 .. 12-05 and the performance survey (YouTube 2026-12-05: "the same three
repositories as 11-07") kept receiving the same anchors (eslazarev/purged-cross-validation 12
times, stefan-jansen/machine-learning-for-trading 12 times ...). byrepo had no cross-run memory
at all (the byserendipity/bybridge history is per theme hash and byrepo never used it), and the
caller rewrites theme_overview every run, so a per-theme memory would not have matched anyway.

This log is global to byrepo (one file, every theme): key = the anchor's id without the scheme
("github.com/owner/repo"), value = how often it was returned, first and last date. Default use
is a one-line instrument only; ``exclude_seen_repos`` (opt-in) drops already-returned anchors
from the pool before the cut, backfilling from them only when the rest cannot fill the count.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

_SEEN_PATH = Path("data/byrepo_seen.json")


def repo_key(work_id: str) -> str:
    s = str(work_id or "").strip().lower()
    for p in ("https://", "http://"):
        if s.startswith(p):
            s = s[len(p):]
    if s.startswith("www."):
        s = s[4:]
    return s.rstrip("/")


def load_seen(path: Optional[Path] = None) -> Dict[str, Dict]:
    path = Path(path or _SEEN_PATH)   # resolved per call so tests can redirect _SEEN_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def record_returned(ids: Iterable[str], *, today: Optional[str] = None,
                    path: Optional[Path] = None) -> None:
    """Add one return to each id (an id listed twice in one call counts once)."""
    today = today or date.today().isoformat()
    path = Path(path or _SEEN_PATH)
    keys = [k for k in dict.fromkeys(repo_key(i) for i in ids) if k]
    if not keys:
        return
    seen = load_seen(path)
    for k in keys:
        e = seen.get(k) or {"count": 0, "first": today, "last": ""}
        e["count"] = int(e.get("count") or 0) + 1
        e["first"] = min(str(e.get("first") or today), today)
        e["last"] = max(str(e.get("last") or ""), today)
        seen[k] = e
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(seen, ensure_ascii=False, indent=1, sort_keys=True),
                          encoding="utf-8")


def split_seen(works: List, seen: Dict[str, Dict]) -> Tuple[List, List]:
    """(not returned before, returned before), each in the given order."""
    fresh, old = [], []
    for w in works:
        (old if repo_key(getattr(w, "id", "")) in seen else fresh).append(w)
    return fresh, old


def pick_excluding_seen(ranked: List, seen: Dict[str, Dict], count: int) -> Tuple[List, List, int]:
    """Top ``count`` of ``ranked`` with already-returned anchors moved behind the fresh ones.

    Returns (picked, excluded_from_top, backfilled): ``excluded_from_top`` are the seen anchors
    that would have been in the plain top ``count``; ``backfilled`` is how many seen anchors had
    to be used anyway because the fresh ones could not fill ``count`` (never drops below it).
    """
    fresh, old = split_seen(ranked, seen)
    picked = fresh[:count]
    backfilled = 0
    if len(picked) < count:
        add = old[:count - len(picked)]
        backfilled = len(add)
        chosen = {id(w) for w in picked + add}
        picked = [w for w in ranked if id(w) in chosen]  # keep the rank order
    chosen = {id(w) for w in picked}
    excluded = [w for w in ranked[:count] if id(w) not in chosen]
    return picked, excluded, backfilled


def _short(key: str) -> str:
    return key[len("github.com/"):] if key.startswith("github.com/") else key


def render_seen_line(returned: List, seen: Dict[str, Dict], *, excluded: Optional[List] = None,
                     backfilled: int = 0, opt_in: bool = False) -> str:
    """One diagnostic line (plus one when the opt-in ran). ``seen`` is the log BEFORE this call."""
    hits = []
    for w in returned:
        k = repo_key(getattr(w, "id", ""))
        e = seen.get(k)
        if e:
            hits.append(f"{_short(k)}（{int(e.get('count') or 0) + 1} 回目・初回 {e.get('first') or '?'}"
                        f"・前回 {e.get('last') or '?'}）")
    n = len(returned)
    if hits:
        line = (f"既出のリポジトリ（F-96・byrepo の全呼び出しの記録）: 返した {n} 件のうち "
                f"**{len(hits)} 件は前の呼び出しでも返した** — " + "、".join(hits) + "。")
        if not opt_in:
            line += " 新しい顔ぶれを先に見るなら exclude_seen_repos:true。"
    else:
        line = f"既出のリポジトリ（F-96）: 返した {n} 件はどれも初めて返すリポジトリ。"
    if opt_in:
        ex = [_short(repo_key(getattr(w, "id", ""))) for w in (excluded or [])]
        line += ("\nexclude_seen_repos: 既出のため上位から外した " + (f"{len(ex)} 件（" + "、".join(ex) + "）"
                 if ex else "0 件") + (f"。新しいものだけでは {backfilled} 件足りず、既出から補った" if backfilled
                                      else "") + "。")
    return line + "\n\n"

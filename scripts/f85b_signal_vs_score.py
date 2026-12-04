"""F-85 (2026-12-04): which per-candidate bybridge signal separates the caller's anomalies?

No API. Reuses the session-log join of scripts/f85d_production_check.py (bybridge materials result
-> the same session's delegate_finalize purpose_sim, by id) and splits anomaly (purpose_sim < 0.20)
by every bridge_signals field. Writes output/f85b/rows.json.
"""
import collections, datetime, glob, json, os, re, sys
sys.path.insert(0, "D:/dev/repos/contra")
from src.mcp_server import BRIDGE_SIGNAL_ROW_ORDER

def short(i): return str(i).rsplit("/", 1)[-1]
def blocks(c):
    cc = c.get("content")
    if isinstance(cc, list): return "".join(x.get("text", "") for x in cc if isinstance(x, dict))
    return cc or ""
def materials(text):
    m = re.search(r"saved to:?\s*(\S+\.txt)", text)
    if m and os.path.exists(m.group(1)):
        raw = open(m.group(1), encoding="utf-8", errors="replace").read()
        try:
            data = json.loads(raw)
            text = "".join(b.get("text", "") for b in data) if isinstance(data, list) else raw
        except json.JSONDecodeError:
            text = raw
    k = text.find("\n[\n{")
    if k < 0: return None, text
    try: return json.loads(text[k:text.rfind("\n]") + 2]), text
    except json.JSONDecodeError: return None, text
def sig(m):
    s = m.get("bridge_signals")
    if isinstance(s, dict): return s
    row = m.get("bridge_signals_row")
    if isinstance(row, list): return dict(zip(BRIDGE_SIGNAL_ROW_ORDER, row))
    return {}

rows, seen_calls = [], set()
for path in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))):
    if os.path.getmtime(path) < 1760000000: continue
    text = open(path, encoding="utf-8", errors="replace").read()
    if "bybridge_collect" not in text or "delegate_finalize" not in text: continue
    uses, results, finals = {}, [], []
    for line in text.splitlines():
        try: rec = json.loads(line)
        except json.JSONDecodeError: continue
        for c in (rec.get("message") or {}).get("content") or []:
            if not isinstance(c, dict): continue
            if c.get("type") == "tool_use" and "bybridge_collect" in c.get("name", ""):
                uses[c["id"]] = (rec.get("timestamp"), c["input"])
            elif c.get("type") == "tool_use" and "delegate_finalize" in c.get("name", ""):
                finals.append(c["input"])
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in uses:
                results.append((uses[c["tool_use_id"]], blocks(c)))
    for (ts, args), res in results:
        if not args.get("materials"): continue
        mats, full = materials(res)
        if not mats: continue
        ids = {short(m["id"]): m for m in mats}
        best = None
        for f in finals:
            cands = f.get("candidates") or f.get("scored") or []
            sc = {short(c.get("id")): c.get("purpose_sim") for c in cands if isinstance(c, dict)}
            if len(set(sc) & set(ids)) >= max(5, len(ids) // 3): best = sc
        if not best: continue
        key = (ts, args.get("theme_overview", "")[:40])
        if key in seen_calls: continue
        seen_calls.add(key)
        for rank, (i, m) in enumerate(ids.items()):
            ps = best.get(i)
            if not isinstance(ps, (int, float)): continue
            s = sig(m)
            rows.append(dict(run=ts, home=args.get("scope_field"), id=i, rank=rank, ps=ps,
                             year=m.get("year") or m.get("publication_year"),
                             cited=m.get("cited_by_count"), abstract=bool(m.get("abstract")), **s))
json.dump(rows, open("D:/dev/repos/contra/output/f85b/rows.json", "w", encoding="utf-8"), ensure_ascii=False)
runs = {r["run"] for r in rows}
print(f"runs={len(runs)} candidates={len(rows)} anomaly={sum(r['ps']<0.2 for r in rows)/len(rows):.0%}")

def split(name, keyf):
    g = collections.defaultdict(list)
    for r in rows:
        try: k = keyf(r)
        except Exception: k = "?"
        g[k].append(r["ps"])
    print(f"\n== {name}")
    for k in sorted(g, key=lambda x: str(x)):
        v = g[k]
        print(f"  {str(k):28s} n={len(v):4d} anomaly={sum(p<0.2 for p in v)/len(v):5.0%} ge35={sum(p>=0.35 for p in v)/len(v):5.0%} mean={sum(v)/len(v):.3f}")

def b(x, cuts):
    if x is None: return "None"
    for c in cuts:
        if x < c: return f"<{c}"
    return f">={cuts[-1]}"
split("shared_bridge_count", lambda r: b(r.get("shared_bridge_count"), [2, 3, 4, 6]))
split("seed_route", lambda r: r.get("seed_route"))
split("topic_seen", lambda r: r.get("topic_seen"))
split("bridge_cited_min", lambda r: b(r.get("bridge_cited_min"), [500, 1000, 5000, 20000]))
split("bridge_hybrid_score", lambda r: b(r.get("bridge_hybrid_score"), [0.1, 0.2, 0.3, 0.5]))
split("bridge_strength", lambda r: b(r.get("bridge_strength"), [0.05, 0.1, 0.2, 0.4]))
split("rank decile", lambda r: r["rank"] // 10)
split("year", lambda r: b(r.get("year"), [2000, 2010, 2016, 2021]))
split("candidate cited", lambda r: b(r.get("cited"), [10, 50, 200, 1000]))
split("abstract", lambda r: r["abstract"])
split("field (top)", lambda r: r.get("openalex_field"))

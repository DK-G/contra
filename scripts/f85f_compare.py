"""F-85-F (2026-12-04): compare two replay arms of one seihai bybridge call (default vs defer_fields).

No API. Reads <work_dir>/replay_<a>.txt and replay_<b>.txt (scripts/bybridge_replay_cache.py) and
joins the caller's purpose_sim from that morning's delegate_finalize (session log) by id.

usage: python scripts/f85f_compare.py <work_dir> <session_jsonl_glob_part> <arm_a> <arm_b>
"""
import collections
import glob
import json
import os
import sys

sys.path.insert(0, "D:/dev/repos/contra")
from src.mcp_server import BRIDGE_SIGNAL_ROW_ORDER  # noqa: E402
from src.pipeline.query import OPENALEX_FIELDS  # noqa: E402

work, sess, arm_a, arm_b = sys.argv[1:5]
FIELD_IX = BRIDGE_SIGNAL_ROW_ORDER.index("openalex_field")


def mats(tag):
    text = open(os.path.join(work, f"replay_{tag}.txt"), encoding="utf-8").read()
    k = text.find("\n[\n{")
    data = json.loads(text[k:text.rfind("\n]") + 2])
    out = []
    for m in data:
        s = m.get("bridge_signals") or {}
        fld = s.get("openalex_field") if isinstance(s, dict) and s else (m.get("bridge_signals_row") or [None] * 10)[FIELD_IX]
        out.append(dict(id=str(m["id"]).rsplit("/", 1)[-1], title=m.get("title"), field=fld, year=m.get("year")))
    return out, text


scores = {}
for path in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
    if sess not in os.path.basename(path):
        continue
    for line in open(path, encoding="utf-8", errors="replace"):
        if "delegate_finalize" not in line:
            continue
        rec = json.loads(line)
        for c in (rec.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and "delegate_finalize" in c.get("name", ""):
                for x in c["input"].get("candidates") or []:
                    if isinstance(x, dict) and isinstance(x.get("purpose_sim"), (int, float)):
                        scores[str(x.get("id")).rsplit("/", 1)[-1]] = x["purpose_sim"]

A, ta = mats(arm_a)
B, tb = mats(arm_b)
ida, idb = {m["id"] for m in A}, {m["id"] for m in B}
print(f"caller scores found: {len(scores)}")
for name, L in ((arm_a, A), (arm_b, B)):
    c = collections.Counter(m["field"] for m in L)
    sc = [scores[m["id"]] for m in L if m["id"] in scores]
    top = [scores.get(m["id"]) for m in L[:10]]
    print(f"\n== {name}: n={len(L)} scored={len(sc)} anomaly={sum(p < .2 for p in sc)} ge35={sum(p >= .35 for p in sc)}")
    print("   top10 scores:", top)
    for f, n in c.most_common(8):
        print(f"   {n:3d} {f}")
print(f"\nsame ids: {len(ida & idb)} / only {arm_a}: {len(ida - idb)} / only {arm_b}: {len(idb - ida)}")
print(f"\n-- only in {arm_b} (unscored by the caller), rank order:")
for i, m in enumerate(B):
    if m["id"] not in ida:
        print(f"  #{i + 1:2d} {m['id']} {m['year']} [{(m['field'] or '')[:24]}] {(m['title'] or '')[:110]}")
print(f"\n-- only in {arm_a}: caller scores", sorted((scores.get(m["id"]) for m in A if m["id"] not in idb), key=lambda x: (x is None, x)))
for line in tb.splitlines():
    if "F-85-F" in line:
        print("\n" + line)

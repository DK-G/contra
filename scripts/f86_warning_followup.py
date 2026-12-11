"""F-86 の警告（出力に relationship の無い候補がある）が出た delegate_finalize の回を
会話記録から数え、呼び手が同じ会話で再投したか・再投で警告が消えたかを並べる。

API は叩かない。使い方: python scripts/f86_warning_followup.py [--since 2026-11-08]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re

MARK = "（F-86）"


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def scan(since: str):
    rows = []
    base = os.path.expanduser("~/.claude/projects")
    for path in glob.glob(os.path.join(base, "*", "*.jsonl")):
        calls = {}  # tool_use_id -> (ts, input)
        order = []
        results = {}
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    msg = ev.get("message") or {}
                    ts = ev.get("timestamp", "")
                    content = msg.get("content")
                    if not isinstance(content, list):
                        continue
                    for c in content:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "tool_use" and "delegate_finalize" in c.get("name", ""):
                            calls[c["id"]] = (ts, c.get("input") or {})
                            order.append(c["id"])
                        elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                            results[c["tool_use_id"]] = _text(c.get("content"))
        except OSError:
            continue
        for i, cid in enumerate(order):
            ts, inp = calls[cid]
            if ts[:10] < since:
                continue
            res = results.get(cid, "")
            if MARK not in res:
                continue
            m = re.search(r"出力 (\d+) 本のうち (\d+) 本は relationship", res)
            later = order[i + 1:]
            later_warn = [MARK in results.get(x, "") for x in later]
            rows.append({
                "ts": ts[:16],
                "session": os.path.basename(path)[:8],
                "project": os.path.basename(os.path.dirname(path))[-30:],
                "missing": f"{m.group(2)}/{m.group(1)}" if m else "?",
                "resubmitted": len(later),
                "resolved": (len(later) > 0 and not later_warn[-1]),
                "history_key": (inp.get("history_key") or "")[:30],
            })
    return sorted(rows, key=lambda r: r["ts"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-08")
    a = ap.parse_args()
    rows = scan(a.since)
    for r in rows:
        print(f"{r['ts']}  {r['session']}  {r['project']:<30}  missing {r['missing']:<5}  "
              f"later_finalize {r['resubmitted']}  resolved {r['resolved']}")
    n = len(rows)
    res = sum(1 for r in rows if r["resubmitted"])
    ok = sum(1 for r in rows if r["resolved"])
    print(f"\n警告の出た回 {n}・同じ会話で再投 {res}・再投で警告が消えた {ok}")


if __name__ == "__main__":
    main()

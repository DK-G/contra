"""F-98: 会話記録の delegate_finalize 呼び出しを、出力枠の多様化（MMR）の切り口内の重複を
平らな 0.18（F-61-R）にした場合と、題＋抄録の語の重なりで重みを付けた場合（F-98）で再生し、
出力に選ばれる id が変わる回を並べる。API は叩かない。履歴は書かない（no_history を強制）。

使い方: python scripts/f98_mmr_text_replay.py [--since 2026-10-20]
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f86s_replay_refusals import calls  # noqa: E402
from src.mcp_server import StdinMcpServer  # noqa: E402
from src.pipeline import classify  # noqa: E402

_HEAD = re.compile(r"^### \d+\. (.+)$", re.M)


def picks(args, on: bool):
    classify._FACET_TEXT_REDUNDANCY = on
    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
        try:
            text = StdinMcpServer().handle_tool_call("delegate_finalize", args)["content"][0]["text"]
        except Exception as exc:
            return None, f"ERR {exc}"
    return _HEAD.findall(text), text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-10-20")
    a = ap.parse_args()
    n = changed = eligible = 0
    for ts, sess, inp in sorted(calls(a.since), key=lambda t: t[:2]):
        cands = inp.get("candidates") or []
        facets = {c.get("facet") for c in cands if isinstance(c, dict) and c.get("facet")}
        if int(inp.get("count", 3) or 3) < 2:
            continue
        n += 1
        if len(facets) < 2:
            continue
        eligible += 1
        args = dict(inp, no_history=True)
        before, _ = picks(args, False)
        after, _ = picks(args, True)
        if before is None or after is None:
            continue
        if before != after:
            changed += 1
            key = inp.get("history_key") or "-"
            print(f"{ts}  {sess}  {key}")
            print("   before: " + " | ".join(t[:48] for t in before))
            print("   after : " + " | ".join(t[:48] for t in after))
    classify._FACET_TEXT_REDUNDANCY = True
    print(f"\ncount>=2 の呼び出し {n} / うち facet 欄が 2 種以上 {eligible} / 出力が変わった {changed}")


if __name__ == "__main__":
    main()

"""F-86-S: 会話記録の delegate_finalize 呼び出しを今のコードで再生し、relationship の無い出力で
止まる（✖ F-86-S）回を数える。API は叩かない。履歴は書かない（no_history を強制）。

使い方: python scripts/f86s_replay_refusals.py [--since 2026-11-20]
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import sys
from contextlib import redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.mcp_server import StdinMcpServer  # noqa: E402


def calls(since: str):
    base = os.path.expanduser("~/.claude/projects")
    for path in glob.glob(os.path.join(base, "*", "*.jsonl")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    content = (ev.get("message") or {}).get("content")
                    if not isinstance(content, list):
                        continue
                    for c in content:
                        if (isinstance(c, dict) and c.get("type") == "tool_use"
                                and "delegate_finalize" in c.get("name", "")):
                            ts = ev.get("timestamp", "")
                            if ts[:10] >= since:
                                yield ts[:16], os.path.basename(path)[:8], c.get("input") or {}
        except OSError:
            continue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-20")
    a = ap.parse_args()
    by_caller = {}
    for ts, sess, inp in sorted(calls(a.since), key=lambda t: t[:2]):
        args = dict(inp, no_history=True)
        with redirect_stderr(io.StringIO()):
            try:
                text = StdinMcpServer().handle_tool_call("delegate_finalize", args)["content"][0]["text"]
            except Exception as exc:  # a malformed logged call
                text = f"ERR {exc}"
        refused = text.startswith("✖ 出力していません")
        # 07 時台 JST (22 UTC) は seihai の日次、それ以外は性能調査・llm-evolve などの呼び手
        caller = "seihai(07JST)" if ts[11:13] in ("21", "22", "23") else (inp.get("history_key") or "other")
        n, r = by_caller.get(caller, (0, 0))
        by_caller[caller] = (n + 1, r + int(refused))
        if refused:
            print(f"{ts}  {sess}  {caller:<14}  {text.splitlines()[0][:150]}")
    print()
    for k, (n, r) in sorted(by_caller.items()):
        print(f"{k:<16} 呼び出し {n:>3}  止まる {r}")


if __name__ == "__main__":
    main()

"""F-100: 会話記録の delegate_finalize を、題つきの点数だけの行をまとめる前後で再生して比べる。

API は叩かない。履歴は書かない（no_history を強制）。まとめた行を除いた残りが一致するかも見る。
使い方: python scripts/f100_warning_replay.py [--since 2026-11-20]
"""
from __future__ import annotations

import argparse
import io
import os
import sys
from contextlib import redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.f86s_replay_refusals import calls  # noqa: E402
from src.mcp_server import StdinMcpServer  # noqa: E402
from src.pipeline import delegate  # noqa: E402


def run(inp):
    with redirect_stderr(io.StringIO()):
        try:
            res = StdinMcpServer().handle_tool_call("delegate_finalize", dict(inp, no_history=True))
            return res["content"][0]["text"]
        except Exception as exc:  # a malformed logged call
            return f"ERR {exc}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-20")
    a = ap.parse_args()
    after_fn = delegate.title_label_ids
    n = changed = errors = 0
    seen = set()
    for ts, sess, inp in sorted(calls(a.since), key=lambda t: t[:2]):
        key = (ts, repr(inp))
        if key in seen:
            continue
        seen.add(key)
        delegate.title_label_ids = lambda materials: set()
        before = run(inp)
        delegate.title_label_ids = after_fn
        after = run(inp)
        n += 1
        errors += before.startswith("ERR")
        if before == after:
            continue
        changed += 1
        def rest(t):
            return [ln for ln in t.splitlines()
                    if "材料欄が欠けたまま" not in ln and "点数だけで送られた候補" not in ln]
        print(f"{ts} {sess} {inp.get('history_key')}: {len(before):,} → {len(after):,} 字・警告 "
              f"{before.count('材料欄が欠けたまま')} → {after.count('材料欄が欠けたまま')} 行・"
              f"ほかの行は{'同一' if rest(before) == rest(after) else '★違う'}")
    print(f"再生 {n} 回・変わった {changed} 回・例外 {errors} 回")


if __name__ == "__main__":
    main()

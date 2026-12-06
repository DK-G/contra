"""F-96: fill data/byrepo_seen.json from the byrepo calls in Claude session logs.

The log only starts recording when F-96 shipped (2026-12-06). Without this, the first calls after
would call eslazarev/purged-cross-validation (already returned 12 times) "never returned before".

Reads every *.jsonl under the given root, pairs each byrepo_search tool_use with its tool_result,
takes the anchors from the "- リンク: <url>" lines (both byrepo output paths print them), drops
duplicate copies of the same call (subagent transcripts repeat it), and replays them in time order
through repo_seen.record_returned. No network.

    python scripts/byrepo_seen_backfill.py C:/Users/<you>/.claude/projects [--dry-run]
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.pipeline import repo_seen  # noqa: E402

_LINK = re.compile(r"^- リンク: (https?://\S+)", re.M)


def scan(root: str):
    calls, results = {}, {}
    for f in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True):
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if "byrepo_search" not in line and "tool_result" not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                content = (d.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_use" and str(c.get("name", "")).endswith("byrepo_search"):
                        calls[c["id"]] = d.get("timestamp", "")
                    elif c.get("type") == "tool_result" and c.get("tool_use_id"):
                        body = c.get("content")
                        if isinstance(body, list):
                            body = "\n".join(x.get("text", "") for x in body if isinstance(x, dict))
                        results[c["tool_use_id"]] = body or ""
    runs, seen_keys, undated = [], set(), 0
    for tid, ts in calls.items():
        links = list(dict.fromkeys(_LINK.findall(results.get(tid) or "")))
        if not links:
            continue
        if not ts:
            undated += 1
            continue
        k = (ts[:16], tuple(links))
        if k in seen_keys:
            continue
        seen_keys.add(k)
        runs.append((ts, links))
    runs.sort()
    return runs, undated


def main() -> int:
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    runs, undated = scan(root)
    cnt = Counter(repo_seen.repo_key(u) for _, links in runs for u in links)
    slots = sum(cnt.values())
    print(f"calls {len(runs)} (undated skipped {undated}) / returned {slots} / distinct {len(cnt)}"
          f" / repeat slots {slots - len(cnt)}")
    for k, v in cnt.most_common(10):
        print(f"  {v:3d} {k}")
    if dry:
        return 0
    if repo_seen.load_seen():
        print("refusing: data/byrepo_seen.json already has entries (backfill once, before use)")
        return 2
    for ts, links in runs:
        repo_seen.record_returned(links, today=ts[:10])
    print(f"wrote {repo_seen._SEEN_PATH} ({len(repo_seen.load_seen())} repositories)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

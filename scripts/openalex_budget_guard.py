"""OpenAlex daily-budget guard for the night routines (2026-11-29, decided by Kira).

The by* tools share one OpenAlex daily budget ($0.10, reset 00:00 UTC = 09:00 JST). seihai's
daily loop runs at 07:05 JST, at the END of the window, so whatever the night routines
(contra-failure-remediation Tue/Fri, contra-field-survey Mon/Wed/Thu/Sat) spend comes out of
seihai's morning. 2026-11-23: at 07:20 seihai had ~12 searches left and bybridge left ~1.

seihai's day measured from the field log: byserendipity raw (3 facets) + bybridge + one extra
raw facet is about $0.02 (bybridge alone $0.011-0.017). The reserve was twice that ($0.04).

2026-12-14: seihai was frozen, so the default reserve is now 0 (Kira). The guard still stops
when the budget is used up or cannot be read.

Run before any real OpenAlex call at night. One filter-list request ($0.0001).
Exit 0 = go, 2 = stop (remaining at or below the reserve), 1 = could not read the meter (treat as stop).

    python scripts/openalex_budget_guard.py            # reserve 0
    python scripts/openalex_budget_guard.py --reserve 0.04
"""
import argparse
import sys

sys.path.insert(0, "D:/dev/repos/contra")
from src.openalex.client import OpenAlexClient, RUN_STATS, budget_line  # noqa: E402

RESERVE_USD = 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reserve", type=float, default=RESERVE_USD)
    args = ap.parse_args()
    try:
        OpenAlexClient().get({"filter": "ids.openalex:W2741809807", "per_page": 1, "select": "id"})
    except Exception as exc:  # noqa: BLE001 - any failure means we cannot vouch for the budget
        print(f"STOP: OpenAlex の予算を読めませんでした（{exc}）。今夜の実 API 呼び出しはしないでください。")
        return 1
    meter = RUN_STATS.get("budget") or {}
    remaining = meter.get("remaining_usd")
    if remaining is None:
        print("STOP: 応答に予算のヘッダがありませんでした。今夜の実 API 呼び出しはしないでください。")
        return 1
    line = budget_line(meter)
    if remaining <= args.reserve:
        print(f"STOP: {line}。残りが取り置き ${args.reserve:g} 以下です。"
              "実 API を叩く項目には着手せず、API を使わない作業（オフライン再生・記録）だけにしてください。")
        return 2
    print(f"GO: {line}。使ってよいのは ${remaining - args.reserve:.4f} まで"
          f"（取り置き ${args.reserve:g}）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

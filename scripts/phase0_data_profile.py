"""Phase 0 read-only quality profile of existing IB 5-minute CSVs (never modifies the input).

Usage:
    python scripts/phase0_data_profile.py --dir "D:/Uchicago Courses/Trading/TraingReviewAgent/data/history" MES MNQ MGC

Checks: duplicate / non-monotonic timestamps, OHLC relationship, negative / zero volume,
gaps > 5 min (session halts + weekends), short in-session gaps (5-60 min, excluding the 15:00-17:00 CT halt),
and 5-minute absolute returns above a threshold. Timestamps in these files are naive America/Chicago.
"""
import argparse

import pandas as pd


def profile(path: str, jump: float) -> dict:
    df = pd.read_csv(path, parse_dates=["time"])
    t = df["time"]
    step = t.diff().dt.total_seconds().div(60)
    gaps = step[step > 5]
    prev_hours = df.loc[gaps.index - 1, "time"].dt.hour.values
    short = [(m, h) for m, h in zip(gaps.values, prev_hours) if m < 60 and h not in (15, 16)]
    ret = df["close"].pct_change().abs()
    hi_bad = df["high"] < df[["open", "close", "low"]].max(axis=1)
    lo_bad = df["low"] > df[["open", "close", "high"]].min(axis=1)
    return {
        "rows": len(df), "first": str(t.min()), "last": str(t.max()), "days": t.dt.date.nunique(),
        "dup_ts": int(t.duplicated().sum()), "non_monotonic": int((step <= 0).sum()),
        "ohlc_violations": int((hi_bad | lo_bad).sum()),
        "neg_volume": int((df["volume"] < 0).sum()), "zero_volume": int((df["volume"] == 0).sum()),
        "gaps_gt_5m": len(gaps), "short_in_session_gaps": len(short),
        f"abs_ret_gt_{jump:.0%}": int((ret > jump).sum()),
        "largest_moves_at": [str(x) for x in df.loc[ret.nlargest(3).index, "time"]],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--source", default="ib")
    ap.add_argument("--jump", type=float, default=0.02)
    a = ap.parse_args()
    for s in a.symbols:
        print(s, profile(f"{a.dir}/{s}_{a.source}_5m.csv", a.jump))


if __name__ == "__main__":
    main()

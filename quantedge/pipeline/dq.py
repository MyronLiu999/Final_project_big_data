"""Data-quality checks on Silver bars. Returns plain dicts (written as JSON reports, never edits data)."""
from __future__ import annotations

import pandas as pd

SHORT_GAP_MAX_MIN = 60   # in-session gaps shorter than this are "missing bars"; longer = halts / weekends


def check(silver: pd.DataFrame, jump_pct: float = 2.0) -> dict:
    s = silver.sort_values("bar_start_utc")
    t = s["bar_start_utc"]
    step = t.diff().dt.total_seconds().div(60)
    tf = int(s["timeframe"].iloc[0].rstrip("m")) if len(s) else 5
    gaps = step[step > tf]
    local_prev = (t.shift().dt.tz_convert("America/Chicago").dt.hour)[gaps.index]
    short = gaps[(gaps < SHORT_GAP_MAX_MIN) & ~local_prev.isin([15, 16])]
    ret = s["close"].pct_change().abs() * 100
    big = s.loc[ret > jump_pct]
    big_on_roll = int(big["is_roll_window"].sum()) if len(big) else 0
    return {
        "root": s["root"].iloc[0] if len(s) else None,
        "rows": int(len(s)),
        "first_utc": str(t.min()), "last_utc": str(t.max()),
        "sessions": int(s["session_date"].nunique()),
        "duplicate_event_id": int(s["event_id"].duplicated().sum()),
        "duplicate_timestamp": int(t.duplicated().sum()),
        "non_monotonic": int((step <= 0).sum()),
        "quality_flags": {k: int(v) for k, v in s["quality_flag"].value_counts().items()},
        "zero_volume_bars": int((s["volume"] == 0).sum()),
        "gaps_gt_timeframe": int(len(gaps)),
        "missing_bar_gaps_lt_60m": int(len(short)),
        "missing_bar_examples": [str(x) for x in t[short.index][:5]],
        f"abs_return_gt_{jump_pct}pct": int(len(big)),
        "of_which_in_roll_window": big_on_roll,
        "contracts": sorted(x for x in s["contract_symbol"].unique() if x),
    }

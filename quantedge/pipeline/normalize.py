"""Bronze -> Silver normalization (pure pandas: the same function runs locally and inside Spark applyInPandas).

Input: one symbol's bronze bars (columns time, open, high, low, close, volume; time = naive America/Chicago,
bar START time, 5-minute bars as downloaded from IB with formatDate=2 and converted by the old downloader).
Output columns = Silver schema (see SILVER_COLUMNS). All timestamps UTC.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pandas as pd

from quantedge import contracts

SILVER_COLUMNS = ["event_id", "root", "contract_symbol", "timeframe", "bar_start_utc", "bar_end_utc",
                  "session_date", "open", "high", "low", "close", "volume", "is_roll_window", "source",
                  "data_version", "quality_flag"]

CME_TZ = "America/Chicago"


def event_id(source: str, contract: str, timeframe: str, bar_start_utc: pd.Timestamp) -> str:
    """Deterministic id: replays, restarts and duplicate deliveries of the same bar get the same id."""
    key = f"{source}|{contract}|{timeframe}|{bar_start_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    return hashlib.sha1(key.encode()).hexdigest()


def session_date(local: pd.Series) -> pd.Series:
    """CME trading date: bars from 17:00 CT belong to the next day's session (Sunday 17:00 -> Monday)."""
    shifted = local + pd.Timedelta(hours=7)          # 17:00 -> 00:00 next day
    return shifted.dt.date


def normalize(df: pd.DataFrame, root: str, source: str, months: str, roll_days: int,
              timeframe: str = "5m", data_version: str = "silver-v1", roll_window_days: int = 1) -> pd.DataFrame:
    df = df.copy()
    local = pd.to_datetime(df["time"])
    # DST: an ambiguous wall time (fall-back hour) is resolved in file order; a non-existent one cannot occur
    # in a correct CT feed, so it is flagged instead of shifted silently.
    loc = local.dt.tz_localize(CME_TZ, ambiguous="infer" if local.is_monotonic_increasing else "NaT",
                               nonexistent="NaT")
    flags = pd.Series("ok", index=df.index)
    flags[loc.isna()] = "bad_local_time"
    utc = loc.dt.tz_convert("UTC")
    step = pd.Timedelta(timeframe.replace("m", "min"))
    first, last = local.min().date(), local.max().date()
    cal = contracts.roll_calendar(root, months, roll_days, first, last)
    cal_dates = local.dt.date
    contract = cal_dates.map(lambda d: contracts.active_contract(cal, d))
    roll_days_set = set()
    for r in cal:
        for k in range(-roll_window_days, roll_window_days + 1):
            roll_days_set.add(r["use_from"] + timedelta(days=k))
    is_roll = cal_dates.map(lambda d: d in roll_days_set)
    o, h, l, c = (df[k].astype(float) for k in ("open", "high", "low", "close"))
    v = df["volume"].astype(float)
    bad_ohlc = (h < pd.concat([o, c, l], axis=1).max(axis=1)) | (l > pd.concat([o, c, h], axis=1).min(axis=1))
    flags[bad_ohlc] = "bad_ohlc"
    flags[v < 0] = "negative_volume"
    flags[(flags == "ok") & contract.notna()] = "contract_derived"
    flags[contract.isna()] = "no_contract"
    out = pd.DataFrame({
        "root": root,
        "contract_symbol": contract.fillna(""),
        "timeframe": timeframe,
        "bar_start_utc": utc,
        "bar_end_utc": utc + step,
        "session_date": session_date(local),
        "open": o, "high": h, "low": l, "close": c,
        "volume": v.fillna(0).astype("int64"),
        "is_roll_window": is_roll.astype(bool),
        "source": source,
        "data_version": data_version,
        "quality_flag": flags,
    })
    out = out[out["bar_start_utc"].notna()]
    out = out.drop_duplicates(subset=["root", "bar_start_utc"], keep="last").sort_values("bar_start_utc")
    out.insert(0, "event_id", [event_id(source, cs, timeframe, t)
                               for cs, t in zip(out["contract_symbol"], out["bar_start_utc"])])
    return out[SILVER_COLUMNS].reset_index(drop=True)


def roll_gaps(silver: pd.DataFrame) -> pd.DataFrame:
    """Price gap at each contract change in the stitched series (first bar of new contract vs last bar of old)."""
    s = silver.sort_values("bar_start_utc")
    chg = s["contract_symbol"] != s["contract_symbol"].shift()
    idx = s.index[chg][1:]
    rows = []
    for i in idx:
        pos = s.index.get_loc(i)
        prev, cur = s.iloc[pos - 1], s.iloc[pos]
        rows.append({"root": cur["root"], "from_contract": prev["contract_symbol"], "to_contract": cur["contract_symbol"],
                     "roll_ts_utc": cur["bar_start_utc"], "last_close_old": prev["close"], "first_open_new": cur["open"],
                     "gap_points": cur["open"] - prev["close"], "gap_pct": (cur["open"] / prev["close"] - 1) * 100})
    return pd.DataFrame(rows)

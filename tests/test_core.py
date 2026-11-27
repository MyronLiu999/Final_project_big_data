from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from quantedge import contracts
from quantedge.core import metrics, regime, runner
from quantedge.core.registry import REGISTRY
from quantedge.legacy.ohlc import Bar
from quantedge.pipeline import dq, normalize


# ---------------------------------------------------------------- contracts / roll calendar
def test_expiry_rules():
    assert contracts.third_friday(2025, 3) == date(2025, 3, 21)
    assert contracts.third_friday(2025, 12) == date(2025, 12, 19)
    assert contracts.third_last_business_day(2025, 12) == date(2025, 12, 29)   # Wed 31, Tue 30, Mon 29


def test_roll_calendar_contiguous():
    cal = contracts.roll_calendar("MES", "HMUZ", 8, date(2025, 1, 1), date(2025, 12, 31))
    for a, b in zip(cal, cal[1:]):
        assert a["use_to"] == b["use_from"]
    assert contracts.active_contract(cal, date(2025, 3, 12)) == "MESH5"
    assert contracts.active_contract(cal, date(2025, 3, 13)) == "MESM5"      # 2025-03-21 - 8 days


# ---------------------------------------------------------------- normalize
def _raw(times, base=100.0):
    rows = []
    for k, t in enumerate(times):
        p = base + k * 0.25
        rows.append({"time": t, "open": p, "high": p + 0.5, "low": p - 0.5, "close": p + 0.25, "volume": 10})
    return pd.DataFrame(rows)


def test_normalize_utc_dst_and_session_date():
    # 2025-11-02 01:00-01:55 CT occurs twice (fall back); 2025-03-09 02:xx CT does not exist
    times = pd.date_range("2025-11-01 23:00", periods=48, freq="5min")
    local = list(times[:24]) + list(times[12:24]) + list(times[24:36])     # repeat the 01:00-01:55 hour
    s = normalize.normalize(_raw(local), "MES", "test", "HMUZ", 8)
    assert s["bar_start_utc"].is_monotonic_increasing
    assert s["bar_start_utc"].duplicated().sum() == 0
    assert (s["bar_start_utc"].dt.tz is not None)
    # 17:00 CT Sunday belongs to Monday's session
    s2 = normalize.normalize(_raw(["2025-11-09 17:00:00", "2025-11-10 08:30:00"]), "MES", "test", "HMUZ", 8)
    assert list(s2["session_date"]) == [date(2025, 11, 10), date(2025, 11, 10)]


def test_event_id_deterministic_and_dedup():
    raw = _raw(["2025-06-02 08:30", "2025-06-02 08:35", "2025-06-02 08:35"])
    a = normalize.normalize(raw, "MES", "test", "HMUZ", 8)
    b = normalize.normalize(raw, "MES", "test", "HMUZ", 8)
    assert len(a) == 2 and list(a["event_id"]) == list(b["event_id"])
    rep = dq.check(a)
    assert rep["duplicate_event_id"] == 0 and rep["rows"] == 2


def test_dq_detects_bad_ohlc_and_gap():
    raw = _raw(["2025-06-02 08:30", "2025-06-02 08:35", "2025-06-02 08:55"])
    raw.loc[1, "high"] = raw.loc[1, "low"] - 1          # high < low
    s = normalize.normalize(raw, "MES", "test", "HMUZ", 8)
    rep = dq.check(s)
    assert rep["quality_flags"].get("bad_ohlc") == 1
    assert rep["missing_bar_gaps_lt_60m"] == 1


# ---------------------------------------------------------------- metrics are mergeable
def _t(r, usd):
    return {"pnl_r": r, "net_pnl": usd, "commission": 1.24}


def test_merge_equals_whole():
    trades = [_t(1.0, 10), _t(-1.0, -10), _t(2.0, 20), _t(-0.5, -5), _t(0.3, 3)]
    whole = metrics.finalize(metrics.from_trades(trades))
    parts = metrics.merge(metrics.from_trades(trades[:2]), metrics.from_trades(trades[2:]))
    assert metrics.finalize(parts) == whole
    assert whole["win_rate"] == 0.6 and whole["profit_factor"] == round(33 / 15, 3)
    assert whole["expectancy_r"] == round(1.8 / 5, 4)


def test_path_metrics():
    pm = metrics.path_metrics([_t(1, 10), _t(-1, -10), _t(-1, -10), _t(1, 30)])
    assert pm["max_drawdown_usd"] == -20 and pm["max_consecutive_losses"] == 2


# ---------------------------------------------------------------- no look-ahead
def _bars(n, start=datetime(2025, 6, 2, 8, 30)):
    out, p = [], 100.0
    for k in range(n):
        p += (1 if (k // 15) % 2 == 0 else -1) * 0.5
        out.append(Bar(start + timedelta(minutes=5 * k), p, p + 1, p - 1, p + 0.25, 100))
    return out


def test_regime_no_lookahead():
    bars = _bars(300)
    full = regime.regimes(bars)
    cut = regime.regimes(bars[:200])
    assert full[:200] == cut


# ---------------------------------------------------------------- hand-checked ORB trade (PnL, costs, timing)
def _day(d, o, moves, vol=100):
    """RTH 08:30-15:00 bars for one day; moves = list of (open, high, low, close) for the first bars, rest flat."""
    rows, t = [], datetime.combine(d, datetime.min.time()) + timedelta(hours=8, minutes=30)
    for k in range(78):
        if k < len(moves):
            op, hi, lo, cl = moves[k]
        else:
            op = hi = lo = cl = moves[-1][3]
            hi, lo = cl + 0.25, cl - 0.25
        rows.append({"time": t + timedelta(minutes=5 * k), "open": op, "high": hi, "low": lo, "close": cl, "volume": vol})
    return rows


def test_orb_plain_hand_checked():
    rows = _day(date(2025, 6, 2), 100, [(100, 101, 99, 100.5)] * 40)
    # day 2: bar 1 bullish 100->104 (range 99.5..104.25); bar 2 trades through 104.50 entry; flat to the close at 106
    rows += _day(date(2025, 6, 3), 100, [(100, 104.25, 99.5, 104), (104, 105, 103.75, 104.75), (104.75, 106.25, 104.5, 106)])
    silver = normalize.normalize(pd.DataFrame(rows), "MES", "test", "HMUZ", 8)
    tr = runner.run(silver, "ORB_PLAIN", "MES")
    day2 = [t for t in tr if t["session_date"] == date(2025, 6, 3)]
    assert len(day2) == 1
    t = day2[0]
    assert t["direction"] == "long"
    assert t["signal_ts"] < t["entry_ts"]                     # usable only after the signal bar closed
    assert t["entry_price"] == 104.25 + 0.25 + 0.25            # 1 tick beyond high + 1 tick slippage
    assert t["stop_price"] == 99.5 - 0.25
    # exit at the last bar close 106 - 1 tick slippage; MES $5/pt; commission 1.24
    exit_px = 106 - 0.25
    assert t["exit_price"] == exit_px
    assert t["net_pnl"] == pytest.approx((exit_px - t["entry_price"]) * 5 - 1.24)
    risk = t["entry_price"] - t["stop_price"]
    assert t["pnl_r"] == pytest.approx(t["net_pnl"] / (risk * 5), abs=1e-4)


def test_registry_has_screenshot_strategies():
    for k in ["TFO", "PB", "TR", "MTR", "FF", "BO", "WEDGE", "OR", "CHAN", "MAG", "DT", "ZONE", "IBS", "ORB_PLAIN"]:
        assert k in REGISTRY
    assert REGISTRY["TFO"].strategy_version != REGISTRY["ORB_PLAIN"].strategy_version

"""Run one strategy over one symbol's Silver bars and return BacktestTrade rows (plain dicts).

Shared by: local backtests, the Spark batch job (inside applyInPandas, one call per (symbol, strategy, chunk)),
and the streaming job (re-run over warm-up + the bars received so far). One code path = no batch/speed rule drift.

Time handling: Silver is UTC; the vendored engine works in exchange-local wall time (America/Chicago), so bars are
converted in, and every output timestamp is converted back to UTC.
"""
from __future__ import annotations

import hashlib
from bisect import bisect_left, bisect_right
from datetime import date, datetime

import pandas as pd

from quantedge.config import instrument_specs, legacy_instrument
from quantedge.core import regime
from quantedge.core.registry import REGISTRY, StrategySpec
from quantedge.legacy import backtest as legacy_bt
from quantedge.legacy.brooks import Params
from quantedge.legacy.ohlc import Bar

TZ = "America/Chicago"

TRADE_COLUMNS = ["trade_id", "signal_id", "run_id", "strategy_id", "strategy_version", "root", "contract_symbol",
                 "timeframe", "direction", "kind", "signal_ts", "entry_ts", "exit_ts", "entry_price", "exit_price",
                 "stop_price", "initial_risk_points", "qty", "commission", "slippage_ticks", "gross_pnl", "net_pnl",
                 "pnl_r", "mae_r", "mfe_r", "hold_minutes", "exit_reason", "trend_regime", "vol_regime",
                 "strong_trend", "session_bucket", "on_roll_window", "session_date", "split", "data_version"]


def to_bars(silver: pd.DataFrame) -> list[Bar]:
    s = silver.sort_values("bar_start_utc")
    local = pd.to_datetime(s["bar_start_utc"], utc=True).dt.tz_convert(TZ).dt.tz_localize(None)
    return [Bar(t.to_pydatetime(), o, h, l, c, float(v))
            for t, o, h, l, c, v in zip(local, s["open"], s["high"], s["low"], s["close"], s["volume"])]


def _utc(t: datetime | None):
    return None if t is None else pd.Timestamp(t).tz_localize(TZ, ambiguous=True, nonexistent="shift_forward").tz_convert("UTC")


def _sid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:20]


def session_bucket(t: datetime, rth: tuple) -> str:
    h0, m0 = (int(x) for x in rth[0].split(":"))
    h1, m1 = (int(x) for x in rth[1].split(":"))
    mins = (t.hour * 60 + t.minute) - (h0 * 60 + m0)
    if mins < 0 or t.hour * 60 + t.minute >= h1 * 60 + m1:
        return "outside_rth"
    return "open_30m" if mins < 30 else "first_2h" if mins < 120 else "midday" if mins < 270 else "last_2h"


def split_of(d: date, boundaries: tuple | None) -> str:
    if not boundaries:
        return "all"
    val_start, test_start = boundaries
    return "train" if d < val_start else "validation" if d < test_start else "test"


def raw_trades(bars: list[Bar], spec: StrategySpec, root: str, start: date | None = None):
    inst = legacy_instrument(root)
    slip = instrument_specs()[root].slippage_ticks
    if spec.kind == "ibs":
        from quantedge.legacy import ibs
        return ibs.backtest(bars, inst, slip, start), inst, slip
    if spec.kind == "zone":
        from quantedge.legacy import range_watch
        return range_watch.backtest(bars, inst, slip, start), inst, slip
    p = Params().update(**spec.params)
    return legacy_bt.run(bars, inst, p, slip), inst, slip


def run(silver: pd.DataFrame, strategy_id: str, root: str, count_from: date | None = None,
        count_to: date | None = None, boundaries: tuple | None = None, run_id: str = "local",
        data_version: str = "silver-v1") -> list[dict]:
    """Trades whose signal falls on an exchange-local date in [count_from, count_to). Bars before count_from are
    warm-up; bars after count_to let open positions finish."""
    spec = REGISTRY[strategy_id]
    bars = to_bars(silver)
    if not bars:
        return []
    times = [b.time for b in bars]
    regs = regime.regimes(bars)
    s = silver.sort_values("bar_start_utc")
    contracts_ = list(s["contract_symbol"])
    roll = list(s["is_roll_window"])
    trades, inst, slip = raw_trades(bars, spec, root, count_from)
    rth = instrument_specs()[root].rth
    out = []
    for t in trades:
        st = t.setup
        sig = st.signal_time
        d = sig.date()
        if (count_from and d < count_from) or (count_to and d >= count_to) or t.exit_time is None:
            continue
        i_sig = min(bisect_right(times, sig) - 1, len(bars) - 1)
        i_in = bisect_left(times, t.entry_time)
        i_out = bisect_right(times, t.exit_time) - 1
        risk = abs(t.fill - st.stop) or abs(st.entry - st.stop)
        seg = bars[i_in:i_out + 1] or [bars[i_in]]
        long = st.side == "long"
        adverse = (t.fill - min(b.low for b in seg)) if long else (max(b.high for b in seg) - t.fill)
        r = regs[max(i_sig, 0)]
        sig_utc = _utc(sig)
        out.append({
            "trade_id": _sid(spec.strategy_version, root, sig.isoformat(), st.side, t.entry_time.isoformat()),
            "signal_id": _sid(spec.strategy_version, root, sig.isoformat(), st.side),
            "run_id": run_id, "strategy_id": spec.strategy_id, "strategy_version": spec.strategy_version,
            "root": root, "contract_symbol": contracts_[i_in] if i_in < len(contracts_) else "",
            "timeframe": spec.timeframe, "direction": st.side, "kind": st.kind,
            "signal_ts": sig_utc, "entry_ts": _utc(t.entry_time), "exit_ts": _utc(t.exit_time),
            "entry_price": float(t.fill), "exit_price": float(t.exit_price), "stop_price": float(st.stop),
            "initial_risk_points": float(risk), "qty": 1, "commission": float(inst.commission_rt),
            "slippage_ticks": float(slip), "gross_pnl": round(float(t.usd) + inst.commission_rt, 4),
            "net_pnl": round(float(t.usd), 4), "pnl_r": round(float(t.r), 4),
            "mae_r": round(adverse / risk, 4) if risk else None, "mfe_r": round(float(t.mfe_r), 4),
            "hold_minutes": (t.exit_time - t.entry_time).total_seconds() / 60.0,
            "exit_reason": t.exit_reason, "trend_regime": r["trend"], "vol_regime": r["vol"],
            "strong_trend": bool(r["strong"]), "session_bucket": session_bucket(sig, rth),
            "on_roll_window": bool(roll[i_in]) if i_in < len(roll) else False,
            "session_date": d, "split": split_of(d, boundaries), "data_version": data_version,
        })
    return out


def signals_from_engine(silver: pd.DataFrame, strategy_id: str, root: str):
    """Streaming helper: run the engine and return (closed trades, setups still pending/active at the last bar)."""
    spec = REGISTRY[strategy_id]
    bars = to_bars(silver)
    if not bars or spec.kind != "engine":
        return [], None
    from quantedge.legacy.engine import SymbolEngine
    inst = legacy_instrument(root)
    eng = SymbolEngine(inst, Params().update(**spec.params), instrument_specs()[root].slippage_ticks)
    last_events = []
    for b in bars:
        last_events = eng.on_bar(b) or last_events
    state = None
    if eng.trade is not None:
        state = ("Active", eng.trade.setup, eng.trade)
    elif eng.pending is not None:
        state = ("Confirmed", eng.pending, None)
    return eng.trades, state

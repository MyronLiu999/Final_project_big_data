"""Backtest = replay history bar by bar through the same SymbolEngine the live monitor uses."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime

from quantedge.legacy.ohlc import Bar
from quantedge.legacy.brooks import Params
from quantedge.legacy.engine import SymbolEngine, Trade
from quantedge.legacy.instruments import Instrument


def run(bars: list[Bar], inst: Instrument, params: Params, slippage_ticks: float = 1.0,
        session: tuple[str, str] | None = None) -> list[Trade]:
    eng = SymbolEngine(inst, params, slippage_ticks, session=session)
    for b in bars:
        eng.on_bar(b)
    return eng.trades


def stats(trades: list[Trade]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    rs = [t.r for t in trades]
    usd = [t.usd for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq, peak, dd = 0.0, 0.0, 0.0
    for u in usd:
        eq += u
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    mean = sum(rs) / n
    sd = math.sqrt(sum((r - mean) ** 2 for r in rs) / (n - 1)) if n > 1 else 0.0
    days = len({t.entry_time.date() for t in trades})
    return {
        "trades": n, "win_rate": round(len(wins) / n, 3),
        "avg_win_r": round(sum(wins) / len(wins), 3) if wins else 0.0,
        "avg_loss_r": round(sum(losses) / len(losses), 3) if losses else 0.0,
        "expectancy_r": round(mean, 3),
        "t_stat": round(mean / (sd / math.sqrt(n)), 2) if sd else 0.0,
        "profit_factor": round(sum(u for u in usd if u > 0) / -sum(u for u in usd if u < 0), 2)
        if any(u < 0 for u in usd) else float("inf"),
        "total_usd_1_contract": round(sum(usd), 2), "max_drawdown_usd": round(dd, 2),
        "total_r": round(sum(rs), 2), "trade_days": days,
        "exits": dict(sorted(_count(t.exit_reason for t in trades).items())),
    }


def _count(it) -> dict:
    d: dict = defaultdict(int)
    for x in it:
        d[x] += 1
    return dict(d)


def by(trades: list[Trade], key) -> dict:
    groups: dict = defaultdict(list)
    for t in trades:
        groups[key(t)].append(t)
    return {k: stats(v) for k, v in sorted(groups.items())}


def split(bars: list[Bar], frac: float = 0.6) -> tuple[list[Bar], list[Bar], datetime]:
    days = sorted({b.time.date() for b in bars})
    cut = days[int(len(days) * frac)]
    return [b for b in bars if b.time.date() < cut], [b for b in bars if b.time.date() >= cut], cut


def fmt(s: dict) -> str:
    if not s.get("trades"):
        return "0 trades"
    return (f"{s['trades']:4d} trades  win {s['win_rate']:.0%}  E={s['expectancy_r']:+.3f}R  t={s['t_stat']:+.2f}  "
            f"PF {s['profit_factor']}  net ${s['total_usd_1_contract']:+,.0f}  maxDD ${s['max_drawdown_usd']:,.0f}  "
            f"exits {s['exits']}")

"""Rule-based market regime (two independent dimensions, thresholds configurable, NOT claimed optimal).

trend: bull / bear / range from the vendored Features.context (EMA slope in ATRs + share of closes beyond the EMA,
       the same definition the strategies use), plus "strong" flag; "unknown" during warm-up.
vol:   ATR(20) percentile against the trailing `lookback_bars` bars: low (< 30th), normal, high (> 70th).
Every value at bar i uses bars <= i only (no look-ahead; tested in tests/test_core.py).
"""
from __future__ import annotations

from bisect import bisect_left, insort

from quantedge.legacy.brooks import Features, Params

WARMUP = 30


def regimes(bars, lookback_bars: int = 2000, low_pct: float = 0.30, high_pct: float = 0.70,
            params: Params | None = None) -> list[dict]:
    f = Features(params or Params())
    window: list[float] = []
    sorted_win: list[float] = []
    out = []
    for i, b in enumerate(bars):
        f.add(b)
        atr = f.atr[i]
        if i < WARMUP:
            out.append({"trend": "unknown", "strong": False, "vol": "unknown", "atr": atr, "atr_pct": None})
        else:
            ctx = f.context(i)
            pct = bisect_left(sorted_win, atr) / len(sorted_win) if sorted_win else 0.5
            vol = "low" if pct < low_pct else "high" if pct > high_pct else "normal"
            out.append({"trend": ctx["trend"], "strong": ctx["strong"], "vol": vol, "atr": atr,
                        "atr_pct": round(pct, 3), "slope_atr": ctx["slope_atr"]})
        window.append(atr)
        insort(sorted_win, atr)
        if len(window) > lookback_bars:
            old = window.pop(0)
            sorted_win.pop(bisect_left(sorted_win, old))
    return out


def label(r: dict) -> str:
    return f"{r['trend']}|{r['vol']}"

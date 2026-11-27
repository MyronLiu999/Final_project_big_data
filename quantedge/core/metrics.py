"""Strategy metrics built from MERGEABLE sums, so batch and speed views can be combined exactly
(never average two win rates or two expectancies). finalize() turns the sums into the reported metrics.

Path-dependent metrics (max drawdown, longest losing streak) are not mergeable; they are computed over an
ordered trade list (path_metrics) and reported for the batch part only.
"""
from __future__ import annotations

import math

SUM_FIELDS = ("n", "wins", "losses", "sum_r", "sum_r2", "sum_win_r", "sum_loss_r", "sum_usd",
              "gross_profit_usd", "gross_loss_usd", "sum_commission_usd", "sum_hold_min", "sum_mfe_r")


def empty() -> dict:
    return {k: 0.0 for k in SUM_FIELDS}


def add_trade(acc: dict, t: dict) -> dict:
    r, usd = float(t["pnl_r"]), float(t["net_pnl"])
    acc["n"] += 1
    acc["sum_r"] += r
    acc["sum_r2"] += r * r
    acc["sum_usd"] += usd
    acc["sum_commission_usd"] += float(t.get("commission", 0.0))
    acc["sum_hold_min"] += float(t.get("hold_minutes", 0.0) or 0.0)
    acc["sum_mfe_r"] += float(t.get("mfe_r", 0.0) or 0.0)
    if usd > 0:
        acc["wins"] += 1
        acc["sum_win_r"] += r
        acc["gross_profit_usd"] += usd
    else:
        acc["losses"] += 1
        acc["sum_loss_r"] += r
        acc["gross_loss_usd"] += usd
    return acc


def merge(a: dict, b: dict) -> dict:
    return {k: float(a.get(k, 0.0)) + float(b.get(k, 0.0)) for k in SUM_FIELDS}


def from_trades(trades) -> dict:
    acc = empty()
    for t in trades:
        add_trade(acc, t)
    return acc


def finalize(s: dict, min_trades: int = 30) -> dict:
    n = int(s.get("n", 0))
    if n == 0:
        return {"total_trades": 0, "evidence": "no_trades"}
    w, l = int(s["wins"]), int(s["losses"])
    mean = s["sum_r"] / n
    var = (s["sum_r2"] - n * mean * mean) / (n - 1) if n > 1 else 0.0
    sd = math.sqrt(max(var, 0.0))
    avg_win = s["sum_win_r"] / w if w else 0.0
    avg_loss = s["sum_loss_r"] / l if l else 0.0
    se = sd / math.sqrt(n) if n > 1 else float("nan")
    t_stat = mean / se if n > 1 and se > 0 else 0.0
    return {
        "total_trades": n, "winning_trades": w, "losing_trades": l,
        "win_rate": round(w / n, 4),
        "avg_win_r": round(avg_win, 4), "avg_loss_r": round(avg_loss, 4),
        "payoff_ratio": round(avg_win / -avg_loss, 3) if avg_loss < 0 else None,
        "profit_factor": round(s["gross_profit_usd"] / -s["gross_loss_usd"], 3) if s["gross_loss_usd"] < 0 else None,
        "gross_profit_usd": round(s["gross_profit_usd"], 2), "gross_loss_usd": round(s["gross_loss_usd"], 2),
        "net_profit_usd": round(s["sum_usd"], 2),
        "expectancy_r": round(mean, 4),                      # net of costs already (R from net PnL)
        "expectancy_usd": round(s["sum_usd"] / n, 2),
        "r_std": round(sd, 4), "t_stat": round(t_stat, 2),
        "expectancy_r_ci95": [round(mean - 1.96 * se, 4), round(mean + 1.96 * se, 4)] if n > 1 else None,
        "transaction_cost_usd": round(s["sum_commission_usd"], 2),
        "avg_holding_minutes": round(s["sum_hold_min"] / n, 1),
        "avg_mfe_r": round(s["sum_mfe_r"] / n, 3),
        # evidence label is about statistical strength, with its sign; never a claim of future profitability
        "evidence": "insufficient" if n < min_trades else ("weak" if abs(t_stat) < 2 else
                                                            ("positive_t>=2" if t_stat > 0 else "negative_t<=-2")),
    }


def path_metrics(trades_sorted) -> dict:
    eq = peak = dd = 0.0
    streak = max_l = max_w = wstreak = 0
    for t in trades_sorted:
        usd = float(t["net_pnl"])
        eq += usd
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
        if usd > 0:
            wstreak, streak = wstreak + 1, 0
        else:
            streak, wstreak = streak + 1, 0
        max_l, max_w = max(max_l, streak), max(max_w, wstreak)
    rec = round(eq / -dd, 2) if dd < 0 else None
    return {"max_drawdown_usd": round(dd, 2), "max_consecutive_losses": max_l, "max_consecutive_wins": max_w,
            "recovery_factor": rec}

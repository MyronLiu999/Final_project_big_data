"""IBS swing alerts (docs/edge_search_2026-11-16.md, idea 8b).

IBS = (close - low) / (high - low) of the day session. Rule (Pagonidis 2014, unchanged): when the day closes in the
bottom 20% of its range (IBS < 0.2) buy at the close; hold until a day closes in the top 20% (IBS > 0.8), then sell
at the close. No stop, no target, usually 3-5 days (up to a few weeks), held overnight and over weekends.

Live version = the one tested on futures: the decision uses the day session up to the bar that closes 5 minutes
before the session end (14:55 CT for index futures; 12:25 for gold), the order is for the close.
Validated only for US stock-index futures (SPY/QQQ/DIA 1993-2026, MES/MNQ/MYM/M2K 2017-26); other markets are
"observation only".

The position is the RULE's position (as if every signal was taken), rebuilt from the warm-up history - not the
user's real position."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

LOW, HIGH = 0.2, 0.8
VALIDATED = {"MES", "ES", "MNQ", "NQ", "MYM", "YM", "M2K", "RTY"}


def _t(s: str) -> time:
    return time.fromisoformat(s)


@dataclass
class IBSDecision:
    action: str                 # "buy" | "sell" | "hold" | "flat"
    ibs: float
    day: date
    time: datetime              # start of the decision bar
    price: float                # its close (the order is for the session close a few minutes later)
    high: float
    low: float
    entry: float | None = None  # buy price of the rule's open position (sell / hold)
    since: date | None = None


class IBSSwing:
    def __init__(self, symbol: str, session: tuple[str, str], bar_minutes: int = 5):
        self.symbol = symbol
        self.s0, self.s1 = _t(session[0]), _t(session[1])
        self.bar = timedelta(minutes=bar_minutes)
        self.validated = symbol.upper() in VALIDATED
        self.day: date | None = None
        self.hi = self.lo = None
        self.holding = False
        self.entry: float | None = None
        self.since: date | None = None
        self.last: IBSDecision | None = None
        self.last_t: datetime | None = None

    def decision_bar_start(self, d: date) -> datetime:
        """The bar that closes 5 minutes before the session end (14:50-14:55 for a 15:00 close)."""
        return datetime.combine(d, self.s1) - 2 * self.bar

    def on_bar(self, bar) -> IBSDecision | None:
        t = bar.time
        if self.last_t is not None and t <= self.last_t:
            return None                               # repeated / out-of-order bar (e.g. a push queued in warm-up)
        self.last_t = t
        if not (self.s0 <= t.time() and (t + self.bar).time() <= self.s1 and (t + self.bar).date() == t.date()):
            return None
        if t.date() != self.day:
            self.day, self.hi, self.lo = t.date(), bar.high, bar.low
        else:
            self.hi, self.lo = max(self.hi, bar.high), min(self.lo, bar.low)
        if t != self.decision_bar_start(t.date()):
            return None
        rng = self.hi - self.lo
        ibs = (bar.close - self.lo) / rng if rng > 0 else 0.5
        kw = dict(ibs=ibs, day=t.date(), time=t, price=bar.close, high=self.hi, low=self.lo)
        if not self.holding and ibs < LOW:
            self.holding, self.entry, self.since = True, bar.close, t.date()
            d = IBSDecision("buy", **kw)
        elif self.holding and ibs > HIGH:
            d = IBSDecision("sell", entry=self.entry, since=self.since, **kw)
            self.holding, self.entry, self.since = False, None, None
        elif self.holding:
            d = IBSDecision("hold", entry=self.entry, since=self.since, **kw)
        else:
            d = IBSDecision("flat", **kw)
        self.last = d
        return d

    def state_text(self) -> str:
        tag = "" if self.validated else "（仅观察：只在股指上验证过）"
        if self.holding:
            return (f"IBS 波段{tag}：按规则持仓中，{self.since:%m-%d} 收盘买入 @ {self.entry:.10g}，"
                    f"等某天 {self.decision_bar_start(date.today()) + self.bar:%H:%M} IBS > {HIGH} 时收盘卖出")
        return (f"IBS 波段{tag}：按规则空仓，每天 {self.decision_bar_start(date.today()) + self.bar:%H:%M} 检查，"
                f"IBS < {LOW} 时收盘买入")


def setup_for(dec: IBSDecision, symbol: str, validated: bool):
    """A Setup the existing alert list / pop-up / Telegram can show."""
    from quantedge.legacy.brooks import Setup
    close_at = (dec.time + timedelta(minutes=10)).strftime("%H:%M")
    if dec.action == "buy":
        reasons = [f"今天收在日内波幅的底部：IBS = {dec.ibs:.2f} < {LOW}（高 {dec.high:.10g} / 低 {dec.low:.10g} / "
                   f"{dec.time + timedelta(minutes=5):%H:%M} 价 {dec.price:.10g}）",
                   f"做法：{close_at} 收盘前买入（收盘价单 / 最后几分钟市价），不设止损和目标",
                   f"卖出：等到某天收在日内波幅顶部（IBS > {HIGH}）时，在那天收盘卖出——程序会再提醒；通常持有 3–5 天",
                   "要过夜、过周末：要承担跳空风险，按能扛住隔夜波动的仓位下单（回测每张 MES 最大回撤约 $1,600）"]
        kind, side = "IBS_BUY", "long"
    else:
        pnl = dec.price - (dec.entry or dec.price)
        reasons = [f"今天收在日内波幅的顶部：IBS = {dec.ibs:.2f} > {HIGH}",
                   f"做法：{close_at} 收盘前卖出平仓（{dec.since:%m-%d} 买入 @ {dec.entry:.10g}，"
                   f"按现价约 {pnl:+.10g} 点）"]
        kind, side = "IBS_SELL", "short"
    if not validated:
        reasons.append("⚠ 这个品种没有验证过（IBS 只在美国股指上验证过），仅观察")
    reasons.append("规则和回测：docs/edge_search_2026-11-16.md（第 8b 项）")
    return Setup(symbol, kind, side, dec.time, dec.price, dec.price, dec.price, 0, reasons,
                 {"exit": "ibs", "ibs": round(dec.ibs, 3), "action": dec.action, "validated": validated},
                 order="close")


def backtest(bars, inst, slippage_ticks: float = 1.0, start=None, session=None) -> list:
    """The live rule over history, as monitor.engine.Trade objects (for the backtest tab / research.run).
    Entry and exit at the session's last close (the bar after the 14:50 decision bar) +- slippage, commission
    per round trip. IBS has no stop: 1R = the 14-day average day-session range at the entry (so R is comparable
    across symbols; the USD numbers are the real thing). A hole of > 10 days in the data drops the open position."""
    from quantedge.legacy.engine import Trade
    s0, s1 = session or inst.session
    sw = IBSSwing(inst.symbol, (s0, s1))
    slip = slippage_ticks * inst.tick
    ranges, day, hi, lo = [], None, None, None
    trades, open_t, pending, last_day = [], None, None, None
    for b in bars:
        d = b.time.date()
        if day is not None and d != day and hi is not None:
            ranges.append(hi - lo)
        if d != day:
            if last_day is not None and (d - last_day).days > 10:
                open_t, pending = None, None
            day, hi, lo = d, None, None
            last_day = d
        dec = sw.on_bar(b)
        if sw.day == d and sw.hi is not None:
            hi, lo = sw.hi, sw.lo
        if pending is not None and b.time == pending.time + sw.bar:         # the session's last bar
            px = b.close
            if pending.action == "buy" and len(ranges) >= 14:
                adr = sum(ranges[-14:]) / 14
                st = setup_for(pending, inst.symbol, sw.validated)
                st.stop = px + slip - adr
                st.reasons.append(f"回测：IBS 没有止损，1R 按 14 天平均日波幅 {adr:.10g} 点计算")
                open_t = Trade(st, b.time + sw.bar, px + slip, st.stop, st.target)
                open_t.planned_target = None
            elif pending.action == "sell" and open_t is not None:
                t = open_t
                t.exit_time, t.exit_price, t.exit_reason = b.time + sw.bar, px - slip, "IBS>0.8"
                pts = t.exit_price - t.fill
                t.usd = pts * inst.point_value - inst.commission_rt
                t.r = (t.usd / inst.point_value) / (t.fill - t.setup.stop)
                if start is None or t.entry_time.date() >= start:
                    trades.append(t)
                open_t = None
            pending = None
        if dec is not None and dec.action in ("buy", "sell"):
            pending = dec
    return trades

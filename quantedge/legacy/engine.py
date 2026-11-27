"""Per-symbol state machine used by BOTH the backtest and the live monitor.

Feed closed bars in time order with on_bar(); it returns events:
  SETUP      new signal bar closed; place a stop order at `entry` for the next bar
  TRIGGERED  the next bar traded through the entry -> in the trade
  CANCELLED  the next bar did not trigger (Brooks: no entry, re-assess)
  EXIT       stop / target / end-of-session exit, with R and USD net of costs

Fill model (conservative on purpose):
- entry: stop order, fills at entry + slippage ticks (or at the open + slippage if the bar gaps past it)
- stop: fills at stop - slippage ticks (worse if the bar opens beyond it)
- target: limit order, fills only if price trades 1 tick THROUGH the target
- a bar that touches both stop and target counts as a loss; the entry bar too
- flat at the end of the session at the close - slippage
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from quantedge.legacy.ohlc import Bar
from quantedge.legacy.brooks import Features, Params, Setup, detect
from quantedge.legacy.instruments import Instrument


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class Trade:
    setup: Setup
    entry_time: datetime
    fill: float
    stop: float
    target: float
    exit_time: datetime | None = None
    exit_price: float | None = None
    exit_reason: str = ""
    r: float = 0.0
    usd: float = 0.0
    mfe_r: float = 0.0
    moved_to_be: bool = False
    scaled: bool = False          # partial profit already taken at the target
    open_frac: float = 1.0        # share of the position still open
    partial_gross: float = 0.0    # USD already realized by the partial exit (per 1 contract-equivalent)
    planned_target: float | None = None
    entry_idx: int = -1           # index of the entry bar in the feature bars (for the swing trailing stop)

    def to_dict(self) -> dict:
        return {"symbol": self.setup.symbol, "strategy": self.setup.strategy, "kind": self.setup.kind,
                "side": self.setup.side, "partial_taken": self.scaled,
                "signal_time": self.setup.signal_time.isoformat(), "entry_time": self.entry_time.isoformat(),
                "fill": self.fill, "stop": self.setup.stop, "target": self.target,
                "exit_time": self.exit_time.isoformat() if self.exit_time else None, "exit_price": self.exit_price,
                "exit_reason": self.exit_reason, "r": round(self.r, 3), "usd": round(self.usd, 2),
                "mfe_r": round(self.mfe_r, 2), "score": self.setup.score}


@dataclass
class Event:
    type: str
    symbol: str
    time: datetime
    setup: Setup | None = None
    trade: Trade | None = None
    text: str = ""
    data: dict = field(default_factory=dict)


class SymbolEngine:
    def __init__(self, inst: Instrument, params: Params, slippage_ticks: float = 1.0, bar_minutes: int = 5,
                 session: tuple[str, str] | None = None):
        self.inst, self.p = inst, params
        self.slip = slippage_ticks * inst.tick
        self.bar_delta = timedelta(minutes=bar_minutes)
        s, e = session or inst.session
        self.s_start, self.s_end = _t(s), _t(e)
        self.overnight = self.s_start > self.s_end          # e.g. night session 17:00 -> 08:30 (crosses midnight)
        self.f = Features(params)
        self.f.day_key = self._tdate
        self.pending: Setup | None = None
        self.pending_age = 0
        self.trade: Trade | None = None
        self.trades: list[Trade] = []
        self.day = None
        self.day_bar_count = 0
        self.day_trades = 0

    # -------------------------------------------------------------- helpers
    def _tdate(self, t: datetime):
        """Trading date of a bar: the calendar date for a day session; for a session that starts in the evening,
        the date of the morning it runs into (17:00 Sunday -> Monday)."""
        if not self.overnight:
            return t.date()
        start = timedelta(hours=self.s_start.hour, minutes=self.s_start.minute)
        return (t + timedelta(days=1) - start).date()

    def _end_dt(self, t: datetime) -> datetime:
        return datetime.combine(self._tdate(t), self.s_end)

    def in_session(self, t: datetime) -> bool:
        if not self.overnight:
            return self.s_start <= t.time() and (t + self.bar_delta).time() <= self.s_end and \
                (t + self.bar_delta).date() == t.date()
        return t.time() >= self.s_start or t + self.bar_delta <= datetime.combine(t.date(), self.s_end)

    def _is_last_bar(self, t: datetime) -> bool:
        if not self.overnight:
            return (t + 2 * self.bar_delta).time() > self.s_end or (t + 2 * self.bar_delta).date() != t.date()
        return t + 2 * self.bar_delta > self._end_dt(t)

    def _entries_allowed(self, t: datetime) -> bool:
        close_t = t + self.bar_delta
        cutoff = self._end_dt(t) - timedelta(minutes=self.p.last_entry_minutes)
        return self.day_bar_count > self.p.skip_first_bars and close_t <= cutoff and \
            self.day_trades < self.p.max_trades_per_day

    def _close(self, b: Bar, price: float, reason: str) -> Event:
        tr = self.trade
        sgn = 1 if tr.setup.side == "long" else -1
        risk = abs(tr.fill - tr.setup.stop)
        tr.exit_time, tr.exit_price = b.time, price
        tr.exit_reason = f"target½+{reason}" if tr.scaled else reason
        # per 1 contract-equivalent: with a scale-out the position is split, the commission per unit is the same
        gross = tr.partial_gross + (price - tr.fill) * sgn * self.inst.point_value * tr.open_frac
        tr.usd = gross - self.inst.commission_rt
        tr.r = tr.usd / (risk * self.inst.point_value) if risk else 0.0
        self.trades.append(tr)
        self.trade = None
        return Event("EXIT", self.inst.symbol, b.time, tr.setup, tr,
                     f"{tr.setup.kind} {reason}: {tr.r:+.2f}R ({tr.usd:+.2f} USD/合约)")

    def _manage(self, b: Bar, entry_bar: bool) -> list[Event]:
        tr = self.trade
        long = tr.setup.side == "long"
        risk = abs(tr.fill - tr.setup.stop)
        fav = (b.high - tr.fill) if long else (tr.fill - b.low)
        opt = self.p.fill_model == "optimistic"         # research upper bound: touch fills, target first
        thru = 0.0 if opt else self.inst.tick
        hit_stop = b.low <= tr.stop if long else b.high >= tr.stop
        hit_target = b.high >= tr.target + thru if long else b.low <= tr.target - thru
        if hit_stop and not (opt and hit_target):
            px = min(tr.stop, b.open) if (long and not entry_bar) else tr.stop
            if not long and not entry_bar:
                px = max(tr.stop, b.open)
            px = px - self.slip if long else px + self.slip
            reason = ("trail" if self.p.exit_mode == "trail" else "breakeven") if tr.moved_to_be else "stop"
            return [self._close(b, px, reason)]
        if risk:
            tr.mfe_r = max(tr.mfe_r, fav / risk)
        fr = self.p.first_scale_r
        if fr and not tr.scaled and risk:          # scalp half at fr x R, rest to the setup's target [TR p.812, 1027]
            lvl = tr.fill + fr * risk if long else tr.fill - fr * risk
            if (b.high >= lvl + thru) if long else (b.low <= lvl - thru):
                sgn = 1 if long else -1
                tr.partial_gross = (lvl - tr.fill) * sgn * self.inst.point_value * 0.5
                tr.open_frac, tr.scaled, tr.planned_target = 0.5, True, lvl
                tr.stop, tr.moved_to_be = tr.fill, True
                return [Event("PARTIAL", self.inst.symbol, b.time, tr.setup, tr,
                              f"{tr.setup.kind} 到 {fr:g}R {lvl:.10g}：平一半，余下止损移到保本")]
        q = self.p.scale_out if tr.setup.scale_out is None else tr.setup.scale_out
        if hit_target and q and not tr.scaled:
            # Brooks: take partial profits at the target, let the rest run with a breakeven stop
            sgn = 1 if long else -1
            tr.partial_gross = (tr.target - tr.fill) * sgn * self.inst.point_value * q
            tr.open_frac, tr.scaled, tr.planned_target = 1 - q, True, tr.target
            hit_px = tr.target
            tr.target = tr.fill + 50 * risk if long else tr.fill - 50 * risk
            if self.p.scale_be:
                tr.stop, tr.moved_to_be = tr.fill, True
            return [Event("PARTIAL", self.inst.symbol, b.time, tr.setup, tr,
                          f"{tr.setup.kind} 到达目标 {hit_px:.10g}：平 {q:.0%}"
                          + ("，余下止损移到保本" if self.p.scale_be else ""))]
        if hit_target:
            return [self._close(b, tr.target, "target")]
        if self.p.breakeven_r and not tr.moved_to_be and risk and fav >= self.p.breakeven_r * risk:
            tr.stop, tr.moved_to_be = tr.fill, True
        if self.p.trail_mode == "swing" or tr.setup.context.get("trail") == "swing":
            self._swing_trail(tr, b, long, entry_bar)
        if self.p.exit_mode == "trail" and risk and tr.mfe_r >= self.p.trail_after_r:
            # Brooks-style trailing stop: 1 tick beyond the bar that just closed, never loosened
            new = b.low - self.inst.tick if long else b.high + self.inst.tick
            if (long and new > tr.stop) or (not long and new < tr.stop):
                tr.stop, tr.moved_to_be = new, True
        return []

    def _swing_trail(self, tr: Trade, b: Bar, long: bool, entry_bar: bool) -> None:
        """Brooks trailing stop, never loosened: after a strong entry bar closes, 1 tick beyond it [TR p.1037];
        after each new high (low), 1 tick beyond the most recent higher low (lower high) [TR p.1020-1021, 1043]."""
        tick, bars, i = self.inst.tick, self.f.bars, len(self.f.bars) - 1
        new = None
        if entry_bar:
            rng = b.high - b.low
            strong = rng > 0 and ((b.close - b.open) if long else (b.open - b.close)) >= 0.5 * rng
            if strong:
                new = b.low - tick if long else b.high + tick
        elif tr.entry_idx >= 0 and i - tr.entry_idx >= 3:
            prev = bars[tr.entry_idx:i]
            made_new = b.high > max(x.high for x in prev) if long else b.low < min(x.low for x in prev)
            if made_new:
                from quantedge.legacy.brooks import swing_points
                sh, sl = swing_points(bars, tr.entry_idx, i)
                pts = sl if long else sh
                if pts:
                    new = bars[pts[-1]].low - tick if long else bars[pts[-1]].high + tick
        if new is not None and ((long and new > tr.stop) or (not long and new < tr.stop)):
            tr.stop = new

    # -------------------------------------------------------------- main
    def on_bar(self, b: Bar) -> list[Event]:
        if not self.in_session(b.time):
            return []
        events: list[Event] = []
        if self._tdate(b.time) != self.day:
            if self.trade and self.f.bars:      # the session's last bar never arrived: flat at the last close
                last = self.f.bars[-1]
                px = last.close - self.slip if self.trade.setup.side == "long" else last.close + self.slip
                events.append(self._close(last, px, "session_end"))
            self.day, self.day_bar_count, self.day_trades = self._tdate(b.time), 0, 0
            if self.pending:
                events.append(Event("CANCELLED", self.inst.symbol, b.time, self.pending, text="新交易日，取消"))
                self.pending = None
        self.day_bar_count += 1
        self.f.add(b)
        i = len(self.f.bars) - 1

        if self.trade:
            events += self._manage(b, entry_bar=False)
        if self.pending and not self.trade:
            s = self.pending
            self.pending_age += 1
            long = s.side == "long"
            if s.order == "market":
                hit, fill = True, b.open
            elif s.order == "limit":
                # limit order: filled only if price trades 1 tick THROUGH it; no slippage (a better open fills there)
                thru = 0.0 if self.p.fill_model == "optimistic" else self.inst.tick
                hit = (b.low <= s.entry - thru) if long else (b.high >= s.entry + thru)
                fill = min(s.entry, b.open) if long else max(s.entry, b.open)
            else:
                hit = (b.high >= s.entry) if long else (b.low <= s.entry)
                fill = max(s.entry, b.open) if long else min(s.entry, b.open)
            if hit:
                self.pending = None
                if s.order != "limit":
                    fill = fill + self.slip if long else fill - self.slip
                stop, target = s.stop, s.target
                if s.order == "market" and s.target_r:   # keep the planned R multiple from the actual fill
                    risk = abs(fill - stop)
                    target = self.inst.round_tick(fill + s.target_r * risk if long else fill - s.target_r * risk)
                self.trade = Trade(s, b.time, fill, stop, target, entry_idx=len(self.f.bars) - 1)
                self.day_trades += 1
                events.append(Event("TRIGGERED", self.inst.symbol, b.time, s, self.trade,
                                    f"{s.kind} 已触发 @ {fill:.10g}"))
                events += self._manage(b, entry_bar=True)
            elif self.pending_age >= s.valid_bars or ((b.low <= s.stop) if long else (b.high >= s.stop)):
                self.pending = None
                why = "未触发" if self.pending_age >= s.valid_bars else "先打到止损位（setup 失败）"
                events.append(Event("CANCELLED", self.inst.symbol, b.time, s, text=f"{s.kind} {why}，取消挂单"))
        if self.trade and self._is_last_bar(b.time):
            px = b.close - self.slip if self.trade.setup.side == "long" else b.close + self.slip
            events.append(self._close(b, px, "session_end"))
        elif self.trade and self.p.flat_minutes and \
                b.time + self.bar_delta >= self._end_dt(b.time) - timedelta(minutes=self.p.flat_minutes):
            px = b.close - self.slip if self.trade.setup.side == "long" else b.close + self.slip
            events.append(self._close(b, px, "final_hour"))     # profit taking in the final hour [Encyc p.1623]
        if not self.trade and not self.pending and not self._is_last_bar(b.time) and self._entries_allowed(b.time):
            s = detect(self.f, i, self.inst.symbol, self.inst.tick, self.p)
            if s:
                s.entry, s.stop, s.target = (self.inst.round_tick(v) for v in (s.entry, s.stop, s.target))
                self.pending_age = 0
                if self.p.exit_mode == "trail" and s.target_r is None and "target_rule" not in s.context:
                    s.target = s.entry + 50 * s.risk if s.side == "long" else s.entry - 50 * s.risk
                    s.context["exit"] = "trail"
                    s.reasons.append(f"出场：盈利 {self.p.trail_after_r:.10g}R 后止损跟随前一根K线"
                                     f"{'低点' if s.side == 'long' else '高点'}，日盘结束前平仓")
                left = s.context.get("min_minutes_left")
                if left and b.time + self.bar_delta > self._end_dt(b.time) - timedelta(minutes=left):
                    return events                      # too late in the session for this setup
                cost_pts = self.inst.commission_rt / self.inst.point_value + 2 * self.slip
                if s.risk <= 0 or cost_pts / s.risk > self.p.max_cost_frac:
                    return events
                s.context["cost_frac"] = round(cost_pts / s.risk, 3)
                self.pending = s
                events.append(Event("SETUP", self.inst.symbol, b.time, s, text=f"{s.kind} 信号K收盘"))
        return events

"""Observation-only alerts: 1-hour / 4-hour trading range low (docs/equal_levels_2026-11-17.md, part 10).

The user's idea, in the version that held up best out of sample:
- range = the last 4 ATR-zigzag swings on the 1h (or 4h) chart are 2 equal highs + 2 equal lows
  (each pair within 20% of the range height; a swing needs a 2 x ATR(14) reversal to count);
- buy LIMIT at the average of the two lows, stop = the range's lowest low - $100 / contract,
  take profit = the average of the two highs, at most 20 range-timeframe bars;
- only when price came down slowly (<= 2 bear bars among the last 6 five-minute bars) and the two lows are really
  equal (gap < 7.8% of the range height) -- the two filters found on 2017-20 and tested once on unseen data:
  +0.20R / trade on 57 trades (t 1.3); then on never-used 2010-16 CFD data 40 trades -0.20R (unfiltered -0.08R) ->
  the filter FAILED the second test; observation only.

Live flow per range timeframe: when price is near the buy level and the filter holds at a 5-minute close, the limit
order is "working" for the next bar (alert); if the filter stops holding it is pulled (update); the first touch of the
level uses the range up (filled if the order was working, else skipped). Same code for backtest and live."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

K, TOL, NEAR = 2.0, 0.2, 0.3
MAX_BEAR, MAX_LOWS_GAP, HOLD, RISK_USD = 2, 0.078, 20, 100.0
TIMEFRAMES = (60, 240)
BAR = timedelta(minutes=5)


@dataclass
class HB:
    start: datetime
    end: datetime
    o: float
    h: float
    l: float
    c: float


def _atr(bars, n=14):
    out, trs = [], []
    for k, b in enumerate(bars):
        pc = bars[k - 1].c if k else b.c
        trs.append(max(b.h - b.l, abs(b.h - pc), abs(b.l - pc)))
        w = trs[-n:]
        out.append(sum(w) / len(w))
    return out


def zigzag(bars, k=K, n=14):
    """[(index, price, side +1 high / -1 low, index at which it became known)] -- research/brooks_public/zigzag.py."""
    a = _atr(bars, n)
    out = []
    if len(bars) < n + 2:
        return out
    hi_i = lo_i = n
    mode = 0
    for j in range(n, len(bars)):
        b = bars[j]
        if b.h >= bars[hi_i].h:
            hi_i = j
        if b.l <= bars[lo_i].l:
            lo_i = j
        th = k * a[j]
        if mode >= 0 and bars[hi_i].h - b.l >= th and hi_i < j:
            out.append((hi_i, bars[hi_i].h, 1, j))
            mode, lo_i, hi_i = -1, j, j
            continue
        if mode <= 0 and b.h - bars[lo_i].l >= th and lo_i < j:
            out.append((lo_i, bars[lo_i].l, -1, j))
            mode, hi_i = 1, j
            lo_i = j
    return out


class ZigZag:
    """zigzag() one bar at a time (same swings as running zigzag() over the whole history, without the O(n^2))."""

    def __init__(self, k=K, n=14):
        self.k, self.n = k, n
        self.bars: list = []
        self.trs = deque(maxlen=n)
        self.swings: list = []
        self.hi_i = self.lo_i = None
        self.mode = 0

    def add(self, b) -> None:
        bars, n = self.bars, self.n
        j = len(bars)
        pc = bars[-1].c if bars else b.c
        self.trs.append(max(b.h - b.l, abs(b.h - pc), abs(b.l - pc)))
        bars.append(b)
        if j < n:
            return
        if j == n:
            self.hi_i = self.lo_i = n
        if b.h >= bars[self.hi_i].h:
            self.hi_i = j
        if b.l <= bars[self.lo_i].l:
            self.lo_i = j
        th = self.k * sum(self.trs) / len(self.trs)
        if self.mode >= 0 and bars[self.hi_i].h - b.l >= th and self.hi_i < j:
            self.swings.append((self.hi_i, bars[self.hi_i].h, 1, j))
            self.mode, self.lo_i, self.hi_i = -1, j, j
            return
        if self.mode <= 0 and b.h - bars[self.lo_i].l >= th and self.lo_i < j:
            self.swings.append((self.lo_i, bars[self.lo_i].l, -1, j))
            self.mode, self.hi_i, self.lo_i = 1, j, j


def current_range(hb, zz=None):
    """The range that is active after the last finished bar of `hb`, or None. Same rule as research range_fade.ranges:
    the last 4 swings, alive until a new swing is confirmed or a close beyond 20% of the height outside it.
    `zz` = the swings of `hb` if already known (ZigZag.swings)."""
    zz = zigzag(hb) if zz is None else zz
    if len(zz) < 4:
        return None
    last = zz[-4:]
    hs = [p for _, p, s, _ in last if s > 0]
    ls = [p for _, p, s, _ in last if s < 0]
    if len(hs) != 2 or len(ls) != 2:
        return None
    top, bot = max(hs), min(ls)
    h = top - bot
    if h <= 0 or abs(hs[0] - hs[1]) > TOL * h or abs(ls[0] - ls[1]) > TOL * h:
        return None
    known = last[-1][3]
    if any(x.c > top + TOL * h or x.c < bot - TOL * h for x in hb[known + 1:]):
        return None
    return {"from": hb[known].end, "buy": sum(ls) / 2, "sell": sum(hs) / 2, "top": top, "bot": bot,
            "lows": ls, "highs": hs, "lows_gap": abs(ls[0] - ls[1]) / h, "height": h}


class RangeWatch:
    """Feed every closed 5-minute bar (all hours) to on_bar(); it returns events (dicts):
    {"type": "SETUP"|"PULLED"|"REARMED"|"FILLED"|"SKIPPED"|"EXPIRED"|"EXIT", "tf": minutes, ...}.

    strict=False (default, the user's choice 2026-11-17): alert whenever price comes near an unused range low; the
    two filters are only reported (bear bars, lows gap) so the user decides. strict=True: the tested rule (order
    works only while both filters hold)."""

    def __init__(self, inst, timeframes=TIMEFRAMES, slippage_ticks: float = 1.0, strict: bool = False):
        self.inst = inst
        self.slip = slippage_ticks * inst.tick
        self.strict = strict
        self.tfs = tuple(timeframes)
        self.zz = {m: ZigZag() for m in self.tfs}     # finished range-timeframe bars + their swings
        self.cur = {m: None for m in self.tfs}        # bar being built
        self.rng = {m: None for m in self.tfs}
        self.used = set()                             # (tf, range "from") already touched / expired
        self.alerted = set()                          # (tf, range "from") with a SETUP sent
        self.open_key = {m: None for m in self.tfs}   # alerted range still waiting for a fill
        self.open_lv = {m: None for m in self.tfs}    # its (buy, sell) levels
        self.working = {m: False for m in self.tfs}   # limit order working for the next bar
        self.pos = {m: None for m in self.tfs}
        self.last6 = deque(maxlen=6)
        self.last_t: datetime | None = None

    # ------------------------------------------------------------------ bars
    def _bucket(self, t: datetime, m: int) -> datetime:
        mins = (t.hour * 60 + t.minute) // m * m
        return datetime.combine(t.date(), datetime.min.time()) + timedelta(minutes=mins)

    def _add_htf(self, b, m) -> None:
        start = self._bucket(b.time, m)
        c = self.cur[m]
        if c is not None and c.start != start:        # the previous range-timeframe bar is finished
            self._finish(m, c)
            c = None
        if c is None:
            self.cur[m] = HB(start, start + timedelta(minutes=m), b.open, b.high, b.low, b.close)
        else:
            c.h, c.l, c.c = max(c.h, b.high), min(c.l, b.low), b.close
        if b.time + BAR >= self.cur[m].end:           # this 5-minute bar closes the bucket
            self._finish(m, self.cur[m])
            self.cur[m] = None

    def _finish(self, m, bar) -> None:
        z = self.zz[m]
        z.add(bar)
        self.rng[m] = current_range(z.bars, z.swings)

    @staticmethod
    def quality(bear6: int, n6: int, lows_gap: float) -> dict:
        slow = n6 == 6 and bear6 <= MAX_BEAR
        equal = lows_gap < MAX_LOWS_GAP
        return {"bear6": bear6, "lows_gap": lows_gap, "slow": slow, "equal": equal, "both": slow and equal}

    # ------------------------------------------------------------------ main
    def on_bar(self, b) -> list[dict]:
        if self.last_t is not None and b.time <= self.last_t:
            return []
        self.last_t = b.time
        tick, slip, pv = self.inst.tick, self.slip, self.inst.point_value
        ev = []
        bear6 = sum(1 for x in self.last6 if x.close < x.open)      # the 6 bars BEFORE this one
        n6 = len(self.last6)
        for m in self.tfs:
            p = self.pos[m]
            if p is not None:                                       # manage the rule's open trade
                px = why = None
                if b.low <= p["stop"]:
                    px, why = min(p["stop"], b.open) - slip, "止损"
                elif b.high >= p["tp"] + tick:
                    px, why = p["tp"], "止盈"
                elif b.time + BAR >= p["t0"] + timedelta(minutes=HOLD * m):
                    px, why = b.close - slip, f"持有满 {HOLD} 根{m // 60}小时K线"
                if px is not None:
                    usd = (px - p["fill"]) * pv - self.inst.commission_rt
                    ev.append({"type": "EXIT", "tf": m, "range": p["range"], "time": b.time + BAR, "price": px,
                               "reason": why, "usd": usd, "r": usd / ((p["fill"] - p["stop"]) * pv)})
                    self.pos[m] = None
                continue
            r = self.rng[m]
            if r is None or r["from"] > b.time:
                self.working[m] = False
                continue
            key = (m, r["from"])
            if key in self.used:
                continue
            if b.low <= r["buy"] - tick:                            # first touch of the level
                self.used.add(key)
                self.open_key[m] = None
                fill = min(r["buy"], b.open)
                stop = r["bot"] - RISK_USD / pv
                q = self.quality(bear6, n6, r["lows_gap"])
                ok = self.working[m] and r["sell"] - fill > tick and fill - stop > tick and (q["both"] or not self.strict)
                self.working[m] = False
                if not ok:
                    if key in self.alerted:
                        ev.append({"type": "SKIPPED", "tf": m, "range": key, "time": b.time,
                                   "text": ("价格到了下沿，但这时不满足“慢慢跌下来”（最近 6 根里阴线多于 2 根），按规则不算成交"
                                            if self.strict else "价格跳空越过了下沿 / 止损，按规则不算成交")})
                    continue
                self.pos[m] = {"fill": fill, "stop": stop, "tp": r["sell"], "t0": b.time, "range": key}
                ev.append({"type": "FILLED", "tf": m, "range": key, "time": b.time, "price": fill, "stop": stop,
                           "tp": r["sell"], **q})
                if b.low <= stop:                                   # stopped in the same bar
                    px = stop - slip
                    usd = (px - fill) * pv - self.inst.commission_rt
                    ev.append({"type": "EXIT", "tf": m, "range": key, "time": b.time + BAR, "price": px,
                               "reason": "止损", "usd": usd, "r": usd / ((fill - stop) * pv)})
                    self.pos[m] = None
        self.last6.append(b)
        for m in self.tfs:
            self._add_htf(b, m)
        bear_now = sum(1 for x in self.last6 if x.close < x.open)
        for m in self.tfs:
            r = self.rng[m]
            ok_key = (m, r["from"]) if r is not None else None
            if (self.open_key[m] is not None and self.open_key[m] != ok_key and r is not None
                    and abs(r["buy"] - self.open_lv[m][0]) <= tick and abs(r["sell"] - self.open_lv[m][1]) <= tick
                    and ok_key not in self.used):
                self.alerted.add(ok_key)                                         # recomputed, same levels:
                self.used.add(self.open_key[m])                                  # the same range, keep the order
                self.open_key[m] = ok_key
            if self.open_key[m] is not None and self.open_key[m] != ok_key:      # alerted range is gone
                ev.append({"type": "EXPIRED", "tf": m, "range": self.open_key[m], "time": b.time,
                           "text": "区间已经失效（价格没回到下沿就出现了新的高低点或突破了区间），撤单"})
                self.used.add(self.open_key[m])
                self.open_key[m] = None
                self.working[m] = False
            if self.pos[m] is not None or r is None or r["from"] > b.time + BAR:
                continue
            key = ok_key
            if key in self.used:
                continue
            near = b.low <= r["buy"] + NEAR * r["height"] and r["sell"] - r["buy"] > tick
            q = self.quality(bear_now, len(self.last6), r["lows_gap"])
            if not self.strict:                                      # loose: one alert, the order stays working
                if near and key not in self.alerted:
                    ev.append({"type": "SETUP", "tf": m, "range": key, "time": b.time, **self.order_for(m), **q})
                    self.alerted.add(key)
                    self.open_key[m], self.open_lv[m] = key, (r["buy"], r["sell"])
                self.working[m] = key in self.alerted
                continue
            want = near and q["both"]
            if want and not self.working[m]:
                ev.append({"type": "SETUP" if key not in self.alerted else "REARMED", "tf": m, "range": key,
                           "time": b.time, **self.order_for(m), **q})
                self.alerted.add(key)
                self.open_key[m], self.open_lv[m] = key, (r["buy"], r["sell"])
            elif not want and self.working[m] and key in self.alerted:
                ev.append({"type": "PULLED", "tf": m, "range": key, "time": b.time,
                           "text": ("最近 6 根里阴线多于 2 根（跌得太急），先撤单" if bear_now > MAX_BEAR
                                    else "价格离开下沿，先撤单")})
            self.working[m] = want
        return ev

    # ------------------------------------------------------------------ text
    def order_for(self, m: int) -> dict:
        r = self.rng[m]
        stop = r["bot"] - RISK_USD / self.inst.point_value
        return {"buy": r["buy"], "stop": stop, "tp": r["sell"], "top": r["top"], "bot": r["bot"],
                "lows": r["lows"], "highs": r["highs"], "lows_gap": r["lows_gap"]}

    def state_text(self) -> str:
        parts = []
        for m in self.tfs:
            lab = f"{m // 60}小时"
            p, r = self.pos[m], self.rng[m]
            if p is not None:
                parts.append(f"{lab}：按规则持仓中，买入 {p['fill']:.10g}，止损 {p['stop']:.10g}，止盈 {p['tp']:.10g}")
            elif r is None:
                parts.append(f"{lab}：现在没有区间")
            elif (m, r["from"]) in self.used:
                parts.append(f"{lab}：区间 {r['bot']:.10g}–{r['top']:.10g} 的下沿已经用过")
            else:
                eq = "低点几乎相同" if r["lows_gap"] < MAX_LOWS_GAP else f"两个低点差 {r['lows_gap']:.0%}"
                parts.append(f"{lab}：区间 {r['bot']:.10g}–{r['top']:.10g}，下沿挂单价 {r['buy']:.10g}（{eq}）"
                             + ("；已提醒，买单挂着" if self.working[m] else ""))
        return ("区间下沿（仅观察，宽松）— " if not self.strict else "区间下沿（仅观察，严格）— ") + "｜".join(parts)


def setup_for(e: dict, symbol: str):
    """A Setup for the alert list / pop-up / Telegram (kind ZONE_LONG)."""
    from quantedge.legacy.brooks import Setup
    lab = f"{e['tf'] // 60} 小时"
    slow = e.get("slow")
    equal = e.get("lows_gap", 1) < MAX_LOWS_GAP
    both = slow and equal
    reasons = [f"{lab}图上的震荡区间：两个相同高点 {e['highs'][0]:.10g} / {e['highs'][1]:.10g}，"
               f"两个相同低点 {e['lows'][0]:.10g} / {e['lows'][1]:.10g}，价格接近下沿",
               f"{'✔' if equal else '✘'} 两个低点相差区间高度的 {e['lows_gap']:.1%}（< 7.8% 算几乎相同）",
               f"{'✔' if slow else '✘'} 最近 6 根 5 分钟K线里阴线 {e.get('bear6', '?')} 根（≤ 2 根算慢慢跌下来）",
               ("两项都符合：这是 2017–20 找出的“好单子”样子（但 2010–16 检验没站住）" if both
                else "不是两项都符合：历史上这类单子平均略亏"),
               f"做法（你自己决定做不做）：在 {e['buy']:.10g} 挂买入限价单；止损 {e['stop']:.10g}"
               f"（区间最低点 {e['bot']:.10g} 下方再留 $100）；止盈 {e['tp']:.10g}（两个高点的平均）；最多持有 20 根{lab}K线",
               "⚠ 只是提醒：不加过滤每笔历史约 −0.05 到 −0.08R；加过滤在 2010–16 是 −0.2R——没有证据能赚钱"
               "（docs/equal_levels_2026-11-17.md）"]
    return Setup(symbol, "ZONE_LONG", "long", e["time"], e["buy"], e["stop"], e["tp"], 0, reasons,
                 {"exit": "zone", "tf": e["tf"], "range_from": e["range"][1].isoformat(), "both_filters": bool(both)},
                 order="limit")


def backtest(bars, inst, slippage_ticks: float = 1.0, start=None, strict: bool = False) -> list:
    """The live rule over history, as monitor.engine.Trade objects (backtest tab / research.run). Feed it weeks of
    bars before `start`: the 1h / 4h ranges need them. Trades entered before `start` are dropped."""
    from quantedge.legacy.engine import Trade
    w = RangeWatch(inst, slippage_ticks=slippage_ticks, strict=strict)
    last_order, open_, out = {}, {}, []
    for b in bars:
        for e in w.on_bar(b):
            if e["type"] in ("SETUP", "REARMED"):
                last_order[(e["tf"], e["range"])] = e
            elif e["type"] == "FILLED":
                o = last_order.get((e["tf"], e["range"]))
                if o is None:
                    continue
                st = setup_for(o, inst.symbol)
                t = Trade(st, e["time"], e["price"], e["stop"], e["tp"])
                t.planned_target = e["tp"]
                open_[e["tf"]] = t
            elif e["type"] == "EXIT" and e["tf"] in open_:
                t = open_.pop(e["tf"])
                t.exit_time, t.exit_price, t.exit_reason = e["time"], e["price"], e["reason"]
                t.usd, t.r = e["usd"], e["r"]
                if start is None or t.entry_time.date() >= start:
                    out.append(t)
    return out

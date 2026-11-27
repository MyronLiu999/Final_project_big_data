"""Deterministic Al Brooks setup detection on closed 5-minute bars (day session only).

Why code and not the LLM for detection: it runs in milliseconds on every bar, gives the same
answer every time, and can be backtested over years. The LLM + RAG layer (llm_check.py) then
reads the same bars with the retrieved Brooks pages and explains / confirms or vetoes the setup.

Setups ([DERIVED INTERPRETATION] of the KB rules, not Brooks quotes):
- H2 / L2 with trend: two-legged pullback in a trend, near the 20-bar EMA, entry on a stop 1 tick
  beyond the signal bar  (counting = market.ohlc.count_pullback, KB 03a §Counting Algorithm).
- H1 / L1 in a strong trend: first pullback when the trend is strong (only if enabled).
- Range fade: second-entry reversal (double top / bottom) at the edge of a trading range.

Each setup carries a plain list of reasons and a 0-100 score built from the same checks, so the
user can see exactly why it fired.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime

from quantedge.legacy.ohlc import Bar, count_pullback


@dataclass
class Params:
    ema_len: int = 20
    atr_len: int = 20
    slope_bars: int = 10
    trend_slope: float = 0.5        # EMA change over slope_bars, in ATRs
    trend_frac: float = 0.60        # share of the last 20 closes on the trend side of the EMA
    strong_slope: float = 1.5
    strong_frac: float = 0.85
    pullback_lookback: int = 30     # find the trend extreme within this many bars
    max_pullback_bars: int = 20
    ema_touch_atr: float = 0.5      # pullback must come within this many ATRs of the EMA
    min_cp: float = 0.5             # signal bar close position (bull: from low; bear: from high)
    min_bar_atr: float = 0.3        # signal bar range, in ATRs
    max_bar_atr: float = 2.0
    stop_mode: str = "signal"       # "signal" bar extreme or "pullback" extreme
    target_r: float = 1.5           # target in multiples of the initial risk
    target_mode: str = "r"          # "r" = target_r * risk
    min_score: int = 50
    setups: tuple = ("ORB",)        # any of ORB, H1, H2, L1, L2, RANGE (only ORB had +EV after costs)
    range_lookback: int = 40
    range_min_atr: float = 3.0
    range_edge: float = 0.2
    skip_first_bars: int = 0        # bars after the open with no new signals
    last_entry_minutes: int = 30    # no new signals in the last N minutes of the session
    breakeven_r: float = 0.0        # move the stop to entry after +N R (0 = off)
    max_trades_per_day: int = 6
    max_cost_frac: float = 1.0      # skip if costs (commission + 2 ticks slippage) > this share of the risk
    exit_mode: str = "fixed"        # "fixed" target, or "trail": after trail_after_r, stop trails the prior bar
    trail_after_r: float = 1.0
    h1_mode: str = "strong"         # H1/L1 allowed when the trend is "strong", or only after a "spike"
    spike_bars: int = 3             # consecutive strong trend bars that make a spike
    min_room_r: float = 0.0         # prior trend extreme must be at least N R away (room to the target)
    # Trend from the open / opening range breakout (ORB)
    orb_bars: int = 1               # opening range = first N bars of the day session
    orb_order: str = "stop"         # "stop" 1 tick beyond the range, or "market" at the next bar open
    orb_valid_bars: int = 3         # the stop order works this many bars
    orb_min_body: float = 0.5       # bar-1 body / range (strong trend bar)
    orb_min_cp: float = 0.67        # close in the outer third
    orb_target_r: float = 2.0       # R multiple for orb_target_mode = "r"
    orb_min_atr: float = 2.0        # opening range at least N x the prior-day ATR (skip quiet opens)
    orb_max_atr: float = 99.0
    orb_direction: str = "bar"      # research baselines only: "bar" (follow bar 1) | "opposite" | "random"
    orb_seed: int = 0               # seed for orb_direction = "random"
    orb_filter: str = ""            # research: comma list of gap | pdx | pdtrend | hivol (all must hold); "" = none
    orb_stop: str = "bar"           # bar (other end of bar 1) | pdclose (beyond the prior day's last 30 min) | pdhl
    orb_max_gap_atr: float = 0.0    # > 0: skip when the opening gap in bar 1's direction is at least this many ATR
    orb_confirm: str = ""           # "" | "bar2" | "bar2_if_huge": wait for a 2nd consecutive trend bar [Encyc p.724, 1624]
    orb_huge_atr: float = 4.0       # bar 1 at least this many ATR = "huge bar so big risk" [Encyc p.1589]
    flat_minutes: int = 0           # > 0: close any open trade this many minutes before the session end [Encyc p.1623]
    # Take-profit target (Brooks: prior swing high/low, prior-day high/low, or a reward/risk multiple)
    # default = backtest winner (2017-2020 + 2026): 2R target, half off there, rest breakeven stop to the close
    orb_target_mode: str = "r"      # close (no target) | r (orb_target_r x risk) | prior_day | swing
    orb_min_target_r: float = 1.0   # a level closer than this many R is skipped (trader's equation)
    orb_fallback_r: float = 2.0     # used when no prior-day / swing level is far enough away
    scale_out: float = 0.5          # share taken at the target (0 = all; 0.5 = half, rest held to the close)
    exit_all: bool = False          # True: every strategy uses the ORB exit settings above (backtest / UI choice)
    stop_mode: str = "default"      # default (strategy's structural stop) | half | wide (1.5x) | atr (stop_atr x ATR)
    stop_atr: float = 1.0
    swing_stop_lookback: int = 30   # stop_mode "swing": look this many bars back for the swing point [Trends p.337]
    swing_stop_max: float = 3.0     # ... but keep the strategy's stop if the swing stop is more than this x its risk
    trail_mode: str = ""            # "" | "swing": Brooks trailing stop (entry bar, then below each higher low)
    first_scale_r: float = 0.0      # > 0: take half at this many R and move the stop to breakeven [TR p.812, 1027]
    wedge_no_fade_strong: bool = False   # no counter-trend wedge against a strong trend [Rev p.180]
    fill_model: str = "conservative"   # research: "optimistic" = limit/target fill on a touch, target before stop
    scale_be: bool = True           # after the partial exit, move the stop on the rest to breakeven
    # Rule set for the pullback (PB) and trading-range (TR) strategies:
    #   "brooks" = conditions taken from the canonical KB (citations in the code and in each alert)
    #   "basic"  = the first simplified version (kept for comparison; negative in every backtest)
    pb_rules: str = "brooks"        # "brooks" | "v2" (strong leg + two-legged pullback, 2026-11-15 audit) | other = basic
    pb2_leg_atr: float = 3.0        # v2: the trend leg before the pullback is at least this many ATR
    pb2_min_depth: float = 0.2      # v2: the pullback retraces 20-70% of that leg
    pb2_max_depth: float = 0.7
    tr_rules: str = "brooks"
    pb_trend_frac: float = 0.70     # clear trend: share of the last 20 closes on the trend side of the EMA
    climax_bar_atr: float = 2.5     # a bar this big in the leg before the pullback = possible climax
    climax_ema_atr: float = 3.0     # trend extreme this far from the EMA = overextended / climax
    pb_min_cp: float = 0.6          # signal bar close position (strong signal bar)
    pb_max_bar_atr: float = 1.5
    pb_min_room_r: float = 1.0      # room from entry to the trend extreme (the target), in R
    pb_stop: str = "pullback"       # "pullback" extreme (actual risk) or "signal" bar
    tr_min_bars: int = 24           # bars into the session before a trading range is assumed (2 hours)
    tr_min_crosses: int = 3         # EMA crosses in the last 20 bars (no one in control)
    tr_edge: float = 0.15           # within this share of the day's range from its high / low
    tr_stop_atr: float = 0.5        # stop beyond the day's extreme by this many ATRs
    # master doc v2.0 S04 / S08 (BROOKS_TOP10_MASTER.md, in the RAG from KB v2)
    pb_leg_break: bool = False      # H2/L2: the first leg's micro trend line must be broken between the legs [M S04.3]
    pb_no_tight_channel: bool = True    # no H2 inside a tight counter-trend channel [M S04.4]
    tr_order: str = "stop"          # "limit" fade at the edge, or "stop" after a reversal signal bar [M S08.2]
    tr_scale_out: float = 0.0       # stop path: share taken at the range middle (rest: breakeven, held) [M S08.2]
    # Top10 patterns (monitor/patterns.py)
    pat_min_cp: float = 0.6         # reversal / signal bar: close in the outer 40%
    pat_max_bar_atr: float = 2.0
    pat_target_r: float = 2.0       # reversals: reward at least twice the risk [Top10 p.3]
    mtr_break_atr: float = 3.0      # counter-trend swing after the extreme (break of the channel)
    mtr_test_atr: float = 0.5       # test within this distance of the old extreme
    ff_max_flag_atr: float = 1.0    # final flag = mostly horizontal, at most this tall
    bo_range_bars: int = 40
    bo_min_range_atr: float = 1.5
    bo_max_range_atr: float = 6.0
    bo_min_bar_atr: float = 1.8     # breakout bar size
    chan_over_atr: float = 0.2      # overshoot of the channel line
    room_check: bool = True         # BROOKS_TOP10_MASTER G0.4/S10: nearest obstacle must be >= room_min_r away
    room_min_r: float = 1.0
    orb_room_check: bool = False    # same check for trend from the open (tested separately)
    tight_pullback_atr: float = 1.5 # channel filter: tight = pullbacks <= this (M S06)
    wedge_second_signal: bool = True  # counter-trend wedges only on a second signal (Rev p.180,186)
    wedge_encyc: bool = False       # encyclopedia wedge: strict pushes, no fade of strong trend / micro channel,
                                    # signal bar closing near its extreme [Encyc p.464, 680, 1735, 1771, 1773]
    bo_mode: str = ""               # "" | "follow" (follow-through bar after bar 18) | "fail18" (failed BO of 18-bar range)
    wedge_v4_gate: bool = False     # counter-trend wedge only after a climactic 3rd push or a weak trend
                                    # (60 encyclopedia charts read 2026-11-15: research/encyc_wedge/notes_*.jsonl)
    wedge_v4_target: bool = False   # counter-trend wedge: half at the EMA (>= 1R), rest trails [Encyc p.2567, 614, 77]
    wedge_strict: bool = False      # each push a real new extreme (>= 2 ticks), all three in today's session (audit 2026-11-15: 7/8 blocks better)
    wedge_merge_pushes: bool = False  # swing points < 0.25 ATR apart are one push (a double bottom/top inside the
                                    # wedge), so the pushes are counted on the earlier, clearly lower lows (MES 2026-11-15)
    bo_skip_first_bars: int = 0     # no breakout entries on the first N bars of the session (fake breakouts at the open)
    bo_stop2: bool = False          # breakout stop beyond the breakout bar AND the bar before it
    wedge_min_bars: int = 10        # wedge from the first push to the signal bar
    wedge_pullback_atr: float = 0.5 # pullback between pushes
    wedge_min_leg_atr: float = 2.0  # total move of the wedge
    or_max_bar: int = 17            # opening reversal: within the first 18 bars (90 minutes)
    dt_k1: float = 0.5              # Dual Thrust (outside strategy, observation only): buy line = open + k1 x Range
    dt_k2: float = 0.5              # sell line = open - k2 x Range (original defaults, not tuned)
    or_move_atr: float = 2.0        # fast move from the open, in prior-day ATRs
    or_magnet_atr: float = 1.0      # extreme within this distance of a magnet
    or_speed_atr: float = 0.4       # the move to the extreme averages at least this much per bar ("fast")
    mag_gap_bars: int = 20

    def update(self, **kw) -> "Params":
        for k, v in kw.items():
            if not hasattr(self, k):
                raise KeyError(f"unknown parameter {k}")
            cur = getattr(self, k)
            if isinstance(cur, tuple) and isinstance(v, str):
                v = tuple(s.strip() for s in v.split(",") if s.strip())
            elif isinstance(cur, bool):
                v = str(v).lower() in ("1", "true", "yes")
            elif isinstance(cur, (int, float)) and isinstance(v, str):
                v = type(cur)(float(v))
            setattr(self, k, v)
        return self


@dataclass
class Setup:
    symbol: str
    kind: str                # H1/H2/L1/L2/RANGE_LONG/RANGE_SHORT
    side: str                # long / short
    signal_time: datetime
    entry: float
    stop: float
    target: float
    score: int
    reasons: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)
    order: str = "stop"      # stop (entry on a stop order) / market (next bar open)
    valid_bars: int = 1      # how many bars the order stays working
    target_r: float | None = None   # None = target price as given; 0 = no target (hold / trail)
    scale_out: float | None = None  # None = Params.scale_out; 0 = take everything at the target (scalp)

    @property
    def risk(self) -> float:
        return abs(self.entry - self.stop)

    @property
    def target_text(self) -> str:
        return target_label(self.context.get("exit"), self.target)

    @property
    def strategy(self) -> str:
        from quantedge.legacy.strategies import strategy_of
        return strategy_of(self.kind)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["signal_time"] = self.signal_time.isoformat()
        d["risk"] = self.risk
        d["target_text"] = self.target_text
        d["strategy"] = self.strategy
        return d


def target_label(exit_mode: str | None, target: float) -> str:
    if exit_mode == "scale":
        return f"{target:.10g}（先平一半，余下保本持有到收盘）"
    return {"eod": "无固定目标，持有到日盘收盘", "trail": "跟踪止损",
            "ibs": "无固定目标：持有到某天收在高位（IBS > 0.8）时收盘卖出",
            "zone": f"{target:.10g}（两个高点的平均，限价单）"}.get(exit_mode or "", f"{target:.10g}")


class Features:
    """EMA / ATR arrays, extended bar by bar (same code path for backtest and live)."""

    def __init__(self, p: Params):
        self.p = p
        self.bars: list[Bar] = []
        self.ema: list[float] = []
        self.atr: list[float] = []
        self._tr: list[float] = []
        self.day_start: list[int] = []   # index of the first bar of that bar's session

    day_key = None                   # set by the engine for sessions that cross midnight (trading date of a bar)

    def add(self, b: Bar) -> None:
        key = self.day_key or (lambda t: t.date())
        new_day = not self.bars or key(b.time) != key(self.bars[-1].time)
        self.day_start.append(len(self.bars) if new_day else self.day_start[-1])
        k = 2 / (self.p.ema_len + 1)
        self.ema.append(b.close if not self.ema else b.close * k + self.ema[-1] * (1 - k))
        prev = self.bars[-1] if self.bars else None
        # the overnight gap is not part of a 5-minute bar's range (day-session chart)
        tr = b.high - b.low if prev is None or new_day else max(b.high, prev.close) - min(b.low, prev.close)
        self._tr.append(tr)
        n = self.p.atr_len
        self.atr.append(sum(self._tr[-n:]) / len(self._tr[-n:]))
        self.bars.append(b)

    def context(self, i: int) -> dict:
        p, bars = self.p, self.bars
        atr = max(self.atr[i], 1e-9)
        j = max(0, i - p.slope_bars)
        slope = (self.ema[i] - self.ema[j]) / atr
        w = range(max(0, i - 19), i + 1)
        above = sum(bars[k].close > self.ema[k] for k in w) / len(w)
        below = sum(bars[k].close < self.ema[k] for k in w) / len(w)
        if slope >= p.trend_slope and above >= p.trend_frac:
            trend = "bull"
        elif slope <= -p.trend_slope and below >= p.trend_frac:
            trend = "bear"
        else:
            trend = "range"
        strong = (trend == "bull" and slope >= p.strong_slope and above >= p.strong_frac) or \
                 (trend == "bear" and slope <= -p.strong_slope and below >= p.strong_frac)
        return {"trend": trend, "strong": strong, "slope_atr": round(slope, 2), "frac_above_ema": round(above, 2),
                "frac_below_ema": round(below, 2), "ema": round(self.ema[i], 4), "atr": round(atr, 4)}


def _signal_quality(b: Bar, side: str, atr: float, p: Params, reasons: list[str]) -> tuple[bool, int]:
    rng = b.high - b.low
    if rng <= 0:
        return False, 0
    cp = (b.close - b.low) / rng if side == "long" else (b.high - b.close) / rng
    body_with = (b.close > b.open) if side == "long" else (b.close < b.open)
    size = rng / atr
    if cp < p.min_cp:
        return False, 0
    if not (p.min_bar_atr <= size <= p.max_bar_atr):
        return False, 0
    pts = 0
    pts += 15 if cp >= 0.7 else 8
    pts += 10 if body_with else 0
    pts += 5 if size <= 1.2 else 0
    word = "多头" if side == "long" else "空头"
    reasons.append(f"信号K：收盘位置 {cp:.0%}（{word}方向）、{'顺势实体' if body_with else '十字/逆向实体'}、大小 {size:.1f}×ATR")
    return True, pts


def detect(f: Features, i: int, symbol: str, tick: float, p: Params) -> Setup | None:
    """Setup whose signal bar is bars[i] (just closed); entry would be on bar i+1."""
    if i < max(p.pullback_lookback, p.ema_len, 21):
        return None
    ctx = f.context(i)
    if not ctx.get("atr"):                             # dead-quiet bars (e.g. at night): no volatility, no setups
        return None
    best = None
    for kind in p.setups:
        s = None
        if kind in ("H1", "H2") and ctx["trend"] == "bull":
            if p.pb_rules == "v2":
                s = _pb_v2(f, i, symbol, tick, p, ctx, "long") if kind == "H2" else None
            else:
                s = (_brooks_pullback if p.pb_rules == "brooks" else _pullback_setup)(
                    f, i, symbol, tick, p, ctx, "long", int(kind[1]))
        elif kind in ("L1", "L2") and ctx["trend"] == "bear":
            if p.pb_rules == "v2":
                s = _pb_v2(f, i, symbol, tick, p, ctx, "short") if kind == "L2" else None
            else:
                s = (_brooks_pullback if p.pb_rules == "brooks" else _pullback_setup)(
                    f, i, symbol, tick, p, ctx, "short", int(kind[1]))
        elif kind == "RANGE" and p.tr_rules == "brooks":
            s = _brooks_range(f, i, symbol, tick, p, ctx)
        elif kind == "RANGE" and ctx["trend"] == "range":
            s = _range_setup(f, i, symbol, tick, p, ctx)
        elif kind == "ORB":
            s = _orb_confirm_setup(f, i, symbol, tick, p, ctx) if p.orb_confirm else _orb_setup(f, i, symbol, tick, p, ctx)
            if s is not None and p.orb_room_check:
                from quantedge.legacy.patterns import room_check
                s = s if room_check(f, i, s, p) else None
        else:
            from quantedge.legacy.patterns import DETECTORS, room_check
            if kind in DETECTORS:
                s = DETECTORS[kind](f, i, symbol, tick, p, ctx)
                if s is not None and not s.context.get("no_room_check") and not room_check(f, i, s, p):   # nearest obstacle first [M G0.4][M S10]
                    s = None
        if s is not None and p.stop_mode != "default":
            _apply_stop(s, ctx, p, tick, f, i)
        if s is not None and ((kind != "ORB" and p.exit_all) or (kind == "ORB" and p.stop_mode != "default")):
            _apply_exit(f, i, s, p)                    # targets follow the (new) risk
        if s and s.score >= p.min_score and (best is None or s.score > best.score):
            best = s
    return best


def swing_points(bars: list[Bar], lo: int, hi: int, n: int = 2) -> tuple[list, list]:
    """Confirmed swing highs / lows (n bars each side) among bars[lo..hi], using bars up to hi only."""
    sh, sl = [], []
    for k in range(max(lo, n), hi - n + 1):
        w = bars[k - n:k + n + 1]
        if bars[k].high >= max(b.high for b in w):
            sh.append(k)
        if bars[k].low <= min(b.low for b in w):
            sl.append(k)
    return sh, sl


def _apply_stop(s: Setup, ctx: dict, p: Params, tick: float, f: "Features | None" = None, i: int = 0) -> None:
    """Research option: replace the strategy's structural stop by a tighter / wider / ATR-based / swing one."""
    up, d = s.side == "long", abs(s.entry - s.stop)
    if p.stop_mode == "swing" and f is not None:
        # Brooks swing stop: 1 tick beyond the most recent swing point beyond the signal-bar stop
        # ("below the bottom of the bull leg / most recent higher low") [Trends p.337][Rev p.328,335][Course2018 p.5304]
        sh, sl = swing_points(f.bars, max(0, i - p.swing_stop_lookback), i)
        cands = [f.bars[k].low for k in sl if f.bars[k].low < s.stop] if up else                 [f.bars[k].high for k in sh if f.bars[k].high > s.stop]
        if not cands:
            return
        v = cands[-1] - tick if up else cands[-1] + tick       # the most recent one
        nd = abs(s.entry - v)
        if nd > p.swing_stop_max * d:
            s.reasons.append(f"摆动止损 {v:.10g} 超过原风险 {p.swing_stop_max:g} 倍，保留原止损 {s.stop:.10g}")
            return
        s.stop = round(v, 6)
        s.reasons.append(f"止损按 Brooks 摆动止损：突破前最近的{'摆动低点' if up else '摆动高点'}"
                         f"{'下' if up else '上'}方 1 跳 {s.stop:.10g}（风险 {nd / d:.1f}× 信号K止损）[Trends p.337]")
        return
    nd = {"half": 0.5 * d, "wide": 1.5 * d, "atr": p.stop_atr * ctx["atr"]}.get(p.stop_mode, d)
    nd = max(round(nd / tick) * tick, 2 * tick)
    s.stop = round(s.entry - nd if up else s.entry + nd, 6)
    s.reasons.append(f"止损按统一设置（{ {'half': '结构止损的一半', 'wide': '结构止损的 1.5 倍', 'atr': f'{p.stop_atr:g} ATR'}.get(p.stop_mode, p.stop_mode) }）：{s.stop:.10g}")


def _apply_exit(f: Features, i: int, s: Setup, p: Params) -> None:
    """exit_all: give a non-ORB setup the same exit as trend from the open (orb_target_mode / orb_target_r,
    scale-out from Params) instead of its own Brooks target."""
    up, risk, d0 = s.side == "long", s.risk, f.day_start[i]
    if risk <= 0:
        return
    if d0 > 0:
        target, tgt_r, label = _orb_target(f, d0, up, s.entry, risk, p)
    else:                                            # first session in the data: no prior day
        rr = p.orb_target_r or p.orb_fallback_r
        target, tgt_r, label = (s.entry + rr * risk if up else s.entry - rr * risk), rr, f"{rr:g} 倍盈亏比"
    own = s.context.get("target_rule")
    s.target, s.target_r, s.scale_out = target, tgt_r, None
    s.context["target_rule"] = label or "close"
    s.context.pop("exit", None)
    if not label:
        s.context["exit"] = "eod" if p.exit_mode != "trail" else "trail"
        s.reasons.append("出场按统一设置：不设固定目标，持有到日盘结束" + (f"（策略自带目标：{own}）" if own else ""))
    else:
        if p.scale_out:
            s.context["exit"] = "scale"
        s.reasons.append(f"出场按统一设置：目标 {target:.10g}，{label}（{abs(target - s.entry) / risk:.1f}R）"
                         + (f"；到目标先平 {p.scale_out:.0%}，余下保本持有到收盘" if p.scale_out else "")
                         + (f"（策略自带目标：{own}）" if own else ""))


def _pullback_setup(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict, side: str,
                    want: int) -> Setup | None:
    bars, atr = f.bars, ctx["atr"]
    up = side == "long"
    lo_i = max(0, i - p.pullback_lookback)
    ext_val = max(b.high for b in bars[lo_i:i + 1]) if up else min(b.low for b in bars[lo_i:i + 1])
    x = max(k for k in range(lo_i, i + 1) if (bars[k].high if up else bars[k].low) == ext_val)
    if x >= i or i - x > p.max_pullback_bars:
        return None
    spike = _spike_before(bars, x, side, p.spike_bars)
    if want == 1 and not (spike if p.h1_mode == "spike" else ctx["strong"]):
        return None
    sig = bars[i]
    # hypothetical next bar that only trades 1 tick beyond the signal bar: would that be H_n / L_n?
    hyp_px = sig.high + tick if up else sig.low - tick
    hyp = Bar(sig.time, hyp_px, hyp_px, hyp_px, hyp_px)
    events = count_pullback(bars[x:i + 1] + [hyp], "bull" if up else "bear")
    if not events or events[-1].get("entry_bar") != i - x + 1:
        return None
    label = events[-1]["label"]
    n = int(label[1])
    if n != want:
        return None
    pb = bars[x + 1:i + 1]
    pb_ext = min(b.low for b in pb) if up else max(b.high for b in pb)
    ema_i = f.ema[i]
    dist = (pb_ext - ema_i) / atr if up else (ema_i - pb_ext) / atr
    reasons = [f"背景：{'多头' if up else '空头'}趋势（EMA 斜率 {ctx['slope_atr']} ATR/10根，"
               f"{ctx['frac_above_ema'] if up else ctx['frac_below_ema']:.0%} 收盘在 EMA {'上方' if up else '下方'}）"
               + ("，强趋势" if ctx["strong"] else "")]
    if dist > p.ema_touch_atr:
        return None
    reasons.append(f"{label}：{i - x} 根K线的两段式回调，回调{'低点' if up else '高点'}距 EMA {dist:+.2f} ATR")
    ok, q = _signal_quality(sig, side, atr, p, reasons)
    if not ok:
        return None
    entry = sig.high + tick if up else sig.low - tick
    if p.stop_mode == "pullback":
        stop = pb_ext - tick if up else pb_ext + tick
    else:
        stop = sig.low - tick if up else sig.high + tick
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    room = (ext_val - entry) / risk if up else (entry - ext_val) / risk
    if room < p.min_room_r:
        return None
    if p.target_mode == "extreme" and room >= 1.0:
        target = ext_val
    else:
        target = entry + p.target_r * risk if up else entry - p.target_r * risk
    if spike:
        reasons.append(f"回调前有 {p.spike_bars}+ 根连续强势{'阳' if up else '阴'}线（spike）")
    reasons.append(f"入场 {entry:.10g}（信号K{'高点上方' if up else '低点下方'}1跳 stop 单），止损 {stop:.10g}，"
                   f"目标 {target:.10g}（{abs(target - entry) / risk:.1f}R）；前{'高' if up else '低'} {ext_val:.10g} "
                   f"距入场 {room:.1f}R")
    score = 40 + q + (10 if n == 2 else 0) + (10 if ctx["strong"] else 0) + (5 if dist <= 0 else 0) \
        + min(10, int(abs(ctx["slope_atr"]) * 4)) + (5 if spike else 0)
    kind = ("H" if up else "L") + str(n)
    return Setup(symbol, kind, side, sig.time, entry, stop, target, min(100, score), reasons,
                 {**ctx, "pullback_bars": i - x, "trend_extreme": ext_val, "ema_distance_atr": round(dist, 2),
                  "spike": spike, "room_r": round(room, 2)})


def _is_trend_bar(b: Bar, up: bool) -> bool:
    rng = b.high - b.low
    if rng <= 0:
        return False
    body = (b.close - b.open) if up else (b.open - b.close)
    cp = (b.close - b.low) / rng if up else (b.high - b.close) / rng
    return body >= 0.5 * rng and cp >= 0.67


def _barbwire(bars: list[Bar]) -> bool:
    """[TR p.752] three or more largely overlapping bars with a doji: the middle bar has more than half of
    its height inside the bars before and after it, and one of the three has a tiny body."""
    if len(bars) < 3:
        return False
    a, m, c = bars[-3:]
    h = m.high - m.low
    if h <= 0:
        return True
    inside = max(0.0, min(m.high, max(a.high, c.high)) - max(m.low, min(a.low, c.low)))
    doji = any(abs(x.close - x.open) <= 0.25 * max(x.high - x.low, 1e-9) for x in (a, m, c))
    return inside > 0.5 * h and doji


def _pb_v2(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict, side: str) -> Setup | None:
    """H2 / L2 after a strong trend leg (2026-11-15, from the trader's audit labels + [M S04] + [TR p.519-520]):
    "after a leg up (down), a two-legged pullback; buy (sell) at the end of the second leg".
    - a strong leg into the trend extreme: >= pb2_leg_atr ATR, at least 3 trend bars, mostly closing with the trend
    - pullback of 4-20 bars retracing 20-70% of the leg (deeper = possible reversal, not a pullback)
    - strict H2/L2 count; the second leg reaches about the first leg's extreme (ABC) [M S04.2-3]
    - strong signal bar; entry 1 tick beyond it; stop 1 tick beyond the pullback extreme (actual risk) [TR p.1023]
    - first target the test of the trend extreme (>= 1R away), rest trails below higher lows [TR p.483, 1020-1021]
    - not in the first 30 minutes, not in the last 60 minutes."""
    bars, atr = f.bars, ctx["atr"]
    up = side == "long"
    d0 = f.day_start[i]
    if i - d0 < 6:
        return None
    hi_ = (lambda b: b.high) if up else (lambda b: -b.low)
    lo_ = (lambda b: b.low) if up else (lambda b: -b.high)
    lb = max(0, i - 40)
    x = max(range(lb, i + 1), key=lambda k: (hi_(bars[k]), k))          # trend extreme (latest if tied)
    if not (4 <= i - x <= 20):
        return None
    s0 = min(range(max(0, x - 30), x + 1), key=lambda k: (lo_(bars[k]), -k))   # start of the leg
    leg = hi_(bars[x]) - lo_(bars[s0])
    if x - s0 < 3 or leg < p.pb2_leg_atr * atr:
        return None
    seg = bars[s0:x + 1]
    trend_bars = sum(1 for b in seg if (b.high - b.low) > 0 and
                     ((b.close - b.open) if up else (b.open - b.close)) >= 0.5 * (b.high - b.low))
    with_closes = sum(1 for a, b in zip(seg, seg[1:]) if (b.close > a.close if up else b.close < a.close))
    if trend_bars < 3 or with_closes < 0.55 * (len(seg) - 1):
        return None                                    # a strong leg, not a drift [TR p.519]
    pbars = bars[x + 1:i + 1]
    pb_ext = min(lo_(b) for b in pbars)                # pullback extreme (in "up" orientation)
    depth = (hi_(bars[x]) - pb_ext) / leg
    if not (p.pb2_min_depth <= depth <= p.pb2_max_depth):
        return None
    sig = bars[i]
    hyp = sig.high + tick if up else sig.low - tick
    events = count_pullback(bars[x:i + 1] + [Bar(sig.time, hyp, hyp, hyp, hyp)], "bull" if up else "bear")
    if not events or events[-1].get("entry_bar") != i - x + 1 or events[-1]["label"][1:] != "2":
        return None
    h1 = next((e for e in events if e.get("label", "")[1:] == "1"), None)
    if h1 is None:
        return None
    a_low = min(lo_(b) for b in bars[x + 1:x + h1["index"] + 1])        # first leg extreme
    c_low = min(lo_(b) for b in bars[x + h1["index"]:i + 1])            # second leg extreme
    if c_low > a_low + 0.2 * atr:
        return None                                    # the second leg must really test the first [M S04.3]
    rng = sig.high - sig.low
    if rng <= 0:
        return None
    body_with = (sig.close > sig.open) if up else (sig.close < sig.open)
    cp = (sig.close - sig.low) / rng if up else (sig.high - sig.close) / rng
    if not body_with or cp < 0.6 or rng > 1.5 * atr:
        return None                                    # strong signal bar [Rev p.495]
    entry = sig.high + tick if up else sig.low - tick
    ext = bars[x].high if up else bars[x].low
    stop_px = min(b.low for b in pbars) - tick if up else max(b.high for b in pbars) + tick
    risk = abs(entry - stop_px)
    room = ((ext - entry) if up else (entry - ext)) / risk if risk else 0
    if risk <= 0 or room < 1.0:
        return None                                    # the test of the extreme must pay at least the risk [TR p.715]
    w = "多头" if up else "空头"
    reasons = [
        f"背景：{w}强势腿 {leg / atr:.1f} ATR（{x - s0} 根，{trend_bars} 根趋势K）之后的回调 [TR p.519]",
        f"{'H2' if up else 'L2'}：{i - x} 根K线的两段式回调，回撤腿长的 {depth:.0%}；第二段到达第一段{'低点' if up else '高点'}附近（ABC）[M S04.2-3]",
        f"信号K：顺势实体、收盘位置 {cp:.0%}，大小 {rng / atr:.1f} ATR [Rev p.495]",
        f"入场 {entry:.10g}（信号K外 1 跳），止损 {stop_px:.10g}（回调{'低点' if up else '高点'}外 1 跳，实际风险）[TR p.1023]",
        f"目标：先测试趋势极值 {ext:.10g}（{room:.1f}R，到达平一半），余下沿更高低点跟踪 [TR p.483, 1020-1021]",
    ]
    s = Setup(symbol, "H2" if up else "L2", side, sig.time, entry, stop_px, ext, 75, reasons,
              {**ctx, "trend_extreme": ext, "leg_atr": round(leg / atr, 2), "depth": round(depth, 2),
               "room_r": round(room, 2), "target_rule": "trend extreme", "rules": "pb_v2", "trail": "swing",
               "min_minutes_left": 60})
    s.context["exit"] = "scale" if p.scale_out else None
    return s


def _brooks_pullback(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict, side: str,
                     want: int) -> Setup | None:
    """H2 / L2 (and H1 / L1 only in a strong spike) built from the canonical KB conditions."""
    bars, atr = f.bars, ctx["atr"]
    up = side == "long"
    frac = ctx["frac_above_ema"] if up else ctx["frac_below_ema"]
    if frac < p.pb_trend_frac:                         # clear trend only [Trends p.321]
        return None
    lo_i = max(0, i - p.pullback_lookback)
    ext_val = max(b.high for b in bars[lo_i:i + 1]) if up else min(b.low for b in bars[lo_i:i + 1])
    x = max(k for k in range(lo_i, i + 1) if (bars[k].high if up else bars[k].low) == ext_val)
    if x >= i or i - x > p.max_pullback_bars:
        return None
    spike = _spike_before(bars, x, side, p.spike_bars)
    if want == 1 and not (spike and ctx["strong"]):    # H1 only in the spike of a strong trend [TR p.538]
        return None
    leg = range(max(lo_i, x - 10), x + 1)
    if any(bars[k].high - bars[k].low >= p.climax_bar_atr * max(f.atr[k], 1e-9) for k in leg):
        return None                                    # large trend bar late in the leg = climax [TR p.552]
    stretch = ((ext_val - f.ema[x]) if up else (f.ema[x] - ext_val)) / max(f.atr[x], 1e-9)
    if stretch >= p.climax_ema_atr:                    # overextended -> expect TBTL correction [Course2018 p.2236]
        return None
    sig = bars[i]
    hyp_px = sig.high + tick if up else sig.low - tick
    events = count_pullback(bars[x:i + 1] + [Bar(sig.time, hyp_px, hyp_px, hyp_px, hyp_px)], "bull" if up else "bear")
    if not events or events[-1].get("entry_bar") != i - x + 1 or int(events[-1]["label"][1]) != want:
        return None
    label = events[-1]["label"]
    leg_note = ""
    if want == 2 and p.pb_leg_break:
        h1 = next((e for e in events if e.get("label") == label[0] + "1"), None)
        if h1 is None or not _leg_line_broken(bars, x, x + h1["index"], up):
            return None                                # two legs need a small trend-line break between them
        leg_note = "；两腿之间第一腿的趋势线被突破 [M S04.3][TR p.519-520]"
    if p.pb_no_tight_channel and _tight_counter_channel(bars[x + 1:i], up):
        return None                                    # local H2 in a tight bear channel is not a buy [M S04.4]
    pb = bars[x + 1:i + 1]
    pb_ext = min(b.low for b in pb) if up else max(b.high for b in pb)
    dist = ((pb_ext - f.ema[i]) if up else (f.ema[i] - pb_ext)) / atr
    if dist > p.ema_touch_atr or dist < -1.0:          # pullback to the moving average, not through it [TR p.483]
        return None
    if _barbwire(bars[i - 2:i + 1]):                   # don't touch barbwire [TR p.752]
        return None
    rng = sig.high - sig.low
    if rng <= 0:
        return None
    cp = (sig.close - sig.low) / rng if up else (sig.high - sig.close) / rng
    body_with = (sig.close > sig.open) if up else (sig.close < sig.open)
    size = rng / atr
    if cp < p.pb_min_cp or not body_with or not (p.min_bar_atr <= size <= p.pb_max_bar_atr):
        return None                                    # strong signal bar [Rev p.495]
    entry = sig.high + tick if up else sig.low - tick
    if p.pb_stop == "pullback":                        # actual risk: beyond the pullback extreme [TR p.1023]
        stop = pb_ext - tick if up else pb_ext + tick
    else:
        stop = sig.low - tick if up else sig.high + tick
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    room = ((ext_val - entry) if up else (entry - ext_val)) / risk
    if room < p.pb_min_room_r:                         # reward at least the risk [TR p.715], [TR p.1059]
        return None
    target = ext_val                                   # test of the trend's extreme [TR p.483]
    w = "多头" if up else "空头"
    reasons = [
        f"背景：清楚的{w}趋势（{frac:.0%} 收盘在 EMA {'上方' if up else '下方'}，EMA 斜率 {ctx['slope_atr']} ATR）"
        f"——顺势回调到均线 [Trends p.321]" + ("，强趋势" if ctx["strong"] else ""),
        f"{label}：{i - x} 根K线的两段式回调，回调{'低点' if up else '高点'}距 EMA {dist:+.2f} ATR [TR p.483]{leg_note}",
        f"不是高潮之后：回调前没有 ≥{p.climax_bar_atr:g} ATR 的大K线，趋势极值离 EMA {stretch:.1f} ATR"
        f"（< {p.climax_ema_atr:g}）[TR p.552]；不是铁丝网 [TR p.752]",
        f"信号K：收盘位置 {cp:.0%}、顺势实体、大小 {size:.1f}×ATR（强信号K）[Rev p.495]",
        f"入场 {entry:.10g}（stop 单），止损 {stop:.10g}（{'回调' + ('低点' if up else '高点') if p.pb_stop == 'pullback' else '信号K'}"
        f"外 1 跳 [TR p.1023]），目标 = 测试趋势极值 {target:.10g}（{room:.1f}R）[TR p.483]",
    ]
    score = 60 + (10 if want == 2 else 0) + (10 if ctx["strong"] else 0) + (5 if spike else 0) + int(min(10, room * 4))
    return Setup(symbol, ("H" if up else "L") + str(want), side, sig.time, entry, stop, target, min(100, score),
                 reasons, {**ctx, "pullback_bars": i - x, "trend_extreme": ext_val, "ema_distance_atr": round(dist, 2),
                           "room_r": round(room, 2), "stretch_atr": round(stretch, 2), "target_rule": "trend extreme",
                           "rules": "brooks"})


def _leg_line_broken(bars: list[Bar], x: int, h1: int, up: bool) -> bool:
    """Bull pullback: the down trend line over the first leg's highs (from the extreme bars[x]) is exceeded by the
    H1 entry bar bars[h1]. Bear rally: mirror over the lows."""
    hi = (lambda b: b.high) if up else (lambda b: -b.low)
    pts = range(x + 1, h1)
    if not pts:
        return True
    slope = max((hi(bars[k]) - hi(bars[x])) / (k - x) for k in pts)      # flattest line every high stays under
    return hi(bars[h1]) > hi(bars[x]) + slope * (h1 - x)


def _tight_counter_channel(pb: list[Bar], up: bool) -> bool:
    """The pullback itself is a tight channel against the trend: >= 6 bars, >= 75% with a lower high and lower low
    (bull trend; mirror for bear)."""
    if len(pb) < 6:
        return False
    n = sum((b.high <= a.high and b.low < a.low) if up else (b.low >= a.low and b.high > a.high)
            for a, b in zip(pb, pb[1:]))
    return n >= 0.75 * (len(pb) - 1)


def _brooks_range(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict) -> Setup | None:
    """Fade the edge of a trading-range day with a limit order on a second test (KB conditions)."""
    bars, atr = f.bars, ctx["atr"]
    d0 = f.day_start[i]
    if i - d0 + 1 < p.tr_min_bars:
        return None
    day = bars[d0:i + 1]
    hi, lo = max(b.high for b in day), min(b.low for b in day)
    height = hi - lo
    if height < p.range_min_atr * atr or abs(ctx["slope_atr"]) >= p.trend_slope:
        return None                                    # flat EMA, wide enough range
    w = range(max(d0 + 1, i - 19), i + 1)
    crosses = sum((bars[k].close - f.ema[k]) * (bars[k - 1].close - f.ema[k - 1]) < 0 for k in w)
    if crosses < p.tr_min_crosses:                     # uncertainty = trading range [TR p.715-716]
        return None
    sig = bars[i]
    for side in ("short", "long"):
        up = side == "long"
        if up and sig.low > lo + p.tr_edge * height or not up and sig.high < hi - p.tr_edge * height:
            continue                                   # only at the edge, never in the middle [TR p.716]
        recent = bars[max(d0, i - 8):i + 1]
        move = (max(b.high for b in recent) - sig.low) if up else (sig.high - min(b.low for b in recent))
        if move < 0.4 * height:                        # after a 5-10 bar move to the edge [TR p.715]
            continue
        edge = lo + p.tr_edge * height if up else hi - p.tr_edge * height
        prior = [k for k in range(max(d0, i - 20), i - 2)
                 if (bars[k].low <= edge if up else bars[k].high >= edge)
                 and ((max(b.high for b in bars[k + 1:i]) >= bars[k].low + 0.5 * atr) if up
                      else (min(b.low for b in bars[k + 1:i]) <= bars[k].high - 0.5 * atr))]
        if not prior:                                  # second entry at the extreme [Rev p.550]
            continue
        if _is_trend_bar(bars[i - 1], not up) and _is_trend_bar(sig, not up):
            continue                                   # 2+ strong breakout bars: don't fade [TR p.756]
        if _is_trend_bar(sig, not up) and (sig.high - sig.low) >= 1.2 * atr:
            continue                                   # fade weak bars, not a strong breakout bar [TR p.973]
        target = (hi + lo) / 2                         # scalp to the middle of the range [TR p.677]
        if p.tr_order == "stop":                       # stop path: reversal signal at the edge [M S08.2]
            from quantedge.legacy.patterns import reversal_bar
            if not reversal_bar(sig, up, atr, p):
                continue
            entry = sig.high + tick if up else sig.low - tick
            stop = (min(lo, sig.low) - tick) if up else (max(hi, sig.high) + tick)      # beyond the test extreme
            risk, reward = abs(entry - stop), abs(target - entry)
            if risk <= 0 or reward < risk:
                continue
            reasons = [
                f"背景：交易区间日（EMA 斜率 {ctx['slope_atr']} ATR，近 20 根穿越 EMA {crosses} 次；日内区间 {lo:.10g}–{hi:.10g}，"
                f"{height / atr:.1f} ATR）——低买高卖 [TR p.715-716][M S08.1]",
                f"强腿冲到区间{'下沿' if up else '上沿'}后第二次测试（前次 {bars[prior[-1]].time:%H:%M}），"
                f"出现{'看涨' if up else '看跌'}反转K [Top10 p.8-9][M S08.2]",
                f"入场 {entry:.10g}（stop 单，信号K{'高点上方' if up else '低点下方'} 1 跳），止损 {stop:.10g}（测试极值外），"
                f"目标 = 先到近处障碍：区间中点 {target:.10g}（{reward / risk:.1f}R）[M S08.2]",
            ]
            if p.tr_scale_out:
                reasons.append(f"到中点先平 {p.tr_scale_out:.0%}，余下止损移到保本、看能否走到对侧 [M S08.2]")
            st = Setup(symbol, "RANGE_LONG" if up else "RANGE_SHORT", side, sig.time, entry, stop, target, 65,
                       reasons, {**ctx, "range_high": hi, "range_low": lo, "crosses": crosses,
                                 "target_rule": "range middle", "rules": "master S08"}, scale_out=p.tr_scale_out)
            if p.tr_scale_out:
                st.context["exit"] = "scale"
            return st
        entry = sig.low - tick if up else sig.high + tick      # limit at/below the low / at/above the high
        stop = (min(lo, sig.low) - p.tr_stop_atr * atr) if up else (max(hi, sig.high) + p.tr_stop_atr * atr)
        risk, reward = abs(entry - stop), abs(target - entry)
        if risk <= 0 or reward < risk:                 # reward at least the risk [TR p.715]
            continue
        reasons = [
            f"背景：交易区间日（EMA 斜率 {ctx['slope_atr']} ATR，近 20 根穿越 EMA {crosses} 次；日内区间 {lo:.10g}–{hi:.10g}，"
            f"{height / atr:.1f} ATR）——低买高卖、scalp [TR p.715-716]",
            f"价格冲到区间{'下沿' if up else '上沿'}，并且是第二次测试（前次 {bars[prior[-1]].time:%H:%M}）[Rev p.550]；"
            f"不是连续强突破K线 [TR p.756]",
            f"入场：限价单{'买在信号K低点下方' if up else '卖在信号K高点上方'} 1 跳 {entry:.10g}（弱信号K用 limit 单反向）[TR p.973]",
            f"止损 {stop:.10g}（日内{'低点' if up else '高点'}外 {p.tr_stop_atr:g} ATR），目标 = 区间中点 {target:.10g}"
            f"（{reward / risk:.1f}R，一次全平）[TR p.677]",
        ]
        return Setup(symbol, "RANGE_LONG" if up else "RANGE_SHORT", side, sig.time, entry, stop, target, 65, reasons,
                     {**ctx, "range_high": hi, "range_low": lo, "crosses": crosses, "target_rule": "range middle",
                      "rules": "brooks"}, order="limit", valid_bars=1, scale_out=0.0)
    return None


def _orb_setup(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict) -> Setup | None:
    """Trend from the open: the opening range (first orb_bars bars) is a strong trend bar / leg;
    enter on its breakout in that direction, stop at the other end, hold for the trend."""
    d0 = f.day_start[i]
    if i != d0 + p.orb_bars - 1 or d0 == 0:
        return None
    rng_bars = f.bars[d0:i + 1]
    hi, lo = max(b.high for b in rng_bars), min(b.low for b in rng_bars)
    o, c = rng_bars[0].open, rng_bars[-1].close
    height = hi - lo
    prev_atr = f.atr[d0 - 1]
    if height <= 0 or not (p.orb_min_atr * prev_atr <= height <= p.orb_max_atr * prev_atr):
        return None
    body = abs(c - o) / height
    up = c > o
    cp = (c - lo) / height if up else (hi - c) / height
    if body < p.orb_min_body or cp < p.orb_min_cp:
        return None
    if p.orb_direction == "opposite":                # null tests for overfitting checks (same days, same risk)
        up = not up
    elif p.orb_direction == "random":
        import random
        up = random.Random(f"{symbol}{f.bars[i].time:%Y%m%d}{p.orb_seed}").random() < 0.5
    if p.orb_filter and not _orb_filters_ok(f, d0, up, rng_bars, p):
        return None
    if p.orb_max_gap_atr > 0:                          # big gap in bar 1's direction: expect a gap test, not a trend
        g = (o - f.bars[d0 - 1].close) / prev_atr
        if (g if up else -g) >= p.orb_max_gap_atr:
            return None
    side = "long" if up else "short"
    if p.orb_order == "market":
        entry = c
    else:
        entry = hi + tick if up else lo - tick
    stop = lo - tick if up else hi + tick
    stop_note = ""
    if p.orb_stop in ("pdclose", "pdhl"):              # trader's note: beyond yesterday's closing low / prior-day extreme
        p0 = f.day_start[d0 - 1]
        ref_bars = f.bars[max(p0, d0 - 6):d0] if p.orb_stop == "pdclose" else f.bars[p0:d0]
        if ref_bars:
            v = min(b.low for b in ref_bars) - tick if up else max(b.high for b in ref_bars) + tick
            base = abs(entry - stop)
            if ((v < stop) if up else (v > stop)) and abs(entry - v) <= 3 * base:
                stop = v
                stop_note = (f"；止损放在{'昨日收盘前 30 分钟' if p.orb_stop == 'pdclose' else '昨日'}"
                             f"{'最低点下' if up else '最高点上'}方 1 跳 {stop:.10g}")
    risk = abs(entry - stop)
    target, tgt_r, tgt_label = _orb_target(f, d0, up, entry, risk, p)
    gap = (o - f.bars[d0 - 1].close) / prev_atr
    reasons = [f"开盘区间（前 {p.orb_bars} 根K线）高 {hi:.10g} / 低 {lo:.10g}，是强势{'阳' if up else '阴'}线："
               f"实体 {body:.0%}，收在{'高' if up else '低'}端 {cp:.0%}，大小 {height / prev_atr:.1f}× 昨日ATR",
               f"Trend from the open 候选：{'向上' if up else '向下'}突破开盘区间就跟随（跳空 {gap:+.1f} ATR）",
               (f"入场：下一根K线开盘市价 ≈ {entry:.10g}" if p.orb_order == "market" else
                f"入场：{'突破高点' if up else '跌破低点'} 1 跳 stop 单 {entry:.10g}（{p.orb_valid_bars} 根K线内有效）")
               + (f"，止损开盘区间另一端 {stop:.10g}" if not stop_note else stop_note)]
    if tgt_label:
        reasons.append(f"止盈目标 {target:.10g}：{tgt_label}（{abs(target - entry) / risk:.1f}R）"
                       + (f"；到目标先平 {p.scale_out:.0%}，余下止损移到保本、持有到收盘" if p.scale_out else ""))
    else:
        reasons.append("不设固定目标，持有到日盘结束" + ("（跟踪止损）" if p.exit_mode == "trail" else ""))
    refs = _reference_levels(f, d0, up, entry, risk)
    if refs:
        reasons.append("参考位：" + "；".join(refs))
    s = Setup(symbol, "ORB_LONG" if up else "ORB_SHORT", side, f.bars[i].time, entry, stop, target,
              min(100, 50 + int(body * 30) + int(cp * 20)), reasons,
              {**ctx, "or_high": hi, "or_low": lo, "or_atr": round(height / prev_atr, 2), "gap_atr": round(gap, 2),
               "target_rule": tgt_label or "close"},
              order=p.orb_order, valid_bars=1 if p.orb_order == "market" else p.orb_valid_bars,
              target_r=tgt_r)
    if not tgt_label:
        s.context["exit"] = "eod" if p.exit_mode != "trail" else "trail"
    elif p.scale_out:
        s.context["exit"] = "scale"
    return s


def _reference_levels(f: Features, d0: int, up: bool, entry: float, risk: float) -> list[str]:
    """Prior-day high/low and the nearest swing in the trade direction, with their distance in R
    (shown in the alert; the backtested target stays the configured one)."""
    out = []
    p0 = f.day_start[d0 - 1]
    prior = f.bars[p0:d0]
    if not prior or risk <= 0:
        return out
    dist = lambda v: (v - entry) / risk if up else (entry - v) / risk
    ph, pl = max(b.high for b in prior), min(b.low for b in prior)
    out.append(f"前一日高点 {ph:.10g}（{dist(ph):+.1f}R）" if up else f"前一日低点 {pl:.10g}（{dist(pl):+.1f}R）")
    out.append(f"前一日收盘 {prior[-1].close:.10g}（{dist(prior[-1].close):+.1f}R）")
    start = f.day_start[p0 - 1] if p0 > 0 else p0
    bars = f.bars[start:d0]
    sw = [bars[k].high if up else bars[k].low for k in range(2, len(bars) - 2)
          if (up and bars[k].high == max(b.high for b in bars[k - 2:k + 3])) or
             (not up and bars[k].low == min(b.low for b in bars[k - 2:k + 3]))]
    ahead = [v for v in sw if dist(v) > 0]
    if ahead:
        v = min(ahead) if up else max(ahead)
        out.append(f"最近{'前高' if up else '前低'} {v:.10g}（{dist(v):+.1f}R）")
    return out


def _orb_confirm_setup(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict) -> Setup | None:
    """Trend from the open, encyclopedia entry: "B above bull bar closing near its H or wait for 2nd consecutive bull
    bar closing near its H" - the 2nd is higher probability [Encyc p.724, 1262, 1592, 1609, 1624, 1626, 1649].
    bar2: always wait for bar 2; bar2_if_huge: only when bar 1 is huge ("big risk") [Encyc p.1589], else as usual.
    Entry 1 tick beyond bar 2, stop beyond the other end of bar 1 (the 2-bar spike)."""
    d0 = f.day_start[i]
    if d0 == 0:
        return None
    if i == d0:                                        # bar 1 closed: normal setup unless we must wait
        if p.orb_confirm == "bar2_if_huge":
            b = f.bars[d0]
            if (b.high - b.low) < p.orb_huge_atr * f.atr[d0 - 1]:
                return _orb_setup(f, i, symbol, tick, p, ctx)
        return None
    if i != d0 + 1:
        return None
    s1 = _orb_setup(f, d0, symbol, tick, p, f.context(d0))      # bar 1 must qualify on its own
    if s1 is None:
        return None
    if p.orb_confirm == "bar2_if_huge" and (f.bars[d0].high - f.bars[d0].low) < p.orb_huge_atr * f.atr[d0 - 1]:
        return None                                    # normal-size bar 1 was handled at its own close
    up = s1.side == "long"
    b2 = f.bars[i]
    rng = b2.high - b2.low
    if rng <= 0:
        return None
    body = (b2.close - b2.open) if up else (b2.open - b2.close)
    cp = (b2.close - b2.low) / rng if up else (b2.high - b2.close) / rng
    if body < 0.5 * rng or cp < p.orb_min_cp:
        return None                                    # no 2nd consecutive trend bar closing near its extreme
    entry = b2.high + tick if up else b2.low - tick
    stop = s1.stop
    risk = abs(entry - stop)
    target, tgt_r, tgt_label = _orb_target(f, d0, up, entry, risk, p)
    reasons = s1.reasons[:1] + [
        f"第 2 根也是{'阳' if up else '阴'}线、收在{'高' if up else '低'}端（{cp:.0%}）：等第二根顺势K再入场，概率更高 [Encyc p.724, 1624]",
        f"入场 {entry:.10g}（第 2 根外 1 跳 stop 单），止损 {stop:.10g}（第 1 根另一端外，两根的冲刺段）"]
    if tgt_label:
        reasons.append(f"止盈目标 {target:.10g}：{tgt_label}（{abs(target - entry) / risk:.1f}R）")
    s = Setup(symbol, s1.kind, s1.side, b2.time, entry, stop, target, s1.score + 5, reasons,
              {**s1.context, "orb_confirm": p.orb_confirm, "target_rule": tgt_label or "close"},
              order="stop", valid_bars=p.orb_valid_bars, target_r=tgt_r)
    if not tgt_label:
        s.context["exit"] = "eod"
    elif p.scale_out:
        s.context["exit"] = "scale"
    return s


def _orb_filters_ok(f: Features, d0: int, up: bool, rng_bars: list[Bar], p: Params) -> bool:
    """Pre-registered research filters for trend from the open (fixed before any test, 2026-11-14)."""
    p0 = f.day_start[d0 - 1]
    prior = f.bars[p0:d0]
    if not prior:
        return False
    for name in (x.strip() for x in p.orb_filter.split(",") if x.strip()):
        if name == "gap":                            # the opening gap points the same way as bar 1
            g = rng_bars[0].open - prior[-1].close
            if (g <= 0) if up else (g >= 0):
                return False
        elif name == "pdx":                          # bar 1 trades through yesterday's high (long) / low (short)
            if up and max(b.high for b in rng_bars) <= max(b.high for b in prior):
                return False
            if not up and min(b.low for b in rng_bars) >= min(b.low for b in prior):
                return False
        elif name == "pdtrend":                      # yesterday's session closed in the same direction
            if (prior[-1].close <= prior[0].open) if up else (prior[-1].close >= prior[0].open):
                return False
        elif name == "hivol":                        # yesterday's ATR at or above its median of the last 20 sessions
            ends, k = [], d0
            while k > 0 and len(ends) < 20:
                ends.append(f.atr[k - 1])
                k = f.day_start[k - 1]
            if len(ends) < 10 or f.atr[d0 - 1] < sorted(ends)[len(ends) // 2]:
                return False
        else:
            raise ValueError(f"unknown orb_filter {name!r}")
    return True


def _orb_target(f: Features, d0: int, up: bool, entry: float, risk: float, p: Params):
    """Returns (target price, target_r for market-order re-pricing or None for a fixed level, label).
    label "" = no target (hold to the close)."""
    far = entry + 50 * risk if up else entry - 50 * risk
    mode = p.orb_target_mode
    if mode == "r" and not p.orb_target_r:          # old config: orb_target_r = 0 meant "hold to the close"
        mode = "close"
    if mode == "close":
        return far, 0.0, ""
    rr = p.orb_target_r or p.orb_fallback_r
    if mode == "r":
        return (entry + rr * risk if up else entry - rr * risk), rr, f"{rr:g} 倍盈亏比"
    min_px = entry + p.orb_min_target_r * risk if up else entry - p.orb_min_target_r * risk
    ok = (lambda v: v >= min_px) if up else (lambda v: v <= min_px)
    level, label = None, ""
    p0 = f.day_start[d0 - 1]                         # prior day session
    prior = f.bars[p0:d0]
    if mode == "prior_day" and prior:
        v = max(b.high for b in prior) if up else min(b.low for b in prior)
        if ok(v):
            level, label = v, "前一日高点" if up else "前一日低点"
    elif mode == "swing":
        start = f.day_start[p0 - 1] if p0 > 0 else p0   # the last two sessions
        bars = f.bars[start:d0]
        cands = []
        for k in range(2, len(bars) - 2):
            w = bars[k - 2:k + 3]
            if up and bars[k].high == max(b.high for b in w):
                cands.append(bars[k].high)
            if not up and bars[k].low == min(b.low for b in w):
                cands.append(bars[k].low)
        if prior:                                    # the prior-day extreme is a swing point too
            cands.append(max(b.high for b in prior) if up else min(b.low for b in prior))
        cands = [v for v in cands if ok(v)]
        if cands:
            level = min(cands) if up else max(cands)
            label = "最近的前高（摆动高点）" if up else "最近的前低（摆动低点）"
    if level is None:
        return (entry + p.orb_fallback_r * risk if up else entry - p.orb_fallback_r * risk), p.orb_fallback_r, \
            f"{p.orb_fallback_r:g} 倍盈亏比（{1 if mode == 'prior_day' else 2} 日内没有距离 ≥{p.orb_min_target_r:g}R 的前高/前低）"
    return level, None, label


def _spike_before(bars: list[Bar], x: int, side: str, n: int) -> bool:
    """n consecutive strong trend bars (with-trend body >= half the range, close in the outer third)
    somewhere in the 8 bars that end at the trend extreme bars[x]."""
    run = 0
    for b in bars[max(0, x - 8):x + 1]:
        rng = b.high - b.low
        ok = rng > 0 and (
            (side == "long" and b.close > b.open and b.close - b.open >= 0.5 * rng and b.close >= b.high - rng / 3) or
            (side == "short" and b.close < b.open and b.open - b.close >= 0.5 * rng and b.close <= b.low + rng / 3))
        run = run + 1 if ok else 0
        if run >= n:
            return True
    return False


def _range_setup(f: Features, i: int, symbol: str, tick: float, p: Params, ctx: dict) -> Setup | None:
    bars, atr = f.bars, ctx["atr"]
    w = bars[max(0, i - p.range_lookback):i + 1]
    hi, lo = max(b.high for b in w), min(b.low for b in w)
    height = hi - lo
    if height < p.range_min_atr * atr:
        return None
    sig = bars[i]
    for side in ("short", "long"):
        up = side == "long"
        edge_ok = sig.low <= lo + p.range_edge * height if up else sig.high >= hi - p.range_edge * height
        if not edge_ok:
            continue
        # second entry: an earlier test of the same edge 3-20 bars ago that failed
        probe = sig.low if up else sig.high
        prior = [k for k in range(max(0, i - 20), i - 2)
                 if abs((bars[k].low if up else bars[k].high) - probe) <= 0.3 * atr]
        if not prior:
            continue
        reasons = [f"背景：交易区间（高 {hi:.10g} / 低 {lo:.10g}，{height / atr:.1f} ATR），信号K在区间"
                   f"{'底部' if up else '顶部'}",
                   f"第二次测试{'下沿' if up else '上沿'}（前次在 {bars[prior[-1]].time:%H:%M}）→ 双{'底' if up else '顶'}/失败突破"]
        ok, q = _signal_quality(sig, side, atr, p, reasons)
        if not ok:
            continue
        entry = sig.high + tick if up else sig.low - tick
        stop = sig.low - tick if up else sig.high + tick
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = entry + p.target_r * risk if up else entry - p.target_r * risk
        reasons.append(f"入场 {entry:.10g}，止损 {stop:.10g}，目标 {target:.10g}（{p.target_r:.10g}R）；区间中点 {(hi + lo) / 2:.10g}")
        return Setup(symbol, "RANGE_LONG" if up else "RANGE_SHORT", side, sig.time, entry, stop, target,
                     min(100, 40 + q + 10), reasons, {**ctx, "range_high": hi, "range_low": lo})
    return None

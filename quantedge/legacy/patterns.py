"""Brooks entry reasons from "10 best price action patterns" [Top10] and BROOKS_TOP10_MASTER.md (v2.0,
2026-11-14, cited as [M S0x]), checked against the 2012 books.

Roles follow the master document [M G0.2]:
  entry patterns (each a strategy):  MTR, FF, BO, WEDGE, OR here; H2/L2 and TR in brooks.py
  CHANNEL        = structure filter (tight channel -> only with-trend), not a signal    [M S06]
  MEASURED_MOVE  = target (breakout range height)                                       [M S07]
  MAGNET         = location / room check (nearest obstacle), never a signal on its own  [M S10]
Shared rule [M G0.4][M S10]: the reward is measured to the NEAREST obstacle in the trade direction; a
setup whose nearest obstacle is closer than `room_min_r` x risk is skipped ("不能穿过近处阻力只挑远处2R").

Each detector looks only at bars up to i (the signal bar that just closed); entry = stop order beyond the
signal bar unless noted. Reasons carry the citation of every rule.
"""

from __future__ import annotations

from quantedge.legacy.ohlc import Bar


def _cp(b: Bar, up: bool) -> float:
    rng = b.high - b.low
    if rng <= 0:
        return 0.0
    return (b.close - b.low) / rng if up else (b.high - b.close) / rng


def reversal_bar(b: Bar, up: bool, atr: float, p) -> bool:
    """Signal bar in direction `up`: with-direction body, close in the outer part, sane size [Rev p.495]."""
    rng = b.high - b.low
    if rng <= 0 or not (p.min_bar_atr <= rng / atr <= p.pat_max_bar_atr):
        return False
    body = (b.close - b.open) if up else (b.open - b.close)
    return body > 0 and _cp(b, up) >= p.pat_min_cp


def _pivots(bars: list[Bar], lo: int, hi: int, n: int = 2) -> tuple[list, list]:
    """Swing highs / lows confirmed by n bars on each side, using bars lo..hi only (no look-ahead)."""
    sh, sl = [], []
    for k in range(max(lo, n), hi - n + 1):
        win = bars[k - n:k + n + 1]
        if bars[k].high == max(b.high for b in win):
            sh.append((k, bars[k].high))
        if bars[k].low == min(b.low for b in win):
            sl.append((k, bars[k].low))
    return sh, sl


def _merge_pushes(pts: list, up: bool, tol: float) -> list:
    """Swing lows (up=True) / highs that lie within `tol` of the previous one are the same push (a double
    bottom / top), not a new one: keep the more extreme of the two (the later one on a tie). Without this the
    wedge is read on the last two near-equal swings and rejected, and the clear three pushes before them are
    never looked at."""
    out: list = []
    for k, v in pts:
        if out and abs(v - out[-1][1]) < tol:
            if (v <= out[-1][1]) if up else (v >= out[-1][1]):
                out[-1] = (k, v)
            continue
        out.append((k, v))
    return out


def _setup(symbol, kind, up, sig, entry, stop, target, score, reasons, ctx, extra=None, **kw):
    from quantedge.legacy.brooks import Setup
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    return Setup(symbol, f"{kind}_{'LONG' if up else 'SHORT'}", "long" if up else "short", sig.time, entry, stop,
                 target, min(100, score), reasons, {**ctx, "target_rule": extra or "2R", "rules": "top10"}, **kw)


def _r_target(entry, stop, up, r):
    risk = abs(entry - stop)
    return entry + r * risk if up else entry - r * risk


def obstacles(f, i, up: bool) -> list[tuple[str, float]]:
    """Magnets that can stop the move [M S10][Top10 p.10]: prior-day high/low, the day's high/low so far,
    swing highs/lows of the last two sessions (confirmed by bar i)."""
    bars = f.bars
    d0 = f.day_start[i]
    out = []
    if d0 > 0:
        p0 = f.day_start[d0 - 1]
        prior = bars[p0:d0]
        out += [("前一日高点", max(b.high for b in prior)), ("前一日低点", min(b.low for b in prior)),
                ("前一日收盘", prior[-1].close)]
        start = f.day_start[p0 - 1] if p0 > 0 else p0
    else:
        start = 0
    day = bars[d0:i + 1]
    out += [("当日高点", max(b.high for b in day)), ("当日低点", min(b.low for b in day))]
    sh, sl = _pivots(bars, start, i)
    out += [("前高（摆动）", v) for _, v in sh] + [("前低（摆动）", v) for _, v in sl]
    return out


def room_check(f, i, s, p) -> bool:
    """Nearest obstacle beyond the entry must be >= room_min_r x risk away [M G0.4][M S10]; adds a reason."""
    if s is None or not p.room_check:
        return s is not None
    up = s.side == "long"
    risk = abs(s.entry - s.stop)
    ahead = [(n, v) for n, v in obstacles(f, i, up) if (v > s.entry if up else v < s.entry)]
    if not ahead:
        s.reasons.append("空间：入场方向上近期没有支撑/阻力 [M S10]")
        return True
    name, v = min(ahead, key=lambda x: abs(x[1] - s.entry))
    room = abs(v - s.entry) / risk if risk else 0
    s.context["room_r"], s.context["nearest_obstacle"] = round(room, 2), v
    if room < p.room_min_r:
        return False
    s.reasons.append(f"空间：最近的{name} {v:.10g} 距入场 {room:.1f}R（≥{p.room_min_r:g}R），"
                     f"不是穿过近处阻力去挑远处目标 [M G0.4][M S10]")
    return True


def channel_type(f, i, up: bool, p) -> str:
    """'tight' / 'broad' / 'none' for a channel in direction `up` over the last 20 bars [M S06][Trends p.252,254].
    Tight = shallow pullbacks (<= tight_pullback_atr) and >= 80% closes on the trend side of the EMA."""
    bars, atr = f.bars, max(f.atr[i], 1e-9)
    w = range(max(1, i - 19), i + 1)
    side = sum((bars[k].close > f.ema[k]) if up else (bars[k].close < f.ema[k]) for k in w) / len(w)
    if side < 0.6:
        return "none"
    ext, deepest = None, 0.0
    for k in w:                                   # deepest pullback against the channel direction
        b = bars[k]
        if up:
            ext = b.high if ext is None else max(ext, b.high)
            deepest = max(deepest, ext - b.low)
        else:
            ext = b.low if ext is None else min(ext, b.low)
            deepest = max(deepest, b.high - ext)
    return "tight" if side >= 0.8 and deepest <= p.tight_pullback_atr * atr else "broad"


# ---------------------------------------------------------------- 1. major trend reversal
def mtr(f, i, symbol, tick, p, ctx):
    bars, atr = f.bars, ctx["atr"]
    if i < 60:
        return None
    sig = bars[i]
    for up in (False, True):                 # up = long = reversal of a bear trend
        lo_i = i - 60
        ext = min(b.low for b in bars[lo_i:i + 1]) if up else max(b.high for b in bars[lo_i:i + 1])
        x = max(k for k in range(lo_i, i + 1) if (bars[k].low if up else bars[k].high) == ext)
        if x > i - 8:                        # the trend extreme must be followed by a break and a test
            continue
        trend = any(f.context(j)["trend"] == ("bear" if up else "bull") for j in range(max(21, x - 30), x + 1, 3))
        if not trend:                         # 1. there was a trend [Top10 p.1]
            continue
        after = range(x + 1, i - 1)
        brk = [k for k in after if ((bars[k].close - f.ema[k]) if up else (f.ema[k] - bars[k].close)) >= 0.5 * atr]
        swing = (max(bars[k].high for k in after) - ext) if up else (ext - min(bars[k].low for k in after))
        if not brk or swing < p.mtr_break_atr * atr:   # 2. break of the channel / moving average [Top10 p.2]
            continue
        test = min(b.low for b in bars[i - 2:i + 1]) if up else max(b.high for b in bars[i - 2:i + 1])
        if abs(test - ext) > p.mtr_test_atr * atr:     # 3. test of the extreme: higher/lower low or high [Top10 p.2]
            continue
        if not reversal_bar(sig, up, atr, p):          # 4. reversal bar [Top10 p.2]
            continue
        entry = sig.high + tick if up else sig.low - tick
        stop = test - tick if up else test + tick
        target = _r_target(entry, stop, up, p.pat_target_r)
        reasons = [f"主要趋势反转：先有{'空头' if up else '多头'}趋势，{'低点' if up else '高点'} {ext:.10g} 之后"
                   f"出现强反向突破（收盘越过均线 0.5 ATR，反向摆动 {swing / atr:.1f} ATR）[Top10 p.1-2]",
                   f"现在回测极值（{'更低低点 / 更高低点' if up else '更高高点 / 更低高点'} {test:.10g}，"
                   f"距原极值 {abs(test - ext) / atr:.1f} ATR）并出现反转K [Top10 p.2]",
                   f"入场 {entry:.10g}（stop），止损 {stop:.10g}（测试极值外），目标 {p.pat_target_r:g}R："
                   f"反转约 40% 成功率，所以目标至少 2 倍风险、预期 10 根两腿 [Top10 p.2-3]"]
        return _setup(symbol, "MTR", up, sig, entry, stop, target, 65, reasons, ctx)
    return None


# ---------------------------------------------------------------- 2. final flag
def final_flag(f, i, symbol, tick, p, ctx):
    bars, atr = f.bars, ctx["atr"]
    if i < 40:
        return None
    sig = bars[i]
    for up in (True, False):                 # up = long = final bear flag fails, reverse up
        trend_dir = "bear" if up else "bull"
        if not any(f.context(j)["trend"] == trend_dir for j in range(i - 15, i - 3)):
            continue                          # late in a trend [Top10 p.3]
        for bo in (i - 1, i - 2):            # breakout bar of the flag, then failure at bar i
            for n in range(2, 11):           # flag = bars bo-n .. bo-1, mostly horizontal [Top10 p.3]
                fl = bars[bo - n:bo]
                fhi, flo = max(b.high for b in fl), min(b.low for b in fl)
                if fhi - flo > p.ff_max_flag_atr * atr:
                    break
                ext40 = min(b.low for b in bars[i - 40:bo]) if up else max(b.high for b in bars[i - 40:bo])
                near_ext = (flo - ext40) <= atr if up else (ext40 - fhi) <= atr
                broke = bars[bo].low < flo - tick if up else bars[bo].high > fhi + tick
                if not (near_ext and broke) or n < 2:
                    continue
                mid = (fhi + flo) / 2
                back = sig.close > mid if up else sig.close < mid
                if not (back and reversal_bar(sig, up, atr, p)):
                    continue
                bo_ext = min(b.low for b in bars[bo:i + 1]) if up else max(b.high for b in bars[bo:i + 1])
                entry = sig.high + tick if up else sig.low - tick
                stop = bo_ext - tick if up else bo_ext + tick
                target = _r_target(entry, stop, up, p.pat_target_r)
                reasons = [f"潜在最终旗形：{'空头' if up else '多头'}趋势后期，靠近趋势极值的 {n} 根横向小旗形"
                           f"（{flo:.10g}–{fhi:.10g}，{(fhi - flo) / atr:.1f} ATR）[Top10 p.3][M S02]",
                           f"顺势突破旗形后 {i - bo} 根就失败、收回旗形中部 → 延续形态可能变成反转 [Top10 p.3][Rev p.222]",
                           f"入场 {entry:.10g}，止损 {stop:.10g}（失败突破极值外），目标 {p.pat_target_r:g}R；"
                           f"反转取得波段约 40%，TBTL 不是定时退出 [Top10 p.3][M S02.3]"]
                return _setup(symbol, "FF", up, sig, entry, stop, target, 65, reasons, ctx)
        # variant without a with-trend breakout: the flag breaks directly the other way [Rev p.222][M S02.1]
        for n in range(2, 11):
            fl = bars[i - n:i]
            fhi, flo = max(b.high for b in fl), min(b.low for b in fl)
            if fhi - flo > p.ff_max_flag_atr * atr:
                break
            ext40 = min(b.low for b in bars[i - 40:i - n]) if up else max(b.high for b in bars[i - 40:i - n])
            near_ext = (flo - ext40) <= atr if up else (ext40 - fhi) <= atr
            out = sig.close > fhi if up else sig.close < flo
            if not (near_ext and out and reversal_bar(sig, up, atr, p)):
                continue
            entry = sig.high + tick if up else sig.low - tick
            stop = flo - tick if up else fhi + tick
            target = _r_target(entry, stop, up, p.pat_target_r)
            reasons = [f"潜在最终旗形：{'空头' if up else '多头'}趋势后期靠近极值的 {n} 根横向旗形"
                       f"（{flo:.10g}–{fhi:.10g}），没有先顺势突破，直接{'向上' if up else '向下'}收盘突破旗形"
                       f"——不要求先假突破 [Rev p.222][M S02.1]",
                       f"入场 {entry:.10g}，止损 {stop:.10g}（旗形另一端外），目标 {p.pat_target_r:g}R [M S02.2]"]
            return _setup(symbol, "FF", up, sig, entry, stop, target, 62, reasons, ctx)
    return None


# ---------------------------------------------------------------- 3. breakout + measured move
def breakout(f, i, symbol, tick, p, ctx):
    if p.bo_mode == "fail18":
        return _fail18(f, i, symbol, tick, p, ctx)
    if p.bo_mode == "follow":
        return _bo_follow(f, i, symbol, tick, p, ctx)
    return _breakout(f, i, symbol, tick, p, ctx)


def _bo_follow(f, i, symbol, tick, p, ctx):
    """Encyclopedia: "BO Mode B, but ok to wait for follow-through bar; got bear bar instead of bull bar so don't B"
    [Encyc p.98]; and the 18-bar range usually holds, BOs after bar 18 are the ones to take [Encyc p.92, 127].
    bars[i-1] = breakout bar (same rules as before), bars[i] = with-trend follow-through bar closing beyond it."""
    bars = f.bars
    if i - f.day_start[i] < 18 or i < 2:
        return None
    s = _breakout(f, i - 1, symbol, tick, p, f.context(i - 1))
    if s is None:
        return None
    up, ft = s.side == "long", bars[i]
    rng = ft.high - ft.low
    body = (ft.close - ft.open) if up else (ft.open - ft.close)
    if rng <= 0 or body <= 0 or (ft.close <= bars[i - 1].close if up else ft.close >= bars[i - 1].close):
        return None
    entry = ft.high + tick if up else ft.low - tick
    risk, reward = abs(entry - s.stop), abs(s.target - entry)
    if risk <= 0 or reward < risk:
        return None
    s.reasons.append(f"等到跟进K：{ft.time:%H:%M} 顺势收盘、收在突破K之外，再在它外 1 跳入场 {entry:.10g} [Encyc p.98]")
    s.signal_time, s.entry = ft.time, entry
    return s


def _fail18(f, i, symbol, tick, p, ctx):
    """Failed breakout of the first 18 bars' range: "When BO of 18 Bar Range fails, the reversal usually is within a
    few bars" / "usually fails within 3 bars of breaking out" [Encyc p.103, 117, 120, 121]."""
    bars, atr = f.bars, ctx["atr"]
    d0 = f.day_start[i]
    if i - d0 < 18:
        return None
    first = bars[d0:d0 + 18]
    hi, lo = max(b.high for b in first), min(b.low for b in first)
    sig = bars[i]
    for up in (False, True):                 # up = long = failed breakout below the range
        recent = bars[max(d0 + 18, i - 2):i + 1]
        poked = any(b.low <= lo - tick for b in recent) if up else any(b.high >= hi + tick for b in recent)
        back = sig.close > lo if up else sig.close < hi
        if not (poked and back) or not reversal_bar(sig, up, atr, p):
            continue
        earlier = bars[d0 + 18:max(d0 + 18, i - 2)]                 # first poke only
        if any((b.low <= lo - tick) if up else (b.high >= hi + tick) for b in earlier):
            continue
        ext = min(b.low for b in recent) if up else max(b.high for b in recent)
        entry = sig.high + tick if up else sig.low - tick
        stop = ext - tick if up else ext + tick
        target = _r_target(entry, stop, up, p.pat_target_r)
        reasons = [f"18 根K线区间（{lo:.10g}–{hi:.10g}）的{'下破' if up else '上破'}在 3 根内失败、收回区间里 [Encyc p.117, 120]",
                   "Brooks：90% 的日子当日高或低在第 18 根前已经形成；18 根区间的突破通常失败 [Encyc p.92, 121]",
                   f"入场 {entry:.10g}（反转K外 1 跳），止损 {stop:.10g}（突破极值外），目标 {p.pat_target_r:g}R"]
        return _setup(symbol, "BO", up, sig, entry, stop, target, 70, reasons, ctx, "2R")
    return None


def _breakout(f, i, symbol, tick, p, ctx):
    bars, atr = f.bars, ctx["atr"]
    if i < p.bo_range_bars + 2:
        return None
    sig = bars[i]
    rng_bars = bars[i - p.bo_range_bars:i]
    hi, lo = max(b.high for b in rng_bars), min(b.low for b in rng_bars)
    height = hi - lo
    if not (p.bo_min_range_atr * atr <= height <= p.bo_max_range_atr * atr):
        return None                           # breakout of a trading range [Top10 p.4]
    size = (sig.high - sig.low) / atr
    if p.bo_skip_first_bars and i - f.day_start[i] < p.bo_skip_first_bars:
        return None                           # trader's audit: the first 20 minutes are mostly fake breakouts
    for up in (True, False):
        beyond = sig.close > hi if up else sig.close < lo
        body = (sig.close - sig.open) if up else (sig.open - sig.close)
        if not beyond or size < p.bo_min_bar_atr or body < 0.6 * (sig.high - sig.low) or _cp(sig, up) < 0.75:
            continue                          # a big trend bar closing beyond the range [Top10 p.4]
        entry = sig.high + tick if up else sig.low - tick       # follow-through
        stop = sig.low - tick if up else sig.high + tick
        if p.bo_stop2:                        # beyond the breakout bar and the bar before it
            stop = min(sig.low, bars[i - 1].low) - tick if up else max(sig.high, bars[i - 1].high) + tick
        mm = hi + height if up else lo - height                 # measured move = range height [Top10 p.8]
        risk = abs(entry - stop)
        reward = (mm - entry) if up else (entry - mm)
        if reward < risk:
            continue
        reasons = [f"突破：{p.bo_range_bars} 根交易区间（{lo:.10g}–{hi:.10g}，{height / atr:.1f} ATR）被一根大趋势K"
                   f"（{size:.1f} ATR、收在{'高' if up else '低'}端）收盘突破；K 越大，突破越可能延续 [Top10 p.4]",
                   f"入场：突破K外 1 跳（跟进确认）{entry:.10g}，止损突破K另一端 {stop:.10g}",
                   f"目标 = 测量移动（区间高度投射）{mm:.10g}（{reward / risk:.1f}R）[Top10 p.8]"]
        return _setup(symbol, "BO", up, sig, entry, stop, mm, 70, reasons, ctx, "measured move")
    return None


# ---------------------------------------------------------------- 5. wedge (three pushes)
def wedge(f, i, symbol, tick, p, ctx):
    bars, atr = f.bars, ctx["atr"]
    if i < 45:
        return None
    sig = bars[i]
    # MES research filter (2026-11-15), not a numerical rule quoted from Brooks.
    # Apply only to the current wedge signal; shared reversal-bar rules stay intact.
    signal_range = sig.high - sig.low
    if signal_range <= 0 or abs(sig.close - sig.open) < 0.5 * signal_range:
        return None
    signal_body_fraction = abs(sig.close - sig.open) / signal_range
    sh, sl = _pivots(bars, i - 40, i - 1)
    for up in (False, True):                 # up = long = wedge bottom (three pushes down)
        pts = sl if up else sh
        if p.wedge_merge_pushes:
            pts = _merge_pushes(pts, up, 0.25 * atr)
        if len(pts) < 2:
            continue
        p3 = min(b.low for b in bars[i - 3:i + 1]) if up else max(b.high for b in bars[i - 3:i + 1])
        (k1, v1), (k2, v2) = pts[-2], pts[-1]
        if k2 >= i - 3 or k2 - k1 < 3 or i - k2 < 4 or i - k1 < p.wedge_min_bars:
            continue
        ok = (v2 < v1 and p3 <= v2 + 0.3 * atr) if up else (v2 > v1 and p3 >= v2 - 0.3 * atr)
        if not ok:                            # three pushes; the third need not exceed the second [Top10 p.5]
            continue
        if p.wedge_encyc:                     # Brooks encyclopedia rules for wedge reversals
            if ctx["strong"] and ctx["trend"] == ("bear" if up else "bull"):
                continue                      # "Strong trends constantly form Wedge Tops; most fail" [Encyc p.464]
            run = 0                           # micro channel into the 3rd push -> "probably minor reversal"
            for k in range(i - 1, max(i - 20, 1), -1):
                cont = bars[k].low >= bars[k - 1].low if not up else bars[k].high <= bars[k - 1].high
                if not cont:
                    break
                run += 1
            if run >= 7:
                continue                      # [Encyc p.680, 1748, 1773, 1794]
            if _cp(sig, up) < 0.67:
                continue                      # signal bar closing near its extreme [Encyc p.1735, 1762, 1780]
        if p.wedge_strict or p.wedge_encyc:   # trader's audit: "three pushes should be standard"
            d0 = f.day_start[i]
            real = (v1 - v2 >= 0.25 * atr and v2 - p3 >= 2 * tick) if up else \
                   (v2 - v1 >= 0.25 * atr and p3 - v2 >= 2 * tick)
            if not real or k1 < d0:
                continue                      # each push a new extreme, all three in today's session

        def pullback(a, b_):                  # a real pullback between two pushes
            seg = bars[a + 1:b_] or [bars[a]]
            return (max(x.high for x in seg) - bars[a].low >= p.wedge_pullback_atr * atr) if up else \
                   (bars[a].high - min(x.low for x in seg) >= p.wedge_pullback_atr * atr)
        start = max(b.high for b in bars[max(0, k1 - 15):k1 + 1]) if up else min(b.low for b in bars[max(0, k1 - 15):k1 + 1])
        leg = (start - p3) if up else (p3 - start)
        if not (pullback(k1, k2) and pullback(k2, i - 3)) or leg < p.wedge_min_leg_atr * atr:
            continue                          # a sloping channel of three clear pushes, not noise [Top10 p.5-6]
        if not reversal_bar(sig, up, atr, p):
            continue
        with_trend = ctx["trend"] == ("bull" if up else "bear")      # wedge pullback in the trend direction
        if not with_trend and p.wedge_no_fade_strong and ctx["strong"] and ctx["trend"] != "range":
            continue                          # don't fade a strong trend with a wedge [Rev p.180]
        if not with_trend:
            # counter-trend wedge reversal: not inside a tight channel, and only on a SECOND signal [Rev p.180,186]
            if channel_type(f, i - 1, not up, p) == "tight":
                continue
            first = [k for k in range(i - 6, i) if reversal_bar(bars[k], up, atr, p)]
            retest = (sig.low >= p3 - 0.3 * atr) if up else (sig.high <= p3 + 0.3 * atr)
            if p.wedge_second_signal and not (first and retest):
                continue
        v4_note = []
        if p.wedge_v4_gate and not with_trend:
            lo20 = max(0, i - 20)
            big = max(range(lo20, i + 1), key=lambda k: bars[k].high - bars[k].low)
            climax = big >= k2                # largest bar of the last 20 is in the 3rd push / signal [Encyc p.5532, 5653]
            seg = bars[k1:i]
            tb = sum(1 for b in seg if (b.high - b.low) > 0 and
                     ((b.open - b.close) if up else (b.close - b.open)) >= 0.5 * (b.high - b.low))
            weak = tb <= 0.4 * max(1, len(seg))   # few trend bars in the pushes = weak trend [Encyc p.3764, 2797]
            if not (climax or weak):
                continue
            v4_note.append(f"第三推是高潮（20 根内最大K线）" if climax else f"推动段只有 {tb}/{len(seg)} 根趋势K，趋势已弱")
        entry = sig.high + tick if up else sig.low - tick
        stop = p3 - tick if up else p3 + tick
        target = _r_target(entry, stop, up, p.pat_target_r)
        v4_target = p.wedge_v4_target and not with_trend
        if v4_target:                         # minimum 2 legs / back to the EMA, then usually a TR [Encyc p.2567, 614, 77]
            risk = abs(entry - stop)
            ema = f.ema[i]
            room = ((ema - entry) if up else (entry - ema))
            target = ema if room >= risk else (entry + risk if up else entry - risk)
            v4_note.append(f"目标先看 EMA {target:.10g}（{abs(target - entry) / risk:.1f}R），到了平一半、余下按更高低点 / 更低高点跟踪")
        kind_txt = (f"楔形{'牛' if up else '熊'}旗（顺势回调，恢复主趋势，第一个信号即可）[Rev p.180][M S05.1]" if with_trend
                    else f"逆势楔形{'底' if up else '顶'}：不在紧通道里，并且是第二个信号 [Rev p.180,186][M S05.2-3]")
        reasons = [f"楔形：三次{'下推' if up else '上推'}（{v1:.10g} → {v2:.10g} → {p3:.10g}），每推之间有真实回撤 [Top10 p.5-6]",
                   kind_txt,
                   f"信号K实体占比 {signal_body_fraction:.0%} ≥50%（MES回测过滤，非原著硬性阈值）",
                   f"入场 {entry:.10g}，止损 {stop:.10g}（楔形极值外），目标 {p.pat_target_r:g}R，先看近处阻力 [M S05.2]"]
        if v4_note:
            reasons = reasons[:-1] + [f"读图规则 v4：{x}" for x in v4_note] +                 [f"入场 {entry:.10g}，止损 {stop:.10g}（楔形极值外）"]
        s = _setup(symbol, "WEDGE", up, sig, entry, stop, target, 68 if with_trend else 62, reasons,
                   {**ctx, "wedge_role": "with_trend_flag" if with_trend else "counter_trend_reversal",
                    "signal_body_fraction": round(signal_body_fraction, 4),
                    "wedge_rule_version": "body50_20261115"}, "EMA" if v4_target else None)
        if s is not None and v4_target:
            s.context["trail"] = "swing"
        return s
    return None


# ---------------------------------------------------------------- 6. failed channel overshoot (observe only)
def channel(f, i, symbol, tick, p, ctx):
    """Counter-trend fade of a channel-line overshoot that closes back inside - only in a BROAD channel, managed as a
    scalp [M S06.1-S06.3][Top10 p.6-7][Trends p.254]. Master G0.2: the channel itself is not a signal; this needs the
    overshoot + close back + reversal bar."""
    bars, atr = f.bars, ctx["atr"]
    if i < 45:
        return None
    sig = bars[i]
    sh, sl = _pivots(bars, i - 40, i - 2)
    for up in (False, True):                 # up = long = failed breakout below a bear channel
        if ctx["trend"] != ("bear" if up else "bull"):
            continue
        if channel_type(f, i - 1, not up, p) == "tight":
            continue                          # tight channel: with-trend only, no counter-trend fade [M S06.1]
        pts = sl if up else sh
        if len(pts) < 2:
            continue
        (k1, v1), (k2, v2) = pts[-2], pts[-1]
        if k2 - k1 < 4:
            continue
        slope = (v2 - v1) / (k2 - k1)
        if (slope >= 0) if up else (slope <= 0):
            continue
        line = v2 + slope * (i - k2)          # channel line through the last two swing points [Top10 p.6-7]
        over = (line - sig.low) if up else (sig.high - line)
        back = sig.close > line if up else sig.close < line
        if over < p.chan_over_atr * atr or not back or not reversal_bar(sig, up, atr, p):
            continue                          # overshoot of the channel line, then a close back inside
        entry = sig.high + tick if up else sig.low - tick
        stop = sig.low - tick if up else sig.high + tick           # beyond the overshoot extreme (swing structure)
        target = _r_target(entry, stop, up, p.pat_target_r)
        reasons = [f"宽{'熊' if up else '牛'}市通道（不是紧通道 [M S06.1]），价格{'跌破' if up else '突破'}通道线 "
                   f"{round(line / tick) * tick:.10g} {over / atr:.1f} ATR 后收回通道内并出现反转K [Top10 p.6-7]",
                   "过冲后收回考虑回到通道内；逆势单按 scalp 管理、一次全平 [M S06.3][Trends p.254]",
                   f"入场 {entry:.10g}，止损 {stop:.10g}（过冲极值外），目标 {p.pat_target_r:g}R"]
        return _setup(symbol, "CHAN", up, sig, entry, stop, target, 60, reasons, ctx, scale_out=0.0)
    return None


# ---------------------------------------------------------------- 9. opening reversal
def opening_reversal(f, i, symbol, tick, p, ctx):
    bars, atr = f.bars, ctx["atr"]
    d0 = f.day_start[i]
    k = i - d0
    if d0 == 0 or not (2 <= k <= p.or_max_bar):     # within the first 60-90 minutes [Top10 p.9]
        return None
    p0 = f.day_start[d0 - 1]
    prior = bars[p0:d0]
    if not prior:
        return None
    prev_atr = f.atr[d0 - 1]
    day = bars[d0:i + 1]
    sig = bars[i]
    for up in (True, False):                 # up = long = selloff into support reverses up
        ext = min(b.low for b in day) if up else max(b.high for b in day)
        if (sig.low if up else sig.high) != ext and (bars[i - 1].low if up else bars[i - 1].high) != ext:
            continue                          # the reversal starts at the day's extreme
        move = (day[0].open - ext) if up else (ext - day[0].open)
        k_ext = next(j for j in range(d0, i + 1) if (bars[j].low if up else bars[j].high) == ext) - d0 + 1
        if move < p.or_move_atr * prev_atr or move / k_ext < p.or_speed_atr * prev_atr:
            continue                          # a FAST move from the open ... [Top10 p.9]
        magnets = {"前一日低点" if up else "前一日高点": min(b.low for b in prior) if up else max(b.high for b in prior),
                   "前一日收盘": prior[-1].close, "EMA": f.ema[i]}
        hit = [(n, v) for n, v in magnets.items() if abs(ext - v) <= p.or_magnet_atr * prev_atr]
        if not hit or not reversal_bar(sig, up, atr, p):
            continue                          # ... to a magnet (support / resistance), then a reversal [Top10 p.9-10]
        entry = sig.high + tick if up else sig.low - tick
        stop = ext - tick if up else ext + tick
        target = _r_target(entry, stop, up, p.pat_target_r)
        name, val = hit[0]
        reasons = [f"开盘反转：开盘后 {k + 1} 根内快速{'下跌' if up else '上涨'} {move / prev_atr:.1f} ATR 到磁铁"
                   f"{name} {val:.10g}，然后出现反转K [Top10 p.9-10]",
                   "开盘反转常带来接下来几小时甚至全天的波段 [Top10 p.9]",
                   f"入场 {entry:.10g}，止损 {stop:.10g}（当日{'低点' if up else '高点'}外），目标 {p.pat_target_r:g}R"]
        return _setup(symbol, "OR", up, sig, entry, stop, target, 65, reasons, ctx)
    return None


# ---------------------------------------------------------------- 10. moving-average magnet (observe only)
def ma_magnet(f, i, symbol, tick, p, ctx):
    """First touch of the EMA after 20+ gap bars, entered only on a with-trend reversal bar and only with room to the
    trend extreme: the magnet says WHERE to look, the bar is the trigger [M S10.2][TR p.483][Top10 p.10]."""
    bars, atr = f.bars, ctx["atr"]
    n = p.mag_gap_bars
    if i < n + 5:
        return None
    sig = bars[i]
    for up in (True, False):
        gap = all((bars[k].low > f.ema[k]) if up else (bars[k].high < f.ema[k]) for k in range(i - n - 1, i - 1))
        if not gap:                           # 20+ bars without touching the moving average [TR p.483]
            continue
        touch = (min(sig.low, bars[i - 1].low) <= f.ema[i] + 0.1 * atr) if up else                 (max(sig.high, bars[i - 1].high) >= f.ema[i] - 0.1 * atr)
        if not touch or not reversal_bar(sig, up, atr, p):
            continue                          # magnet alone is not an entry: needs the price-action trigger [M S10.2]
        ext = max(b.high for b in bars[i - n - 1:i]) if up else min(b.low for b in bars[i - n - 1:i])
        entry = sig.high + tick if up else sig.low - tick
        pb = min(bars[i - 1].low, sig.low) if up else max(bars[i - 1].high, sig.high)
        stop = pb - tick if up else pb + tick
        risk = abs(entry - stop)
        room = ((ext - entry) if up else (entry - ext)) / risk if risk else 0
        if room < 1.0:
            continue                          # room for the with-trend trade [M S10.2]
        reasons = [f"磁铁（均线）：连续 {n}+ 根K线没有碰均线，这是第一次回到均线 [TR p.483][Top10 p.10]",
                   "磁铁只说明在哪里找机会；入场要等顺势反转K [M S10.2]",
                   f"入场 {entry:.10g}，止损 {stop:.10g}，目标 = 测试趋势极值 {ext:.10g}（{room:.1f}R）[TR p.483]"]
        return _setup(symbol, "MAG", up, sig, entry, stop, ext, 65, reasons, ctx, "trend extreme")
    return None


# ---------------------------------------------------------------- outside strategy: Dual Thrust (observation only)
def dual_thrust(f, i, symbol, tick, p, ctx):
    """Dual Thrust (Michael Chalek), original parameters N=1, K1=K2=0.5 (docs/external_strategies_2026-11-16.md):
    Range = max(HH-LC, HC-LL) of the previous session, buy line = today's open + K1 x Range, sell line = open - K2 x Range.
    Live version: a bar CLOSING beyond a line -> market order at the next bar's open (the close-confirmed variant
    published by 掘金); stop = the opposite line (stop-and-reverse: the opposite signal follows when a bar closes
    beyond it); no target, flat at the session close. Not a Brooks setup, not validated (t = 1.4)."""
    bars = f.bars
    d0 = f.day_start[i]
    if d0 == 0:
        return None
    prior = bars[f.day_start[d0 - 1]:d0]
    if len(prior) < 10:
        return None
    hh, ll = max(b.high for b in prior), min(b.low for b in prior)
    hc = lc = prior[-1].close                       # N = 1: highest / lowest close of one day = that close
    rng = max(hh - lc, hc - ll)
    k1, k2 = p.dt_k1, p.dt_k2
    o = bars[d0].open
    up_line, dn_line = o + k1 * rng, o - k2 * rng
    sig = bars[i]
    for up in (True, False):
        if not ((sig.close > up_line) if up else (sig.close < dn_line)):
            continue
        entry = sig.close                            # estimate: the fill is the next bar's open
        stop = dn_line if up else up_line
        if (entry - stop) * (1 if up else -1) <= 0:
            continue
        target = entry + 50 * (entry - stop)         # no target: held to the close (or the opposite line)
        reasons = [f"Dual Thrust（外部策略，仅观察，未经验证）：前一时段区间 Range = max(最高−收盘, 收盘−最低) = {rng:.10g}",
                   f"今日开盘 {o:.10g}；买入线 = 开盘 + {k1:g}×Range = {up_line:.10g}，卖出线 = 开盘 − {k2:g}×Range = {dn_line:.10g}",
                   f"信号K收盘 {sig.close:.10g} {'站上买入线' if up else '跌破卖出线'} → 下一根K线开盘市价{'买入' if up else '卖出'}",
                   f"止损 = 另一条线 {stop:.10g}（反手：收盘越过它就反向）；不设目标，收盘前平仓",
                   "回测（外部原版，2017–26 MES/MNQ/MGC）：6/8 个时段为正、t 1.4，利润主要来自 MNQ——不是已验证的策略"]
        return _setup(symbol, "DT", up, sig, entry, stop, target, 50, reasons,
                      {**ctx, "no_room_check": True, "exit": "eod", "dt_lines": [round(up_line, 6), round(dn_line, 6)]},
                      "收盘前平仓", order="market", valid_bars=1, scale_out=0.0)
    return None


DETECTORS = {"MTR": mtr, "FF": final_flag, "BO": breakout, "WEDGE": wedge, "CHAN": channel,
             "OR": opening_reversal, "MAG": ma_magnet, "DT": dual_thrust}

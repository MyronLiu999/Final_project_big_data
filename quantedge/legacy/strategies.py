"""Strategy catalogue: every setup kind belongs to exactly one strategy = one entry reason.

Trades are classified by strategy (not by long/short or H1 vs H2), so the stats answer
"how does trading THIS reason work for me" once enough trades exist (e.g. 100).

`validated` = positive expectancy after costs in the multi-year backtest (MONITOR.md). Strategies
that are not validated can still be switched on for observation; the UI marks them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Strategy:
    key: str
    name: str            # shown in the UI
    reason: str          # the entry reason shared by all its setups
    kinds: tuple         # setup kinds produced by monitor/brooks.py
    setups_param: str    # value(s) for Params.setups that switch it on
    validated: bool
    backtest_note: str


STRATEGIES: dict[str, Strategy] = {s.key: s for s in [
    Strategy("TFO", "开盘趋势 Trend from the open",
             "日盘第 1 根K线是大而强的趋势K，顺着它的方向突破就跟随（stop 单），止损在这根K线另一端",
             ("ORB_LONG", "ORB_SHORT"), "ORB", True,
             "MES+MNQ+MGC（第1根 ≥2 ATR，挂单 3 根）：2017-18 +0.21R · 2019 +0.17R · 2020 -0.04R · IB 真实期货 2024-26 +0.20R（435 笔，t 2.5）"),
    Strategy("PB", "顺势回调 With-trend pullback (H1/H2, L1/L2)",
             "清楚的趋势中两段式回调到 EMA，不在高潮之后、不在铁丝网或紧密逆向通道里 [M S04]，强信号K外 1 跳 stop 入场，"
             "止损在回调极值外，目标测试趋势极值（按原书条件，见各条引用）",
             ("H1", "H2", "L1", "L2"), "H1,H2,L1,L2", False,
             "按主文档 S04 加“不在紧密逆向通道里”：2017-18 -0.24R（84 笔）· 2019 -0.33R · 2020 -0.39R · IB 2024-26 -0.34R（99 笔）；加“两腿间趋势线突破”更差（2017-18 -0.44R）——仍为负"),
    Strategy("TR", "区间反转 Trading-range reversal",
             "交易区间日（均线平、反复穿越），强腿冲到边缘后第二次测试出现反转K，信号K外 1 跳 stop 入场，止损测试极值外，目标先到区间中点 [M S08]",
             ("RANGE_LONG", "RANGE_SHORT"), "RANGE", False,
             "按主文档 S08 改为边缘第二次测试后的反转K stop 入场：2017-18 -0.37R（61 笔）· 2019 +0.24R · 2020 +0.16R · IB 2024-26 +0.04R（73 笔，t 0.2）；旧限价摸边版 -0.41R / -0.37R / -0.83R / -0.20R——比旧版好，但设计期仍为负"),
    Strategy("MTR", "主要趋势反转 Major trend reversal",
             "趋势 → 强反向突破（越过均线）→ 回测趋势极值 → 反转K，stop 入场；约 40% 成功率，目标 ≥2R [Top10 p.1-3]",
             ("MTR_LONG", "MTR_SHORT"), "MTR", False, "按主文档 v2.0（加最近阻力检查）：2017-18 只有 9 笔（-0.88R），IB 2024-26 20 笔 +0.03R——反转多发生在前摆动点旁，空间不足，很少出信号"),
    Strategy("FF", "最终旗形 Final flag",
             "趋势后期靠近极值的横向小旗形：顺势突破后失败收回，或直接反向突破旗形（不要求先假突破）[Top10 p.3-4][Rev p.222]",
             ("FF_LONG", "FF_SHORT"), "FF", False, "按主文档 v2.0：2017-18 -0.01R（42 笔）· 2019 -0.47R · 2020 -0.22R · IB 2024-26 -0.03R（70 笔）"),
    Strategy("BO", "突破 + 测量移动 Breakout",
             "交易区间被大趋势K收盘突破，跟进入场，目标 = 区间高度的测量移动 [Top10 p.4, p.8]",
             ("BO_LONG", "BO_SHORT"), "BO", False, "按主文档 v2.0：2017-18 +0.09R（74 笔）· 2019 +0.21R · 2020 -0.48R · IB 2024-26 -0.10R（98 笔）——未证实"),
    Strategy("WEDGE", "楔形 Wedge (three pushes)",
             "三推：顺势楔形旗第一个信号即可；逆势楔形要第二个信号、且不在紧通道里 [Top10 p.5-6][Rev p.180,186]；"
             "信号K实体≥50%（MES回测过滤，非原著硬性阈值）",
             ("WEDGE_LONG", "WEDGE_SHORT"), "WEDGE", False,
             "实体≥50%研究版：MES IB 2024-09-12至2026-11-13，固定1张、2R全平、来回手续费$1.24；"
             "1跳滑点96笔净+$325.96，2跳+$128.46；验证期仍亏损，其他品种未验证。"
             "图表百科版（wedge_encyc：真三推、同一交易日、不逆强趋势、不接 7 根以上微通道、信号K收在极端）"
             "[Encyc p.464,680,1735,1771]：8 块里 7 块比旧版好，-0.144R → +0.053R/笔（82 笔，MES+MNQ+MGC 2017-26）"
             "——不再明显亏钱，但样本小、未证实盈利"),
    Strategy("OR", "开盘反转 Opening reversal",
             "开盘 90 分钟内快速冲到磁铁（前日高低点、前日收盘、均线）后反转 [Top10 p.9-10]",
             ("OR_LONG", "OR_SHORT"), "OR", False, "按主文档 v2.0：2017-18 +0.21R 但只有 28 笔 · 2019 -0.22R · 2020 +0.59R（7 笔）· IB 2024-26 -0.23R（41 笔）"),
    Strategy("CHAN", "通道线失败 Failed channel overshoot（仅观察）",
             "宽通道里突破通道线后收回、出现反转K → 逆势 scalp；紧通道不做 [M S06][Top10 p.6-7]。"
             "主文档：通道本身是过滤器，不是独立信号",
             ("CHAN_LONG", "CHAN_SHORT"), "CHAN", False, "按主文档 v2.0（只在宽通道、scalp）：2017-18 +0.09R（45 笔）· 2019 -0.11R · 2020 -0.20R · IB 2024-26 -0.12R（62 笔）——不稳定，仅观察"),
    Strategy("MAG", "磁铁：均线 20 根缺口K（仅观察）",
             "连续 20+ 根不碰均线后第一次回到均线，出现顺势反转K、到趋势极值有 ≥1R 空间 → 目标测试趋势极值 "
             "[M S10.2][TR p.483]。主文档：磁铁是位置概念，不是独立信号",
             ("MAG_LONG", "MAG_SHORT"), "MAG", False, "按主文档 v2.0（反转K + ≥1R 空间）：2017-18 +0.16R（54 笔）· 2019 +0.06R · 2020 -0.15R · IB 2024-26 -0.00R（84 笔）——约为 0，仅观察"),
    Strategy("DT", "Dual Thrust（外部策略，仅观察）",
             "不是 Brooks 策略：前一时段 Range = max(最高−收盘, 收盘−最低)，开盘 ± 0.5×Range 两条线；K线收盘越过一条线，"
             "下一根开盘市价跟进，止损在另一条线（越过就反手），不设目标、收盘前平仓（原版 N=1, K1=K2=0.5，未调参）",
             ("DT_LONG", "DT_SHORT"), "DT", False,
             "外部原版（2017–20 CFD + IB 2024–26，MES+MNQ+MGC）：6/8 个时段为正、t 1.4；"
             "监控版（收盘确认、下一根开盘入场）：4072 笔 +0.012R/笔、t 0.7，MES −0.016R、MNQ +0.053R、MGC 0.000R——"
             "利润几乎全来自 MNQ，未证实（docs/external_strategies_2026-11-16.md）"),
    Strategy("ZONE", "区间下沿（1小时/4小时，仅观察）",
             "1 小时 / 4 小时图上两个相同高点 + 两个相同低点 = 震荡区间；价格接近下沿就提醒（宽松：不要求过滤条件，"
             "提醒里标出“慢慢跌下来（阴线 ≤ 2/6）”和“低点几乎一样（差 < 7.8%）”是否符合，由你决定）；在两个低点的平均价挂买入限价单；止损 = 区间最低点下方再留 $100，"
             "止盈 = 两个高点的平均，最多持有 20 根大周期K线（你的想法，2026-11-17）",
             ("ZONE_LONG",), "ZONE", False,
             "不加过滤：MES/MNQ/MGC 2017–26 约打平到小亏（30 多个版本都没通过）。两个过滤条件在 2017–20 上找出、"
             "只检验一次：2024–26 MES/MNQ/MGC 24 笔 +0.20R、MYM+M2K 33 笔 +0.21R，合计 t 1.3；"
             "再用从没用过的 2010–16 指数/黄金数据检验：40 笔 -0.20R/笔（不过滤 -0.08R）——检验失败，没有证据能赚钱。宽松模式（现在的提醒）IB 2024–26：MES 每年约 50 次提醒、30 笔，每笔 −$14；MNQ −$51；MGC −$20，"
             "仅观察（docs/equal_levels_2026-11-17.md 第十、十一步）"),
    Strategy("IBS", "IBS波段 IBS swing（持有几天，只限股指）",
             "不是 Brooks 策略、不是日内：当天收在日内波幅底部 20%（IBS = (收−低)/(高−低) < 0.2）14:55 提醒、收盘买入；"
             "持有到某天收在顶部 20%（IBS > 0.8）收盘卖出；不设止损和目标，过夜过周末（Pagonidis 2014，原参数）",
             ("IBS_BUY", "IBS_SELL"), "IBS", True,
             "SPY 1993–2014 / 2015–26 t 4.1 / 3.4（持仓日 +13 bp vs 其他日 ≈ 0），全球 11 个股市 ETF 都成立；"
             "期货 MES+MNQ+MGC t 5.7、8/8 段为正，MYM+M2K t 3.4；每张每笔 MES +$62、MNQ +$158，最大回撤 MES −$1.6k。"
             "只在股指上验证（黄金、原油没有）；R 按 14 天平均日波幅计（docs/edge_search_2026-11-16.md）"),
]}

# Not entry signals (BROOKS_TOP10_MASTER.md G0.2): used as filter / target / location inside the strategies
CONCEPTS = {
    "CHANNEL": "通道：结构过滤器——紧通道只做顺势，宽通道才考虑双向 [M S06][Trends p.252,254]；“通道线失败”策略仅供观察",
    "MEASURED_MOVE": "测量移动：目标（突破的区间高度投射）；不单独发信号 [M S07][TR p.343-347]",
    "MAGNET": "磁铁（前日高低点、当日高低点、前高前低、均线）：位置与空间检查——最近障碍要 ≥1R [M S10][Top10 p.10]；“磁铁：均线”策略仅供观察",
}

KIND_TO_STRATEGY = {k: s.key for s in STRATEGIES.values() for k in s.kinds}


def strategy_of(kind: str) -> str:
    if kind.startswith("TEST"):
        return "TEST"
    return KIND_TO_STRATEGY.get(kind, "OTHER")


def name_of(key: str) -> str:
    if key == "TEST":
        return "🧪 测试提醒（不是交易信号）"
    if key == "IBS":
        return "📈 IBS波段 IBS swing（收在低位买、收在高位卖，持有几天）"
    s = STRATEGIES.get(key)
    return s.name if s else key


def setups_for(keys) -> str:
    """Strategy keys -> the Params.setups string."""
    return ",".join(STRATEGIES[k].setups_param for k in keys if k in STRATEGIES)


def keys_from_setups(setups) -> list[str]:
    """Params.setups (tuple or comma string) -> strategy keys that are switched on."""
    items = setups.split(",") if isinstance(setups, str) else list(setups)
    items = {x.strip() for x in items}
    return [s.key for s in STRATEGIES.values()
            if items & set(s.setups_param.split(",")) or items & set(s.kinds)]

# Night session (Globex open -> day open) backtest, research/night_session.py, 2026-11-15:
# R/trade on IB futures 2024-26 (trades) and on OANDA CFD 2017-20. No strategy is validated at night.
NIGHT_NOTE = {
    "TFO": "夜盘回测：IB 2024-26 +0.09R（293 笔，后半段 -0.01R）· CFD 2017-20 -0.14R——未验证",
    "PB": "夜盘回测：IB -0.13R（216 笔）· CFD -0.37R——为负",
    "TR": "夜盘回测：IB -0.08R（194 笔）· CFD -0.43R——为负",
    "MTR": "夜盘回测：IB +0.41R 但只有 29 笔 · CFD -0.64R——未验证",
    "FF": "夜盘回测：IB -0.16R（297 笔）· CFD -0.01R——为负",
    "BO": "夜盘回测：IB +0.06R（241 笔）· CFD -0.21R——未验证",
    "WEDGE": "夜盘回测：IB -0.40R（77 笔）· CFD -0.52R——为负",
    "OR": "夜盘回测：IB +1.43R 但只有 18 笔 · CFD -0.70R——未验证",
    "CHAN": "夜盘回测：IB -0.22R（110 笔）· CFD -0.13R——为负",
    "MAG": "夜盘回测：IB +0.12R（137 笔）· CFD -0.69R——未验证",
}

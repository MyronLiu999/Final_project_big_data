# 01 · 数据源核查（Phase 0，2026-11-26）

> 标记说明：**[V]** = 在官方页面上直接核实；**[S]** = 通过限定官方域名的搜索结果核实，使用前需在原页面再次确认；**[U]** = 未核实，不得当作事实使用。
> 新版 IB 文档（interactivebrokers.com/docs/tws-api/...）对自动抓取返回 403，因此 IB 部分使用官方旧版文档 interactivebrokers.github.io/tws-api（已标记 deprecated，但限制条款一致）。

## 0. 本地已有数据（优先复用，不重复下载）

位置：`D:\Uchicago Courses\Trading\TraingReviewAgent\data\history\`。质量检查脚本：[scripts/phase0_data_profile.py](../../scripts/phase0_data_profile.py)。

| 文件 | 来源 | 周期 | 范围 | 行数 | 性质 |
|---|---|---|---|---|---|
| `MES_ib_5m.csv` | IBKR（用户账户下载） | 5m | 2024-09-12 → 2026-11-13 | 153,252 | **真实 CME 期货**，按换月日拼接（expiry − 8 天），不复权 |
| `MNQ_ib_5m.csv` | IBKR | 5m | 2024-09-12 → 2026-11-13 | 153,252 | 同上 |
| `MGC_ib_5m.csv` | IBKR | 5m | 2024-09-24 → 2026-11-13 | 151,422 | 同上（金属换月 expiry − 33 天） |
| `NQ/SI/HG/CL/MCL/MYM/M2K/ZC/ZN/6E_ib_5m.csv` | IBKR | 5m | 约 2024-09/10 → 2026-11 | 约 14.6–15.4 万/个 | 第二阶段扩展用 |
| `*_oanda2010-2016_5m.csv`、`*_oanda2017-2020_5m.csv` | OANDA CFD | 5m | 2010-01 → 2020-05 | MES 代理约 69 万 | **CFD 代理，不是 CME 期货** |
| `oanda_raw/{SPX500,NAS100,US2000,XAU,WTICO}_USD/YYYY-MM.csv` | OANDA CFD | 1m | 2010-01 → 2020-05（每个品种 125 个月） | 701 MB | CFD 代理，适合用作**可扩展性测试**的真实数据 |
| `*_yahoo_5m.csv` | Yahoo | 5m | 2026-09 → 2026-11 | 约 1.6 万 | 延迟数据，仅用于测试 |

### 质量检查结果（MES / MNQ / MGC IB 5m，只读运行）

| 检查项 | MES | MNQ | MGC |
|---|---|---|---|
| 重复时间戳 | 0 | 0 | 0 |
| 非单调时间 | 0 | 0 | 0 |
| OHLC 关系错误 | 0 | 0 | 0 |
| 负成交量 / 零成交量 | 0 / 133 | 0 / 131 | 0 / 166 |
| 交易时段内的短缺口（5–60 分钟） | 0 | 0 | 0 |
| 大于 5 分钟的缺口（日内停盘与周末） | 568 | 568 | 560 |
| 5 分钟涨跌幅绝对值 > 2% | 7 | 10 | 2 |

最大的几次 5 分钟波动出现在 2025-04-06 17:00 CT（关税新闻后周日开盘）和 2026-03-23 06:05，这些是真实行情，不是数据错误。

**已发现的问题（Phase 1 必须解决）：**

1. **没有 `contract_symbol` 列**：拼接后的序列丢失了每根 K 线所属的合约，换月时点只能按 `ib_history.py` 的规则（expiry − roll_days）重新推算。这违反了需求 §10（保留原始合约、记录实际换月时间）。解决办法：按合约重新拉取，存入 Bronze 层（IB 只保留到期后约 2 年的数据，现有区间仍可获取）。
2. **时间戳是芝加哥本地时间，且不带时区**（`to_chicago()`）：需要转换为 UTC，并验证夏令时切换日（3 月、11 月）的处理。
3. **换月价差未标记**：不复权拼接在换月处会产生价格跳空（MES 通常 0.3–1%，低于上面 2% 的阈值）。如果不标记，会被误识别为突破或 FVG，必须生成 `roll_calendar` 表，并在特征计算中屏蔽跨换月窗口。
4. **只有 5m，没有 1m**：需求要求优先保存 1m 原始 K 线。IB 可以下载约 2 年的 1m 数据（MES 约 70 万行）。

## 1. Interactive Brokers TWS API（第一优先级，已有账户和 IB Gateway）

| 项目 | 事实 | 标记 |
|---|---|---|
| 历史请求限速（bar ≤ 30 秒） | 15 秒内发出相同请求；2 秒内对同一 Contract / Exchange / Tick Type 发出 6 个或更多请求；任意 10 分钟内超过 60 个请求，以上任一情况都算违规 | [V] historical_limitations |
| 已到期期货 | 到期日起超过 2 年的数据不可获取；查询时需要设置 `includeExpired=True` | [V] |
| 每种 bar size 的最大 duration | 文档有 Step Sizes 表，并建议“一次只请求几千根”；1m/5m 的确切上限未提取到。现有代码使用 `durationStr="1 M"` + 5 mins，实际运行正常 | [U] |
| reqHistoricalTicks | 每个请求最多 1000 条，不能跨交易时段 | [V] |
| reqRealTimeBars | 只有 5 秒 bar；每 10 分钟最多 60 个新请求，并占用 market data line | [V] |
| market data lines | 默认 100 条 | [V] |
| 订阅费 | 实时和历史数据都需要按用户名付费订阅，按整月收取。“US Securities Snapshot and Futures Value Bundle”约 USD 10/月，佣金满 USD 30 时免收，包含 CME/CBOT/COMEX/NYMEX 的 L1 行情 | [S]，可能过时 |
| 用途 | MVP 的**主数据源**：按合约下载 1m/5m 历史 → Bronze。现场演示时可选接入实时 5s bar | — |
| 许可 | 行情仅供个人使用，**不得再分发**。课程演示可以展示聚合结果；不要把原始 IB 数据提交到 GitHub | 一般性条款，需按用户协议确认 |

## 2. Databento（第二优先级，付费；未经授权不得下载）

| 项目 | 事实 | 标记 |
|---|---|---|
| Schema | MBO、MBP-10、MBP-1、TBBO、BBO、Trades、OHLCV-1s/1m/1h/1d、Definition、Statistics、Status、Imbalance | [V] |
| GLBX.MDP3 起始时间 | 2010-06-06。2017-05 之前来自 FIX/FAST（最细只有 MBP-10）；2017-05 起有完整 MBO | [S] |
| 计价 | 历史数据按未压缩二进制大小计费（$/GB）；新用户有 **$125 免费额度**，6 个月内有效；实时 CME 数据需订阅（2025-04 公布 Standard $179/月，当前价格 [U]） | [S] |
| 下载前估价 | `client.metadata.get_cost(dataset, start, end, symbols, schema, stype_in)` 返回美元金额；start/end 对齐到 10 分钟边界时估价最准确 | [V] |
| 符号 | 母符号 `MES.FUT`；连续合约 `MES.c.0`（日历）/ `MES.n.0`（持仓量）/ `MES.v.0`（成交量）。**连续合约价格不复权** | [V] |
| 许可 | 非展示与再分发条款 [U] | — |
| 本项目用途 | (a) 用 `ohlcv-1m` + `definition` 补足 2010–2024 的真实 MES/MNQ/MGC 期货 1m 数据，替代 CFD 代理；(b) 第二阶段用 `trades`/`mbp-1` 计算订单流（CVD、OBI） | — |
| **执行流程** | 1. `get_cost` 估价 → 2. 写入成本报告 → 3. 下载最小样本（如 MES 1 天 ohlcv-1m）→ 4. **等待用户书面授权** → 5. 再下载全量（尽量控制在 $125 免费额度内） | 需求 §5.2 |

## 3. CME DataMine 与合约规格

| 项目 | 事实 | 标记 |
|---|---|---|
| DataMine 覆盖 | Time & Sales 与 EOD 从 1982 年起；BBO 从 1999 年起；Market Depth 从 2005 年起；门户与 API 自助下载 | [S] |
| 价格 / 学术折扣 | 未公开，需联系 CMEDataSales | [U] |
| MES | 乘数 $5 × S&P 500，tick 0.25 = $1.25，季月 H/M/U/Z | [S] |
| MNQ | $2 × NDX，tick 0.25 = $0.50，季月 H/M/U/Z | [S] |
| MGC | 10 oz，tick 0.10 = $1.00；上市月份 [U]（现有代码用 G/J/M/Q/V/Z） | [S]/[U] |
| GC | 100 oz | [S] |
| ES / NQ | 现有代码分别为 $50 / $20，本次未在 CME 页面核实 | [U] |
| 本项目用途 | MVP 不购买 DataMine。合约规格写入 [configs/instruments.yaml](../../configs/instruments.yaml)，每项都标注了核实状态 | — |

## 4. FRED / ALFRED（宏观数据，免费）

- 需要 API key（存入环境变量 `FRED_API_KEY`）[V]；官方未公布具体限流数值 [U]，请求时应自我节流。
- `realtime_start` / `realtime_end` 可以返回指定日期当时已知的数据版本（ALFRED）[V]，用来避免数据修订带来的 look-ahead bias。
- 条款 [V]：应用中必须显示 “This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.”；带版权声明的第三方序列只能个人使用。
- **MVP 不包含宏观特征**。第二阶段先接入 CPI/NFP/FOMC 的**公布时间**，用于风险过滤，不使用一致预期数据。

## 5. CFTC COT（免费）

- 持仓截至周二收盘，一般在周五 15:30 ET 发布 [V]。**availability_time = 发布时间**，不能使用持仓日期。
- 报告类型：TFF 覆盖 ES/NQ（股指），Disaggregated 覆盖 GC/SI/HG/CL [V]。
- 历史数据：Legacy 从 1986 年起，TFF/Disaggregated 从 2006-06-13 起，年度压缩包；Public Reporting API 少量使用无需 token [V]。
- **MVP 不包含**，属于第三阶段的中长期特征。

## 6. Binance 公共数据（免费，仅用于压力测试）

- 现货、U 本位和币本位合约的 klines（1s–1mo）、aggTrades、trades，按日和按月打包，附 CHECKSUM [V]。
- **许可：数据集采用 CC BY-NC-SA 4.0，仅限非商业用途**（学术研究和个人回测可以），禁止商业产品和转售 [V]。
- 用途：Kafka 吞吐和 Spark tick 聚合的可扩展性实验。**其结果不能作为 CME 策略有效的证据**。

## 7. MVP 实际需要的数据（结论）

| 需求 | 数据 | 来源 | 成本 |
|---|---|---|---|
| 主回测与 Batch 层 | MES 1m（逐合约），约 2024-09 → 2026-11 | IB（已有账户） | $0（已订阅） |
| 立即可用的起步数据 | MES 5m 拼接 CSV（已有） | 本地 | $0 |
| 回放 / Speed 层 | 同一份 MES 数据，按时间回放 | 本地 | $0 |
| 可扩展性实验（真实数据） | OANDA 1m CFD 2010–2020，5 个品种，701 MB | 本地 | $0（标注为 CFD 代理） |
| 可扩展性实验（高吞吐） | Binance BTCUSDT aggTrades 若干月 | 免费 | $0（非商业） |
| 可选：更长的真实期货历史 | MES/MNQ/MGC ohlcv-1m 2010–2024 | Databento | **先估价，需授权** |

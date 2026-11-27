# 03 · MVP 实施计划、任务依赖、测试与验收

## 1. MVP 范围（对应需求 §36）

| 维度 | MVP 选择 | 理由 |
|---|---|---|
| 资产 | **MES**（MNQ、MGC 只是改配置，作为第二步） | 已有真实 IB 数据，流动性最好 |
| 主周期 | 5m（由 1m 聚合；在 1m 拿到之前先用已有的 5m 起步） | 与已有研究一致 |
| 数据集 | IB MES 2024-09 → 2026-11（真实期货） | 可追溯，费用 $0 |
| Regime 分类器 | 规则驱动的二维分类：trend ∈ {bull, bear, range, transition}，vol ∈ {low, normal, high} | 可解释，阈值可配置，不宣称最优 |
| 基准策略 | **Plain ORB**：第 1 根 RTH 5m bar 的高/低点外 1 tick 挂 stop 单，止损在另一端，收盘平仓，没有任何过滤 | 经典且简单，能直接检验 Brooks 过滤条件是否增加价值 |
| Price Action 策略 | **Brooks H2/L2 顺势回调**（复用 `brooks.py` 中的 `_brooks_pullback`） | 需求 Phase 2 指定的顺势回调。已有研究显示它扣成本后为负期望，**会如实报告** |
| 加分项（时间允许） | Brooks TFO（带过滤的 ORB，已有研究显示小幅正期望）、ICT Liquidity Sweep + MSS | 体现 §16“复杂策略 vs 基准” |
| 回测 | 事件驱动，下一根 bar 成交，同一根 bar 同时触及止损和止盈时算亏损，成本参数可配置 | 复用 `engine.py` 的成交模型 |
| Batch | J1–J4 | — |
| Speed | 回放生产者 + S1 | — |
| Serving | HBase 9 张表中的 MVP 子集：`strategy_perf`、`regime_perf`、`bars_5m`、`latest_state`、`latest_signals`、`signal_history`、`speed_perf_delta`、`batch_metadata` | — |
| Web | Streamlit：Chart、Strategy Dashboard、Regime 表现、Signal Center、System Monitor | 需求允许第一阶段用 Streamlit |
| 实验 | 可扩展性 ×1、故障恢复 ×1、Batch/Speed 一致性 ×1 | §36 硬性要求 |

**明确不做**：ML、订单流、新闻、宏观、自动交易、实盘账户连接、付费数据下载（需授权）。

## 2. 可复用 vs 新建

| 模块 | 现有资产（TraingReviewAgent，路径见报告） | 处理方式 |
|---|---|---|
| Bar 模型、EMA、摆动点、H/L 计数 | `market/ohlc.py`（168 行） | **移植**到 `quantedge/core/bars.py`、`features.py`，增加 UTC 和 contract 字段 |
| Brooks 检测器 | `monitor/brooks.py`（1,009 行）、`patterns.py`（588 行） | **移植并包装**为策略插件接口（§17），保持规则不变，记录 `strategy_version` |
| 执行和成交模型 | `monitor/engine.py`（287 行，保守成交，部分平仓，移动到保本） | **移植**，把 `Instrument` 硬编码改为读取 `configs/instruments.yaml` |
| 回测统计 | `monitor/backtest.py`（76 行） | 扩展为完整指标集（§19）和可合并统计量 |
| Walk-forward | `research/walk_forward.py`（277 行） | Phase 6 参考 |
| IB 下载 | `monitor/ib_history.py`（209 行，限速、断点续传、includeExpired） | **改造**为 `DataProvider`：按合约写 Bronze，保留 `contract_symbol`，新增 1m |
| 合约规格 | `monitor/instruments.py` | 迁移到 YAML 并补充核实状态 |
| 实时数据源 | `monitor/live.py`、`feeds.py`（IB / Yahoo / 回放） | 参考；新的 Speed 层改为走 Kafka |
| Brooks 规则文档 | `TradingAIKnowledgeBase/BROOKS_TOP10_MASTER.md`（带书页引用）、BrooksCanonicalKB | 作为策略规则文档的**理论来源**引用，不复制原书内容 |
| 研究结论 | `MONITOR.md`、`docs/research_round_*.md` | 作为先验研究记录引用；MVP 在新的管道中**独立复现**，再对比结果 |
| 课程代码 | W4 `write_to_hbase.hql`、W5 `sparksql.scala`、W6 web app（Node + HBase REST + MSK IAM）、W8 kappa/lakehouse pom | 版本、IAM 连接、HBase REST 访问模式 |
| **需要新建** | Bronze/Silver/Gold 管道、roll calendar、Spark 作业 J1–J4、S1、Kafka 回放生产者、HBase schema、FastAPI、Streamlit、一致性与故障实验、可合并统计 | — |

> 学术诚信：课程允许使用 AI（lecture 06a：“Feel free to make use of our existing app and AI”），但请在 Canvas/Ed 上确认 Final Project 的具体 AI 政策和提交要求（阻塞项 B4）。

## 3. 任务清单与依赖

```mermaid
flowchart TD
  T0[T0 仓库骨架+配置+CI 测试框架] --> T1[T1 core: Bar/Instrument/时间工具]
  T1 --> T2[T2 CSV/IB DataProvider → Bronze]
  T2 --> T3[T3 J1 normalize + roll_calendar + DQ 报告]
  T1 --> T4[T4 core: 特征 EMA/ATR/ER/ADX/VWAP]
  T4 --> T5[T5 core: regime 规则]
  T4 --> T6[T6 core: 策略插件接口 + ORB + H2/L2 移植]
  T6 --> T7[T7 core: 执行模拟器 + 成本 + 指标]
  T3 --> T8[T8 J2 Spark 特征/regime]
  T5 --> T8
  T7 --> T9[T9 J3 Spark 分布式回测 + 切分 + stats]
  T8 --> T9
  T9 --> T10[T10 J4 HBase batch 视图 + 版本切换]
  T3 --> T11[T11 回放生产者 → Kafka + 故障注入]
  T7 --> T12[T12 S1 Streaming → HBase speed 视图]
  T11 --> T12
  T10 --> T13[T13 FastAPI 合并视图]
  T12 --> T13
  T13 --> T14[T14 Streamlit 前端]
  T9 --> E1[E1 可扩展性实验]
  T12 --> E2[E2 故障恢复实验]
  T12 --> E3[E3 Batch/Speed 一致性实验]
  T10 --> E3
  E1 & E2 & E3 & T14 --> T15[T15 文档/截图/报告]
```

| ID | 任务 | 测试方法 | 验收标准 |
|---|---|---|---|
| T0 | 仓库骨架、`pyproject.toml`、pytest、`configs/`、`.env.example` | `pytest -q` 可以运行 | 没有密钥；目录结构符合 §32（只建用得到的目录） |
| T1 | `Bar`、`Instrument`（读 YAML）、UTC 与 CME 交易日函数 | 单测：DST 切换日（2025-03-09、2025-11-02）、17:00 CT 跨日归属 | 所有时间都是 tz-aware UTC |
| T2 | `DataProvider` 接口；`CsvFileProvider`（导入已有 CSV）、`IbkrProvider`（逐合约 1m） | 单测：manifest 和 sha256；集成测试：IB 小样本（1 个合约 1 天） | Bronze 文件不可变；同一文件重复导入不会产生重复数据 |
| T3 | J1：UTC、去重、OHLC 校验、缺口检测、roll calendar、DQ 报告 | 在构造数据中注入重复、缺口、错误 OHLC 和换月跳空，检查能否检测出来 | 能识别缺失和重复数据（Phase 1 验收）；DQ 报告写入 `docs/reports/` |
| T4 | 特征 | 用手算小样本核对 EMA/ATR/VWAP；**前视测试**：截断未来数据后，过去的特征值不变 | 误差 < 1e-9；前视测试通过 |
| T5 | regime 规则 | 构造上涨、下跌、震荡、高波动样本做断言 | 阈值来自配置；输出包含 `unknown` |
| T6 | 策略接口、ORB、H2/L2 | 正例、反例和边界用例（各 ≥3 个），确认时间断言（信号不早于 `bar_end`） | 与旧版 `brooks.py` 在同一份 CSV 上信号逐条一致（回归测试），差异要列明原因 |
| T7 | 执行模拟器与指标 | 人工构造 5 笔已知结果的交易，核对 PnL、手续费、R、MAE/MFE、最大回撤 | PnL 可以人工复核（Phase 2 验收） |
| T8 | J2 | Spark local 与纯 Python 结果对比 | 差异为 0 |
| T9 | J3：按日分发、60/20/20 时间切分、stats | Spark 与单机 `core` 的交易列表完全一致 | 每个结果都附数据版本、样本区间、成本假设和 git commit |
| T10 | J4：HBase batch 视图与原子切换 | 写入后读回；切换过程中 API 不会读到半成品 | `batch_metadata:active` 只在校验通过后改变 |
| T11 | 回放生产者：速度 1/10/100x、暂停、单步；注入重复、乱序、延迟、缺失 | 消费端统计与注入数量对账 | 回放只发送 `≤ 当前回放时钟` 的数据 |
| T12 | S1：去重、watermark、5m 聚合、策略状态、幂等写 HBase | 杀掉作业后重启，检查 checkpoint 恢复 | 同一事件不会重复统计（Phase 4 验收） |
| T13 | FastAPI | pytest + httpx，用 HBase mock 和真实集群各跑一次 | 数据过期时返回明确的 `stale` 状态 |
| T14 | Streamlit | 手动检查加截图；检查所有数值都来自 API | 页面上没有硬编码的数字 |
| E1 | 可扩展性：10k/100k/1M/1,300 万 bar（OANDA 1m）× 单机 Python vs Spark；CSV vs Parquet；HBase get vs 全量扫描 | 记录耗时、P50/P95/P99 | 如实报告，包括小数据量下 Spark 更慢的情况 |
| E2 | 故障恢复：S1 运行中途被 kill，期间生产者继续发送；HBase 短暂不可用 | 重启后与无故障运行的结果对账 | 不丢失、不重复，或明确列出差异 |
| E3 | 一致性：同一时段的 Batch 与回放 Streaming 结果对比 | C1 作业比较 bar、特征、信号的数量、时间和方向 | 每处不一致都有原因记录 |

**里程碑（具体日期需对照 Final Project 截止日确定，阻塞项 B5）：**
M1 = T0–T3（数据管道）· M2 = T4–T7（策略与回测，可在本地完成）· M3 = T8–T10（Batch 层）· M4 = T11–T12（Speed 层）· M5 = T13–T14 + E1–E3 + 文档。
如果时间紧，优先级为 M1 → M2 → M3 → M4 → M5 的最小前端。前端用 Streamlit，不做 React。

## 4. 风险与阻塞项

| ID | 类型 | 内容 | 缓解措施 |
|---|---|---|---|
| B1 | 阻塞 | 集群上 PySpark 的 Python 版本以及 pandas/pyarrow 是否可用 | 登录集群执行 `python3 -c "import pandas, pyarrow"`。不可用时打包 conda env（`--archives`），或改为 `mapPartitions` 纯 Python 方案 |
| B2 | 阻塞 | MSK topic 创建权限，以及前缀和配额规定 | 向老师确认；参考 W5 的 `kafka.client.properties` |
| B3 | 阻塞 | IB Gateway 必须在本机登录才能下载 1m 数据；行情订阅是否覆盖 CME 历史数据 | 先用已有的 5m CSV 完成 M1/M2，1m 下载与之并行 |
| B4 | 政策 | Final Project 的 AI 使用政策和提交格式 | 查看 Canvas，或在 Ed 上询问 |
| B5 | 进度 | 截止日期未知；今天是 2026-11-26，学期即将结束 | 尽快确认，必要时进一步压缩范围 |
| R1 | 统计 | MES 两年数据中 ORB 每品种只有约 200 笔交易，t 值 < 2，证据不足 | 报告中标记“证据不足”；可选用 Databento 补 2010–2024 数据（需授权） |
| R2 | 数据 | 现有 CSV 没有合约字段，换月跳空可能被误识别为信号 | T2/T3 逐合约重新下载并生成 roll calendar；换月窗口内屏蔽信号 |
| R3 | 数据 | OANDA 是 CFD，不是 CME 期货 | 只用于可扩展性实验，并始终标注为代理数据 |
| R4 | 一致性 | Python 策略在 Streaming 的有状态处理中实现较复杂 | 先用 `foreachBatch` + 从 HBase 读取最近 N 根 bar 重新计算（简单、幂等），之后再优化为 `applyInPandasWithState` |
| R5 | 成本 | 误用 AWS 资源产生费用 | 只使用课程集群；新资源必须经过授权 |
| R6 | 安全 | TraingReviewAgent 的 `.env.example` 工作区中有真实 OpenAI key（**未提交**，git 历史中也没有） | 用户自行移到 `.env` 并轮换该 key；QuantEdge 仓库的 `.gitignore` 已排除 `.env` |
| R7 | 许可 | IB 数据和 Binance 数据（CC BY-NC-SA）不得再分发 | 原始数据不提交到 Git，`data/` 已加入 gitignore |

## 附录 A：数据模型字段

按需求 §9 实现，MVP 期间的调整如下：
- `MarketBar`：采用 §9.2 的全部字段，另加 `root`、`session_date`、`is_roll_window`、`replay_ts`。
- `StrategySignal`：采用 §9.5 的全部字段。`feature_snapshot` 存为 JSON 字符串。`signal_status` 的取值为 Forming / Confirmed / Active / Invalidated / Expired / Closed。
- `BacktestTrade`：采用 §9.6 的全部字段，另加 `split`、`trend_regime`、`vol_regime`、`session_bucket`，用于归因分析。
- `BacktestRun`：采用 §9.7 的全部字段。`performance_metrics` 存为 JSON。`git_commit` 和 `dataset_version` 为必填，否则拒绝写入。
- `MarketFeature`：Gold 层使用**宽表**（每个特征一列，加 `feature_version`、`availability_ts`），比 §9.4 的长表更适合 Spark 和 Parquet。如果 API 需要长表，再由宽表转换。
- `TradeTick`：MVP 不实现，等到 Phase 7 订单流阶段。

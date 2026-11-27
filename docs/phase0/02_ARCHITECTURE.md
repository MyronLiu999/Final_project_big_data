# 02 · QuantEdge Lambda 架构设计（MPCS 53014，Phase 0）

## 1. 技术版本（对齐课程集群，不默认使用最新版）

| 组件 | 版本 | 依据 |
|---|---|---|
| Spark | **3.5.8** | 课程 `lambda_alternatives/*/pom.xml` |
| Scala | **2.12.18** | 同上 |
| Hadoop client | 3.3.4 | 同上 |
| Kafka 连接器 | `spark-sql-kafka-0-10_2.12:3.5.8` + `aws-msk-iam-auth:2.4.0` | 同上（MSK 使用 IAM SASL，端口 9098） |
| Hive | 集群自带（beeline） | lecture 03 |
| HBase | 集群自带；Web 层通过 **HBase REST** 只读访问 | W6 weather-delays `hbase.js` |
| 集群 | `hadoop@ec2-18-222-123-32.us-east-2.compute.amazonaws.com`（lecture 07 新集群），区域 us-east-2 | lecture 07 |
| 本地 | Windows 11，Python 3.14，OpenJDK 17，Maven 3.6.1，Docker 28.5，WSL2 Ubuntu | 本机检测 |
| **待确认** | 集群 Python 版本、pandas/pyarrow 是否可用（决定 PySpark `applyInPandas` 方案是否可行）、HBase 版本 | **阻塞项 B1** |

所有共享资源都以 **`mengyuan1_`** 为前缀（HDFS 路径、Hive 表、HBase 表、Kafka topic）。这是课程的强制要求。

## 2. 总体数据流

```mermaid
flowchart LR
  subgraph Sources
    IB[IB Gateway<br/>历史 1m/5m 逐合约]
    CSV[本地已有 IB CSV]
    DBN[Databento<br/>可选·需授权]
  end
  subgraph Ingestion["Ingestion (Python, DataProvider 接口)"]
    DP[providers/ibkr.py<br/>providers/csv_file.py]
    BR[Bronze writer<br/>原始文件+sha256+manifest]
    RP[Replay Producer<br/>1x/10x/100x, 故障注入]
  end
  subgraph Batch["Batch Layer (HDFS/S3 + Hive + Spark)"]
    B[(Bronze<br/>raw, immutable)]
    S[(Silver<br/>UTC 1m bars, 去重, contract_symbol, roll_calendar)]
    G[(Gold<br/>5m bars, features, regimes, signals, trades, stats)]
    J1[job1 normalize]
    J2[job2 aggregate+features+regime]
    J3[job3 backtest+stats]
  end
  subgraph Speed["Speed Layer (Kafka + Spark Structured Streaming)"]
    K1[[mengyuan1.market.raw.bars]]
    SS[stream job:<br/>dedup→5m window→features→signals]
    K2[[mengyuan1.strategy.signals]]
  end
  subgraph Serving["Serving Layer (HBase)"]
    HB1[(batch views<br/>strategy_perf / regime_perf / bars_5m)]
    HB2[(speed views<br/>latest_state / latest_signals / speed_perf_delta)]
    HB3[(batch_metadata<br/>active version, cutoff, offsets)]
  end
  API[FastAPI<br/>merge batch+speed by cutoff]
  WEB[Web App<br/>Streamlit MVP → React]

  IB-->DP; CSV-->DP; DBN-.->DP
  DP-->BR-->B
  B-->J1-->S-->J2-->G-->J3-->G
  G-->HB1
  S-->RP-->K1-->SS-->HB2
  SS-->K2
  J3-->HB3
  HB1-->API; HB2-->API; HB3-->API
  API-->WEB
```

## 3. 关键设计决策（含替代方案）

### D1. 策略核心用 Python 编写，在 Batch 和 Speed 两层共用（需求 §17）
- **选择**：纯 Python 包 `quantedge/core`（不依赖 Spark 和 I/O），包含 bar 模型、特征、regime、策略插件、执行模拟器。Batch 层用 PySpark 的 `groupBy(instrument, session_date).applyInPandas(...)` 调用；Speed 层在 Structured Streaming 中用 `applyInPandasWithState`（Spark ≥3.4 支持），或 `foreachBatch` 加 HBase 状态调用同一份代码。
- **理由**：现有 Brooks 检测器（`monitor/brooks.py`、`patterns.py`、`engine.py`，约 2,000 行）都是 Python，并且已经是“回测与实盘同一份代码”的设计。用 Scala 重写会造成 Batch 与 Speed 规则不一致的风险。
- **替代方案**：(a) 全部用 Scala Spark，与课程示例最一致，但需要重写策略；(b) 混合方案：Scala 负责清洗和聚合（课程风格），Python 负责策略。**推荐 (b)：J1/J2 的 SQL 部分用 Spark SQL/Hive（语言无关），策略部分用 PySpark。**
- **风险**：集群缺少 pandas/pyarrow（B1）。兜底：在 driver 上用本地 Python 跑回测，Spark 只做分发（`mapPartitions` 加 cloudpickle），或打包 conda env（`--archives`）。

### D2. 分布式回测的正确分区（需求 §18.2）
- MVP 的策略都是**日内策略，收盘强制平仓，每个策略同时最多一个仓位**，所以不同交易日之间没有持仓或资金的路径依赖。这样**（instrument, strategy_version, param_set, session_date）可以作为独立的任务单元**。
- 但特征有回看窗口（EMA、ATR、前日高低点）。因此先在 J2 中按 instrument 做**有序窗口计算**（`Window.partitionBy(instrument).orderBy(ts)`），把特征物化到 Gold 层，然后 J3 再按日分发。
- 账户层面的风险规则（连续亏损限制、日亏损限额）属于跨日路径依赖，在 J3 之后按 instrument × strategy **顺序回放**，不能并行拆分。
- 参数网格（Phase 6）：`crossJoin(param_grid)` 后按 (param_set, session_date) 分发，可以线性扩展。

### D3. Batch / Speed 分离视图，用 cutoff 合并（需求 §25；与 HW 8-2 的分析一致）
- 不让两层写同一张 HBase 表或同一个计数器。
- Batch 视图保存**可合并统计量**：`n_trades, n_wins, sum_r, sum_r2, sum_win_r, sum_loss_r, gross_profit, gross_loss, max_dd`（最大回撤在 batch 内单独计算，合并时标记为“仅 batch 部分”）。
- Speed 视图只累加 `event_time > batch.event_time_cutoff` 的已平仓交易。按确定性的 `trade_id` 写行（**不使用 HBase increment**），API 读取时对 speed 行求和，因此消息重试不会导致重复计数。
- API 合并：`total = batch(active_version) ⊕ Σ speed_rows(trade.exit_time > cutoff)`，胜率等比率**从合并后的计数重新计算**，不对两个比率取平均。
- 版本切换：J3 写入 `strategy_perf` 时 row key 带 `batch_version`；校验（行数、覆盖范围、重复数）通过后，单行 `put` 更新 `batch_metadata:active`，实现原子切换。旧 speed 行由 `exit_time <= new_cutoff` 规则在读取时自动过滤，之后再异步清理。
- 迟到数据：event_time ≤ 当前 cutoff 的迟到 bar 只进入 Bronze/Silver，在下一次 batch 中重算；Speed 层通过 watermark 丢弃并计数（`late_dropped`），在 System Monitor 页面中显示。

### D4. 幂等与去重
- `event_id = sha1(source|contract_symbol|timeframe|bar_start_utc)`，确定且稳定。回放、重启和重复注入都会生成同一个 id。
- Streaming 层：`withWatermark("bar_start", "10 minutes").dropDuplicates(["event_id"])`（Spark 3.5 支持 `dropDuplicatesWithinWatermark`）。
- HBase 写入：row key 确定，并采用覆盖写（put 是幂等的）。`signal_id = sha1(strategy_version|contract|signal_bar_start|direction)`。
- 不假设“Kafka + checkpoint 能保证 exactly-once 写入 HBase”。`foreachBatch` 可能重放同一个 batchId，正确性依靠幂等写入。

### D5. 时间语义
- 内部统一使用 UTC。Silver 层同时保存 `bar_start_utc`、`exchange_tz`、`session_date`（CME 交易日：17:00 CT 开盘的那一天算下一交易日）。
- 字段：`exchange_ts`（事件时间）、`ingest_ts`、`replay_ts`、`process_ts`、`confirmation_ts`（信号 K 线收盘时间 = `bar_end`）。
- 信号只能在 `bar_end` 之后使用；成交默认在下一根 bar（与现有 `engine.py` 的保守成交模型一致）。

### D6. 为什么用这些组件（课程要回答的 10 个问题）
详见 [00_PHASE0_REPORT.md §7](00_PHASE0_REPORT.md#7-课程必须回答的-10-个架构问题)。

## 4. 数据湖分层（HDFS `/tmp/mengyuan1/quantedge/` 或 S3）

| 层 | 路径与分区 | 格式 | 内容 |
|---|---|---|---|
| Bronze | `bronze/source=ibkr/root=MES/contract=MESZ5/ingest_date=YYYY-MM-DD/` | 原始 CSV/JSON + `manifest.json`（sha256、下载时间、请求参数、provider 版本） | 不可变，只追加 |
| Silver | `silver/bars_1m/root=MES/year=2025/month=12/` | Parquet（snappy），按月合并，避免小文件（每月每品种约 2 万行，对应 1 个文件） | UTC、去重、`contract_symbol`、`is_roll_window`、`quality_flag` |
| Silver | `silver/roll_calendar/` | Parquet | root、from_contract、to_contract、roll_ts_utc、rule、price_gap |
| Gold | `gold/bars_5m/`、`gold/features/feature_version=v1/`、`gold/regimes/`、`gold/signals/`、`gold/trades/run_id=.../`、`gold/stats/` | Parquet | 可直接分析，带 `data_version` 和 `run_id` |

数据规模估计：MES 1m 两年约 70 万行，约 30 MB Parquet。**数据量本身不大**。“大数据”体现在三处：(a) 多品种、多年代（OANDA 1m 2010–2020，5 个品种，约 1,300 万行）；(b) 参数网格 × 策略 × 交易日的组合爆炸（如 3 品种 × 4 策略 × 200 组参数 × 2,500 交易日 = 600 万个任务单元）；(c) 流式回放。报告中会如实说明。

## 5. Hive 表（外部表，指向 Silver/Gold 的 Parquet）

```sql
CREATE EXTERNAL TABLE mengyuan1_qe_bars_1m (
  event_id STRING, contract_symbol STRING, bar_start_utc TIMESTAMP, bar_end_utc TIMESTAMP,
  session_date DATE, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT,
  is_roll_window BOOLEAN, source STRING, data_version STRING, quality_flag STRING)
PARTITIONED BY (root STRING, year INT, month INT)
STORED AS PARQUET LOCATION '/tmp/mengyuan1/quantedge/silver/bars_1m';

CREATE EXTERNAL TABLE mengyuan1_qe_trades (
  run_id STRING, trade_id STRING, signal_id STRING, strategy_id STRING, strategy_version STRING,
  contract_symbol STRING, direction STRING, signal_ts TIMESTAMP, entry_ts TIMESTAMP, exit_ts TIMESTAMP,
  entry_price DOUBLE, exit_price DOUBLE, stop_price DOUBLE, qty INT, commission DOUBLE, slippage DOUBLE,
  gross_pnl DOUBLE, net_pnl DOUBLE, pnl_r DOUBLE, mae_r DOUBLE, mfe_r DOUBLE, exit_reason STRING,
  trend_regime STRING, vol_regime STRING, session_bucket STRING, split STRING)   -- split: train/validation/test
PARTITIONED BY (root STRING, timeframe STRING)
STORED AS PARQUET LOCATION '/tmp/mengyuan1/quantedge/gold/trades';
```
（features、signals、stats 的结构见 [03_MVP_PLAN.md 附录 A](03_MVP_PLAN.md#附录-a数据模型字段)。）

## 6. Spark 作业

| 作业 | 输入 → 输出 | 语言 | 要点 |
|---|---|---|---|
| **J1 normalize** | Bronze → Silver `bars_1m` + `roll_calendar` + DQ 报告 | PySpark / Spark SQL | UTC 转换、去重、OHLC 校验、缺口检测（对照 CME 交易日历）、换月窗口标记 |
| **J2 features** | Silver → Gold `bars_5m`、`features`、`regimes` | Spark SQL 窗口函数 + PySpark | 1m→5m 聚合（`window(bar_start, '5 minutes')`）；EMA 用 `applyInPandas` 按 instrument 顺序计算（EMA 的递推不适合用 SQL 窗口）；ATR、ER、ADX；regime 规则 |
| **J3 backtest** | Gold features → Gold `signals`、`trades`、`stats` | PySpark `applyInPandas`（调用 `quantedge.core`） | 按 (instrument, strategy, params, session_date) 分发；train/validation/test 按时间切分（60/20/20）；成本参数来自配置 |
| **J4 serve** | Gold stats → HBase | Hive `HBaseStorageHandler`（与课程 HW4 相同）或 happybase | 写入 `batch_version` 行；校验后切换 `batch_metadata:active` |
| **S1 stream** | Kafka `market.raw.bars` → HBase speed 视图 + Kafka `strategy.signals` | PySpark Structured Streaming | checkpoint 存 HDFS；watermark 10 分钟；`dropDuplicates(event_id)`；有状态的 5m 聚合与策略状态机 |
| **C1 consistency** | 同一天的 Batch 输出 vs Streaming 输出 | PySpark | 逐项比较 bar、特征、信号，不一致之处要写明原因 |

## 7. Kafka Topics（课程 MSK，前缀 `mengyuan1.`）

| Topic | Key | 分区数 | 说明 |
|---|---|---|---|
| `mengyuan1.market.raw.bars` | `contract_symbol` | 3 | 回放或实时的 1m bar（JSON，带 `schema_version`） |
| `mengyuan1.strategy.signals` | `instrument#strategy_id` | 3 | 确认后的信号，前端推送和信号历史都从这里取 |
| `mengyuan1.system.dead_letter` | 原 key | 1 | 解析失败或 schema 不符的消息 |
| （Phase 2+）`market.features`、`market.regimes`、`strategy.outcomes`、`risk.alerts`、`macro.events` | — | — | 推迟。MVP 不为凑数量而建 topic |

3 个分区的理由：MVP 只有 1–3 个品种，按品种分区就能保证同一合约内有序；分区再多也不会增加并行度，反而会消耗共享集群的资源。
Kafka **只保证单个分区内有序**。跨品种的事件顺序不需要保证，策略逐品种计算。

消息结构（v1）：
```json
{"schema_version":1,"event_id":"sha1…","source":"replay:ibkr","contract_symbol":"MESZ5","root":"MES",
 "timeframe":"1m","bar_start_utc":"2025-12-01T14:30:00Z","open":0,"high":0,"low":0,"close":0,"volume":0,
 "exchange_ts":"…","replay_ts":"…","data_version":"silver-v1"}
```

## 8. HBase 表（前缀 `mengyuan1_qe_`）

| 表 | Row key | CF | 查询方式 |
|---|---|---|---|
| `strategy_perf` | `{root}#{tf}#{strategy_version}#{split}#{batch_version}` | `m`（可合并计数与和）、`v`（版本、cutoff、样本区间、成本假设） | get |
| `regime_perf` | `{root}#{tf}#{strategy_version}#{split}#{trend}|{vol}#{batch_version}` | `m`、`v` | prefix scan（每个策略约 9–15 行） |
| `bars_5m` | `{root}#{yyyymmdd}#{hhmm}`（前端按日获取） | `p`（OHLCV、contract）、`f`（EMA、VWAP 等少量绘图特征） | 按日范围扫描，每日约 276 行 |
| `trades` | `{root}#{strategy_version}#{run_id}#{entry_ts}` | `t` | 范围扫描（Backtest Lab 交易列表） |
| `latest_state` | `{root}#{tf}` | `p`、`f`、`r`（regime）、`q`（数据质量、延迟） | get |
| `latest_signals` | `{root}#{tf}#{strategy_id}` | `s` | get / prefix scan |
| `signal_history` | `{salt}#{root}#{reverse_ts}#{signal_id}`（salt = hash(root) % 4） | `s` | 前缀扫描读取最新 N 条；salt 避免单调时间戳造成写入热点 |
| `speed_perf_delta` | `{root}#{tf}#{strategy_version}#{trade_id}` | `m` | prefix scan 后在 API 端求和 |
| `batch_metadata` | `active` / `{batch_version}` | `b`（cutoff、kafka offsets、data_version、generated_at、status、row counts） | get |

原始 tick 和 1m 数据**不进入 HBase**，只保存在数据湖中。

## 9. API（FastAPI，读取 HBase REST；回测任务异步执行）

MVP 实现（✅），后续（⏳）：

| 接口 | 状态 | 数据来源 |
|---|---|---|
| `GET /health` | ✅ | HBase、Kafka lag、`batch_metadata` |
| `GET /api/v1/instruments` | ✅ | `configs/instruments.yaml` |
| `GET /api/v1/market/bars?root&date&tf` | ✅ | `bars_5m` |
| `GET /api/v1/market/regime?root&tf` | ✅ | `latest_state` |
| `GET /api/v1/signals/latest?root` | ✅ | `latest_signals` |
| `GET /api/v1/signals/history?root&limit` | ✅ | `signal_history` |
| `GET /api/v1/strategies` | ✅ | registry |
| `GET /api/v1/strategies/{id}/performance?root&split` | ✅ | `strategy_perf` ⊕ `speed_perf_delta` |
| `GET /api/v1/strategies/{id}/regime-performance` | ✅ | `regime_perf` |
| `GET /api/v1/system/status` | ✅ | lag、late/dup 计数、batch 版本 |
| `POST /api/v1/replay/start|pause|stop` | ✅ | 控制回放生产者进程 |
| `POST /api/v1/backtests`、`GET /api/v1/backtests/{id}` | ⏳ Phase 3 后期 | 提交 Spark 作业（EMR step 或 spark-submit），返回 run_id，不阻塞请求 |
| `GET /strategies/{id}/loss-analysis`、`/events`、`/market/features` | ⏳ Phase 6 | — |

鉴权：MVP 部署在本地或集群内网，使用 API key header（环境变量）。课程 W6 方案（CloudFront + API Gateway + Cognito）作为可选的部署扩展。

## 10. 部署形态

- **开发**：Windows + WSL2。`quantedge/core` 和单元测试在本机运行；Spark 本地模式（`pip install pyspark==3.5.*`）用于小样本测试。
- **课程演示**：数据和作业运行在课程集群（HDFS、Hive、Spark、HBase、MSK）。回放生产者在集群节点上运行（MSK 只能从 VPC 内访问）。API 运行在集群节点上，或使用课程现有的 Lambda + HBase REST 模式。
- **不新建 AWS 付费资源**，除非用户明确授权。HBase 和 Kafka 不暴露到公网。

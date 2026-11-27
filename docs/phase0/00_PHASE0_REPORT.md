# 00 · QuantEdge Phase 0 报告（2026-11-26）

> 本阶段只做检查、调研和设计。**没有编写业务代码，没有下载或购买数据，没有改动任何已有项目，没有 push。**
> 配套文档：[01 数据源](01_DATA_SOURCES.md) · [02 架构](02_ARCHITECTURE.md) · [03 MVP 计划](03_MVP_PLAN.md)

## 1. 当前项目状态

- `Final_project_big_data/` 是空的 Git 仓库（还没有任何 commit，也没有 remote）。
- 课程（MPCS 53014）对 Final Project 的要求：“design and implement a Big Data web application of your own choosing”（Lecture 01），占总成绩 1/3。所有共享资源名都必须带 CNetID（`mengyuan1`）。本地**没有找到**更详细的评分细则（阻塞项 B4/B5）。

## 2. 可复用资产（已扫描）

| 资产 | 位置 | 价值 |
|---|---|---|
| **TraingReviewAgent**（GitHub `MyronLiu999/TraingReviewAgent`，有未提交的修改） | `D:\Uchicago Courses\Trading\TraingReviewAgent` | Brooks 检测器（`monitor/brooks.py`、`patterns.py`）；回测与实盘共用的状态机（`monitor/engine.py`，带保守成交模型）；IB 下载器（`monitor/ib_history.py`）；合约规格；walk-forward 和研究脚本（`research/`，约 30 个）；单元测试 14 套；LLM 教练（与本项目无关，不复用） |
| **IB 历史数据** | 同上 `data/history/` | MES/MNQ/MGC 等 15 个品种的 5m 数据，2024-09 → 2026-11，每个品种约 15 万行，质量检查通过（见 01 §0） |
| **OANDA 1m CFD 原始数据** | `data/history/oanda_raw/`（701 MB） | 2010–2020 年 5 个指数和商品代理品种，适合可扩展性实验 |
| **Brooks 规则文档** | `D:\Uchicago Courses\Trading\TradingAIKnowledgeBase\BROOKS_TOP10_MASTER.md`、`BrooksCanonicalKB`（带页码、SHA-256 校验的只读快照） | 每个策略的“理论来源 / 原始定义”可以引用原书页码 |
| **Al Brooks 原著 PDF 与课程视频** | `D:\Uchicago Courses\Trading\阿尔-布鲁克斯的书（英文原版）` 等 | 理论来源（版权材料，不复制进仓库） |
| **既有研究结论**（先验，需在新管道中复现） | `TraingReviewAgent/MONITOR.md` | H2/L2 顺势回调扣成本后为负期望（IB 2024–26 MES −0.27R，526 笔，t≈−5）；开盘趋势（TFO）小幅为正（MES +0.13R，188 笔，t 1.1，**证据不足**） |
| IB Gateway | `D:\Uchicago Courses\Trading\ibgateway` | 本机已安装 |
| 课程代码 | `Big Data/W4–W8` | Hive→HBase、Spark SQL、Node web app（HBase REST + MSK IAM）、Kappa/Lakehouse 示例，并据此确定版本（Spark 3.5.8 / Scala 2.12.18） |
| MLTrading 课程笔记本 | `D:\Quant\MLTrading` | HMM、K-means、XGBoost 示例，供 Phase 6 参考 |
| ICT 资料 | **未找到** | ICT 策略需要用户提供定义来源（需求 §15） |

## 3. 缺失模块

数据湖分层、逐合约数据与 roll calendar、UTC 时间体系、Spark Batch 作业、Kafka 回放与 Streaming、HBase serving schema、FastAPI、Web 前端、Batch/Speed 一致性机制、可合并统计、正式的策略插件接口、ICT 引擎、宏观、COT、新闻、ML。详见 [03 §2](03_MVP_PLAN.md#2-可复用-vs-新建)。

## 4. 数据可获得性（摘要）

- **立即可用，$0**：IB MES/MNQ/MGC 5m（真实数据，但缺合约字段）；OANDA 1m CFD（代理数据）。
- **可免费获取**：IB 逐合约 1m（约 2 年，受 2 年过期规则限制）；FRED/ALFRED、CFTC COT、Binance（非商业许可）。
- **付费，需授权**：Databento（新用户有 $125 额度，下载前可用 `get_cost` 估价）、CME DataMine（价格未公开）。
- 详情及每条事实的核实状态见 [01_DATA_SOURCES.md](01_DATA_SOURCES.md)。

## 5. 系统架构

Lambda Architecture：IB/CSV → Bronze（不可变）→ Spark J1/J2/J3 → Gold → HBase batch 视图；Silver → 回放生产者 → Kafka → Spark Structured Streaming → HBase speed 视图；FastAPI 按 `batch_metadata.cutoff` 合并两层 → Streamlit。
详见 [02_ARCHITECTURE.md](02_ARCHITECTURE.md)，包含数据流图、Hive DDL、9 张 HBase 表的 row key、Kafka topic 与消息结构、6 个 Spark 作业和 API 列表。

## 6. 开发优先级

M1 数据管道 → M2 策略与回测（本地）→ M3 Batch 层 → M4 Speed 层 → M5 API、前端、三项实验和文档。任务依赖、测试方法和验收标准见 [03 §3](03_MVP_PLAN.md#3-任务清单与依赖)。

## 7. 课程必须回答的 10 个架构问题

| # | 问题 | 本项目的回答 |
|---|---|---|
| 1 | 为什么用大数据架构 | 多品种 × 多年 × 1m 数据（OANDA 代理约 1,300 万行），再乘以参数网格和交易日，组合规模达到数百万个回测单元；同时需要实时回放和低延迟查询。单机可以跑单个回测，但无法同时满足批量重算、流式处理和服务化查询。（如实说明：单个品种两年 5m 数据只有约 15 万行，规模不大） |
| 2 | 为什么历史计算用 Spark | 按 (品种, 策略, 参数, 交易日) 分发的回测可以做到线性扩展；读写 Parquet 快，支持列裁剪；同一套 DataFrame/SQL 同时服务 Batch 和 Streaming |
| 3 | 为什么实时数据走 Kafka | 解耦生产者（IB 或回放）与消费者；可持久化、可重放（同一份日志可以用来重算和做一致性实验）；分区内有序；支持消费者组与 offset 恢复 |
| 4 | 为什么 Serving 用 HBase | 前端的查询模式是按 key get 或小范围扫描（某品种、某策略的绩效，某天的 bars，最新信号），延迟要求低；预计算视图写入后很少更新；与课程一致 |
| 5 | 为什么要预计算 | 不能每次刷新页面都扫描全部历史数据；回测统计需要跑几分钟到几小时的 Spark 作业，查询只需毫秒级的 get |
| 6 | 如何解决重复数据 | 确定性的 `event_id`/`signal_id`/`trade_id`；Streaming 层用 `dropDuplicates` 加 watermark；HBase 用确定性 row key 覆盖写，不用 increment |
| 7 | 如何处理乱序事件 | 以 event time 为准，设置 10 分钟 watermark；迟到超过 watermark 的数据记入 `late_dropped` 计数，并在下一次 batch 重算中补回；Kafka 只保证单个分区内有序，按合约分区 |
| 8 | 如何同步 Batch 与 Speed | 分离视图；每个 batch 版本记录 `event_time_cutoff` 和 Kafka offsets；speed 层只统计 cutoff 之后的数据；API 合并计数后再计算比率；校验通过后原子切换 `active` |
| 9 | 如何故障恢复 | Kafka 副本与 offset 管理；Spark checkpoint；幂等写入保证重放安全；Bronze 不可变，任何 Gold 层结果都可以重算；E2 实验验证 |
| 10 | 如何扩展规模 | 新增品种只需改配置并增加分区；Spark 增加 executor 即可；HBase row key 加 salt 防止热点；Parquet 分区按月合并；E1 实验给出实测扩展曲线 |

## 8. 课程版本与长期商业化版本的边界

| 维度 | 课程 MVP（本学期） | 长期版本 |
|---|---|---|
| 资产与周期 | MES 5m（MNQ、MGC 只需改配置） | 8 个以上品种，1s–1d，tick 和订单簿 |
| 数据 | IB 两年数据（真实）+ OANDA（代理，只用于规模测试） | Databento/DataMine 授权的全历史数据，实时 L1/L2 |
| 存储 | 课程 HDFS/Hive，Parquet 分层 | S3 + Iceberg/Delta（事务、time travel） |
| 计算 | 课程 EMR + MSK | 按需 EMR Serverless 或自建集群；可能引入 Flink 低延迟处理 |
| 策略 | 1 个基准 + 1 个 PA（加分项：TFO、ICT sweep） | 完整的 Brooks/ICT 策略库，ML 信号过滤，walk-forward、DSR、PBO |
| 前端 | Streamlit | React + TypeScript + Lightweight Charts + WebSocket |
| 交易 | **只做分析和回测** | 模拟交易 → 经单独验证和授权后才考虑实盘（独立项目） |
| 许可 | 个人和学术用途 | 商业化需要重新评估所有数据许可（IB、Binance CC BY-NC-SA、FRED 第三方序列、Databento 再分发条款） |
| 安全 | 环境变量 + 内网访问 | Secret Manager、IAM 最小权限、Cognito/API Gateway、审计 |

## 9. 需要用户确认或提供的内容

1. Final Project 的截止日期、评分细则和 AI 使用政策（Canvas/Ed）。
2. 是否允许在集群上运行 PySpark（Python 依赖情况），以及能否创建 MSK topic。
3. MVP 的 PA 策略是否确认为 **H2/L2 顺势回调**（已有研究显示为负期望，会如实报告），还是改用 TFO？基准策略是否确认为 Plain ORB？
4. 是否需要用 Databento 补充 2010–2024 年的真实期货数据（先估价，不下载）。
5. ICT 的定义来源（课程、书籍或笔记），否则 ICT 只能作为加分项，并使用自定义且明确标注的规则。
6. 请尽快把 TraingReviewAgent 工作区 `.env.example` 中的 OpenAI key 移到 `.env` 并轮换（该 key 未提交到 Git）。

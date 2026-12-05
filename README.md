# QuantEdge

Real-time quant strategy research and trading-decision analysis platform on a **Lambda Architecture** —
MPCS 53014 Big Data Application Architecture final project (CNetID `mengyuan1`), and a long-term personal research system.

> Analysis, backtesting and replay only. No orders are sent and no strategy is claimed to be profitable. Every
> statistic carries its data source, sample period, split (train / validation / test), cost assumptions, batch
> version and an evidence label.

```
IB futures 5m (CSV, Bronze, sha256 manifest)                              Historical replay (event-time order, faults)
        │                                                                              │
  HDFS Bronze ─ J1 Spark normalize ─► Silver Parquet (UTC, contract, roll) ─► Replay producer ─► Kafka (MSK, IAM)
                         │                                                                     │
                 J2 Spark distributed backtests (14 strategies × quarters)        Spark Structured Streaming
                         │                                                       (watermark, dedup, checkpoint,
                 Gold trades Parquet ── Hive external tables                      same strategy code, idempotent)
                         │                                                                     │
                 J3 Spark SQL aggregates ─► HBase batch views (versioned)      HBase speed views (by trade_id)
                                         └──────────── FastAPI merges by batch cutoff ─────────┘
                                                              │
                                                     Streamlit web app (5 pages)
```

## Status (2026-11-26)
| Layer | State | Evidence |
|---|---|---|
| Data pipeline (Bronze → Silver, DQ, roll calendar) | ✅ running on the course cluster | DQ: 0 duplicates, 0 bad OHLC, 0 in-session gaps; roll gaps 0.2–1.1 % found exactly at derived roll dates |
| Strategy library | ✅ 13 monitor strategies (rules unchanged, vendored) + plain-ORB baseline | parity with the original engine: identical trade counts / expectancy |
| Batch layer (Spark J1–J3, Hive, HBase) | ✅ | 420 backtest units in 58 s on YARN; 4,603 trades; versioned views with atomic switch |
| Speed layer (Kafka → Structured Streaming → HBase) | ✅ | 8,280 replayed bars; recovery after a killed job verified |
| API (FastAPI) + Web (Streamlit) | ✅ local, via SSH tunnel to cluster HBase REST | all numbers come from HBase views |
| Experiments: scalability / fault tolerance / batch-speed consistency | ✅ | [docs/REPORT.md](docs/REPORT.md) |
| IB per-contract 1-minute download | ⚠ code written, **not run** (IB Gateway was not logged in) | `quantedge/ingest/ibkr.py` |
| Databento | ⚠ not used: no API key; cost estimate + authorization required first | docs/phase0/01_DATA_SOURCES.md |
| ML, order flow, macro, ICT, live trading | ✗ out of MVP scope | docs/phase0/03_MVP_PLAN.md |

## Documents
- [docs/REPORT.md](docs/REPORT.md) — what was built, course questions, experiment results, strategy results, limitations
- [docs/RUNBOOK.md](docs/RUNBOOK.md) — every command to reproduce
- [docs/phase0/](docs/phase0/) — Phase 0 requirements, data-source verification, architecture design, MVP plan

## Layout
| Path | Content |
|---|---|
| `quantedge/legacy/` | strategy engine vendored from TraingReviewAgent@f48b6f3 (rules unchanged; imports + Python 3.9 compat only) |
| `quantedge/core/` | registry (plugin contract, strategy_version), runner (shared by batch + speed), regime, mergeable metrics |
| `quantedge/pipeline/`, `quantedge/ingest/`, `quantedge/contracts.py` | normalization, DQ, Bronze/DataProvider, IB provider, contract & roll calendar |
| `quantedge/serving/` | HBase REST client (stdlib), table / row-key contract, batch+speed merge |
| `batch/` | Spark jobs J1 normalize, J2 backtest, J3 serve; Hive DDL |
| `streaming/` | replay producer (fault injection), Structured Streaming job |
| `api/` | FastAPI (reads the HBase views, merges batch + speed) |
| `web/` | main web app: React + Vite + Chart.js (Strategy, Compare, Day review, Live) |
| `frontend/` | original Streamlit prototype |
| `experiments/` | E1–E3 scripts and `results/` |
| `configs/` | contract specs (with verification status), cost assumptions |
| `tests/` | 14 unit tests (contracts, DST, dedup, DQ, hand-checked ORB PnL, no-look-ahead, mergeable metrics, serving merge) |

## Conventions
- Every shared cluster resource is prefixed with `mengyuan1` (HDFS, Hive, HBase, Kafka).
- Secrets only in environment variables (`.env`, see `.env.example`); market data is never committed (`data/` is ignored).
- UTC internally; a signal is usable only after its bar closes; fills on the next bar (conservative fill model).

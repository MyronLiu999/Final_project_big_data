# QuantEdge — MVP build report (2026-11-26)

All numbers below were produced in this session on the MPCS 53014 course cluster (or locally where stated) and are
reproducible with [RUNBOOK.md](RUNBOOK.md). Raw outputs: [experiments/results/](../experiments/results/).

## 1. What was built

| Component | Implementation | Runs where |
|---|---|---|
| Bronze | IB 5m CSVs (MES, MNQ, MGC, 2024-09 → 2026-11) copied under content-addressed names + `manifest.jsonl` (sha256, rows, source, ingest time, time convention) | HDFS `/tmp/mengyuan1/quantedge/bronze` |
| J1 normalize (Spark) | `applyInPandas` per instrument → UTC timestamps, CME session date, deterministic `event_id`, derived `contract_symbol` + roll window, OHLC / volume / time checks → Silver Parquet partitioned `root/year/month` (one file per month) + DQ JSON | YARN, 28 s |
| J2 backtest (Spark) | work unit = (instrument, strategy, quarter) with 70-day warm-up and 35-day look-ahead; each unit runs the shared strategy code; chronological 60/20/20 train/validation/test split | YARN, 420 units in 58 s |
| J3 serve (Spark SQL) | mergeable sums per (instrument, strategy, split) and per 8 dimensions (regime, trend, vol, session, direction, year, exit, roll window); path metrics per group; writes HBase with `batch_version` in every key; validation then one `put` to `batch_metadata/active` | YARN, ~50 s |
| Hive | external tables `mengyuan1_qe_bars_5m`, `mengyuan1_qe_trades` over the Parquet lake | HiveServer2 |
| Replay producer | Silver → Kafka in event-time order (a bar is sent only when the replay clock passes its end), speed 1/10/100×/max, pause/resume/stop through an HBase control row, fault injection (duplicate, out-of-order, delay, drop) | cluster master → MSK (IAM) |
| Stream job (Spark Structured Streaming) | Kafka source, `withWatermark` + `dropDuplicatesWithinWatermark(event_id)`, HDFS checkpoint, `foreachBatch`: idempotent bar puts, re-run of the same strategy code over warm-up + received bars, speed views keyed by `trade_id`, signals to `mengyuan1.strategy.signals`, malformed → `mengyuan1.system.dead_letter`, metrics to `system_metrics` | YARN |
| Serving (HBase, 12 tables) | `strategy_perf`, `group_perf`, `trades`, `bars_5m`, `batch_metadata` (batch); `speed_bars`, `speed_perf_delta`, `latest_signals`, `signal_history` (salted, reverse time), `latest_state`, `system_metrics`, `control` (speed) | HBase 2.6.4, REST :8070 |
| API | FastAPI, 17 endpoints, only key gets / bounded prefix scans; merges batch + speed by cutoff; stale-data flag | local (tunnel) |
| Web | Streamlit: Market & Chart (candles, EMA, strategy entries/exits/stops), Strategy Dashboard (all splits, evidence), Regime & Loss Analysis (heatmap, 7 dimensions, equity/drawdown, MAE/MFE, CSV export), Signal Center (status, invalidation, out-of-sample stats, stale warning), System Monitor (batch/stream/replay status + replay control) | local |

### Strategies (scope set by the user: the 13 strategies of the existing monitor + baseline)
The rules were vendored unchanged from TraingReviewAgent (commit f48b6f3, working tree of 2026-11-26) — only import
paths and `from __future__ import annotations` (Python 3.9) were changed. Parity check: the new runner reproduces the
original engine's results exactly (MES: same trade count and expectancy for all 13 strategies).
`ORB_PLAIN` is the new baseline: the same engine with every Brooks filter switched off (first RTH 5m bar, stop order 1
tick beyond in its direction, stop at the other end, flat at the close). Each strategy has a `strategy_version` =
hash(source revision, parameters).

### Deviations from the Phase 0 design (and why)
| Design | Built | Reason |
|---|---|---|
| 1-minute Silver from per-contract IB downloads | 5-minute Silver from the existing stitched IB CSVs; contract re-derived from the original roll rule and flagged `contract_derived` | IB Gateway was not logged in; re-downloading was not possible today. The derived roll dates are confirmed by the price gaps (0.2–1.1 %) that appear exactly there |
| `regime_perf` table | generic `group_perf` (8 dimensions incl. regime) | one table serves both regime and loss-attribution queries |
| Streaming 1m → 5m windowing | source bars are already 5m; the stream does dedup/watermark/state but no re-aggregation | source granularity |
| `applyInPandasWithState` | `foreachBatch` + recompute from state in HBase | simpler, idempotent, tolerant to out-of-order input (risk R4 in the plan) |
| Python 3.9 on executors | executors run Python 3.11 + pandas 3.0.5 (found on the cluster) | code tested on both 3.9/pandas 2.2 and 3.11/pandas 3.0.5 |

## 2. Data quality (J1, real IB data)
| | MES | MNQ | MGC |
|---|---|---|---|
| rows / sessions | 153,252 / 562 | 153,252 / 562 | 151,422 / 553 |
| range (UTC) | 2024-09-12 → 2026-11-13 | same | 2024-09-24 → 2026-11-13 |
| duplicate event ids / timestamps | 0 / 0 | 0 / 0 | 0 / 0 |
| bad OHLC / negative volume | 0 / 0 | 0 / 0 | 0 / 0 |
| in-session missing bars (5–60 min gaps) | 0 | 0 | 0 |
| zero-volume bars | 133 | 131 | 166 |
| 5-min moves > 2 % (all real events, none on roll days) | 7 | 10 | 2 |
| contracts | MESZ4 … MESZ6 (9) | MNQZ4 … MNQZ6 (9) | MGCV4 … MGCZ6 (14) |

Roll gaps found at derived roll dates (MES): Z4→H5 +1.10 %, H5→M5 +0.20 %, M5→U5 +0.79 %, U5→Z5 +0.76 %, Z5→H6
+0.17 %, H6→M6 +0.46 %, M6→U6 +0.01 %, U6→Z6 +0.96 %. These are not market moves: signals on roll days carry
`on_roll_window = true` and are a separate loss-analysis dimension. DST: CME is closed at the Sunday 02:00 switch, so no
ambiguous bars exist; conversion is unit-tested.

## 3. The 10 course questions (as implemented)
1. **Why big data?** 3 instruments × 14 strategies × 10 quarters = 420 independent backtests per batch, plus a stream of
   bars, plus low-latency queries. With the 2010–2020 proxy data the input is 2.1 M bars (E1). Honest scale note: one
   instrument's two-year 5m history is only 153 k rows; the parallelism (strategies × periods) is what Spark buys.
2. **Why Spark for history?** Embarrassingly parallel work units (§1 J2) and SQL aggregation (J3) over Parquet; E1 shows
   the scaling and the fixed start-up cost.
3. **Why Kafka?** Producer/consumer decoupling, durable replayable log (the same topic fed the baseline, the fault test
   and the recovery), per-partition order by instrument key, consumer offsets in the checkpoint.
4. **Why HBase?** Every UI query is a row get or a bounded prefix scan (0.5 ms p50 get, 13 ms for one session of bars,
   §5); no full scans per request.
5. **Why precompute?** A backtest of all strategies takes ~1 min on the cluster (minutes locally); a view read takes ~1 ms.
6. **Duplicates?** Deterministic `event_id`/`signal_id`/`trade_id`; Spark `dropDuplicatesWithinWatermark`; HBase puts
   under deterministic keys (no increments). E2: 413 injected duplicates → 0 extra bars, 0 extra trades.
7. **Out-of-order events?** Event-time watermark (30 min); the speed layer recomputes from state, so reordering within
   the watermark changes nothing (E2: 242 swapped pairs → identical results). Data later than the watermark is dropped
   by Spark (counted in `stream#progress`) and recovered by the next batch run.
8. **Batch/speed sync?** Separate views; each batch records `event_time_cutoff`; speed counts only trades that close
   after it; the API merges sums and recomputes ratios; validation then atomic switch. E3 verified it end to end and
   found (and fixed) a real boundary bug.
9. **Recovery?** Kafka retention + Spark checkpoint + idempotent sinks; Bronze is immutable so Silver/Gold/HBase can be
   rebuilt. E2: job killed mid-stream, restarted, results identical.
10. **Scaling?** More executors / partitions (E1), more instruments = more work units, HBase salted keys for the
    time-ordered table, Parquet compaction per month.

## 4. Strategy results (batch b2-20261114, IB futures 2024-09 → 2026-11, net of $1.24 RT + 1 tick slippage per side)
Expectancy in R per trade (net). Split boundaries (MES/MNQ): validation from 2026-01-05, test from 2026-06-10.
"insufficient" = fewer than 30 trades in that split. **None of this is evidence of future profitability.**

| Strategy | MES all n / exp R (t) | MES test exp R (n) | MNQ all n / exp R (t) | MNQ test exp R (n) | MGC all n / exp R (t) | MGC test exp R (n) |
|---|---|---|---|---|---|---|
| ORB_PLAIN (baseline) | 426 / −0.039 (−0.42) | +0.063 (88) | 436 / +0.099 (1.06) | +0.126 (88) | 417 / −0.063 (−0.49) | −0.102 (83) |
| TFO 开盘趋势 | 145 / +0.063 (0.52) | +0.090 (38) | 203 / +0.213 (2.00) | +0.252 (43) | 87 / +0.377 (1.77) | −0.100 (11) |
| PB 顺势回调 | 32 / −0.249 (−1.01) | −0.245 (11) | 33 / −0.115 (−0.48) | −0.344 (5) | 34 / −0.642 (−4.82) | −0.501 (9) |
| DT Dual Thrust | 556 / +0.005 (0.13) | −0.056 (116) | 541 / +0.087 (2.29) | −0.014 (110) | 534 / +0.012 (0.31) | −0.145 (116) |
| IBS 波段 | 51 / +0.196 (1.34) | +0.224 (11) | 55 / +0.394 (2.49) | +0.276 (13) | 41 / +0.798 (2.00) | −1.134 (7) |
| WEDGE 楔形 | 94 / +0.097 (0.54) | +0.629 (20) | 104 / −0.008 (−0.05) | +0.181 (22) | 119 / −0.288 (−2.56) | −0.180 (37) |
| ZONE 区间下沿 | 66 / −0.148 (−0.76) | +0.213 (11) | 46 / −0.404 (−1.58) | −0.505 (8) | 57 / −0.119 (−0.51) | −0.373 (11) |
| TR, MTR, FF, BO, OR, CHAN, MAG | 7–65 trades each, all "insufficient" in the test split; see the dashboard | | | | | |

Reading (association, not causation):
- **Brooks TFO vs the plain ORB baseline:** on MES and MNQ the filtered version has higher expectancy in every split
  shown, but both have |t| ≤ 2 except MNQ TFO (t = 2.0 overall); on MGC the test split has only 11 trades. The filters
  plausibly add value on the index futures; the sample does not prove it.
- **PB (with-trend pullback, H2/L2)** is negative on all three instruments and in every split, consistent with the
  earlier research (MGC t = −4.8). It should not be traded as implemented.
- **IBS** is positive on the index futures in all splits but is a multi-day hold with no stop (R is normalised by a
  14-day range); MGC flips sign out of sample (gold was never part of its validation).
- Most groups in the regime / loss tables have fewer than 30 trades; the UI marks them "insufficient" and they must
  not be turned into filters.

## 5. E1 — scalability (data: OANDA CFD 5m **proxy**, 2010–2020; 4 strategies ORB_PLAIN, TFO, PB, DT)
| Case | Input bars | Trades | Single Python process (laptop) | Spark on YARN (3 workers, incl. ~20 s start-up) | Speed-up |
|---|---|---|---|---|---|
| S1 MES 2019-10 → 2020-05 | 41,969 | 337 | 5.5 s | 25.0 s | 0.2× (Spark slower: start-up dominates) |
| S2 MES 2017 → 2020-05 | 222,397 | 1,692 | 31.7 s | 28.4 s | 1.1× |
| S3 MES 2010 → 2020-05 | 688,754 | 5,154 | 115.4 s | 36.9 s | 3.1× |
| S4 MES+MNQ+MGC 2010 → 2020-05 | 2,144,518 | 15,453 | 425.8 s | 62.5 s | 6.8× |

Trade counts are identical between the single process and Spark in every case (the chunked, warm-up-based
distribution reproduces the sequential run). Spark wall time grows ~2.5× for 51× more input, the single process
~78×. J1 normalisation of the 2.1 M proxy bars: 36.9 s on YARN vs 40.0 s locally — a single-group-per-instrument job gains little; its value is running next to the data in HDFS.

CSV vs Parquet (MES proxy, 688,754 rows, pandas): CSV (6 columns, 37.2 MB) 0.88 s; Parquet Silver (16 columns incl.
40-char event ids, 43.0 MB) 0.78 s for all columns, **0.23 s for the 2 columns a chart needs** — the gain comes from
column pruning; the Silver file is not smaller because it carries more columns than the raw CSV.
(`experiments/results/e1_local.json`, `e1_cluster.tsv`)

HBase serving latency (cluster, REST on localhost, `experiments/results/e1_hbase_latency_on_cluster.json`):
get `strategy_perf` p50 0.52 ms / p95 0.70 / p99 1.62; prefix scan of regime rows p50 1.58 ms; one session of bars
(~276 rows) p50 13.1 ms / p99 79 ms. Through the full path (client → local FastAPI → internet SSH tunnel → HBase REST):
p50 50–200 ms, p99 ≤ 380 ms. For comparison, recomputing one strategy's statistics from Silver costs ~5 s locally per
instrument (and 25 s+ as a Spark job because of start-up) — the reason views are precomputed.

## 6. E2 — fault tolerance (`experiments/results/e2_fault_tolerance.json`)
Replay of 8,280 bars with 413 duplicates, 242 out-of-order swaps and 80 bars delayed by 60 bars; the stream job was
killed (`yarn application -kill`) after micro-batch 2 and restarted on the same checkpoint (resumed at batch 3).
Result vs the fault-free run: bars 8,280 = 8,280 (0 missing, 0 extra, 0 value differences); trades 78 = 78 (0 differences).
Not exercised: the watermark drop path (at max replay speed one micro-batch covers ~50 h of event time, so the delays
stayed inside the watermark; `droppedByWatermark = 0`). A 1×/10× replay would be needed to demonstrate it.

## 7. E3 — batch / speed consistency (`experiments/results/e3_consistency.json`)
Same bars (2026-11-01 → 11-13), same strategy code: the speed layer (cutoff 2026-11-01) produced 78 trades; the full
batch b2 produced the same 78 trades entered after the cutoff, with 0 differences in PnL, exit price or R.
**Inconsistency found:** b2 had 4,603 trades but b1 (4,524) + speed (78) = 4,602. The missing trade (MGC IBS, entered
2026-10-28, exited 2026-11-02) straddled the cutoff: the batch drops positions still open at the cutoff and the speed
layer only counted entries after it. **Fix:** the speed layer now counts every trade that exits after the cutoff.
After the fix: 79 = 79, 0 differences. Then the active view was switched b1 → b2: for 42 instrument × strategy pairs
the merged metrics before the switch (b1 + 79 speed trades) equal those after (b2 + 0 speed trades); the only
differences are $0.01 in net profit on 2 rows (per-trade rounding), counts/expectancy/PF identical.

## 8. Known limitations (honest list)
- 5-minute stitched data with **derived** contract identity (no per-contract 1m download yet); two years of futures
  history → small samples per split; OANDA CFD used only as performance proxy.
- Speed layer recomputes all strategies on the driver every micro-batch (~25 s for 3 instruments × 14 strategies,
  ~80 bars/s): fine for 5m bars at 1×–100× replay, not for tick data. Next step: per-instrument executors
  (`applyInPandasWithState`) and incremental engine state.
- The 3 instrument keys hash into only 2 of the 3 Kafka partitions (partition 1 empty) — a custom partitioner or more
  keys would balance it.
- Max drawdown / streaks are batch-only (not mergeable); the merged view reports counts, sums, expectancy, PF, t.
- API runs locally through an SSH tunnel (no public deployment, no new AWS resources); API-key auth is optional.
- `POST /api/v1/backtests` returns 501: new backtests are submitted as Spark jobs (new `batch_version`).
- Commission/slippage are assumptions from the earlier research (configs/costs.yaml), not a broker quote.
- Not done: IB 1m re-download, Databento (no key; needs cost estimate + authorization), ML, order flow, macro, ICT,
  walk-forward optimisation, DSR/PBO, Prop-account risk rules.
- Raw IB data was uploaded to the shared course HDFS under `/tmp/mengyuan1` (readable by cluster users); remove it
  after grading if the data licence requires (RUNBOOK §7).

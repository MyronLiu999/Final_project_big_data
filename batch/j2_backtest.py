"""Batch job J2: distributed backtests. Silver -> Gold trades (Parquet, partitioned root/strategy_id).

Work unit = (root, strategy, calendar quarter). Each unit receives its quarter's bars plus WARMUP_DAYS before
(indicator / range warm-up, prior day) and LOOKAHEAD_DAYS after (so multi-day positions can close), and counts
only trades signalled inside its quarter. Intraday strategies are flat every session, so units are independent;
for multi-day IBS and ZONE the warm-up replays the earlier path. Equivalence with one sequential run is
checked by experiments/compare_batch_local.py (differences reported, not hidden).

Only bars with bar_start_utc < --cutoff enter the batch view; later data belongs to the speed layer until the next
batch run (Lambda cutoff).
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

WARMUP_DAYS, LOOKAHEAD_DAYS = 70, 35

TRADE_SCHEMA = T.StructType([
    T.StructField(n, t) for n, t in [
        ("trade_id", T.StringType()), ("signal_id", T.StringType()), ("run_id", T.StringType()),
        ("strategy_id", T.StringType()), ("strategy_version", T.StringType()), ("root", T.StringType()),
        ("contract_symbol", T.StringType()), ("timeframe", T.StringType()), ("direction", T.StringType()),
        ("kind", T.StringType()), ("signal_ts", T.TimestampType()), ("entry_ts", T.TimestampType()),
        ("exit_ts", T.TimestampType()), ("entry_price", T.DoubleType()), ("exit_price", T.DoubleType()),
        ("stop_price", T.DoubleType()), ("initial_risk_points", T.DoubleType()), ("qty", T.IntegerType()),
        ("commission", T.DoubleType()), ("slippage_ticks", T.DoubleType()), ("gross_pnl", T.DoubleType()),
        ("net_pnl", T.DoubleType()), ("pnl_r", T.DoubleType()), ("mae_r", T.DoubleType()), ("mfe_r", T.DoubleType()),
        ("hold_minutes", T.DoubleType()), ("exit_reason", T.StringType()), ("trend_regime", T.StringType()),
        ("vol_regime", T.StringType()), ("strong_trend", T.BooleanType()), ("session_bucket", T.StringType()),
        ("on_roll_window", T.BooleanType()), ("session_date", T.DateType()), ("split", T.StringType()),
        ("data_version", T.StringType()), ("chunk_id", T.StringType())]])


def quarters(first: date, last: date):
    q = date(first.year, 3 * ((first.month - 1) // 3) + 1, 1)
    while q <= last:
        nxt = date(q.year + (q.month == 10), (q.month + 2) % 12 + 1, 1)
        yield q, nxt
        q = nxt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--silver", required=True)
    ap.add_argument("--gold", required=True)
    ap.add_argument("--roots", nargs="+", required=True)
    ap.add_argument("--strategies", nargs="*", default=None)
    ap.add_argument("--cutoff", required=True, help="UTC timestamp; bars at/after it are left to the speed layer")
    ap.add_argument("--batch-version", required=True)
    ap.add_argument("--train", type=float, default=0.6)
    ap.add_argument("--val", type=float, default=0.2)
    ap.add_argument("--partitions", type=int, default=48)
    ap.add_argument("--start", default=None, help="optional: only bars at/after this UTC date (scalability runs)")
    a = ap.parse_args()

    spark = SparkSession.builder.appName("mengyuan1_qe_j2_backtest").getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    spark.conf.set("spark.sql.execution.arrow.maxRecordsPerBatch", "200000")
    from quantedge.core.registry import REGISTRY
    sids = a.strategies or list(REGISTRY)

    silver = (spark.read.parquet(a.silver).where(F.col("root").isin(a.roots))
              .where(F.col("bar_start_utc") < F.lit(a.cutoff).cast("timestamp")))
    if a.start:
        silver = silver.where(F.col("bar_start_utc") >= F.lit(a.start).cast("timestamp"))
    # chronological train / validation / test boundaries per root (on session dates inside the batch)
    bounds, chunks = {}, []
    for r in silver.groupBy("root").agg(F.collect_set("session_date").alias("d")).collect():
        ds = sorted(r.d)
        bounds[r.root] = (ds[int(len(ds) * a.train)].isoformat(), ds[int(len(ds) * (a.train + a.val))].isoformat())
        for q0, q1 in quarters(ds[0], ds[-1]):
            chunks.append((r.root, q0.isoformat(), q0, q1, q0 - timedelta(days=WARMUP_DAYS), q1 + timedelta(days=LOOKAHEAD_DAYS)))
    print("split boundaries (validation_start, test_start):", json.dumps(bounds))
    ch = spark.createDataFrame(chunks, "c_root string, chunk_id string, q0 date, q1 date, load_from date, load_to date")
    strat = spark.createDataFrame([(s,) for s in sids], "strategy_id string")
    units = ch.crossJoin(strat)
    data = (silver.join(F.broadcast(units), (silver.root == units.c_root) &
                        (silver.session_date >= units.load_from) & (silver.session_date < units.load_to))
            .drop("c_root", "load_from", "load_to"))
    bounds_b, version = bounds, a.batch_version

    def run_unit(pdf):
        import pandas as pd

        from quantedge.core import runner
        if pdf.empty:
            return pd.DataFrame(columns=[f.name for f in TRADE_SCHEMA])
        root, sid, cid = pdf["root"].iloc[0], pdf["strategy_id"].iloc[0], pdf["chunk_id"].iloc[0]
        q0, q1 = pd.Timestamp(pdf["q0"].iloc[0]).date(), pd.Timestamp(pdf["q1"].iloc[0]).date()
        pdf = pdf.copy()
        pdf["bar_start_utc"] = pd.to_datetime(pdf["bar_start_utc"]).dt.tz_localize("UTC")
        b = tuple(date.fromisoformat(x) for x in bounds_b[root])
        tr = runner.run(pdf, sid, root, count_from=q0, count_to=q1, boundaries=b, run_id=version)
        out = pd.DataFrame(tr, columns=runner.TRADE_COLUMNS)
        for c in ("signal_ts", "entry_ts", "exit_ts"):
            out[c] = pd.to_datetime(out[c], utc=True).dt.tz_localize(None)
        out["chunk_id"] = cid
        return out[[f.name for f in TRADE_SCHEMA]]

    trades = (data.repartition(a.partitions, "root", "strategy_id", "chunk_id")
              .groupBy("root", "strategy_id", "chunk_id").applyInPandas(run_unit, TRADE_SCHEMA))
    out = f"{a.gold}/trades/batch_version={a.batch_version}"
    trades.write.mode("overwrite").partitionBy("root", "strategy_id").parquet(out)
    res = spark.read.parquet(out)
    print("J2 trades:", res.count(), "units:", units.count(), "input_bars:", silver.count())
    res.groupBy("root", "strategy_id").agg(F.count("*").alias("n"), F.round(F.avg("pnl_r"), 4).alias("exp_r")) \
        .orderBy("root", "strategy_id").show(60, truncate=False)
    spark.createDataFrame([(json.dumps({"bounds": bounds, "cutoff": a.cutoff, "strategies": sids}),)], "meta string") \
        .coalesce(1).write.mode("overwrite").text(f"{a.gold}/trades_meta/batch_version={a.batch_version}")


if __name__ == "__main__":
    main()

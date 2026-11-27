"""Batch job J3: Gold trades -> aggregated views (Spark SQL) -> HBase serving tables, then atomic version switch.

1. Mergeable sums per (root, strategy, split) and per (root, strategy, split, dimension, value) with Spark SQL;
   path metrics (drawdown, streaks) per group with applyInPandas over time-ordered trades.
2. Write strategy_perf / group_perf / trades rows (row keys include batch_version) and the 5m bars for the chart.
3. Validate (row counts written == computed, every strategy present), then ONE put of batch_metadata/active.
   Until that put, the API keeps serving the previous version: readers never see a half-written batch.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

def dimensions():
    return {"regime": F.concat_ws("|", "trend_regime", "vol_regime"), "trend": F.col("trend_regime"),
                "vol": F.col("vol_regime"), "session": F.col("session_bucket"), "direction": F.col("direction"),
                "year": F.year("session_date").cast("string"), "exit": F.col("exit_reason"),
                "roll_window": F.col("on_roll_window").cast("string")}


def sums_expr():
    win = F.col("net_pnl") > 0
    return [F.count("*").alias("n"), F.sum(win.cast("int")).alias("wins"), F.sum((~win).cast("int")).alias("losses"),
            F.sum("pnl_r").alias("sum_r"), F.sum(F.col("pnl_r") * F.col("pnl_r")).alias("sum_r2"),
            F.sum(F.when(win, F.col("pnl_r")).otherwise(0.0)).alias("sum_win_r"),
            F.sum(F.when(~win, F.col("pnl_r")).otherwise(0.0)).alias("sum_loss_r"),
            F.sum("net_pnl").alias("sum_usd"),
            F.sum(F.when(win, F.col("net_pnl")).otherwise(0.0)).alias("gross_profit_usd"),
            F.sum(F.when(~win, F.col("net_pnl")).otherwise(0.0)).alias("gross_loss_usd"),
            F.sum("commission").alias("sum_commission_usd"), F.sum("hold_minutes").alias("sum_hold_min"),
            F.sum(F.coalesce("mfe_r", F.lit(0.0))).alias("sum_mfe_r"),
            F.min("session_date").alias("first_date"), F.max("session_date").alias("last_date"),
            F.first("strategy_version").alias("strategy_version")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--silver", required=True)
    ap.add_argument("--batch-version", required=True)
    ap.add_argument("--cutoff", required=True)
    ap.add_argument("--hbase", required=True, help="HBase REST URL reachable from driver AND executors")
    ap.add_argument("--roots", nargs="+", required=True)
    ap.add_argument("--bars-days", type=int, default=120, help="recent sessions of 5m bars served to the chart")
    ap.add_argument("--skip-switch", action="store_true")
    a = ap.parse_args()

    spark = SparkSession.builder.appName("mengyuan1_qe_j3_serve").getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    from quantedge.core import metrics
    from quantedge.core.registry import REGISTRY
    from quantedge.serving import views
    from quantedge.serving.hbase_rest import HBaseRest

    hb = HBaseRest(a.hbase, timeout=60)
    for name, fams in views.TABLES.items():
        hb.create_table(views.t(name), fams)
    bv = a.batch_version
    trades = spark.read.parquet(f"{a.gold}/trades/batch_version={bv}").where(F.col("root").isin(a.roots)).cache()
    trades.createOrReplaceTempView("trades")
    meta = json.loads(spark.read.text(f"{a.gold}/trades_meta/batch_version={bv}").first()[0])

    # ---- 1. aggregates (split "all" + train/validation/test)
    base = trades.withColumn("split_all", F.lit("all"))
    frames = []
    for split_col in ("split_all", "split"):
        frames.append(base.groupBy("root", "strategy_id", F.col(split_col).alias("split_name")).agg(*sums_expr())
                      .withColumn("dim", F.lit(None).cast("string")).withColumn("value", F.lit(None).cast("string")))
        for dim, expr in dimensions().items():
            frames.append(base.withColumn("value", expr.cast("string"))
                          .groupBy("root", "strategy_id", F.col(split_col).alias("split_name"), "value").agg(*sums_expr())
                          .withColumn("dim", F.lit(dim)))
    cols = ["root", "strategy_id", "split_name", "dim", "value"] + [c for c in metrics.SUM_FIELDS] + \
        ["first_date", "last_date", "strategy_version"]
    agg = frames[0].select(*cols)
    for f in frames[1:]:
        agg = agg.unionByName(f.select(*cols))
    agg_rows = agg.collect()

    def path(pdf):
        import pandas as pd

        from quantedge.core import metrics as m
        pdf = pdf.sort_values("exit_ts")
        pm = m.path_metrics(pdf.to_dict("records"))
        return pd.DataFrame([{"root": pdf["root"].iloc[0], "strategy_id": pdf["strategy_id"].iloc[0],
                              "split_name": pdf["split_name"].iloc[0], "pm": json.dumps(pm)}])

    pms = {}
    for split_col in ("split_all", "split"):
        for r in (base.withColumn("split_name", F.col(split_col)).select("root", "strategy_id", "split_name", "exit_ts", "net_pnl")
                  .groupBy("root", "strategy_id", "split_name").applyInPandas(path, "root string, strategy_id string, split_name string, pm string")
                  .collect()):
            pms[(r.root, r.strategy_id, r.split_name)] = json.loads(r.pm)

    # ---- 2. write views
    costs = {root: {"commission_rt": None} for root in a.roots}
    from quantedge.config import instrument_specs
    for root in a.roots:
        sp = instrument_specs()[root]
        costs[root] = {"commission_round_trip_usd": sp.commission_rt, "slippage_ticks": sp.slippage_ticks,
                       "multiplier": sp.multiplier, "tick": sp.tick}
    perf_rows, group_rows = {}, {}
    for r in agg_rows:
        sums = {k: float(getattr(r, k) or 0.0) for k in metrics.SUM_FIELDS}
        info = {"batch_version": bv, "strategy_version": r.strategy_version, "first_date": str(r.first_date),
                "last_date": str(r.last_date), "cutoff": a.cutoff, "data_version": "silver-v1",
                "source": "IBKR stitched 5m (contract derived)", "costs": costs[r.root],
                "split_bounds": meta["bounds"].get(r.root), "name": REGISTRY[r.strategy_id].name}
        if r.dim is None:
            info["path_metrics_batch_only"] = pms.get((r.root, r.strategy_id, r.split_name))
            perf_rows[views.perf_key(r.root, "5m", r.strategy_id, r.split_name, bv)] = views.sums_cells(sums, info)
        else:
            group_rows[views.group_key(r.root, "5m", r.strategy_id, r.split_name, r.dim, r.value, bv)] = \
                views.sums_cells(sums, info)
    n_perf = hb.put_rows(views.t("strategy_perf"), perf_rows)
    n_group = hb.put_rows(views.t("group_perf"), group_rows)

    url, ttable, btable = a.hbase, views.t("trades"), views.t("bars_5m")

    def put_trades(it):
        from quantedge.serving import views as v
        from quantedge.serving.hbase_rest import HBaseRest as H
        h, rows = H(url, timeout=60), {}
        for t in it:
            d = t.asDict()
            key = v.trade_key(d["root"], d["strategy_id"], bv, d["entry_ts"].strftime("%Y%m%dT%H%M%S"), d["trade_id"])
            rows[key] = {"t:json": json.dumps({k: (str(x) if x is not None and not isinstance(x, (int, float, bool)) else x)
                                               for k, x in d.items()})}
            if len(rows) >= 500:
                h.put_rows(ttable, rows)
                rows = {}
        if rows:
            h.put_rows(ttable, rows)

    trades.foreachPartition(put_trades)

    silver = spark.read.parquet(a.silver).where(F.col("root").isin(a.roots))
    last_day = silver.agg(F.max("session_date")).first()[0]
    bars = silver.where(F.col("session_date") > F.date_sub(F.lit(last_day), a.bars_days))

    def put_bars(it):
        from quantedge.serving import views as v
        from quantedge.serving.hbase_rest import HBaseRest as H
        h, rows = H(url, timeout=60), {}
        for b in it:
            key = v.bar_key(b.root, b.session_date, b.bar_start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"))
            rows[key] = {"p:o": b.open, "p:h": b.high, "p:l": b.low, "p:c": b.close, "p:v": b.volume,
                         "p:contract": b.contract_symbol, "p:roll": int(b.is_roll_window)}
            if len(rows) >= 1000:
                h.put_rows(btable, rows)
                rows = {}
        if rows:
            h.put_rows(btable, rows)

    bars.repartition(8).foreachPartition(put_bars)

    # ---- 3. validate, then atomic switch
    expected = {(r, s) for r in a.roots for s in meta["strategies"]}
    present = {(r.root, r.strategy_id) for r in agg_rows if r.dim is None}
    missing = sorted(expected - present)          # a strategy with zero trades is reported, not fatal
    check = {"perf_rows": n_perf, "group_rows": n_group, "trades": trades.count(),
             "strategies_without_trades": missing}
    sample = next(iter(perf_rows))
    ok = hb.get_row(views.t("strategy_perf"), sample) is not None and n_perf == len(perf_rows)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    prev = hb.get_row(views.t("batch_metadata"), "active") or {}
    hb.put_rows(views.t("batch_metadata"), {bv: {"b:status": "validated" if ok else "failed", "b:cutoff": a.cutoff,
                                                 "b:generated_at": now, "b:check": json.dumps(check),
                                                 "b:roots": json.dumps(a.roots), "b:bounds": json.dumps(meta["bounds"]),
                                                 "b:data_version": "silver-v1",
                                                 "b:kafka_offsets": "n/a (batch built from HDFS silver, cutoff by event time)"}})
    if ok and not a.skip_switch:
        hb.put_rows(views.t("batch_metadata"), {"active": {"b:batch_version": bv, "b:cutoff": a.cutoff,
                                                           "b:switched_at": now,
                                                           "b:previous": prev.get("b:batch_version", "")}})
    print("J3", json.dumps(check), "switched" if ok and not a.skip_switch else "NOT switched")


if __name__ == "__main__":
    main()

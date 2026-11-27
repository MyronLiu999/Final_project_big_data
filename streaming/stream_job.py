"""Speed layer: Kafka (mengyuan1.market.raw.bars) -> Spark Structured Streaming -> HBase speed views.

Per micro-batch:
  1. parse JSON (malformed -> mengyuan1.system.dead_letter), event-time watermark + dropDuplicatesWithinWatermark
     on the deterministic event_id (Spark state; restart-safe through the HDFS checkpoint);
  2. idempotent put of the bars into speed_bars (row key = root#session_date#bar_start);
  3. for each affected root, re-run the SAME strategy code as the batch layer (quantedge.core.runner) over
     warm-up history (Silver, before the batch cutoff) + all speed bars, and write
       - speed_perf_delta: closed trades after the batch cutoff, keyed by trade_id (re-running = overwrite, no
         double counting even when Spark replays a micro-batch after a failure),
       - latest_signals / signal_history (signal status Confirmed / Active / Closed), latest_state (price, regime,
         data freshness);
  4. publish newly seen signals to mengyuan1.strategy.signals; write per-batch metrics to system_metrics.

Recomputing from state (instead of incrementally mutating counters) makes out-of-order bars harmless as long as
they arrive within the watermark; later ones are dropped by Spark (counted) and picked up by the next batch run.

spark-submit --master yarn --packages org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.8 --py-files quantedge.zip \
    streaming/stream_job.py --hbase http://<master>:8070 --silver /tmp/mengyuan1/quantedge/silver/bars_5m
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime, timezone

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

MSG_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("schema_version", T.IntegerType()), ("event_id", T.StringType()), ("source", T.StringType()),
    ("root", T.StringType()), ("contract_symbol", T.StringType()), ("timeframe", T.StringType()),
    ("bar_start_utc", T.TimestampType()), ("bar_end_utc", T.TimestampType()), ("session_date", T.DateType()),
    ("open", T.DoubleType()), ("high", T.DoubleType()), ("low", T.DoubleType()), ("close", T.DoubleType()),
    ("volume", T.LongType()), ("is_roll_window", T.BooleanType()), ("data_version", T.StringType()),
    ("replay_ts", T.StringType())]])


def kafka_opts(bs: str) -> dict:
    return {"kafka.bootstrap.servers": bs, "kafka.security.protocol": "SASL_SSL",
            "kafka.sasl.mechanism": "AWS_MSK_IAM",
            "kafka.sasl.jaas.config": "software.amazon.msk.auth.iam.IAMLoginModule required;",
            "kafka.sasl.client.callback.handler.class": "software.amazon.msk.auth.iam.IAMClientCallbackHandler"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hbase", required=True)
    ap.add_argument("--silver", required=True)
    ap.add_argument("--bootstrap", default=os.environ.get("BS"))
    ap.add_argument("--topic", default="mengyuan1.market.raw.bars")
    ap.add_argument("--signals-topic", default="mengyuan1.strategy.signals")
    ap.add_argument("--dlq-topic", default="mengyuan1.system.dead_letter")
    ap.add_argument("--checkpoint", default="/tmp/mengyuan1/quantedge/checkpoints/stream_v1")
    ap.add_argument("--strategies", nargs="*", default=None)
    ap.add_argument("--watermark", default="30 minutes")
    ap.add_argument("--trigger", default="5 seconds")
    ap.add_argument("--starting-offsets", default="earliest")
    ap.add_argument("--max-offsets", type=int, default=2000)
    ap.add_argument("--run-seconds", type=int, default=0, help="stop after N seconds (experiments); 0 = forever")
    a = ap.parse_args()

    spark = SparkSession.builder.appName("mengyuan1_qe_stream").getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    spark.sparkContext.setLogLevel("WARN")
    import pandas as pd

    from quantedge.core import regime, runner
    from quantedge.core.registry import REGISTRY
    from quantedge.serving import views
    from quantedge.serving.hbase_rest import HBaseRest

    hb = HBaseRest(a.hbase, timeout=60)
    for name, fams in views.TABLES.items():
        hb.create_table(views.t(name), fams)
    sids = a.strategies or list(REGISTRY)
    active = hb.get_row(views.t("batch_metadata"), "active") or {}
    cutoff_iso = active.get("b:cutoff", "1970-01-01T00:00:00")
    cutoff = pd.Timestamp(cutoff_iso, tz="UTC")
    print("speed layer: batch", active.get("b:batch_version"), "cutoff", cutoff_iso, flush=True)

    warm_cache: dict = {}

    def warmup(root: str) -> pd.DataFrame:
        if root not in warm_cache:
            w = (spark.read.parquet(a.silver).where(F.col("root") == root)
                 .where(F.col("bar_start_utc") < F.lit(cutoff_iso).cast("timestamp"))
                 .where(F.col("session_date") >= F.date_sub(F.lit(cutoff.date().isoformat()).cast("date"), 75))
                 .toPandas())
            w["bar_start_utc"] = pd.to_datetime(w["bar_start_utc"]).dt.tz_localize("UTC")
            warm_cache[root] = w
        return warm_cache[root]

    published: set = set()
    bar_cols = ["event_id", "root", "contract_symbol", "timeframe", "bar_start_utc", "session_date", "open", "high",
                "low", "close", "volume", "is_roll_window"]

    def process(df, batch_id):
        t0 = time.time()
        rows = df.collect()
        good = [r for r in rows if r.event_id is not None and r.root is not None and r.bar_start_utc is not None]
        bad = [r for r in rows if r not in good]
        if bad:
            spark.createDataFrame([(str(batch_id), json.dumps(r.asDict(), default=str)) for r in bad], "key string, value string") \
                .write.format("kafka").options(**kafka_opts(a.bootstrap)).option("topic", a.dlq_topic).save()
        if not good:
            return
        now = datetime.now(timezone.utc)
        # 2. idempotent bar writes
        bars = {}
        lags = []
        for r in good:
            key = views.bar_key(r.root, r.session_date, r.bar_start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"))
            bars[key] = {"p:o": r.open, "p:h": r.high, "p:l": r.low, "p:c": r.close, "p:v": r.volume,
                         "p:contract": r.contract_symbol, "p:roll": int(bool(r.is_roll_window)), "p:event_id": r.event_id,
                         "p:replay_ts": r.replay_ts or ""}
            if r.replay_ts:
                lags.append((now - datetime.fromisoformat(r.replay_ts.replace("Z", "+00:00"))).total_seconds())
        hb.put_rows(views.t("speed_bars"), bars)
        # 3. recompute per root from state
        n_trades = n_sig = 0
        new_signals = []
        for root in sorted({r.root for r in good}):
            sb = hb.scan_prefix(views.t("speed_bars"), f"{root}#", limit=200000)
            sp = pd.DataFrame([{"root": root, "contract_symbol": c.get("p:contract", ""), "timeframe": "5m",
                                "bar_start_utc": pd.Timestamp(k.split("#")[2]), "session_date": k.split("#")[1],
                                "open": float(c["p:o"]), "high": float(c["p:h"]), "low": float(c["p:l"]),
                                "close": float(c["p:c"]), "volume": int(float(c["p:v"])),
                                "is_roll_window": c.get("p:roll") == "1", "event_id": c.get("p:event_id", "")}
                               for k, c in sb], columns=bar_cols)
            if sp.empty:
                continue
            sp = sp[sp["bar_start_utc"] >= cutoff]
            combined = pd.concat([warmup(root)[bar_cols], sp[bar_cols]], ignore_index=True) \
                .drop_duplicates("bar_start_utc", keep="last").sort_values("bar_start_utc").reset_index(drop=True)
            last = combined.iloc[-1]
            deltas, hist, latest = {}, {}, {}
            for sid in sids:
                # Every trade that CLOSES after the cutoff belongs to the speed view, including positions opened
                # before the cutoff (the batch view only contains trades closed before it). Filtering on entry time
                # lost a multi-day IBS trade that straddled the cutoff (found by experiment E3).
                trades = runner.run(combined, sid, root, run_id=f"speed-{batch_id}")
                trades = [t for t in trades if t["exit_ts"] > cutoff]
                for t in trades:
                    rec = {k: (v.isoformat().replace("+00:00", "Z") if hasattr(v, "isoformat") else v) for k, v in t.items()}
                    deltas[views.speed_delta_key(root, "5m", sid, t["trade_id"])] = {"m:json": json.dumps(rec, default=str)}
                    hist[views.signal_history_key(root, rec["signal_ts"], t["signal_id"])] = {
                        "s:json": json.dumps({**rec, "signal_status": "Closed", "data_mode": "replay"}, default=str)}
                n_trades += len(trades)
                status, setup = None, None
                if REGISTRY[sid].kind == "engine":
                    _, st = runner.signals_from_engine(combined, sid, root)
                    if st:
                        status, setup = st[0], st[1]
                if setup is not None:
                    sig_ts = runner._utc(setup.signal_time)
                    sig = {"strategy_id": sid, "root": root, "direction": setup.side, "kind": setup.kind,
                           "signal_status": status, "signal_ts": sig_ts.isoformat().replace("+00:00", "Z"),
                           "confirmation_ts": (sig_ts + pd.Timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
                           "entry_reference": setup.entry, "stop_loss": setup.stop, "take_profit": setup.target,
                           "risk_reward": round(abs(setup.target - setup.entry) / setup.risk, 2) if setup.risk else None,
                           "invalidation": f"price trades through {setup.stop} before entry / order expires after "
                                           f"{setup.valid_bars} bar(s)",
                           "reasons": setup.reasons[:4], "strategy_version": REGISTRY[sid].strategy_version,
                           "data_mode": "replay"}
                elif trades:
                    t = trades[-1]
                    sig = {"strategy_id": sid, "root": root, "direction": t["direction"], "kind": t["kind"],
                           "signal_status": "Closed", "signal_ts": t["signal_ts"].isoformat().replace("+00:00", "Z"),
                           "entry_reference": t["entry_price"], "stop_loss": t["stop_price"], "exit_price": t["exit_price"],
                           "pnl_r": t["pnl_r"], "exit_reason": t["exit_reason"],
                           "strategy_version": REGISTRY[sid].strategy_version, "data_mode": "replay"}
                else:
                    continue
                sig["signal_id"] = runner._sid(sig["strategy_version"], root, sig["signal_ts"], sig["direction"])
                latest[f"{root}#5m#{sid}"] = {"s:json": json.dumps(sig, default=str)}
                if (sig["signal_id"], sig["signal_status"]) not in published:
                    published.add((sig["signal_id"], sig["signal_status"]))
                    new_signals.append((f"{root}#{sid}", json.dumps(sig, default=str)))
                n_sig += 1
            hb.put_rows(views.t("speed_perf_delta"), deltas)
            hb.put_rows(views.t("signal_history"), hist)
            hb.put_rows(views.t("latest_signals"), latest)
            reg = regime.regimes(runner.to_bars(combined.tail(3000)))[-1]
            hb.put_rows(views.t("latest_state"), {f"{root}#5m": {
                "s:price": float(last["close"]), "s:bar_start_utc": pd.Timestamp(last["bar_start_utc"]).isoformat(),
                "s:contract": last["contract_symbol"], "s:trend": reg["trend"], "s:vol": reg["vol"],
                "s:strong": str(reg["strong"]), "s:processed_at": now.isoformat(), "s:data_mode": "replay",
                "s:speed_bars": str(len(sp)), "s:batch_version": active.get("b:batch_version", "")}})
        if new_signals:
            spark.createDataFrame(new_signals, "key string, value string").write.format("kafka") \
                .options(**kafka_opts(a.bootstrap)).option("topic", a.signals_topic).save()
        m = {"batch_id": batch_id, "rows": len(rows), "good": len(good), "dead_letter": len(bad),
             "bars_written": len(bars), "trades_after_cutoff": n_trades, "signals": n_sig,
             "new_signals_published": len(new_signals), "max_lag_s": round(max(lags), 2) if lags else None,
             "processing_s": round(time.time() - t0, 2), "at": now.isoformat()}
        hb.put_rows(views.t("system_metrics"), {f"stream#batch#{batch_id:08d}": {"x:json": json.dumps(m)},
                                                "stream#latest": {"x:json": json.dumps(m)}})
        print("BATCH", json.dumps(m), flush=True)

    raw = (spark.readStream.format("kafka").options(**kafka_opts(a.bootstrap)).option("subscribe", a.topic)
           .option("startingOffsets", a.starting_offsets).option("maxOffsetsPerTrigger", a.max_offsets)
           .option("failOnDataLoss", "false").load())
    parsed = (raw.select(F.col("key").cast("string").alias("k"), F.col("value").cast("string").alias("v"),
                         F.col("partition"), F.col("offset"))
              .withColumn("m", F.from_json("v", MSG_SCHEMA)).select("m.*", "partition", "offset"))
    deduped = (parsed.withWatermark("bar_start_utc", a.watermark)
               .dropDuplicatesWithinWatermark(["event_id"]))
    q = (deduped.writeStream.foreachBatch(process).option("checkpointLocation", a.checkpoint)
         .trigger(processingTime=a.trigger).start())

    def monitor():
        while q.isActive:
            p = q.lastProgress
            if p:
                ops = p.get("stateOperators") or [{}]
                hb.put_rows(views.t("system_metrics"), {"stream#progress": {"x:json": json.dumps({
                    "batchId": p.get("batchId"), "inputRowsPerSecond": p.get("inputRowsPerSecond"),
                    "processedRowsPerSecond": p.get("processedRowsPerSecond"), "numInputRows": p.get("numInputRows"),
                    "watermark": (p.get("eventTime") or {}).get("watermark"),
                    "stateRows": ops[0].get("numRowsTotal"), "droppedByWatermark": ops[0].get("numRowsDroppedByWatermark"),
                    "duplicatesDropped": (ops[0].get("customMetrics") or {}).get("numDroppedDuplicateRows"),
                    "sources": [{"endOffset": s.get("endOffset"), "latestOffset": s.get("latestOffset")} for s in p.get("sources", [])],
                    "timestamp": p.get("timestamp")})}})
            time.sleep(5)

    threading.Thread(target=monitor, daemon=True).start()
    if a.run_seconds:
        q.awaitTermination(a.run_seconds)
        q.stop()
    else:
        q.awaitTermination()


if __name__ == "__main__":
    main()

"""Batch job J1: Bronze (raw CSV in HDFS) -> Silver (UTC Parquet, partitioned root/year/month) + DQ report.

spark-submit --master yarn --py-files quantedge.zip batch/j1_normalize.py \
    --bronze /tmp/mengyuan1/quantedge/bronze --silver /tmp/mengyuan1/quantedge/silver/bars_5m \
    --reports /tmp/mengyuan1/quantedge/reports --roots MES MNQ MGC
"""
from __future__ import annotations

import argparse
import json

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

SILVER_SCHEMA = T.StructType([
    T.StructField("event_id", T.StringType()), T.StructField("root", T.StringType()),
    T.StructField("contract_symbol", T.StringType()), T.StructField("timeframe", T.StringType()),
    T.StructField("bar_start_utc", T.TimestampType()), T.StructField("bar_end_utc", T.TimestampType()),
    T.StructField("session_date", T.DateType()), T.StructField("open", T.DoubleType()),
    T.StructField("high", T.DoubleType()), T.StructField("low", T.DoubleType()),
    T.StructField("close", T.DoubleType()), T.StructField("volume", T.LongType()),
    T.StructField("is_roll_window", T.BooleanType()), T.StructField("source", T.StringType()),
    T.StructField("data_version", T.StringType()), T.StructField("quality_flag", T.StringType()),
])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bronze", required=True)
    ap.add_argument("--silver", required=True)
    ap.add_argument("--reports", required=True)
    ap.add_argument("--roots", nargs="+", required=True)
    ap.add_argument("--source", default="ibkr_csv_stitched_5m")
    ap.add_argument("--data-version", default="silver-v1")
    a = ap.parse_args()

    spark = SparkSession.builder.appName("mengyuan1_qe_j1_normalize").getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    paths = [f"{a.bronze}/source={a.source}/root={r}/*.csv" for r in a.roots]
    raw = (spark.read.option("header", True).csv(paths)
           .withColumn("root", F.regexp_extract(F.input_file_name(), r"root=([A-Z0-9]+)", 1)))
    source, dv = a.source, a.data_version

    def norm(pdf):
        import pandas as pd

        from quantedge.config import instrument_specs
        from quantedge.pipeline import normalize
        root = pdf["root"].iloc[0]
        sp = instrument_specs()[root]
        for c in ("open", "high", "low", "close", "volume"):
            pdf[c] = pd.to_numeric(pdf[c])
        pdf = pdf.sort_values("time", kind="stable").reset_index(drop=True)   # Spark does not keep file order
        s = normalize.normalize(pdf.drop(columns=["root"]), root, source, sp.listing_months, sp.roll_days,
                                data_version=dv)
        s["bar_start_utc"] = s["bar_start_utc"].dt.tz_convert("UTC").dt.tz_localize(None)
        s["bar_end_utc"] = s["bar_end_utc"].dt.tz_convert("UTC").dt.tz_localize(None)
        return s

    silver = raw.groupBy("root").applyInPandas(norm, SILVER_SCHEMA).cache()
    (silver.withColumn("year", F.year("session_date")).withColumn("month", F.month("session_date"))
     .repartition("root", "year", "month")            # one file per root/month: no small-file explosion
     .write.mode("overwrite").partitionBy("root", "year", "month").parquet(a.silver))

    def dq_udf(pdf):
        import pandas as pd

        from quantedge.pipeline import dq, normalize
        pdf["bar_start_utc"] = pd.to_datetime(pdf["bar_start_utc"]).dt.tz_localize("UTC")
        rep = dq.check(pdf)
        rep["roll_gaps"] = normalize.roll_gaps(pdf).astype(str).to_dict("records")
        return pd.DataFrame({"root": [rep["root"]], "report": [json.dumps(rep, default=str)]})

    reps = silver.groupBy("root").applyInPandas(dq_udf, "root string, report string").collect()
    spark.createDataFrame([(r.root, r.report) for r in reps], "root string, report string") \
        .coalesce(1).write.mode("overwrite").json(f"{a.reports}/dq")
    for r in reps:
        d = json.loads(r.report)
        print("DQ", r.root, json.dumps({k: v for k, v in d.items() if k != "roll_gaps"}))
    print("J1 silver rows:", silver.count())


if __name__ == "__main__":
    main()

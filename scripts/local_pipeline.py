"""Local (single-machine) pipeline: Bronze ingest -> Silver Parquet -> DQ report -> backtests -> stats.

This is the reference implementation the Spark jobs are compared against (same quantedge functions).
    python scripts/local_pipeline.py --roots MES MNQ MGC --src "D:/Uchicago Courses/Trading/TraingReviewAgent/data/history"
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quantedge.config import instrument_specs  # noqa: E402
from quantedge.core import metrics, runner  # noqa: E402
from quantedge.core.registry import REGISTRY  # noqa: E402
from quantedge.ingest.bronze import CsvFileProvider, ingest  # noqa: E402
from quantedge.pipeline import dq, normalize  # noqa: E402


def boundaries(dates, train=0.6, val=0.2):
    ds = sorted(set(dates))
    return ds[int(len(ds) * train)], ds[int(len(ds) * (train + val))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="+", default=["MES"])
    ap.add_argument("--src", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--strategies", nargs="*", default=list(REGISTRY))
    a = ap.parse_args()
    data = Path(a.data)
    specs = instrument_specs()
    reports, all_trades = {}, []
    for root in a.roots:
        t0 = time.time()
        man = ingest(CsvFileProvider(a.src), root, str(data / "bronze"))
        f = man["files"][0]
        raw = pd.read_csv(data / "bronze" / f"source={f['source']}" / f"root={root}" / f["bronze_file"])
        sp = specs[root]
        silver = normalize.normalize(raw, root, f["source"], sp.listing_months, sp.roll_days)
        out = data / "silver" / "bars_5m" / f"root={root}"
        out.mkdir(parents=True, exist_ok=True)
        silver.to_parquet(out / "part-0.parquet", index=False)
        rep = dq.check(silver)
        rep["roll_gaps"] = normalize.roll_gaps(silver).astype(str).to_dict("records")
        reports[root] = rep
        b = boundaries(silver["session_date"])
        print(f"{root}: silver {len(silver)} rows in {time.time() - t0:.1f}s; split val>={b[0]} test>={b[1]}")
        for sid in a.strategies:
            t1 = time.time()
            tr = runner.run(silver, sid, root, boundaries=b, run_id="local")
            all_trades += tr
            m = metrics.finalize(metrics.from_trades(tr))
            print(f"  {sid:10s} n={m['total_trades']:4d} expR={m.get('expectancy_r')} t={m.get('t_stat')} "
                  f"{time.time() - t1:.1f}s")
    (data / "reports").mkdir(parents=True, exist_ok=True)
    (data / "reports" / "dq_local.json").write_text(json.dumps(reports, indent=1, default=str), encoding="utf-8")
    df = pd.DataFrame(all_trades, columns=runner.TRADE_COLUMNS)
    (data / "gold").mkdir(parents=True, exist_ok=True)
    df.to_parquet(data / "gold" / "trades_local.parquet", index=False)
    print("trades:", len(df))


if __name__ == "__main__":
    main()

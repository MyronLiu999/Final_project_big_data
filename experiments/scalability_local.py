"""E1 single-process baseline: the same strategies on the same OANDA CFD PROXY data as experiments/scalability_cluster.sh,
one Python process (no Spark). Also CSV vs Parquet read time. Results -> experiments/results/e1_local.json.

    python experiments/scalability_local.py --src "D:/Uchicago Courses/Trading/TraingReviewAgent/data/history"
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quantedge.config import instrument_specs  # noqa: E402
from quantedge.core import runner  # noqa: E402
from quantedge.pipeline import normalize  # noqa: E402

STRATS = ["ORB_PLAIN", "TFO", "PB", "DT"]
CASES = [("S1", ["MES"], "2019-10-01"), ("S2", ["MES"], "2017-01-01"), ("S3", ["MES"], "2010-01-01"),
         ("S4", ["MES", "MNQ", "MGC"], "2010-01-01")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--cases", nargs="*", default=[c[0] for c in CASES])
    a = ap.parse_args()
    res = {"machine": platform.processor() or platform.machine(), "python": sys.version.split()[0], "cases": [],
           "data": "OANDA CFD 5m proxy (NOT CME futures)", "strategies": STRATS}
    silver = {}
    t0 = time.time()
    for root in ("MES", "MNQ", "MGC"):
        raw = pd.concat([pd.read_csv(f"{a.src}/{root}_oanda2010-2016_5m.csv"),
                         pd.read_csv(f"{a.src}/{root}_oanda2017-2020_5m.csv")], ignore_index=True)
        sp = instrument_specs()[root]
        silver[root] = normalize.normalize(raw, root, "oanda_cfd_5m", sp.listing_months, sp.roll_days,
                                           data_version="proxy-oanda-v1")
    res["normalize_s"] = round(time.time() - t0, 2)
    # CSV vs Parquet read
    p = Path("data/proxy_mes.parquet")
    p.parent.mkdir(exist_ok=True)
    silver["MES"].to_parquet(p, index=False)
    t = time.time(); pd.read_csv(f"{a.src}/MES_oanda2010-2016_5m.csv"); pd.read_csv(f"{a.src}/MES_oanda2017-2020_5m.csv")
    csv_s = time.time() - t
    t = time.time(); pd.read_parquet(p); pq_s = time.time() - t
    t = time.time(); pd.read_parquet(p, columns=["bar_start_utc", "close"]); pq_cols_s = time.time() - t
    res["read"] = {"rows": len(silver["MES"]), "csv_s": round(csv_s, 3), "parquet_all_columns_s": round(pq_s, 3),
                   "parquet_2_columns_s": round(pq_cols_s, 3),
                   "csv_bytes": sum(Path(f"{a.src}/MES_oanda{y}_5m.csv").stat().st_size for y in ("2010-2016", "2017-2020")),
                   "parquet_bytes": p.stat().st_size}
    print(res["read"], flush=True)
    for name, roots, start in CASES:
        if name not in a.cases:
            continue
        t = time.time()
        n_bars = n_tr = 0
        for root in roots:
            s = silver[root]
            s = s[s["bar_start_utc"] >= pd.Timestamp(start, tz="UTC")]
            n_bars += len(s)
            for sid in STRATS:
                n_tr += len(runner.run(s, sid, root))
        w = round(time.time() - t, 2)
        res["cases"].append({"case": name, "roots": roots, "start": start, "input_bars": n_bars, "trades": n_tr, "wall_s": w})
        print(res["cases"][-1], flush=True)
    Path("experiments/results").mkdir(parents=True, exist_ok=True)
    Path("experiments/results/e1_local.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

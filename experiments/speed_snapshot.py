"""Dump / reset the speed-layer HBase views (experiments only).

    python3 speed_snapshot.py dump  out.json     # speed_bars keys+event ids, speed trades
    python3 speed_snapshot.py reset              # delete + recreate speed tables (batch views untouched)
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "quantedge.zip"))
from quantedge.serving import views  # noqa: E402
from quantedge.serving.hbase_rest import HBaseRest  # noqa: E402

SPEED = ["speed_bars", "speed_perf_delta", "signal_history", "latest_signals", "latest_state", "system_metrics"]


def main():
    hb = HBaseRest(os.environ.get("QE_HBASE_REST_URL", "http://localhost:8070"), timeout=120)
    if sys.argv[1] == "reset":
        for n in SPEED:
            hb.delete_table(views.t(n))
            hb.create_table(views.t(n), views.TABLES[n])
        print("reset", SPEED)
        return
    out = {"bars": {}, "trades": {}}
    for root in ("MES", "MNQ", "MGC"):
        for k, c in hb.scan_prefix(views.t("speed_bars"), f"{root}#", limit=500000):
            out["bars"][k] = [c["p:o"], c["p:h"], c["p:l"], c["p:c"], c["p:v"], c.get("p:event_id")]
        for k, c in hb.scan_prefix(views.t("speed_perf_delta"), f"{root}#", limit=500000):
            out["trades"][k] = json.loads(c["m:json"])
    json.dump(out, open(sys.argv[2], "w"))
    print("dumped bars", len(out["bars"]), "trades", len(out["trades"]))


if __name__ == "__main__":
    main()

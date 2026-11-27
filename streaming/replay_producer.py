"""Market Replay Producer: Silver bars -> Kafka topic mengyuan1.market.raw.bars, in event-time order.

A bar is published only when the replay clock reaches its bar_end_utc (the bar is complete), so consumers never see
information from the future. Original event time, replay time and (consumer-side) processing time are separate fields.

Control (no restart needed): HBase row mengyuan1_qe_control/replay  {c:state = running|paused|stopped, c:speed}.
The API's /replay/start|pause|stop endpoints write that row. Status is written to mengyuan1_qe_control/replay_status.

Fault injection for the fault-tolerance experiments: --dup-rate (send twice), --ooo-rate (swap with the next bar),
--delay-rate/--delay-bars (hold a bar back N bars), --drop-rate (never send). Every injected fault is counted.

Runs on the cluster master (MSK is only reachable inside the VPC); Kafka writes go through the Kafka distribution's
console producer with the course's IAM client config, so no extra Python packages are needed.
    python3 replay_producer.py --silver ~/mengyuan1_qe/silver_cache --roots MES MNQ MGC --start 2026-11-01 --speed 100
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from quantedge.serving.hbase_rest import HBaseRest
except ImportError:                                    # running from a plain folder next to quantedge.zip
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "quantedge.zip"))
    from quantedge.serving.hbase_rest import HBaseRest

KAFKA_BIN = os.path.expanduser("~/kafka_2.12-3.9.2/bin/kafka-console-producer.sh")
MAX_IDLE_S = 1.0          # weekend / halt gaps are compressed to at most this much wall time


def load(silver: str, roots, start: str, end: str | None) -> pd.DataFrame:
    df = pd.read_parquet(silver)
    df = df[df["root"].astype(str).isin(roots)]
    t = pd.to_datetime(df["bar_start_utc"], utc=True)
    df = df[t >= pd.Timestamp(start, tz="UTC")]
    if end:
        df = df[pd.to_datetime(df["bar_start_utc"], utc=True) < pd.Timestamp(end, tz="UTC")]
    df = df.copy()
    df["bar_start_utc"] = pd.to_datetime(df["bar_start_utc"], utc=True)
    df["bar_end_utc"] = pd.to_datetime(df["bar_end_utc"], utc=True)
    return df.sort_values(["bar_end_utc", "root"]).reset_index(drop=True)


def message(r, replay_ts: str) -> tuple[str, str]:
    iso = lambda x: x.strftime("%Y-%m-%dT%H:%M:%SZ")
    v = {"schema_version": 1, "event_id": r.event_id, "source": f"replay:{r.source}", "root": str(r.root),
         "contract_symbol": r.contract_symbol, "timeframe": r.timeframe, "bar_start_utc": iso(r.bar_start_utc),
         "bar_end_utc": iso(r.bar_end_utc), "session_date": str(r.session_date), "open": float(r.open),
         "high": float(r.high), "low": float(r.low), "close": float(r.close), "volume": int(r.volume),
         "is_roll_window": bool(r.is_roll_window), "data_version": r.data_version, "replay_ts": replay_ts}
    return str(r.root), json.dumps(v, separators=(",", ":"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--silver", required=True)
    ap.add_argument("--roots", nargs="+", default=["MES"])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end")
    ap.add_argument("--speed", type=float, default=100.0, help="1, 10, 100 ... ; 0 = as fast as possible")
    ap.add_argument("--topic", default="mengyuan1.market.raw.bars")
    ap.add_argument("--hbase", default=os.environ.get("QE_HBASE_REST_URL", "http://localhost:8070"))
    ap.add_argument("--dup-rate", type=float, default=0.0)
    ap.add_argument("--ooo-rate", type=float, default=0.0)
    ap.add_argument("--delay-rate", type=float, default=0.0)
    ap.add_argument("--delay-bars", type=int, default=12)
    ap.add_argument("--drop-rate", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-bars", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true", help="print messages instead of producing")
    a = ap.parse_args()

    rnd = random.Random(a.seed)
    hb = HBaseRest(a.hbase)
    ctl_table = "mengyuan1_qe_control"
    hb.create_table(ctl_table, ["c"])
    hb.put_rows(ctl_table, {"replay": {"c:state": "running", "c:speed": str(a.speed)}})
    df = load(a.silver, a.roots, a.start, a.end)
    if a.max_bars:
        df = df.head(a.max_bars)
    print(f"replaying {len(df)} bars {a.roots} from {a.start} at {a.speed}x", flush=True)
    prod = None
    if not a.dry_run:
        prod = subprocess.Popen([KAFKA_BIN, "--bootstrap-server", os.environ["BS"], "--producer.config",
                                 os.path.expanduser("~/client.properties"), "--topic", a.topic,
                                 "--property", "parse.key=true", "--property", "key.separator=\t",
                                 "--producer-property", "linger.ms=5", "--producer-property", "acks=all"],
                                stdin=subprocess.PIPE, text=True, bufsize=1)
    stats = {"sent": 0, "duplicates_injected": 0, "dropped_injected": 0, "out_of_order_injected": 0,
             "delayed_injected": 0, "bars_total": len(df)}
    held: list[tuple[int, tuple]] = []          # (release_at_index, message)
    rows = list(df.itertuples(index=False))
    i, prev_end, last_status = 0, None, 0.0

    def send(km):
        if a.dry_run:
            print(km[1])
        else:
            prod.stdin.write(f"{km[0]}\t{km[1]}\n")
            prod.stdin.flush()
        stats["sent"] += 1

    while i < len(rows):
        ctl = hb.get_row(ctl_table, "replay") or {}
        state, speed = ctl.get("c:state", "running"), float(ctl.get("c:speed", a.speed) or a.speed)
        if state == "stopped":
            break
        if state == "paused":
            time.sleep(0.5)
            continue
        r = rows[i]
        if prev_end is not None and speed > 0:
            raw = max((r.bar_end_utc - prev_end).total_seconds(), 0.0)
            time.sleep(min(raw / speed, MAX_IDLE_S) if raw > 300 else raw / speed)   # compress halts / weekends
        prev_end = r.bar_end_utc
        replay_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        km = message(r, replay_ts)
        for rel, m in [h for h in held if h[0] <= i]:
            send(m)
        held = [h for h in held if h[0] > i]
        u = rnd.random()
        if u < a.drop_rate:
            stats["dropped_injected"] += 1
        elif u < a.drop_rate + a.delay_rate:
            held.append((i + a.delay_bars, km))
            stats["delayed_injected"] += 1
        elif u < a.drop_rate + a.delay_rate + a.ooo_rate and i + 1 < len(rows):
            nxt = message(rows[i + 1], replay_ts)       # the next bar goes first, then this one
            send(nxt)
            send(km)
            stats["out_of_order_injected"] += 1
            i += 1
        else:
            send(km)
            if rnd.random() < a.dup_rate:
                send(km)
                stats["duplicates_injected"] += 1
        i += 1
        if time.time() - last_status > 2 or i == len(rows):
            hb.put_rows(ctl_table, {"replay_status": {"c:state": state, "c:replay_event_ts": r.bar_end_utc.isoformat(),
                                                      "c:updated": replay_ts, "c:stats": json.dumps(stats),
                                                      "c:roots": json.dumps(a.roots), "c:speed": str(speed)}})
            last_status = time.time()
    for _, m in held:
        send(m)
    if prod:
        prod.stdin.close()
        prod.wait(timeout=60)
    hb.put_rows(ctl_table, {"replay": {"c:state": "stopped"},
                            "replay_status": {"c:state": "finished", "c:stats": json.dumps(stats)}})
    print("REPLAY", json.dumps(stats), flush=True)


if __name__ == "__main__":
    main()

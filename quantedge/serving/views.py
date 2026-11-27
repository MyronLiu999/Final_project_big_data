"""Serving-layer contract: HBase table names, row keys, and the batch + speed merge rule.

Batch views carry a batch_version in the row key and are only read for the version that `batch_metadata/active`
points to (atomic switch = one put). Speed rows are keyed by trade_id (idempotent) and only counted when their
exit time is after the active batch's event_time_cutoff, so data never counts twice across the two layers.
"""
from __future__ import annotations

import json

from quantedge.config import table
from quantedge.core import metrics

TABLES = {
    # name: column families
    "strategy_perf": ["m", "v"],
    "group_perf": ["m", "v"],
    "bars_5m": ["p"],
    "trades": ["t"],
    "latest_state": ["s"],
    "latest_signals": ["s"],
    "signal_history": ["s"],
    "speed_perf_delta": ["m"],
    "speed_bars": ["p"],
    "batch_metadata": ["b"],
    "control": ["c"],
    "system_metrics": ["x"],
}

SEP = "#"
SALT_BUCKETS = 4


def t(name: str) -> str:
    return table(name)


def perf_key(root, tf, sid, split, batch_version):
    return SEP.join([root, tf, sid, split, batch_version])


def group_key(root, tf, sid, split, dim, value, batch_version):
    return SEP.join([root, tf, sid, split, f"{dim}={value}", batch_version])


def bar_key(root, session_date, bar_start_iso):
    return SEP.join([root, str(session_date), bar_start_iso])


def trade_key(root, sid, batch_version, entry_iso, trade_id):
    return SEP.join([root, sid, batch_version, entry_iso, trade_id[:8]])


def speed_delta_key(root, tf, sid, trade_id):
    return SEP.join([root, tf, sid, trade_id])


def signal_history_key(root, signal_ts_iso, signal_id):
    """Salted + reverse-time key: latest first in a prefix scan, writes spread over SALT_BUCKETS regions."""
    import hashlib
    salt = int(hashlib.md5(root.encode()).hexdigest(), 16) % SALT_BUCKETS
    from datetime import datetime
    ts = datetime.fromisoformat(signal_ts_iso.replace("Z", "+00:00")).timestamp()
    return SEP.join([str(salt), root, f"{10**11 - int(ts):011d}", signal_id])


def sums_cells(sums: dict, meta: dict) -> dict:
    final = metrics.finalize(sums)
    return {"m:sums": json.dumps(sums), "m:metrics": json.dumps(final, default=str),
            "v:meta": json.dumps(meta, default=str)}


def merge_batch_and_speed(batch_sums: dict | None, speed_rows: list[dict], cutoff_iso: str) -> tuple[dict, int]:
    """Exact merge: add speed trades that closed after the batch cutoff. Returns (merged sums, n speed trades used)."""
    acc = dict(batch_sums or metrics.empty())
    used = 0
    for r in speed_rows:
        if r.get("exit_ts", "") > cutoff_iso:
            metrics.add_trade(acc, r)
            used += 1
    return acc, used

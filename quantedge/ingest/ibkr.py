"""IbkrProvider: per-contract 1-minute (or 5-minute) history from IB Gateway / TWS into Bronze.

Unlike the old stitched downloader, every file is ONE contract (contract identity preserved, needed for roll handling).
Respects IB historical pacing (official limits: no identical request within 15 s, < 6 requests per contract within 2 s,
<= 60 requests per 10 minutes -> one request every 10.5 s). Expired futures are only available for ~2 years after
expiration (includeExpired=True). Read-only API connection; no orders are ever sent.

STATUS: written against the ib_async API used by the old downloader; NOT run in this session (IB Gateway was not
logged in). Run manually:
    python -m quantedge.ingest.ibkr --root MES --bar "1 min" --out data/bronze
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from quantedge.config import instrument_specs
from quantedge.ingest.bronze import DataProvider, sha256

REQUEST_GAP_S = 10.5
DURATION = {"1 min": "1 W", "5 mins": "1 M"}   # chunk per request; keeps each response to a few thousand bars


class IbkrProvider(DataProvider):
    def __init__(self, bar: str = "1 min", host: str | None = None, port: int | None = None, client_id: int | None = None):
        self.bar = bar
        self.source = f"ibkr_contract_{bar.replace(' ', '')}"
        self.host = host or os.environ.get("IB_HOST", "127.0.0.1")
        self.port = int(port or os.environ.get("IB_PORT", 4001))
        self.client_id = int(client_id or os.environ.get("IB_CLIENT_ID", 31))

    def fetch(self, root: str, dest_dir: Path) -> list[Path]:
        from ib_async import IB, Future   # optional dependency
        spec = instrument_specs()[root]
        ib = IB()
        ib.connect(self.host, self.port, clientId=self.client_id, timeout=15, readonly=True)
        paths = []
        try:
            cds = ib.reqContractDetails(Future(symbol=root, exchange=spec.exchange, currency="USD", includeExpired=True))
            cons = sorted((c.contract for c in cds), key=lambda c: c.lastTradeDateOrContractMonth)
            for c in cons:
                c.includeExpired = True
                exp = datetime.strptime(c.lastTradeDateOrContractMonth[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
                if exp < datetime.now(timezone.utc) - timedelta(days=730):
                    continue                                   # older than IB keeps
                out = dest_dir / f"{c.localSymbol}_{self.bar.replace(' ', '')}.csv"
                if out.exists():
                    continue
                rows, cursor = [], min(exp + timedelta(days=1), datetime.now(timezone.utc))
                stop_at = exp - timedelta(days=120)
                while cursor > stop_at:
                    bars = ib.reqHistoricalData(c, endDateTime=cursor.strftime("%Y%m%d-%H:%M:%S"),
                                                durationStr=DURATION[self.bar], barSizeSetting=self.bar,
                                                whatToShow="TRADES", useRTH=False, formatDate=2, timeout=120)
                    time.sleep(REQUEST_GAP_S)
                    if not bars:
                        break
                    rows += [(b.date.astimezone(timezone.utc).isoformat(), b.open, b.high, b.low, b.close, b.volume,
                              getattr(b, "barCount", None)) for b in bars]
                    first = min(b.date for b in bars)
                    if first >= cursor:
                        break
                    cursor = first
                with open(out, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["bar_start_utc", "open", "high", "low", "close", "volume", "trade_count"])
                    w.writerows(sorted(set(rows)))
                meta = {"contract": c.localSymbol, "conId": c.conId, "expiry": c.lastTradeDateOrContractMonth,
                        "multiplier": c.multiplier, "exchange": c.exchange, "bar": self.bar, "sha256": sha256(out)}
                out.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
                paths.append(out)
        finally:
            ib.disconnect()
        return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--bar", default="1 min", choices=list(DURATION))
    ap.add_argument("--out", default="data/bronze")
    a = ap.parse_args()
    p = IbkrProvider(a.bar)
    d = Path(a.out) / f"source={p.source}" / f"root={a.root}"
    d.mkdir(parents=True, exist_ok=True)
    print(p.fetch(a.root, d))

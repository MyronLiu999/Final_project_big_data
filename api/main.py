"""QuantEdge API (FastAPI). Reads ONLY precomputed HBase views (never scans raw history per request).

Run locally with an SSH tunnel to the cluster's HBase REST server:
    ssh -i ~/.ssh/hadoop_key -N -L 8070:localhost:8070 hadoop@<cluster>
    set QE_HBASE_REST_URL=http://localhost:8070
    uvicorn api.main:app --port 8000
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quantedge.config import instrument_specs  # noqa: E402
from quantedge.core import metrics  # noqa: E402
from quantedge.core.registry import REGISTRY  # noqa: E402
from quantedge.serving import views  # noqa: E402
from quantedge.serving.hbase_rest import HBaseRest  # noqa: E402

app = FastAPI(title="QuantEdge API", version="0.1.0",
              description="Analysis and backtesting only. No order execution. Results are historical, not promises.")
hb = HBaseRest(os.environ.get("QE_HBASE_REST_URL", "http://127.0.0.1:8070"), timeout=20)
STALE_AFTER_S = int(os.environ.get("QE_STALE_AFTER_S", "900"))
SPLITS = ("all", "train", "validation", "test")


def auth(x_api_key: Optional[str] = Header(default=None)):
    want = os.environ.get("QE_API_KEY")
    if want and x_api_key != want:
        raise HTTPException(401, "missing or wrong X-API-Key")


def active() -> dict:
    a = hb.get_row(views.t("batch_metadata"), "active")
    if not a:
        raise HTTPException(503, "no active batch view (run batch jobs J1-J3)")
    return {"batch_version": a["b:batch_version"], "cutoff": a["b:cutoff"], "switched_at": a.get("b:switched_at"),
            "previous": a.get("b:previous")}


def _check_root(root: str):
    if root not in instrument_specs():
        raise HTTPException(404, f"unknown instrument {root}")


def _check_sid(sid: str):
    if sid not in REGISTRY:
        raise HTTPException(404, f"unknown strategy {sid}")


def speed_trades(root: str, sid: str) -> list[dict]:
    rows = hb.scan_prefix(views.t("speed_perf_delta"), f"{root}#5m#{sid}#", limit=100000)
    return [json.loads(c["m:json"]) for _, c in rows]


def perf(root: str, sid: str, split: str, act: dict) -> dict:
    row = hb.get_row(views.t("strategy_perf"), views.perf_key(root, "5m", sid, split, act["batch_version"]))
    batch_sums = json.loads(row["m:sums"]) if row else None
    meta = json.loads(row["v:meta"]) if row else {}
    out = {"strategy_id": sid, "root": root, "split": split, "batch_version": act["batch_version"],
           "batch_cutoff": act["cutoff"], "batch": metrics.finalize(batch_sums or metrics.empty()), "meta": meta}
    if split == "all":             # speed trades are recent = out of every training window; merged only into "all"
        sp = speed_trades(root, sid)
        merged, used = views.merge_batch_and_speed(batch_sums, sp, act["cutoff"])
        out["speed_trades_after_cutoff"] = used
        out["merged"] = metrics.finalize(merged)
    return out


@app.get("/health")
def health():
    t0 = time.time()
    try:
        act = active()
        ok = True
    except HTTPException as e:
        act, ok = {"error": e.detail}, False
    except Exception as e:      # HBase unreachable
        act, ok = {"error": str(e)}, False
    return {"status": "ok" if ok else "degraded", "hbase_ms": round((time.time() - t0) * 1000, 1), "active_batch": act}


@app.get("/api/v1/instruments", dependencies=[Depends(auth)])
def instruments():
    return [{"root": k, "exchange": s.exchange, "multiplier": s.multiplier, "tick_size": s.tick,
             "tick_value": s.multiplier * s.tick, "rth": s.rth, "commission_rt_assumption": s.commission_rt,
             "slippage_ticks_assumption": s.slippage_ticks, "spec_verified": s.verified}
            for k, s in instrument_specs().items()]


@app.get("/api/v1/strategies", dependencies=[Depends(auth)])
def strategies():
    return [s.export() for s in REGISTRY.values()]


@app.get("/api/v1/strategies/{sid}/performance", dependencies=[Depends(auth)])
def strategy_performance(sid: str, root: str = "MES", split: str = Query("all", enum=list(SPLITS))):
    _check_sid(sid), _check_root(root)
    return perf(root, sid, split, active())


@app.get("/api/v1/dashboard", dependencies=[Depends(auth)])
def dashboard(root: str = "MES"):
    _check_root(root)
    act = active()
    rows = []
    for sid in REGISTRY:
        r = {"strategy_id": sid, "name": REGISTRY[sid].name, "is_baseline": REGISTRY[sid].is_baseline,
             "strategy_version": REGISTRY[sid].strategy_version}
        for split in SPLITS:
            p = perf(root, sid, split, act)
            r[split] = p["batch"]
            if split == "all":
                r["merged"], r["speed_trades"] = p["merged"], p["speed_trades_after_cutoff"]
                r["meta"] = p["meta"]
        rows.append(r)
    return {"root": root, "active_batch": act, "rows": rows}


def groups(root: str, sid: str, split: str, dim: str, act: dict) -> list[dict]:
    prefix = f"{root}#5m#{sid}#{split}#{dim}="
    out = []
    for key, c in hb.scan_prefix(views.t("group_perf"), prefix, limit=5000):
        if not key.endswith("#" + act["batch_version"]):
            continue
        value = key[len(prefix):-(len(act["batch_version"]) + 1)]
        out.append({"value": value, **metrics.finalize(json.loads(c["m:sums"]))})
    return sorted(out, key=lambda r: r["value"])


@app.get("/api/v1/strategies/{sid}/regime-performance", dependencies=[Depends(auth)])
def regime_performance(sid: str, root: str = "MES", split: str = Query("all", enum=list(SPLITS))):
    _check_sid(sid), _check_root(root)
    act = active()
    return {"strategy_id": sid, "root": root, "split": split, "batch_version": act["batch_version"],
            "regime": groups(root, sid, split, "regime", act), "trend": groups(root, sid, split, "trend", act),
            "vol": groups(root, sid, split, "vol", act),
            "note": "Statistical association only; groups with evidence='insufficient' must not become filters."}


@app.get("/api/v1/strategies/{sid}/loss-analysis", dependencies=[Depends(auth)])
def loss_analysis(sid: str, root: str = "MES", split: str = Query("all", enum=list(SPLITS))):
    _check_sid(sid), _check_root(root)
    act = active()
    dims = {d: groups(root, sid, split, d, act) for d in ("session", "direction", "exit", "year", "vol", "trend", "roll_window")}
    return {"strategy_id": sid, "root": root, "split": split, "batch_version": act["batch_version"], "groups": dims}


@app.get("/api/v1/strategies/{sid}/trades", dependencies=[Depends(auth)])
def strategy_trades(sid: str, root: str = "MES", limit: int = Query(2000, le=20000),
                    session_date: Optional[str] = Query(None, description="only trades signalled in this session")):
    _check_sid(sid), _check_root(root)
    act = active()
    base = f"{root}#{sid}#{act['batch_version']}#"
    if session_date:              # row key carries the UTC entry time: scan the session's two UTC dates only
        d = datetime.fromisoformat(session_date)
        prefixes = [base + (d - timedelta(days=1)).strftime("%Y%m%d"), base + d.strftime("%Y%m%d")]
    else:
        prefixes = [base]
    batch = [json.loads(c["t:json"]) for p in prefixes for _, c in hb.scan_prefix(views.t("trades"), p, limit=limit)]
    speed = [t for t in speed_trades(root, sid) if t.get("exit_ts", "") > act["cutoff"]]
    if session_date:
        batch = [t for t in batch if str(t.get("session_date")) == session_date]
        speed = [t for t in speed if str(t.get("session_date")) == session_date]
    for t in speed:
        t["layer"] = "speed"
    return {"batch_version": act["batch_version"], "batch": batch, "speed": speed}


def _bars(table: str, root: str, session_date: str) -> list[dict]:
    rows = hb.scan_prefix(views.t(table), f"{root}#{session_date}#", limit=2000)
    return [{"t": k.split("#")[2], "o": float(c["p:o"]), "h": float(c["p:h"]), "l": float(c["p:l"]),
             "c": float(c["p:c"]), "v": int(float(c["p:v"])), "contract": c.get("p:contract"),
             "layer": "speed" if table == "speed_bars" else "batch"} for k, c in rows]


@app.get("/api/v1/market/bars", dependencies=[Depends(auth)])
def market_bars(root: str = "MES", session_date: str = Query(..., description="YYYY-MM-DD exchange session")):
    _check_root(root)
    by_t = {b["t"]: b for b in _bars("bars_5m", root, session_date)}
    for b in _bars("speed_bars", root, session_date):
        by_t.setdefault(b["t"], b)         # batch wins where both exist (same event_id content)
    return {"root": root, "session_date": session_date, "bars": [by_t[k] for k in sorted(by_t)]}


@app.get("/api/v1/market/regime", dependencies=[Depends(auth)])
def market_regime(root: str = "MES"):
    _check_root(root)
    s = hb.get_row(views.t("latest_state"), f"{root}#5m")
    if not s:
        raise HTTPException(404, "no speed-layer state yet (start the replay / stream)")
    out = {k.split(":", 1)[1]: v for k, v in s.items()}
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(out["processed_at"])).total_seconds()
    out["seconds_since_processed"] = round(age, 1)
    out["stale"] = age > STALE_AFTER_S
    return out


@app.get("/api/v1/signals/latest", dependencies=[Depends(auth)])
def signals_latest(root: str = "MES"):
    _check_root(root)
    st = market_regime(root) if hb.get_row(views.t("latest_state"), f"{root}#5m") else None
    rows = [json.loads(c["s:json"]) for _, c in hb.scan_prefix(views.t("latest_signals"), f"{root}#5m#", limit=100)]
    for r in rows:
        r["strategy_name"] = REGISTRY[r["strategy_id"]].name if r.get("strategy_id") in REGISTRY else r.get("strategy_id")
    stale = bool(st and st["stale"])
    return {"root": root, "data_stale": stale,
            "warning": "Data is stale: no new signals should be acted on." if stale else None,
            "state": st, "signals": sorted(rows, key=lambda r: r.get("signal_ts", ""), reverse=True)}


@app.get("/api/v1/signals/history", dependencies=[Depends(auth)])
def signals_history(root: str = "MES", limit: int = Query(200, le=5000)):
    _check_root(root)
    salt = views.signal_history_key(root, "2000-01-01T00:00:00Z", "x").split("#")[0]
    rows = hb.scan_prefix(views.t("signal_history"), f"{salt}#{root}#", limit=limit)
    return [json.loads(c["s:json"]) for _, c in rows]


@app.get("/api/v1/system/status", dependencies=[Depends(auth)])
def system_status():
    act = hb.get_row(views.t("batch_metadata"), "active") or {}
    ver = hb.get_row(views.t("batch_metadata"), act.get("b:batch_version", "-")) or {}
    get = lambda k: json.loads((hb.get_row(views.t("system_metrics"), k) or {}).get("x:json", "null"))
    rs = hb.get_row(views.t("control"), "replay_status") or {}
    rc = hb.get_row(views.t("control"), "replay") or {}
    return {"active_batch": act, "batch_version_record": {k: (json.loads(v) if v[:1] in "[{" else v) for k, v in ver.items()},
            "stream_latest_batch": get("stream#latest"), "stream_progress": get("stream#progress"),
            "replay_control": rc, "replay_status": {k: (json.loads(v) if v[:1] in "[{" else v) for k, v in rs.items()}}


def _control(state: str, speed: Optional[float] = None):
    cells = {"c:state": state, "c:updated": datetime.now(timezone.utc).isoformat()}
    if speed is not None:
        cells["c:speed"] = str(speed)
    hb.put_rows(views.t("control"), {"replay": cells})
    return {"replay": cells}


@app.post("/api/v1/replay/start", dependencies=[Depends(auth)])
def replay_start(speed: float = 100.0, start: str = "2026-11-01", roots: str = "MES,MNQ,MGC"):
    out = _control("running", speed)
    cmd = os.environ.get("QE_REPLAY_CMD")      # set only where the producer can run (cluster master)
    if cmd:
        subprocess.Popen(cmd.format(speed=speed, start=start, roots=roots.replace(",", " ")), shell=True)
        out["launched"] = True
    else:
        out["launched"] = False
        out["note"] = "control row set; a producer must be running on the cluster (python3 replay_producer.py ...)"
    return out


@app.post("/api/v1/replay/pause", dependencies=[Depends(auth)])
def replay_pause():
    return _control("paused")


@app.post("/api/v1/replay/resume", dependencies=[Depends(auth)])
def replay_resume(speed: Optional[float] = None):
    return _control("running", speed)


@app.post("/api/v1/replay/stop", dependencies=[Depends(auth)])
def replay_stop():
    return _control("stopped")


@app.post("/api/v1/backtests", dependencies=[Depends(auth)])
def submit_backtest():
    raise HTTPException(501, "Ad-hoc backtest submission is not implemented in the MVP. Run batch/j2_backtest.py "
                             "(spark-submit) with the desired strategies; results appear under a new batch_version.")

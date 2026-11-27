"""QuantEdge web app (Streamlit). Every number on screen comes from the FastAPI backend (HBase views);
nothing is hard-coded. Run:  streamlit run frontend/app.py   (API at QE_API_URL, default http://localhost:8000)
"""
from __future__ import annotations

import os
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

API = os.environ.get("QE_API_URL", "http://127.0.0.1:8000")
HEAD = {"X-API-Key": os.environ["QE_API_KEY"]} if os.environ.get("QE_API_KEY") else {}
st.set_page_config(page_title="QuantEdge", layout="wide", page_icon="📈")


@st.cache_data(ttl=10)
def get(path: str, **params):
    r = requests.get(API + path, params=params, headers=HEAD, timeout=60)
    if r.status_code != 200:
        return {"_error": f"{r.status_code}: {r.text[:300]}"}
    return r.json()


def post(path: str, **params):
    r = requests.post(API + path, params=params, headers=HEAD, timeout=30)
    get.clear()
    return r.json()


def utc(s):
    return pd.to_datetime(s, utc=True, format="mixed")


DISCLAIMER = ("Research / analysis only — no orders are sent. Backtest results are historical, net of the configured "
              "cost assumptions, and are not a promise of future returns.")

with st.sidebar:
    st.title("QuantEdge")
    health = get("/health")
    if health.get("status") == "ok":
        ab = health["active_batch"]
        st.success(f"Batch view {ab['batch_version']}  \ncutoff {ab['cutoff']} UTC")
    else:
        st.error(f"Backend: {health}")
    page = st.radio("Page", ["Market & Chart", "Strategy Dashboard", "Regime & Loss Analysis", "Signal Center",
                             "System Monitor"])
    insts = get("/api/v1/instruments")
    roots = [i["root"] for i in insts if i["root"] in ("MES", "MNQ", "MGC")] if isinstance(insts, list) else ["MES"]
    root = st.selectbox("Instrument", roots)
    tz = st.selectbox("Display timezone", ["America/Chicago", "America/New_York", "UTC"])
    strategies = get("/api/v1/strategies")
    names = {s["strategy_id"]: s["name"] for s in strategies} if isinstance(strategies, list) else {}
    st.caption(DISCLAIMER)

# ------------------------------------------------------------------------------------------------ Market & Chart
if page == "Market & Chart":
    stt = get("/api/v1/market/regime", root=root)
    c1, c2, c3, c4, c5 = st.columns(5)
    if "_error" not in stt:
        c1.metric(f"{root} last", stt["price"], stt.get("contract"))
        c2.metric("Trend regime", stt["trend"] + (" (strong)" if stt.get("strong") == "True" else ""))
        c3.metric("Volatility regime", stt["vol"])
        c4.metric("Data mode", stt["data_mode"], "STALE" if stt["stale"] else "fresh",
                  delta_color="inverse" if stt["stale"] else "normal")
        c5.metric("Last bar (UTC)", stt["bar_start_utc"][:16].replace("T", " "))
        default_day = utc(stt["bar_start_utc"]).tz_convert("America/Chicago").date()
    else:
        st.info("No speed-layer state yet — start the replay (System Monitor).")
        default_day = date(2026, 10, 30)
    d = st.date_input("Session date", default_day)
    sel = st.multiselect("Strategy markers", list(names), default=["TFO", "ORB_PLAIN"],
                         format_func=lambda k: f"{k} — {names.get(k, k)}")
    bars = get("/api/v1/market/bars", root=root, session_date=d.isoformat())
    df = pd.DataFrame(bars.get("bars", []))
    if df.empty:
        st.warning("No bars for this session in the serving layer (weekend/holiday, or outside the served range).")
    else:
        df["t"] = utc(df["t"]).dt.tz_convert(tz)
        df["ema20"] = df["c"].ewm(span=20, adjust=False).mean()   # display only (strategies compute their own)
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.8, 0.2], vertical_spacing=0.02)
        fig.add_trace(go.Candlestick(x=df["t"], open=df["o"], high=df["h"], low=df["l"], close=df["c"], name=root), 1, 1)
        fig.add_trace(go.Scatter(x=df["t"], y=df["ema20"], name="EMA20", line=dict(width=1)), 1, 1)
        fig.add_trace(go.Bar(x=df["t"], y=df["v"], name="Volume", marker_color="#888"), 2, 1)
        for sid in sel:
            tr = get(f"/api/v1/strategies/{sid}/trades", root=root, limit=500, session_date=d.isoformat())
            rows = (tr.get("batch") or []) + (tr.get("speed") or [])
            t = pd.DataFrame(rows)
            if t.empty:
                continue
            t["entry_ts"], t["exit_ts"] = utc(t["entry_ts"]).dt.tz_convert(tz), utc(t["exit_ts"]).dt.tz_convert(tz)
            for _, x in t.iterrows():
                up = x["direction"] == "long"
                fig.add_trace(go.Scatter(x=[x["entry_ts"]], y=[x["entry_price"]], mode="markers+text",
                                         marker=dict(symbol="triangle-up" if up else "triangle-down", size=13,
                                                     color="green" if up else "red"),
                                         text=[sid], textposition="top center", name=f"{sid} entry"), 1, 1)
                fig.add_trace(go.Scatter(x=[x["exit_ts"]], y=[x["exit_price"]], mode="markers",
                                         marker=dict(symbol="x", size=10, color="black"),
                                         name=f"{sid} exit {x['pnl_r']:+.2f}R ({x['exit_reason']})"), 1, 1)
                fig.add_shape(type="line", x0=x["entry_ts"], x1=x["exit_ts"], y0=x["stop_price"], y1=x["stop_price"],
                              line=dict(color="red", dash="dot", width=1), row=1, col=1)
        fig.update_layout(height=650, xaxis_rangeslider_visible=False, showlegend=True, margin=dict(t=20))
        st.plotly_chart(fig, use_container_width=True)
        st.caption(f"{len(df)} bars · layers: {df['layer'].value_counts().to_dict()} · contract(s): "
                   f"{sorted(df['contract'].dropna().unique())}")

# ------------------------------------------------------------------------------------------------ Dashboard
elif page == "Strategy Dashboard":
    st.header(f"Strategy dashboard — {root} 5m")
    data = get("/api/v1/dashboard", root=root)
    if "_error" in data:
        st.error(data["_error"])
    else:
        rows = []
        for r in data["rows"]:
            a, te, m = r["all"], r["test"], r["merged"]
            rows.append({"strategy": r["strategy_id"], "name": r["name"], "baseline": r["is_baseline"],
                         "trades (batch)": a.get("total_trades", 0), "win rate": a.get("win_rate"),
                         "PF": a.get("profit_factor"), "exp R": a.get("expectancy_r"), "t": a.get("t_stat"),
                         "max DD $": (r["meta"].get("path_metrics_batch_only") or {}).get("max_drawdown_usd"),
                         "test trades": te.get("total_trades", 0), "test exp R": te.get("expectancy_r"),
                         "test evidence": te.get("evidence"),
                         "+speed trades": r["speed_trades"], "exp R incl. speed": m.get("expectancy_r"),
                         "evidence": a.get("evidence"), "version": r["strategy_version"]})
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True, hide_index=True)
        meta = next((r["meta"] for r in data["rows"] if r["meta"]), {})
        st.caption(f"Batch {data['active_batch']['batch_version']} · sample {meta.get('first_date')} → "
                   f"{meta.get('last_date')} · split bounds (validation, test) {meta.get('split_bounds')} · "
                   f"costs {meta.get('costs')} · source {meta.get('source')}. "
                   "Expectancy is in R net of commission and slippage. 'insufficient' = fewer than 30 trades.")
        fig = go.Figure()
        for split in ("train", "validation", "test"):
            fig.add_trace(go.Bar(name=split, x=[r["strategy_id"] for r in data["rows"]],
                                 y=[r[split].get("expectancy_r") for r in data["rows"]]))
        fig.update_layout(barmode="group", title="Expectancy (R / trade) by chronological split", height=400)
        st.plotly_chart(fig, use_container_width=True)

# ------------------------------------------------------------------------------------------------ Loss analysis
elif page == "Regime & Loss Analysis":
    sid = st.selectbox("Strategy", list(names), format_func=lambda k: f"{k} — {names.get(k, k)}",
                       index=list(names).index("TFO") if "TFO" in names else 0)
    split = st.radio("Split", ["all", "train", "validation", "test"], horizontal=True)
    rp = get(f"/api/v1/strategies/{sid}/regime-performance", root=root, split=split)
    if "_error" not in rp:
        reg = pd.DataFrame(rp["regime"])
        if not reg.empty:
            reg[["trend", "vol"]] = reg["value"].str.split("|", expand=True)
            piv = reg.pivot(index="trend", columns="vol", values="expectancy_r")
            cnt = reg.pivot(index="trend", columns="vol", values="total_trades")
            fig = go.Figure(go.Heatmap(z=piv.values, x=list(piv.columns), y=list(piv.index), colorscale="RdYlGn",
                                       zmid=0, text=cnt.values, texttemplate="n=%{text}<br>%{z:.2f}R"))
            fig.update_layout(title=f"{sid}: expectancy (R) by regime at signal time (n = trades)", height=380)
            st.plotly_chart(fig, use_container_width=True)
        st.caption(rp["note"])
    la = get(f"/api/v1/strategies/{sid}/loss-analysis", root=root, split=split)
    if "_error" not in la:
        cols = st.columns(2)
        for k, (dim, g) in enumerate(la["groups"].items()):
            g = pd.DataFrame(g)
            if g.empty:
                continue
            with cols[k % 2]:
                st.subheader(dim)
                st.dataframe(g[["value", "total_trades", "win_rate", "expectancy_r", "expectancy_r_ci95",
                                "profit_factor", "net_profit_usd", "evidence"]], hide_index=True, use_container_width=True)
    tr = get(f"/api/v1/strategies/{sid}/trades", root=root, limit=20000)
    t = pd.DataFrame((tr.get("batch") or []) + (tr.get("speed") or []))
    if not t.empty:
        t["exit_ts"] = utc(t["exit_ts"])
        t = t.sort_values("exit_ts")
        if split != "all":
            t = t[t["split"] == split]
        t["equity"] = t["net_pnl"].cumsum()
        t["dd"] = t["equity"] - t["equity"].cummax()
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.7, 0.3])
        fig.add_trace(go.Scatter(x=t["exit_ts"], y=t["equity"], name="equity $ (1 contract)"), 1, 1)
        fig.add_trace(go.Scatter(x=t["exit_ts"], y=t["dd"], name="drawdown $", fill="tozeroy"), 2, 1)
        fig.update_layout(height=420, title="Equity and drawdown (net of costs)")
        st.plotly_chart(fig, use_container_width=True)
        fig = go.Figure(go.Scatter(x=t["mae_r"], y=t["mfe_r"], mode="markers",
                                   marker=dict(color=(t["pnl_r"] > 0).map({True: "green", False: "red"})),
                                   text=t["exit_reason"]))
        fig.update_layout(title="MAE vs MFE (R) — green = winner", xaxis_title="MAE (R)", yaxis_title="MFE (R)", height=420)
        st.plotly_chart(fig, use_container_width=True)
        st.download_button("Export trades CSV", t.to_csv(index=False), f"{root}_{sid}_trades.csv")

# ------------------------------------------------------------------------------------------------ Signals
elif page == "Signal Center":
    s = get("/api/v1/signals/latest", root=root)
    if s.get("data_stale"):
        st.error(s["warning"])
    if s.get("state"):
        st.info(f"Market regime: trend **{s['state']['trend']}**, volatility **{s['state']['vol']}** · last bar "
                f"{s['state']['bar_start_utc']} · mode {s['state']['data_mode']} · processed "
                f"{s['state']['seconds_since_processed']} s ago")
    sig = pd.DataFrame(s.get("signals", []))
    if sig.empty:
        st.write("No signals yet.")
    else:
        perf = {}
        for sid in sig["strategy_id"].unique():
            p = get(f"/api/v1/strategies/{sid}/performance", root=root, split="test")
            perf[sid] = p.get("batch", {}) if isinstance(p, dict) else {}
        sig["hist test trades"] = sig["strategy_id"].map(lambda k: perf[k].get("total_trades"))
        sig["hist test win rate"] = sig["strategy_id"].map(lambda k: perf[k].get("win_rate"))
        sig["hist test exp R"] = sig["strategy_id"].map(lambda k: perf[k].get("expectancy_r"))
        sig["evidence"] = sig["strategy_id"].map(lambda k: perf[k].get("evidence"))
        show = [c for c in ["signal_status", "strategy_id", "strategy_name", "direction", "signal_ts", "confirmation_ts",
                            "entry_reference", "stop_loss", "take_profit", "risk_reward", "invalidation", "exit_price",
                            "pnl_r", "hist test trades", "hist test win rate", "hist test exp R", "evidence", "data_mode"]
                if c in sig.columns]
        st.dataframe(sig[show], hide_index=True, use_container_width=True)
        st.caption("Historical numbers = out-of-sample (test split) of the active batch view. 'Closed' = most recent "
                   "completed trade of the strategy; Confirmed = signal bar closed, stop order working; Active = in trade.")
    st.subheader("Signal history (speed layer)")
    h = pd.DataFrame(get("/api/v1/signals/history", root=root, limit=300))
    if not h.empty:
        st.dataframe(h[["signal_ts", "strategy_id", "direction", "entry_price", "stop_price", "exit_price", "pnl_r",
                        "exit_reason", "trend_regime", "vol_regime", "data_mode"]], hide_index=True, use_container_width=True)

# ------------------------------------------------------------------------------------------------ System
elif page == "System Monitor":
    s = get("/api/v1/system/status")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Batch layer")
        st.json({"active": s.get("active_batch"), "record": s.get("batch_version_record")})
    with c2:
        st.subheader("Speed layer")
        st.json({"latest micro-batch": s.get("stream_latest_batch"), "streaming progress": s.get("stream_progress")})
    st.subheader("Replay")
    st.json({"control": s.get("replay_control"), "status": s.get("replay_status")})
    b1, b2, b3, b4, sp = st.columns([1, 1, 1, 1, 2])
    speed = sp.select_slider("Speed", [1, 10, 100, 1000], value=100)
    if b1.button("Start"):
        st.write(post("/api/v1/replay/start", speed=speed))
    if b2.button("Pause"):
        st.write(post("/api/v1/replay/pause"))
    if b3.button("Resume"):
        st.write(post("/api/v1/replay/resume", speed=speed))
    if b4.button("Stop"):
        st.write(post("/api/v1/replay/stop"))
    t0 = pd.Timestamp.now()
    h = get("/health")
    st.caption(f"API health {h.get('status')} · HBase round trip {h.get('hbase_ms')} ms")

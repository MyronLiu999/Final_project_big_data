"""Contract specs for the instruments the monitor can watch.

Costs are per contract, round trip, in USD (broker commission + exchange/NFA fees, IBKR-like
tiered pricing for micro futures). Slippage is modelled in ticks on stop orders (entry, stop-out);
limit-order targets fill at the price (but only when price trades THROUGH it, see engine.py).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Instrument:
    symbol: str            # our name, e.g. "MES"
    tick: float            # minimum price increment
    point_value: float     # USD per 1.0 price point per contract
    commission_rt: float   # USD per contract, round trip
    session: tuple[str, str]  # RTH in exchange (Chicago) time: new entries only inside, flat at end
    ib_symbol: str
    ib_exchange: str
    yahoo: str             # Yahoo continuous future (delayed ~10 min, for testing only)
    databento: str         # Databento continuous symbol (GLBX.MDP3)
    description: str = ""
    months: str = ""       # liquid contract months for stitching IB history, e.g. "HMUZ" ("" = built-in default)
    roll_days: int = 0     # roll to the next contract this many days before expiry (0 = built-in default)
    custom: bool = False   # added by the user (saved in data/instruments_custom.json)
    ib_trading_class: str = ""   # when one IB symbol has several sizes, e.g. SI (5000 oz) vs SIL (micro, 1000 oz)

    @property
    def tick_value(self) -> float:
        return self.tick * self.point_value

    def round_tick(self, price: float) -> float:
        return round(round(price / self.tick) * self.tick, 6)


INSTRUMENTS: dict[str, Instrument] = {i.symbol: i for i in [
    Instrument("MES", 0.25, 5.0, 1.24, ("08:30", "15:00"), "MES", "CME", "MES=F", "MES.c.0", "Micro E-mini S&P 500"),
    Instrument("ES", 0.25, 50.0, 4.50, ("08:30", "15:00"), "ES", "CME", "ES=F", "ES.c.0", "E-mini S&P 500"),
    Instrument("MYM", 1.0, 0.5, 1.24, ("08:30", "15:00"), "MYM", "CBOT", "MYM=F", "MYM.c.0", "Micro E-mini Dow"),
    Instrument("YM", 1.0, 5.0, 4.50, ("08:30", "15:00"), "YM", "CBOT", "YM=F", "YM.c.0", "E-mini Dow"),
    Instrument("MNQ", 0.25, 2.0, 1.24, ("08:30", "15:00"), "MNQ", "CME", "MNQ=F", "MNQ.c.0", "Micro E-mini Nasdaq-100"),
    Instrument("NQ", 0.25, 20.0, 4.50, ("08:30", "15:00"), "NQ", "CME", "NQ=F", "NQ.c.0", "E-mini Nasdaq-100"),
    Instrument("M2K", 0.1, 5.0, 1.24, ("08:30", "15:00"), "M2K", "CME", "M2K=F", "M2K.c.0", "Micro Russell 2000"),
    Instrument("MGC", 0.1, 10.0, 1.24, ("07:20", "12:30"), "MGC", "COMEX", "MGC=F", "MGC.c.0", "Micro Gold"),
    Instrument("GC", 0.1, 100.0, 4.50, ("07:20", "12:30"), "GC", "COMEX", "GC=F", "GC.c.0", "Gold"),
    Instrument("MCL", 0.01, 100.0, 1.24, ("08:00", "13:30"), "MCL", "NYMEX", "MCL=F", "MCL.c.0", "Micro WTI Crude"),
    Instrument("CL", 0.01, 1000.0, 4.50, ("08:00", "13:30"), "CL", "NYMEX", "CL=F", "CL.c.0", "WTI Crude"),
    # corn: CBOT day session; trend from the open passed on IB 2024-26 (docs/research_round_2026-11-15.md)
    Instrument("ZC", 0.0025, 5000.0, 4.50, ("08:30", "13:20"), "ZC", "CBOT", "ZC=F", "ZC.c.0", "Corn",
               months="HKNUZ", roll_days=20),
]}


BUILTIN = frozenset(INSTRUMENTS)


def night_session(inst: "Instrument") -> tuple[str, str]:
    """Electronic night session up to the day session, in Chicago time: CME Globex opens 17:00 (stocks, metals,
    energy, rates, FX); CBOT grains trade 19:00-07:45 and reopen at 08:30."""
    if inst.ib_exchange == "CBOT" and inst.session == ("08:30", "13:20"):
        return "19:00", "07:45"
    return "17:00", inst.session[0]
_custom_file = os.path.join("data", "instruments_custom.json")


def set_custom_file(path: str) -> list[str]:
    """Where user-added instruments are kept; loads them. Returns the symbols loaded."""
    global _custom_file
    _custom_file = path
    return load_custom()


def load_custom(path: str | None = None) -> list[str]:
    try:
        with open(path or _custom_file, encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for r in rows:
        if r.get("symbol", "").upper() in BUILTIN:
            continue
        inst = Instrument(**{**r, "symbol": r["symbol"].upper(), "session": tuple(r["session"]), "custom": True})
        INSTRUMENTS[inst.symbol] = inst
        out.append(inst.symbol)
    return out


def _save_custom() -> None:
    os.makedirs(os.path.dirname(_custom_file) or ".", exist_ok=True)
    rows = [{**asdict(i), "session": list(i.session)} for i in INSTRUMENTS.values() if i.custom]
    with open(_custom_file, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)


def add_custom(inst: Instrument) -> Instrument:
    sym = inst.symbol.upper()
    if sym in BUILTIN:
        raise ValueError(f"{sym} 已经是内置品种")
    if inst.tick <= 0 or inst.point_value <= 0:
        raise ValueError("最小跳动和每点价值必须大于 0")
    for t in inst.session:
        h, m = t.split(":")
        if not (0 <= int(h) < 24 and 0 <= int(m) < 60):
            raise ValueError(f"时段格式应为 HH:MM，收到 {t!r}")
    inst = Instrument(**{**asdict(inst), "symbol": sym, "session": tuple(inst.session), "custom": True})
    INSTRUMENTS[sym] = inst
    _save_custom()
    return inst


def remove_custom(symbol: str) -> None:
    sym = symbol.upper()
    if sym in INSTRUMENTS and INSTRUMENTS[sym].custom:
        del INSTRUMENTS[sym]
        _save_custom()


def get(symbol: str) -> Instrument:
    s = symbol.upper().replace("=F", "")
    if s not in INSTRUMENTS:
        load_custom()
    if s not in INSTRUMENTS:
        raise KeyError(f"Unknown instrument {symbol!r}; known: {', '.join(INSTRUMENTS)}")
    return INSTRUMENTS[s]

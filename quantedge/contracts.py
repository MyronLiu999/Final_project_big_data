"""Futures contract calendar: expiries, the contract in use at a time, and the roll calendar.

The existing IB CSVs are a stitched front-contract series without a contract column. The download rule that built
them (TraingReviewAgent monitor/ib_history.py) is deterministic: contract C is used from (expiry(prev) - roll_days)
to (expiry(C) - roll_days). We re-derive the contract per bar from the same rule, using exchange expiry rules:

- CME equity index futures (MES, MNQ, ES, NQ): last trading day = 3rd Friday of the contract month.
- COMEX gold (MGC, GC): last trading day = 3rd-last business day of the contract month.

Exchange holidays are ignored in the expiry calculation (a holiday shifts it by a day at most); every derived
contract is flagged quality_flag="contract_derived" so it is never confused with a contract reported by the vendor.
"""
from __future__ import annotations

from datetime import date, timedelta

MONTH_CODES = "FGHJKMNQUVXZ"


def third_friday(y: int, m: int) -> date:
    d = date(y, m, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def third_last_business_day(y: int, m: int) -> date:
    d = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    n = 0
    while True:
        if d.weekday() < 5:
            n += 1
            if n == 3:
                return d
        d -= timedelta(days=1)


def expiry(root: str, y: int, m: int) -> date:
    if root in ("MGC", "GC"):
        return third_last_business_day(y, m)
    return third_friday(y, m)


def contract_symbol(root: str, y: int, m: int) -> str:
    return f"{root}{MONTH_CODES[m - 1]}{y % 10}"


def contracts(root: str, months: str, start: date, end: date) -> list[tuple[str, date]]:
    """(contract_symbol, expiry) for listed months covering [start, end + 1 year], sorted by expiry."""
    out = []
    for y in range(start.year - 1, end.year + 2):
        for m in range(1, 13):
            if MONTH_CODES[m - 1] in months:
                out.append((contract_symbol(root, y, m), expiry(root, y, m)))
    return sorted(out, key=lambda c: c[1])


def roll_calendar(root: str, months: str, roll_days: int, start: date, end: date) -> list[dict]:
    """One row per contract: the session dates [use_from, use_to) it is the active contract."""
    cons = contracts(root, months, start, end)
    rows = []
    for i in range(1, len(cons)):
        prev_exp, (sym, exp) = cons[i - 1][1], cons[i]
        use_from, use_to = prev_exp - timedelta(days=roll_days), exp - timedelta(days=roll_days)
        if use_to < start or use_from > end + timedelta(days=1):
            continue
        rows.append({"root": root, "contract_symbol": sym, "expiry": exp, "use_from": use_from, "use_to": use_to,
                     "from_contract": cons[i - 1][0], "rule": f"expiry-{roll_days}d", "derived": True})
    return rows


def active_contract(calendar: list[dict], d: date) -> str | None:
    for r in calendar:
        if r["use_from"] <= d < r["use_to"]:
            return r["contract_symbol"]
    return None

"""Configuration: contract specs (configs/instruments.yaml), cost assumptions (configs/costs.yaml), env settings.

Nothing here is hard-coded in strategy code; strategies receive an Instrument built from these files.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:          # cluster executors (Python 3.11) have no pyyaml
    yaml = None

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("QE_CONFIG_DIR", ROOT / "configs"))
CNETID = os.environ.get("QE_CNETID", "mengyuan1")


_CACHE: dict = {}


def _load(name: str) -> dict:
    """YAML from configs/ when available; inside a Spark --py-files zip (no configs dir, no pyyaml on the cluster's
    Python 3.11) the JSON copies packaged by scripts/build_zip.py are used instead (same content)."""
    if name in _CACHE:
        return _CACHE[name]
    path = CONFIG_DIR / name
    if yaml is not None and path.exists():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    else:
        import pkgutil
        data = json.loads(pkgutil.get_data("quantedge", f"_configs/{name.rsplit('.', 1)[0]}.json").decode("utf-8"))
    _CACHE[name] = data
    return data


@dataclass(frozen=True)
class Spec:
    root: str
    exchange: str
    multiplier: float
    tick: float
    listing_months: str
    tz: str
    rth: tuple
    roll_days: int
    commission_rt: float
    slippage_ticks: float
    verified: str


def instrument_specs() -> dict[str, Spec]:
    inst = _load("instruments.yaml")["instruments"]
    costs = _load("costs.yaml")
    out = {}
    for root, d in inst.items():
        c = costs.get("per_contract", {}).get(root, costs.get("default", {}))
        out[root] = Spec(root, d["exchange"], float(d["contract_multiplier"]), float(d["tick_size"]),
                         d.get("listing_months", "HMUZ"), d.get("trading_timezone", "America/Chicago"),
                         tuple(d.get("rth_session", ("08:30", "15:00"))),
                         int(d.get("roll_rule", {}).get("days", 8)),
                         float(c.get("commission_round_trip_usd", 0.0)), float(c.get("slippage_ticks", 1.0)),
                         str(d.get("verified", "unverified")))
    return out


def legacy_instrument(root: str):
    """The vendored engine's Instrument, with tick / multiplier / commission taken from our config files."""
    from dataclasses import replace

    from quantedge.legacy.instruments import get
    s = instrument_specs()[root]
    return replace(get(root), tick=s.tick, point_value=s.multiplier, commission_rt=s.commission_rt,
                   session=tuple(s.rth))


def table(name: str) -> str:
    """Every shared resource carries the CNetID prefix (course rule)."""
    return f"{CNETID}_qe_{name}"


def topic(name: str) -> str:
    return f"{CNETID}.{name}"

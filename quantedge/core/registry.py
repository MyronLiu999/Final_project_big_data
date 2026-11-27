"""Strategy registry: the 13 strategies of the existing monitor (rules unchanged, vendored from TraingReviewAgent
commit f48b6f3) plus one plain baseline (ORB_PLAIN). Every strategy exposes the same plugin contract:

    strategy_id, strategy_version, name, kind ("engine" | "ibs" | "zone"), params (exported), validated_note,
    supported_instruments, timeframe, required_history_days, holding ("intraday" | "multi_day").

`strategy_version` is a hash of (vendored source revision, params): changing a rule or a parameter changes the
version, so results of different rule sets are never mixed in statistics.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from quantedge.legacy.strategies import STRATEGIES as LEGACY

LEGACY_REVISION = "TraingReviewAgent@f48b6f3+wt20261126"

# Plain opening-range breakout: same engine, every Brooks filter switched off, held to the close.
ORB_PLAIN_PARAMS = {"setups": "ORB", "orb_min_atr": 0.0, "orb_max_atr": 999.0, "orb_min_body": 0.0,
                    "orb_min_cp": 0.0, "orb_target_mode": "close", "scale_out": 0.0, "orb_valid_bars": 6}


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    name: str
    kind: str
    params: dict = field(default_factory=dict)
    note: str = ""
    validated_in_prior_research: bool = False
    holding: str = "intraday"
    required_history_days: int = 10
    timeframe: str = "5m"
    is_baseline: bool = False

    @property
    def strategy_version(self) -> str:
        blob = json.dumps({"rev": LEGACY_REVISION, "id": self.strategy_id, "params": self.params}, sort_keys=True)
        return f"{self.strategy_id}-{hashlib.sha1(blob.encode()).hexdigest()[:8]}"

    def export(self) -> dict:
        return {"strategy_id": self.strategy_id, "strategy_version": self.strategy_version, "name": self.name,
                "kind": self.kind, "params": self.params, "holding": self.holding, "timeframe": self.timeframe,
                "required_history_days": self.required_history_days, "is_baseline": self.is_baseline,
                "validated_in_prior_research": self.validated_in_prior_research, "prior_research_note": self.note,
                "source": LEGACY_REVISION}


def _build() -> dict[str, StrategySpec]:
    out = {"ORB_PLAIN": StrategySpec("ORB_PLAIN", "Baseline: plain opening-range breakout (no filters)", "engine",
                                     ORB_PLAIN_PARAMS, "Baseline for TFO: first RTH 5m bar, stop 1 tick beyond in its "
                                     "direction, stop at the other end, flat at the close.", is_baseline=True)}
    for k, s in LEGACY.items():
        kind = {"IBS": "ibs", "ZONE": "zone"}.get(k, "engine")
        params = {} if kind != "engine" else {"setups": s.setups_param}
        out[k] = StrategySpec(k, s.name, kind, params, s.backtest_note, s.validated,
                              holding="multi_day" if k == "IBS" else "intraday",
                              required_history_days=60 if k == "ZONE" else 10,
                              is_baseline=(k == "DT"))
    return out


REGISTRY: dict[str, StrategySpec] = _build()
MVP_STRATEGIES = ("ORB_PLAIN", "TFO", "PB")   # baseline + the two confirmed price-action strategies
SCREENSHOT_SET = tuple(k for k in REGISTRY)    # the 13 monitor strategies + baseline

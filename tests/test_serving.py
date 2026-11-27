from __future__ import annotations

from quantedge.core import metrics
from quantedge.serving import views


def _t(exit_ts, r, usd, tid):
    return {"exit_ts": exit_ts, "pnl_r": r, "net_pnl": usd, "commission": 1.24, "trade_id": tid}


def test_merge_counts_only_after_cutoff_and_is_idempotent():
    batch = metrics.from_trades([_t("2026-10-30T15:00:00Z", 1.0, 10, "a")])
    speed = [_t("2026-10-31T20:00:00Z", 5.0, 50, "old"),        # already inside the batch window -> ignored
             _t("2026-11-03T15:00:00Z", -1.0, -10, "b")]
    merged, used = views.merge_batch_and_speed(batch, speed, "2026-11-01T00:00:00")
    assert used == 1 and merged["n"] == 2 and merged["sum_usd"] == 0
    # replaying the same speed rows (same trade ids -> same HBase rows) gives the same answer
    again, _ = views.merge_batch_and_speed(batch, speed, "2026-11-01T00:00:00")
    assert again == merged


def test_version_switch_no_double_count():
    """After a new batch absorbs the speed trades, merged totals are unchanged (E3 in the report checks this live)."""
    old_batch = [_t("2026-10-30T15:00:00Z", 1.0, 10, "a")]
    speed = [_t("2026-11-03T15:00:00Z", -1.0, -10, "b"), _t("2026-11-04T15:00:00Z", 2.0, 20, "c")]
    before, _ = views.merge_batch_and_speed(metrics.from_trades(old_batch), speed, "2026-11-01T00:00:00")
    new_batch = metrics.from_trades(old_batch + speed)
    after, used = views.merge_batch_and_speed(new_batch, speed, "2026-11-14T00:00:00")
    assert used == 0 and metrics.finalize(before) == metrics.finalize(after)


def test_signal_history_key_latest_first_and_salted():
    k1 = views.signal_history_key("MES", "2026-11-03T15:00:00Z", "x")
    k2 = views.signal_history_key("MES", "2026-11-04T15:00:00Z", "y")
    assert k2 < k1                                   # newer sorts first in a prefix scan
    assert k1.split("#")[0] == k2.split("#")[0]      # same salt bucket per instrument
    assert 0 <= int(k1.split("#")[0]) < views.SALT_BUCKETS


def test_table_names_carry_cnetid():
    assert views.t("strategy_perf").startswith("mengyuan1_qe_")

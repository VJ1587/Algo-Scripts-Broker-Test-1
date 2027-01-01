"""Trading Desk seventh-review scenario for PR #3."""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402

# 2026-03-15 is a US/EU mismatch day. 18:00 New York is 22:00 UTC.
NOW = pd.Timestamp("2026-03-15 22:00:00", tz="UTC")
# An NY+7 server stamps 17:00 New York as 00:00 server time.
STALE_SERVER_STAMP = int(pd.Timestamp("2026-03-16 00:00:00", tz="UTC").timestamp())


def test_unconfirmed_mismatch_does_not_treat_a_1700_tick_as_fresh_at_1800():
    assert rl.is_dst_mismatch(NOW)
    assert rl.unconfirmed_mismatch("unconfirmed", NOW)
    converted = sc.mt5_to_utc([STALE_SERVER_STAMP], 2)[0]
    # The old dual-clock check accepted this one-hour-old tick as fresh under UTC+2.
    assert abs((NOW - converted).total_seconds()) <= 180
    assert not rl.unconfirmed_mismatch("eu", NOW)
    assert not rl.unconfirmed_mismatch("ny_plus_7", NOW)
    # Day boundary stays on the later 18:00 NY rule when the tick is ignored.
    before = pd.Timestamp("2026-03-15 17:30", tz="America/New_York")
    after = pd.Timestamp("2026-03-15 18:00", tz="America/New_York")
    assert rl.server_day_id(before, dst_rule="unconfirmed") != rl.server_day_id(after, dst_rule="unconfirmed")
    gate = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    script = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    assert "unconfirmed_mismatch" in gate and "unconfirmed_mismatch" in script
    assert 'settings = ["ny_close", 2]' not in gate
    assert 'candidates = ["ny_close", 2]' not in script
    assert "not midnight" in script

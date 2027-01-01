"""Trading Desk targeted check: unconfirmed mismatch deal day."""
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402

# EU server, 2026-03-16. A -$60 loss closed at 18:30 New York. Checked at 19:00 New York.
CLOSE_NY = pd.Timestamp("2026-03-16 18:30", tz="America/New_York")
NOW_NY = pd.Timestamp("2026-03-16 19:00", tz="America/New_York")


def eu_server_stamp(ny_time) -> int:
    """EU mismatch server is UTC+2. MT5 stores that wall clock as if it were UTC."""
    utc = ny_time.tz_convert("UTC")
    server_wall = utc + pd.Timedelta(hours=2)
    return int(server_wall.timestamp())


def realized_under(rule: str) -> Decimal:
    stamp = eu_server_stamp(CLOSE_NY)
    setting = 2 if rule == "eu" else "ny_close"
    if rule == "unconfirmed":
        counted = False
        for clock, clock_rule in ((2, "eu"), ("ny_close", "ny_plus_7")):
            converted = sc.mt5_to_utc([stamp], clock)[0]
            if rl.deal_counts_as_today(converted, NOW_NY, "unconfirmed") and str(rl.server_day_id(converted, dst_rule=clock_rule)) == str(rl.server_day_id(NOW_NY, dst_rule=clock_rule)):
                counted = True
        return Decimal("60") if counted else Decimal(0)
    converted = sc.mt5_to_utc([stamp], setting)[0]
    if str(rl.server_day_id(converted, dst_rule=rule)) == str(rl.server_day_id(NOW_NY, dst_rule=rule)):
        return Decimal("60")
    return Decimal(0)


def test_eu_server_loss_at_1830_counts_under_unconfirmed_mismatch():
    assert rl.is_dst_mismatch(NOW_NY)
    assert realized_under("eu") == Decimal("60")
    assert realized_under("ny_plus_7") == Decimal("60")
    assert realized_under("unconfirmed") == Decimal("60")
    # NY+7 conversion of the EU stamp lands at 17:30 NY, which the later-boundary day excludes.
    wrong = sc.mt5_to_utc([eu_server_stamp(CLOSE_NY)], "ny_close")[0]
    assert wrong.tz_convert("America/New_York").hour == 17
    assert str(rl.server_day_id(wrong, dst_rule="unconfirmed")) != str(rl.server_day_id(NOW_NY, dst_rule="unconfirmed"))


def test_snapshot_checks_env_and_connection_before_unconfirmed_skip():
    src = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    skip = src.index("unconfirmed mismatch week")
    assert src.index("FOREXCOM_LOGIN") < skip
    assert src.index("terminal is not connected") < skip

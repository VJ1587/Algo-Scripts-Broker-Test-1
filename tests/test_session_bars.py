"""Session-bar tests: NY 17:00 resample, Friday week close, DST transitions."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scanner as sc  # noqa: E402
import session_bars as sess  # noqa: E402
import broker_v11_algo as bv  # noqa: E402


def _h1(start_utc, periods):
    idx = pd.date_range(start_utc, periods=periods, freq="1h", tz="UTC")
    n = len(idx)
    return pd.DataFrame({"open": range(n), "high": range(1, n + 1), "low": range(n),
                         "close": range(n)}, index=idx, dtype=float)


def test_h4_and_d1_anchor_on_ny_close_in_summer():
    # 2026-07-06 17:00 NY = 21:00 UTC
    df = _h1("2026-07-06 21:00", 30)
    h4 = sc.resample_ny_close(df, "4H")
    d1 = sc.resample_ny_close(df, "D")
    assert h4.index[0] == pd.Timestamp("2026-07-06 21:00", tz="UTC")
    assert d1.index[0] == pd.Timestamp("2026-07-06 21:00", tz="UTC")
    assert all(ts.tz_convert("America/New_York").hour in (17, 21, 1, 5, 9, 13) for ts in h4.index)
    assert all(ts.tz_convert("America/New_York").hour == 17 for ts in d1.index)


def test_h4_and_d1_anchor_on_ny_close_in_winter():
    # 2026-12-07 17:00 NY = 22:00 UTC
    df = _h1("2026-12-07 22:00", 30)
    h4 = sc.resample_ny_close(df, "4H")
    d1 = sc.resample_ny_close(df, "D")
    assert h4.index[0] == pd.Timestamp("2026-12-07 22:00", tz="UTC")
    assert d1.index[0] == pd.Timestamp("2026-12-07 22:00", tz="UTC")
    assert d1.index[0].tz_convert("America/New_York").hour == 17


def test_resample_across_spring_dst_keeps_ny_close():
    # US spring forward 2026-03-08. Session open Saturday is closed; use Friday 17:00 EST
    # through Monday. Friday 2026-03-06 17:00 EST = 22:00 UTC; Monday 17:00 EDT = 21:00 UTC.
    df = _h1("2026-03-06 22:00", 80)
    d1 = sc.resample_ny_close(df, "D")
    ny_hours = [ts.tz_convert("America/New_York").hour for ts in d1.index]
    assert ny_hours and all(h == 17 for h in ny_hours)
    # After the change the next Sunday/Monday open is 21:00 UTC, not 22:00.
    assert pd.Timestamp("2026-03-08 21:00", tz="UTC") in d1.index or pd.Timestamp("2026-03-09 21:00", tz="UTC") in set(d1.index)


def test_resample_across_fall_dst_keeps_ny_close():
    # US fall back 2026-11-01. Friday 2026-10-30 17:00 EDT = 21:00 UTC.
    df = _h1("2026-10-30 21:00", 80)
    d1 = sc.resample_ny_close(df, "D")
    assert all(ts.tz_convert("America/New_York").hour == 17 for ts in d1.index)
    # After fall-back, 17:00 NY is 22:00 UTC.
    assert pd.Timestamp("2026-11-01 22:00", tz="UTC") in d1.index or pd.Timestamp("2026-11-02 22:00", tz="UTC") in set(d1.index)


def test_weekly_recognizes_friday_session_after_ny_plus_7():
    # Thursday 17:00 NY is the Friday session open once MT5 stamps are converted.
    opens = pd.DatetimeIndex([
        "2026-10-04 17:00",  # Sunday -> Monday session
        "2026-10-05 17:00",
        "2026-10-06 17:00",
        "2026-10-07 17:00",
        "2026-10-08 17:00",  # Thursday 17:00 = Friday session
    ]).tz_localize("America/New_York").tz_convert("UTC")
    dfd = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}, index=opens)
    # Old bug: UTC dayofweek of Thursday 21:00 is Thursday (3), so Friday was never seen.
    assert list(opens.day_of_week)[-1] != 4
    wk = sc.weekly_from_daily(dfd)
    assert len(wk) == 1


def test_weekly_drops_week_until_friday_session():
    opens = pd.DatetimeIndex([
        "2026-10-04 17:00", "2026-10-05 17:00", "2026-10-06 17:00",
    ]).tz_localize("America/New_York").tz_convert("UTC")
    dfd = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}, index=opens)
    assert sc.weekly_from_daily(dfd).empty


def test_mt5_summer_and_winter_still_map_to_ny_close():
    summer = int(pd.Timestamp("2026-10-06 00:00").timestamp())
    winter = int(pd.Timestamp("2026-12-07 00:00").timestamp())
    out = sc.mt5_to_utc([summer, winter], "ny_close")
    assert out[0] == pd.Timestamp("2026-10-05 21:00", tz="UTC")
    assert out[1] == pd.Timestamp("2026-12-06 22:00", tz="UTC")


def test_mt5_fall_back_hour_keeps_both_sides_when_ordered():
    # Server = NY+7. First 01:30 EDT -> 08:30 server; second 01:30 EST -> 09:30 server.
    # Ordered series walks 01:00/01:30 twice: first EDT, then EST. Both sides are kept.
    stamps = [
        int(pd.Timestamp("2026-11-01 08:00:00").timestamp()),  # 01:00 EDT
        int(pd.Timestamp("2026-11-01 08:30:00").timestamp()),  # 01:30 EDT
        int(pd.Timestamp("2026-11-01 08:00:00").timestamp()),  # 01:00 EST
        int(pd.Timestamp("2026-11-01 08:30:00").timestamp()),  # 01:30 EST
    ]
    out = sc.mt5_to_utc(stamps, "ny_close")
    assert list(out) == [
        pd.Timestamp("2026-11-01 05:00", tz="UTC"),
        pd.Timestamp("2026-11-01 05:30", tz="UTC"),
        pd.Timestamp("2026-11-01 06:00", tz="UTC"),
        pd.Timestamp("2026-11-01 06:30", tz="UTC"),
    ]


def test_mt5_lone_fall_back_stamp_is_not_silently_assigned():
    lone = int(pd.Timestamp("2026-11-01 08:30:00").timestamp())
    with pytest.raises(sess.AmbiguousServerTime):
        sc.mt5_to_utc([lone], "ny_close")


def test_mt5_spring_forward_missing_hour_does_not_crash_series():
    # 02:30 NY does not exist on 2026-03-08. Server 09:30 = 02:30 NY.
    before = int(pd.Timestamp("2026-03-08 08:30:00").timestamp())  # 01:30 EST
    missing = int(pd.Timestamp("2026-03-08 09:30:00").timestamp())  # 02:30 missing
    after = int(pd.Timestamp("2026-03-08 10:30:00").timestamp())   # 03:30 EDT
    out = sc.mt5_to_utc([before, missing, after], "ny_close")
    assert len(out) == 3
    assert out[0] == pd.Timestamp("2026-03-08 06:30", tz="UTC")
    assert out[2] == pd.Timestamp("2026-03-08 07:30", tz="UTC")


def test_broker_resample_uses_ny_close_not_utc_midnight():
    idx = pd.date_range("2026-07-06 21:00", periods=12, freq="1h", tz="UTC")
    quotes = pd.DataFrame({
        "bid_open": 1.0, "bid_high": 1.1, "bid_low": 0.9, "bid_close": 1.0,
        "ask_open": 1.0, "ask_high": 1.1, "ask_low": 0.9, "ask_close": 1.0,
    }, index=idx)
    h4 = bv.resample_quotes(quotes, "4h")
    d1 = bv.resample_quotes(quotes, "24h")
    assert h4.index[0] == pd.Timestamp("2026-07-06 21:00", tz="UTC")
    assert d1.index[0] == pd.Timestamp("2026-07-06 21:00", tz="UTC")
    assert h4.index[0].hour != 0

"""fcs-1 playbook engine: 50% trigger, stop below 61.8, TP1 choice, partial accounting, structure rules, causality."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "kl_fib" / "tests"))

from fib_swing import engine as F  # noqa: E402
from test_position import uptrend_then  # noqa: E402

ANY = {"min_conf": 1}   # geometry tests: the fib touch alone qualifies


def last_leg_signals(r, a=1.20, b=1.30):
    s = r["signals"]
    return s[((s.a - a).abs() < 0.01) & ((s.b - b).abs() < 0.01)] if len(s) else s


def test_pullback_to_55pct_signals_long_with_stop_below_618():
    r = F.simulate(uptrend_then(1.245, 1.34), "EURUSD", "utc", "2H", cfg=ANY)
    s = last_leg_signals(r)
    assert len(s) == 1
    x = s.iloc[0]
    l618 = x.b - 0.618 * (x.b - x.a)
    assert x.side == 1 and x.deep >= 0.5 - 0.01
    assert x.stop < l618 and abs(x.stop - (l618 - 0.0003)) < 1e-9
    assert x.entry > x.stop
    assert x.tp1 == min(x.tp1_ext27, x.tp1_next_major) if x.tp1_next_major > x.entry else x.tp1 == x.tp1_ext27


def test_pullback_short_of_50pct_does_not_signal():
    r = F.simulate(uptrend_then(1.27, 1.34), "EURUSD", "utc", "2H", cfg=ANY)   # about 30% retracement
    assert len(last_leg_signals(r)) == 0


def test_min_conf_three_is_respected():
    r = F.simulate(uptrend_then(1.245, 1.34), "EURUSD", "utc", "2H")
    s = r["signals"]
    assert not len(s) or (s.conf >= 3).all()
    assert not len(s) or (s.c_fib == 1).all()


def test_partial_accounting():
    r = F.simulate(uptrend_then(1.245, 1.34), "EURUSD", "utc", "2H", cfg={**ANY, "partial": 0.75})
    t = r["trades"]
    t = t[t.reason != "open"] if len(t) else t
    hit = t[t.tp1_at.notna()] if len(t) else t
    assert len(hit), "no trade reached TP1"
    for x in hit.itertuples():
        r1 = x.side * (x.tp1 - x.entry) / x.risk
        rx = x.side * (x.exit_price - x.entry) / x.risk
        assert abs(x.gross_r - (0.75 * r1 + 0.25 * rx)) < 1e-9


@pytest.mark.parametrize("tf", ["1H", "2H", "4H"])
def test_no_lookahead(tf):
    h1 = uptrend_then(1.245, 1.34)
    full = F.simulate(h1, "EURUSD", "utc", tf, cfg=ANY)["signals"]
    cut = h1.index[int(len(h1) * 0.8)]
    part = F.simulate(h1.loc[h1.index < cut], "EURUSD", "utc", tf, cfg=ANY)["signals"]
    if len(part):
        early = full[full.signal_at <= str(cut)]
        pd.testing.assert_frame_equal(part.reset_index(drop=True), early.reset_index(drop=True), check_dtype=False)


def test_sessions():
    assert F.session_of(pd.Timestamp("2026-12-09 03:00", tz="UTC")) == "Asia"
    assert F.session_of(pd.Timestamp("2026-12-09 13:00", tz="UTC")) == "London+New York"
    assert F.session_ok("USDJPY", "Asia") and not F.session_ok("EURUSD", "Asia")


def test_run_reports_every_timeframe_without_raising():
    out = F.run(uptrend_then(1.245, 1.34).iloc[:50], "EURUSD")
    assert set(out["tracks"]) == {"2H", "1H", "4H"} and out["version"] == F.VERSION


def test_min_stop_atr_blocks_signals_with_a_stop_too_close():
    # [fcs-1.1.0] every signal keeps the stop at least min_stop_atr x ATR(14) from the entry close
    h1 = uptrend_then(1.245, 1.34)
    base = F.simulate(h1, "EURUSD", "utc", "2H", cfg={**ANY, "min_stop_atr": 0.0})["signals"]
    huge = F.simulate(h1, "EURUSD", "utc", "2H", cfg={**ANY, "min_stop_atr": 1e6})["signals"]
    assert len(base) >= 1 and len(huge) == 0
    r = F.simulate(h1, "EURUSD", "utc", "2H", cfg=ANY)
    from kl_fib import engine as kle
    b = kle.aggregate(h1.assign(spread_mean=0.0), "2h", "utc")
    atr = pd.Series(kle.atr14(*b[["high", "low", "close"]].to_numpy(float).T), index=[t.isoformat() for t in b.index])
    for _, x in r["signals"].iterrows():
        assert x.risk >= 0.5 * atr[x.bar_at] - 1e-12


def test_default_min_stop_atr():
    assert F.DEFAULTS["min_stop_atr"] == 0.5 and F.VERSION.startswith("fcs-1.1.0")

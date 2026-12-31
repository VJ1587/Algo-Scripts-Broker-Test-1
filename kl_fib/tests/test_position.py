"""Position track pos-1.0.0 (4H / Daily legs): leg geometry, trigger, Daily-close invalidation, causality."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from kl_fib import position as P  # noqa: E402


def h1_path(points, hours_per_leg=48, start="2024-01-01", noise=0.0003, seed=0):
    """H1 bars that walk linearly through the given price points (Mon-Fri only), small seeded noise."""
    rng = np.random.default_rng(seed)
    path = np.concatenate([np.linspace(a, b, hours_per_leg, endpoint=False) for a, b in zip(points[:-1], points[1:])])
    idx = pd.date_range(start, periods=len(path) * 2, freq="h", tz="UTC")
    idx = idx[idx.day_of_week < 5][:len(path)]
    c = path + rng.normal(0, noise, len(path))
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) + np.abs(rng.normal(0, noise, len(c)))
    lo = np.minimum(o, c) - np.abs(rng.normal(0, noise, len(c)))
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c}, index=idx)


def uptrend_then(pullback_to, after):
    # stair-step uptrend (HH/HL on the Daily), a final leg 1.20 -> 1.30, then a pullback and the given continuation
    pts = [1.00, 1.10, 1.05, 1.15, 1.10, 1.20, 1.15, 1.25, 1.20, 1.30, pullback_to, after]
    return h1_path(pts, hours_per_leg=120)


def test_leg_of_picks_latest_swing_pair():
    from market_structure import Pivot
    seq = [Pivot(1, "L", 1.0, 3), Pivot(5, "H", 2.0, 8), Pivot(9, "L", 1.5, 12)]
    a, b = P.leg_of(seq, 1)
    assert (a.price, b.price) == (1.0, 2.0)
    a, b = P.leg_of(seq, -1)
    assert (a.price, b.price) == (2.0, 1.5)


def test_daily_pullback_to_382_signals_long():
    h1 = uptrend_then(1.258, 1.34)          # 38.2 of 1.20 -> 1.30 is 1.2618
    r = P.simulate_track(h1, "EURUSD", "utc", "D")
    s = r["signals"]
    assert len(s), "no Daily position signal"
    last = s.iloc[-1]
    assert last.side == 1 and abs(last.b - 1.30) < 0.01 and abs(last.a - 1.20) < 0.01
    assert last.deep >= 0.382 and last.stop < 1.2214 and last.c_bias == 1 and last.conf >= 3


def test_close_beyond_786_alone_does_not_invalidate():
    """pos-1.1.0: no limit on the fib levels; a pullback below the 78.6 that holds A stays alive."""
    h1 = uptrend_then(1.205, 1.21)          # 78.6 of 1.20 -> 1.30 is 1.2214; A (1.20) holds
    lv = P.simulate_track(h1, "EURUSD", "utc", "D")["latest"]
    assert abs(lv["b"] - 1.30) < 0.01 and lv["state"] != -1


def test_structure_check_long_and_short():
    assert P.structure_check(1, 1.20, 1.30, 1.199) == -1      # long: close below A = lower low
    assert P.structure_check(1, 1.20, 1.30, 1.301) == -4      # long: close above B before entry
    assert P.structure_check(1, 1.20, 1.30, 1.215) is None    # below the 78.6 (1.2214) but A holds
    assert P.structure_check(-1, 1.30, 1.20, 1.301) == -1     # short: close above A
    assert P.structure_check(-1, 1.30, 1.20, 1.199) == -4
    assert P.structure_check(-1, 1.30, 1.20, 1.285) is None


@pytest.mark.parametrize("tf", ["4H", "D"])
def test_no_lookahead(tf):
    h1 = uptrend_then(1.258, 1.34)
    full = P.simulate_track(h1, "EURUSD", "utc", tf)["signals"]
    cut = h1.index[int(len(h1) * 0.8)]
    part = P.simulate_track(h1.loc[h1.index < cut], "EURUSD", "utc", tf)["signals"]
    if len(part):
        early = full[full.signal_at <= str(cut)] if len(full) else full
        pd.testing.assert_frame_equal(part.reset_index(drop=True)[early.columns].iloc[:len(early)],
                                      early.reset_index(drop=True), check_dtype=False)


def test_run_never_raises_and_reports_both_tracks():
    out = P.run(h1_path([1.0, 1.01], hours_per_leg=10), "EURUSD")
    assert set(out["tracks"]) == {"4H", "D"} and out["version"] == P.POSITION_VERSION

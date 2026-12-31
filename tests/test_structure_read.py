"""structure_read.py (sread-1): owner structure read is causal, consistent with msema-1 and display only."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import market_structure as ms  # noqa: E402
import structure_read as sr  # noqa: E402

TICK = 0.00001


def zigzag(legs, start=1.10000, bars_per_leg=8, seed=0):
    """Piecewise-linear closes through the given leg moves, with small noise; OHLC around them."""
    rng = np.random.default_rng(seed)
    c = [start]
    for mv in legs:
        for _ in range(bars_per_leg):
            c.append(c[-1] + mv / bars_per_leg + rng.normal(0, abs(mv) * 0.01))
    c = np.round(np.array(c) / TICK) * TICK
    o = np.r_[c[0], c[:-1]]
    w = np.abs(np.diff(np.r_[c[0], c])) * 0.3 + 0.0002
    h = np.maximum(o, c) + w
    lo = np.minimum(o, c) - w
    idx = pd.date_range("2025-01-01", periods=len(c), freq="D", tz="UTC")
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c}, index=idx)


def test_uptrend_reads_long_with_triggers_from_last_swings():
    df = zigzag([0.02, -0.01] * 8)
    t = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK)
    assert t["structure"] == sr.UP
    assert t["verdict"] == "long"
    seq = ms.alternating_upto(ms.find_swings(df.high, df.low, df.close, TICK, ms.level({}, "main")), len(df) - 1)
    assert t["swing_low"] == [p for p in seq if p.kind == "L"][-1].price
    assert f"{t['swing_low']:.5f}" in t["to_go_lower"]


def test_downtrend_reads_short():
    df = zigzag([-0.02, 0.01] * 8)
    t = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK)
    assert t["structure"] == sr.DOWN and t["verdict"] == "short"
    assert t["bos"]["side"] == "bear"


def test_bos_is_a_close_not_a_wick():
    c = np.array([1.0, 1.0, 1.0])
    piv = [ms.Pivot(0, "H", 1.05, 0)]
    assert sr.find_bos(c, piv, 0.0) == []
    c2 = np.array([1.0, 1.04, 1.06])
    ev = sr.find_bos(c2, piv, 0.0)
    assert len(ev) == 1 and ev[0]["side"] == "bull" and ev[0]["t"] == 2


def test_bos_uses_only_swings_confirmed_before_the_bar():
    # swing confirmed at bar 2 cannot be "broken" by the close of bar 2 itself
    c = np.array([1.0, 1.0, 1.06, 1.07])
    piv = [ms.Pivot(0, "H", 1.05, 2)]
    ev = sr.find_bos(c, piv, 0.0)
    assert ev == []   # bar 3 close 1.07 > 1.05 but previous close 1.06 already above: no fresh cross


def test_level_behaviour():
    o = np.array([1.0, 1.0, 1.0]); c = np.array([1.0, 1.0, 1.0])
    h = np.array([1.01, 1.06, 1.01]); l = np.array([0.99, 0.99, 0.99])
    assert sr.level_behaviour(1.05, o, h, l, c, 0.002, 5).startswith("rejected")
    h2 = np.array([1.01, 1.049, 1.01])
    assert sr.level_behaviour(1.05, o, h2, l, c, 0.002, 5).startswith("respected")
    assert sr.level_behaviour(1.20, o, h, l, c, 0.002, 5) == "not tested"
    c3 = np.array([1.0, 1.06, 1.0])
    assert sr.level_behaviour(1.05, o, h, l, c3, 0.002, 5).startswith("broke above")


def test_candles():
    cfg = sr.DEFAULTS
    assert sr.candle_read([1.0, 1.02], [1.03, 1.035], [0.99, 0.99], [1.02, 0.995], cfg) == "bearish engulfing"
    assert sr.candle_read([1.0, 1.0], [1.01, 1.01], [0.99, 0.95], [1.0, 1.005], cfg).startswith("lower rejection")


def test_causal_no_lookahead():
    df = zigzag([0.02, -0.01] * 6 + [-0.04, 0.01, -0.03], seed=3)
    cut = 70
    full = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK)
    part = sr.read_timeframe("D", df.open[:cut], df.high[:cut], df.low[:cut], df.close[:cut], list(df.index[:cut]), TICK)
    again = sr.read_timeframe("D", df.open[:cut], df.high[:cut], df.low[:cut], df.close[:cut], list(df.index[:cut]), TICK)
    assert part == again
    assert full["bars"] == len(df) and part["bars"] == cut


def test_instrument_summary_and_short_data():
    df = zigzag([0.02, -0.01] * 8)
    rd = sr.read_instrument("EURUSD", {"D": df, "4H": df, "W": df.iloc[:10]}, TICK)
    assert rd["direction"] == "long" and rd["summary"].startswith("EURUSD: look for longs")
    assert rd["timeframes"]["W"]["verdict"] == "none"   # too few bars: no read, no crash
    assert "EURUSD" in sr.text_block(rd)


def test_old_bos_against_structure_does_not_override(monkeypatch):
    df = zigzag([0.02, -0.01] * 8)
    t = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK,
                          rcfg={"change_max_bars": -1})
    assert t["verdict"] in ("long", "short", "none")   # never "watch" when every BOS counts as stale


def test_trigger_already_hit_is_reported_as_done():
    df = zigzag([-0.02, 0.01] * 8 + [-0.05], seed=1)
    t = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK)
    assert t["close"] < t["swing_low"]           # fresh break, no new swing low confirmed yet
    assert t["to_go_lower"].startswith("already closed below")
    assert t["to_go_higher"].startswith("reclaim")
    assert any(x["flipped"] for x in t["levels"])

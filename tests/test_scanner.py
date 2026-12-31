"""Unit tests for scanner.py. Run: python -m pytest -q"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scanner as sc  # noqa: E402

CFG = sc.load_config(Path(__file__).resolve().parents[1] / "scanner_config.yaml")
UNIVERSE = {i.symbol: i for i in sc.build_universe(CFG)}


def bars(h, l, o=None, c=None, start="2026-01-01", freq="4h"):
    n = len(h)
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    h, l = np.asarray(h, float), np.asarray(l, float)
    c = (h + l) / 2 if c is None else np.asarray(c, float)
    o = c if o is None else np.asarray(o, float)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, index=idx)


# --------------------------------------------------------------- universe
def test_universe_has_37_instruments_and_grids():
    assert len(UNIVERSE) == 37
    assert UNIVERSE["USDJPY"].grid_major == 5.0 and UNIVERSE["USDJPY"].tick == 0.001
    assert UNIVERSE["EURUSD"].grid_major == 0.05 and UNIVERSE["EURUSD"].grid_mid == 0.025
    assert UNIVERSE["CL"].grid_mid == 2.5 and UNIVERSE["GC"].fut_contract == 1
    cu = UNIVERSE["XCUUSD"]
    assert cu.asset == "copper" and cu.grid_major == 0.5 and cu.cot == "COPPER" and cu.fut_contract is None
    assert sc.setup_kind(cu) == "a_only" and sc.uses_weekly(cu) and cu.sentiment_legs == [("COPPER", +1)]
    hg = UNIVERSE["HG"]
    assert hg.asset == "copper" and hg.group == "Futures" and hg.fut_contract == 1 and hg.roll == "hg"
    assert (hg.tv_symbol, hg.tv_exchange, hg.tick) == ("HG", "COMEX", 0.0005) and hg.underlying == cu.underlying
    nq = UNIVERSE["NQ"]
    assert nq.asset == "ndx" and nq.grid_major == 500 and nq.grid_mid == 250 and nq.cot == "NDX" and nq.roll == "nq"
    assert (nq.tv_symbol, nq.tv_exchange, nq.tick) == ("NQ", "CME_MINI", 0.25)
    assert sc.setup_kind(nq) == "a_only" and sc.uses_weekly(nq) and nq.sentiment_legs == [("SPX", +1)]
    assert CFG["trade_plan"]["entry_width"]["ndx"] == 20.0 and CFG["cot"]["markets"]["NDX"]["code"] == "209742"
    assert all("ndx" in w for w in CFG["sentiment"]["theme_weights"].values())
    assert {"nq", "hg"} <= set(CFG["roll_rules"])


# --------------------------------------------------------------- indicators
def test_ema_seed_and_recursion():
    v = np.arange(1, 11, dtype=float)
    e = sc.ema(v, 3)
    assert np.isnan(e[1]) and e[2] == pytest.approx(2.0)
    assert e[3] == pytest.approx(0.5 * 4 + 0.5 * 2.0)


def test_atr_seed_uses_first_n_true_ranges():
    df = bars([2] * 20, [1] * 20, c=[1.5] * 20, freq="1h")
    a = sc.atr(df, 14)
    assert np.isnan(a[13]) and a[14] == pytest.approx(1.0) and a[19] == pytest.approx(1.0)


# --------------------------------------------------------------- structure (msema-1)
import market_structure as ms  # noqa: E402

T = 0.01                                            # tick for the hand built series below
INT = ms.level(CFG, "internal")                     # 2 / 2 bars, ATR x 1.0, 5 ticks
MAIN = ms.level(CFG, "main")                        # 4 / 4 bars, ATR x 1.5, 10 ticks


def swings(df, which="internal", tick=T):
    return sc.find_swings(df, CFG, tick, which)


def test_structure_config_is_the_extracted_definition():
    assert (INT.left_bars, INT.right_bars, INT.atr_length, INT.atr_mult, INT.fixed_ticks, INT.mode) == \
        (2, 2, 14, 1.0, 5, "Max of ATR/Fixed")
    assert (MAIN.left_bars, MAIN.right_bars, MAIN.atr_length, MAIN.atr_mult, MAIN.fixed_ticks, MAIN.mode) == \
        (4, 4, 14, 1.5, 10, "Max of ATR/Fixed")
    assert ms.structure_cfg(CFG)["equal_tolerance_ticks"] == 5 and "pivot_width" not in CFG["features"]
    bad = {"structure": {"main": {"mode": "Nearest"}}}
    with pytest.raises(ValueError):
        ms.level(bad, "main")


def test_confirmation_distance_modes():
    lv = ms.SwingLevel(2, 2, True, 14, 1.5, 10, "Max of ATR/Fixed")
    assert ms.confirmation_distance(1.0, lv, T) == pytest.approx(1.5)                     # ATR wins
    assert ms.confirmation_distance(0.01, lv, T) == pytest.approx(0.10)                   # fixed wins
    assert ms.confirmation_distance(float("nan"), lv, T) == pytest.approx(0.10)           # no ATR yet: fixed
    atr_only = ms.SwingLevel(2, 2, True, 14, 1.5, 10, "ATR Only")
    assert ms.confirmation_distance(0.01, atr_only, T) == pytest.approx(0.015)
    fixed_only = ms.SwingLevel(2, 2, True, 14, 1.5, 10, "Fixed Only")
    assert ms.confirmation_distance(5.0, fixed_only, T) == pytest.approx(0.10)
    no_atr = ms.SwingLevel(2, 2, False, 14, 1.5, 0, "ATR Only")
    assert ms.confirmation_distance(5.0, no_atr, T) == pytest.approx(T)                   # never below one tick


def test_candidate_strict_left_ties_right_and_confirms_on_the_move_away():
    # bar 2 is the high: strictly above bars 0-1, level with bar 3 (allowed on the right). Bar 3 is not a
    # candidate (tie on its left). No ATR yet, so 5 ticks (0.05) confirm: lows 4.97 / 4.96 are not enough,
    # bar 6 (low 4.0) confirms. The swing is usable from bar 6, four bars after the high.
    h = [1, 2, 5, 5, 4, 3, 2]
    l = [0.5, 1.5, 4.98, 4.98, 4.97, 4.96, 4.0]
    hs = [p for p in swings(bars(h, l)) if p.kind == "H"]
    assert [(p.k, p.price, p.confirm) for p in hs] == [(2, 5.0, 6)]


def test_atr_sets_the_confirmation_distance():
    h = [1, 2, 5, 5, 4, 3, 2, 1]
    l = [0.5, 1.5, 4.98, 4.98, 4.97, 4.96, 4.2, 3.9]
    df = bars(h, l)
    one = np.ones(len(h))                                # ATR 1.0 at the pivot: internal needs a 1.0 move
    hs = [p for p in ms.find_swings(df["high"].values, df["low"].values, df["close"].values, T, INT, one)
          if p.kind == "H"]
    assert [(p.k, p.confirm) for p in hs] == [(2, 7)]    # 4.2 is not 1.0 below 5.0; 3.9 is


def test_new_extreme_cancels_the_candidate():
    # bar 2 (5.0) is a candidate from bar 4 but bar 5 trades above it before a 0.05 drop: cancelled.
    # Bar 5 (5.2) becomes the high. The old strict 2 bar pivot would have kept bar 2.
    h = [1, 2, 5, 4.9, 4.9, 5.2, 4.0, 3.0, 2.0]
    l = [0.5, 1.5, 4.97, 4.97, 4.97, 4.97, 3.9, 2.9, 1.9]
    hs = [p for p in swings(bars(h, l)) if p.kind == "H"]
    assert [(p.k, p.price, p.confirm) for p in hs] == [(5, 5.2, 7)]


def test_main_needs_four_bars_each_side():
    h = [1, 2, 3, 4, 9, 4, 3, 2, 1, 1, 1]
    l = [x - 0.5 for x in h]
    assert [p.k for p in swings(bars(h, l), "main") if p.kind == "H"] == [4]
    h2 = [1, 2, 3, 4, 9, 4, 3, 9.5, 1, 1, 1]            # a higher bar inside the right four: no main high at 4
    assert 4 not in [p.k for p in swings(bars(h2, [x - 0.5 for x in h2]), "main") if p.kind == "H"]


def test_swings_never_look_ahead_and_never_move():
    rng = np.random.default_rng(5)
    c = 1.2 + np.cumsum(rng.normal(0, 0.002, 900))
    df = bars(c + 0.001, c - 0.001, c=c, freq="4h")
    for which in ("internal", "main"):
        full = swings(df, which, 0.00001)
        lv = ms.level(CFG, which)
        assert len(full) > 10 and all(p.confirm >= p.k + lv.right_bars for p in full)
        for n in (300, 600):
            assert swings(df.iloc[:n], which, 0.00001) == [p for p in full if p.confirm < n]
        seq = sc.alternating_upto(full, len(df) - 1)
        assert all(a.kind != b.kind for a, b in zip(seq, seq[1:]))
    assert len(sc.alternating_upto(swings(df, "main", 0.00001), len(df) - 1)) < \
        len(sc.alternating_upto(swings(df, "internal", 0.00001), len(df) - 1))


def test_classes_and_equal_tolerance():
    P = sc.Pivot
    seq = [P(0, "L", 1.00, 2), P(2, "H", 2.00, 4), P(4, "L", 1.02, 6), P(6, "H", 2.04, 8), P(8, "L", 1.50, 10)]
    assert ms.labels(seq, 0.05) == ["LL", "HH", "EL", "EH", "HL"]
    assert ms.labels(seq, 0.0) == ["LL", "HH", "HL", "HH", "HL"]
    assert ms.state(seq[:3], 0.05) == "Not Set"


def test_alternation_keeps_more_extreme_and_earlier_on_tie():
    seq = []
    for p in [sc.Pivot(1, "H", 5, 3), sc.Pivot(4, "H", 6, 6), sc.Pivot(7, "H", 6, 9)]:
        sc.add_alternating(seq, p)
    assert len(seq) == 1 and seq[0].k == 4


def test_structure():
    P = sc.Pivot
    up = [P(0, "L", 1, 2), P(2, "H", 3, 4), P(4, "L", 2, 6), P(6, "H", 4, 8)]
    assert sc.structure(up) == sc.LONG and ms.state(up, 0.0) == "Uptrend"
    dn = [P(0, "H", 4, 2), P(2, "L", 2, 4), P(4, "H", 3, 6), P(6, "L", 1, 8)]
    assert sc.structure(dn) == sc.SHORT and ms.state(dn, 0.0) == "Downtrend"
    assert sc.structure(up[:3]) is None
    # higher high but an equal low (within 5 ticks) is a range, not an uptrend
    eq = [P(0, "L", 1.00, 2), P(2, "H", 3, 4), P(4, "L", 1.03, 6), P(6, "H", 4, 8)]
    assert sc.structure(eq, 0.05) is None and sc.structure(eq, 0.0) == sc.LONG
    assert ms.state(eq, 0.05) == "Range"


# --------------------------------------------------------------- daily bias
def _zigzag_up():
    # rising swings: lows 10, 12, 14 / highs 15, 17, 19
    seq = [10, 15, 12, 17, 14, 19]
    h, l = [], []
    for i, v in enumerate(seq):
        for j in range(5):
            mid = v if j == 2 else (v - 0.5 if i % 2 else v + 0.5)
            h.append(mid + 0.3 if i % 2 else mid + 1.0)
            l.append(mid - 1.0 if i % 2 else mid - 0.3)
    return h, l


def test_daily_bias_long_and_wick_does_not_invalidate():
    h, l = _zigzag_up()
    df = bars(h, l, freq="1D")
    b = sc.daily_bias(df, swings(df, "main"))
    assert b.bias == sc.LONG
    inv = b.invalidation
    # wick below invalidation but close above -> still long
    h2, l2 = h + [20], l + [inv - 5]
    df2 = bars(h2, l2, c=list((np.array(h) + np.array(l)) / 2) + [inv + 1], freq="1D")
    assert sc.daily_bias(df2, swings(df2, "main")).bias == sc.LONG
    # close below invalidation -> not long
    df3 = bars(h + [inv], l + [inv - 6], c=list((np.array(h) + np.array(l)) / 2) + [inv - 1], freq="1D")
    b3 = sc.daily_bias(df3, swings(df3, "main"))
    assert b3.bias != sc.LONG and b3.invalidated_on_last_bar


# --------------------------------------------------------------- zones and fib
def test_zone_and_nearest_level():
    eu = UNIVERSE["EURUSD"]
    lvl, kind = sc.nearest_level(eu, 1.1740)
    assert lvl == pytest.approx(1.175) and kind == "mid"
    lvl, kind = sc.nearest_level(eu, 1.2010)
    assert lvl == pytest.approx(1.20) and kind == "major"
    assert sc.zone_half_width(eu, 0.0001, CFG["features"]) == pytest.approx(0.00002)  # two ticks win
    assert sc.zone_half_width(eu, 0.01, CFG["features"]) == pytest.approx(0.001)
    assert sc.in_psych_zone(eu, 1.1741, 0.001)[0] and not sc.in_psych_zone(eu, 1.1600, 0.001)[0]


def test_psych_zone_fixed_10_pips_fx_and_atr_where_unset():
    eu, uj, xau = UNIVERSE["EURUSD"], UNIVERSE["USDJPY"], UNIVERSE["XAUUSD"]
    assert sc.psych_zone_half_width(eu, 0.0004) == (pytest.approx(0.0015), "fixed")
    assert sc.psych_zone_half_width(uj, 0.04) == (pytest.approx(0.15), "fixed")
    assert sc.psych_zone_half_width(xau, 1.7) == (pytest.approx(10.0), "fixed")  # gold majors +/- $10 (cfg-0.12.0)
    assert sc.psych_zone_half_width(UNIVERSE["GC"], 1.7) == (pytest.approx(10.0), "fixed")
    assert sc.psych_zone_half_width(UNIVERSE["ES"], 3.0) == (pytest.approx(20.0), "fixed")   # S&P unchanged
    assert sc.psych_zone_half_width(UNIVERSE["WTI"], 0.3) == (pytest.approx(1.0), "fixed")  # oil: gold ratio
    assert all(i.psych_zone_hw is not None for i in UNIVERSE.values())                       # no ATR fallback left
    # gold 3,300 major: 3,291 is inside the $3,290-$3,310 zone, 3,289 is outside (was inside at +/- $20)
    assert sc.in_psych_zone(xau, 3291.0, 10.0)[1:] == (pytest.approx(3300.0), "major")
    assert sc.in_psych_zone(xau, 3291.0, 10.0)[0] and not sc.in_psych_zone(xau, 3289.0, 10.0)[0]
    # cfg-0.11.0: gold mids (every $50) are +/- $8; S&P mids unchanged
    assert sc.in_psych_zone(xau, 4142.0, 10.0)[1:] == (pytest.approx(4150.0), "mid")
    assert sc.in_psych_zone(xau, 4142.0, 10.0)[0] and sc.in_psych_zone(xau, 4158.0, 10.0)[0]
    assert not sc.in_psych_zone(xau, 4141.0, 10.0)[0] and not sc.in_psych_zone(xau, 4136.5, 10.0)[0]
    assert not sc.in_psych_zone(xau, 4119.7, 10.0)[0]                                        # 4,100 major: $19.70 away
    assert sc.in_psych_zone(xau, 4109.9, 10.0)[0]
    assert sc.in_psych_zone(UNIVERSE["GC"], 4141.0, 10.0)[0] is False                        # GC shares the gold grid
    assert sc.in_psych_zone(UNIVERSE["ES"], 4141.0, 20.0)[0]                                 # S&P mid still +/- 20
    assert sc.level_half_width(xau, "mid", 10.0) == pytest.approx(8.0)
    assert sc.level_half_width(xau, "major", 10.0) == pytest.approx(10.0)
    # cfg-0.12.0: gold chart patterns still sized on $20; other grids use their zone width
    assert xau.pattern_hw == pytest.approx(20.0) and UNIVERSE["EURUSD"].pattern_hw is None
    assert sc.level_half_width(UNIVERSE["EURUSD"], "mid", 0.0015) == pytest.approx(0.0015)    # no mid width set
    # 1.1736 is 14 pips under the 1.1750 mid level: inside; 1.1734 is 16 pips under: outside
    assert sc.in_psych_zone(eu, 1.1736, 0.0015)[0] and not sc.in_psych_zone(eu, 1.1734, 0.0015)[0]


def test_zone_wick_tests_long_and_short():
    lo, hi = 1.1735, 1.1765                     # 1.1750 +/- 15 pips
    # long: two lower wicks into the zone that close back above the floor, one plain bar, one close through
    o = [1.1780, 1.1775, 1.1790, 1.1745]
    c = [1.1782, 1.1778, 1.1795, 1.1720]
    l = [1.1760, 1.1740, 1.1785, 1.1715]
    h = [1.1784, 1.1780, 1.1797, 1.1748]
    df = bars(h, l, o=o, c=c, freq="2h")
    assert sc.zone_wick_tests(df, sc.LONG, lo, hi, 6) == 2
    assert sc.zone_wick_tests(df, sc.LONG, lo, hi, 2) == 0     # lookback excludes the wick bars
    # short mirror: upper wick into the zone from below, close back under the ceiling
    df_s = bars([1.1760], [1.1700], o=[1.1712], c=[1.1708], freq="2h")
    assert sc.zone_wick_tests(df_s, sc.SHORT, lo, hi, 6) == 1
    assert sc.zone_wick_tests(df_s, sc.LONG, lo, hi, 6) == 0


def test_fib_formula_matches_v1_example():
    imp = sc.Impulse(sc.LONG, 4000, 4200, "", "", 0, 5, 0.8, 1, 1, 0, 5)
    assert imp.fib(0.382) == pytest.approx(4123.6) and imp.fib(0.618) == pytest.approx(4076.4)


# --------------------------------------------------------------- impulse
def test_select_impulse_long():
    # flat base, swing high H0, low A, strong rally to B that breaks H0, then two bars to confirm
    h = [10.5, 10.6, 10.7, 11.0, 10.7, 10.5, 10.2, 10.0, 10.3, 10.6, 11.0, 11.5, 12.0, 12.5, 13.0, 12.7, 12.6]
    l = [x - 0.4 for x in h]
    l[7] = 9.4
    c = [(a + b) / 2 for a, b in zip(h, l)]
    pre_h = [10.5 + 0.01 * (i % 3) for i in range(30)]
    df = bars(pre_h + h, [x - 0.4 for x in pre_h] + l, c=[x - 0.2 for x in pre_h] + c)
    piv = swings(df, "internal")
    a = sc.atr(df, 14)
    a[:] = 0.5
    imp, why = sc.select_impulse(df, piv, a, sc.LONG, CFG["features"])
    assert imp is not None, why
    assert imp.a_price == pytest.approx(9.4) and imp.b_price == pytest.approx(13.0)


# --------------------------------------------------------------- candles
ZL, ZH = 1.0985, 1.1015                         # 1.1000 key level +/- 15 pips


def _trend(n, first_close, step):
    """n candles with closes first_close, first_close+step, ...; bodies 8 pips in the trend direction."""
    c = [first_close + i * step for i in range(n)]
    o = [x - 0.0008 if step > 0 else x + 0.0008 for x in c]
    return o, [max(a, b) + 0.0002 for a, b in zip(o, c)], [min(a, b) - 0.0002 for a, b in zip(o, c)], c


def _candles(trend, extra, shift=0.0):
    o, h, l, c = (list(x) for x in trend)
    for eo, eh, el, ec in extra:
        o.append(eo); h.append(eh); l.append(el); c.append(ec)
    df = bars(np.array(h) + shift, np.array(l) + shift, o=np.array(o) + shift, c=np.array(c) + shift, freq="2h")
    return df, np.full(len(df), 0.004)


def _c4(df, atr2, direction):
    return sc.candle_signal(df, atr2, UNIVERSE["EURUSD"], direction, CFG["features"]["candle"], ZL, ZH)


DOWN = _trend(7, 1.1100, -0.0015)               # pullback into the zone from above
UP = _trend(7, 1.0900, 0.0015)                  # rally into the zone from below
HAMMER = (1.1005, 1.1010, 1.0980, 1.1008)       # o, h, l, c: long lower wick into the zone


def test_c4_hammer_in_zone_only():
    assert _c4(*_candles(DOWN, [HAMMER]), sc.LONG) == "hammer"
    assert _c4(*_candles(DOWN, [HAMMER], shift=0.0100), sc.LONG) == ""      # same candle, outside the zone
    # same shape after a rally is a hanging man: bearish, not a long signal
    assert _c4(*_candles(UP, [HAMMER]), sc.LONG) == ""
    assert _c4(*_candles(UP, [HAMMER]), sc.SHORT) == "hanging man"


def test_c4_shooting_star_and_inverted_hammer():
    star = (1.0995, 1.1020, 1.0990, 1.0992)
    assert _c4(*_candles(UP, [star]), sc.SHORT) == "shooting star"
    assert _c4(*_candles(DOWN, [star]), sc.LONG) == "inverted hammer"


def test_c4_engulfing_tweezer_morning_star():
    df = bars([1.105, 1.106], [1.099, 1.098], o=[1.104, 1.0995], c=[1.100, 1.1055], freq="2h")
    assert _c4(df, np.array([0.004, 0.004]), sc.LONG) == "bullish engulfing"
    # closes 40 pips above the zone: still valid, the engulfing candle wicked into it
    df = bars([1.1012, 1.1060], [1.0995, 1.0990], o=[1.1010, 1.0998], c=[1.0999, 1.1055], freq="2h")
    assert _c4(df, np.array([0.004, 0.004]), sc.LONG) == "bullish engulfing"
    # only the prior candle touched the zone; the engulfing candle never tested it
    df = bars([1.1030, 1.1070], [1.1010, 1.1018], o=[1.1028, 1.1018], c=[1.1020, 1.1065], freq="2h")
    assert _c4(df, np.array([0.004, 0.004]), sc.LONG) == ""
    tweezer = [(1.1030, 1.1032, 1.0995, 1.1005), (1.1006, 1.1030, 1.0996, 1.1028)]
    assert _c4(*_candles(DOWN, tweezer), sc.LONG) == "tweezer bottom"
    morning = [(1.1040, 1.1042, 1.1008, 1.1010), (1.1005, 1.1010, 1.0990, 1.1004), (1.1006, 1.1037, 1.1004, 1.1035)]
    assert _c4(*_candles(DOWN, morning), sc.LONG) == "morning star"


def test_c4_marubozu_confirms_zone_reversal():
    marubozu = (1.1008, 1.1052, 1.1007, 1.1050)
    assert _c4(*_candles(DOWN, [HAMMER, marubozu]), sc.LONG) == "hammer + marubozu"
    assert _c4(*_candles(DOWN, [HAMMER, marubozu], shift=0.0100), sc.LONG) == ""


# --------------------------------------------------------------- COT
def _series(nets, pubs_start="2025-01-07"):
    d = pd.date_range(pubs_start, periods=len(nets), freq="7D")
    df = pd.DataFrame({"report_date": d, "net": nets, "open_interest": 1000.0})
    df["publication_ts"] = [sc.cot_publication_ts(pd.Timestamp(x), CFG["cot"]) for x in d]
    return sc.CotSeries("X", "TFF", df)


def test_cot_index_and_unavailable():
    s = _series(list(range(52)))
    asof = s.frame["publication_ts"].iloc[-1] + pd.Timedelta(hours=1)
    idx, _ = sc.cot_index_at(s, asof, 52)
    assert idx == pytest.approx(100.0)
    idx, _ = sc.cot_index_at(_series(list(range(40))), asof, 52)
    assert idx is None
    flat = _series([5] * 52)
    assert sc.cot_index_at(flat, asof, 52)[0] is None


def test_cot_publication_not_on_position_date():
    s = _series(list(range(53)))
    tuesday = pd.Timestamp(s.frame["report_date"].iloc[-1]).tz_localize("UTC") + pd.Timedelta(hours=23)
    _, last = sc.cot_index_at(s, tuesday, 52)
    assert pd.Timestamp(last["report_date"]) < pd.Timestamp(s.frame["report_date"].iloc[-1])


@pytest.mark.parametrize("idx,chg,exp", [(95, 1, -2), (85, -1, -1), (50, 1, 1), (50, -1, 0), (50, 0, 0),
                                         (15, 1, 1), (15, -1, 0), (5, 1, 2), (5, -1, 0)])
def test_cot_points_long_table(idx, chg, exp):
    r = sc.CotReading(idx, None, chg, "", "", "TFF", "ok")
    assert sc.cot_points(r, sc.LONG, CFG["cot"]) == exp


def test_cot_points_short_mirror_and_status():
    r = sc.CotReading(5, None, -1, "", "", "TFF", "ok")      # crowded short + falling => short side is crowded
    assert sc.cot_points(r, sc.SHORT, CFG["cot"]) == -2
    assert sc.cot_points(sc.CotReading(5, None, 1, "", "", "", "stale"), sc.LONG, CFG["cot"]) == 0


def test_cot_pair_mapping_inversion_and_cross():
    base = _series(list(range(60)))           # rising: latest index 100
    flat = _series([0] * 30 + list(range(30)))
    cot = {"JPY": base, "EUR": base, "GBP": flat}
    asof = base.frame["publication_ts"].iloc[-1] + pd.Timedelta(hours=1)
    usdjpy = sc.cot_for_instrument(UNIVERSE["USDJPY"], cot, asof, CFG["cot"])
    assert usdjpy.index == pytest.approx(0.0) and usdjpy.weekly_change < 0
    eurgbp = sc.cot_for_instrument(UNIVERSE["EURGBP"], cot, asof, CFG["cot"])
    assert eurgbp.index == pytest.approx(50 + (100 - 100) / 2)
    stale = sc.cot_for_instrument(UNIVERSE["USDJPY"], cot, asof + pd.Timedelta(days=11), CFG["cot"])
    assert stale.status == "stale"
    assert sc.cot_for_instrument(UNIVERSE["AUDUSD"], cot, asof, CFG["cot"]).status == "unavailable"


def test_cot_publication_dst():
    # Tuesday 2026-07-07 -> Friday 15:30 EDT = 19:30 UTC; Tuesday 2026-01-06 -> 20:30 UTC
    assert sc.cot_publication_ts(pd.Timestamp("2026-07-07"), CFG["cot"]).hour == 19
    assert sc.cot_publication_ts(pd.Timestamp("2026-01-06"), CFG["cot"]).hour == 20


# --------------------------------------------------------------- sentiment
ENG = sc.SentimentEngine(CFG)


def H(title, tone, hours, asof):
    h = sc.Headline(title, "t", (asof - pd.Timedelta(hours=hours)).isoformat())
    h.tone, h.theme = tone, ENG.tag_theme(title)
    return h


def test_hawkish_fed_lifts_usdjpy_weighs_eurusd():
    asof = pd.Timestamp("2026-10-02T12:05Z")
    hs = [H("Fed signals hawkish rate hike path", -0.3, 1, asof)]
    assert hs[0].theme == "central_bank"
    s_uj = ENG.score(UNIVERSE["USDJPY"], hs, asof)["S"]
    s_eu = ENG.score(UNIVERSE["EURUSD"], hs, asof)["S"]
    assert s_uj > 0 and s_eu < 0


def test_gold_conflict_inverts_tone_and_thin_news():
    asof = pd.Timestamp("2026-10-02T12:05Z")
    hs = [H("Missile attack sparks escalation fears", -0.8, 1, asof)]
    res = ENG.score(UNIVERSE["XAUUSD"], hs, asof)
    assert res["S"] > 0 and res["thin"] is True       # one headline, weight 0.9 < 1.0
    assert ENG.points(res["S"], res["thin"], sc.LONG) == 0


def test_sentiment_points_thresholds():
    p = ENG.points
    assert p(0.5, False, sc.LONG) == 2 and p(0.2, False, sc.LONG) == 1 and p(0.19, False, sc.LONG) == 0
    assert p(-0.2, False, sc.LONG) == -1 and p(-0.5, False, sc.LONG) == -2 and p(0.6, False, sc.SHORT) == -2


def test_old_headlines_ignored():
    asof = pd.Timestamp("2026-10-02T12:05Z")
    hs = [H("Fed hawkish rate hike", 0.5, 30, asof)]
    assert ENG.score(UNIVERSE["EURUSD"], hs, asof)["S"] is None


# --------------------------------------------------------------- ranking
def gr(checks: str, golden=False, stacked=False):
    """A Row with the given checks passed, e.g. gr('1235', golden=True, stacked=True)."""
    r = sc.Row("X", "FX", "long")
    for i in checks:
        setattr(r, f"c{i}", True)
    r.c3_golden, r.stacked = golden, stacked
    r.technical = len(checks)
    return r


@pytest.mark.parametrize(
    "checks,golden,stacked,kind,section,grade",
    [
        ("1235", True, True, "major", "qualified", "A"),     # C1 + C2 + C3 stacked + C5: A without waiting for C4
        ("1234", True, False, "major", "qualified", "B"),    # golden Fib but not inside the zone: B
        ("125", False, False, "major", "qualified", "B"),    # C1 + C2 + C5
        ("135", True, False, "major", "qualified", "B"),     # C1 + C3 at 50/61.8 + C5
        ("135", False, False, "major", "qualified", "B"),    # cfg-0.19.0: any 3, 38.2% included
        ("156", False, False, "major", "qualified", "B"),    # cfg-0.19.0: trend state only still qualifies (caution)
        ("12", False, False, "major", "developing", ""),     # 2 checks: watch
        ("2345", True, True, "major", "qualified", "B"),     # cfg-0.19.0: no C1 qualifies with a caution, never A
        ("1", False, False, "major", "not shown", ""),
        ("1235", True, True, "minor", "qualified", "A"),     # minor rule is now a caution
        ("12345", True, True, "minor", "qualified", "A"),
        ("125", False, False, "minor", "qualified", "B"),
        ("123", False, False, "gold", "qualified", "B"),     # gold B = C1 + C2 + C3
        ("125", False, False, "gold", "qualified", "B"),     # gold without C3: caution
        ("1235", True, True, "gold", "qualified", "B"),      # gold A needs C4
        ("1234", True, True, "gold", "qualified", "A"),
        ("1235", True, True, "a_only", "qualified", "A"),    # S&P and oil: A setups count
        ("1256", False, False, "a_only", "qualified", "B"),  # B now qualifies with a caution
    ],
)
def test_grade_setup(checks, golden, stacked, kind, section, grade):
    s, g, note = sc.grade_setup(gr(checks, golden, stacked), kind)
    assert (s, g) == (section, grade)
    if s == "developing":
        assert note


def test_grade_notes_spell_out_execution():
    assert "Full size" in sc.grade_setup(gr("1235", True, True), "major")[2]
    assert "Smaller size" in sc.grade_setup(gr("125"), "major")[2]
    assert "very small" in sc.grade_setup(gr("123"), "gold")[2]
    assert "size up" in sc.grade_setup(gr("12356", True, True), "major")[2]       # 5+ confluences
    assert sc.setup_kind(UNIVERSE["GBPAUD"]) == "minor" and sc.setup_kind(UNIVERSE["EURUSD"]) == "major"
    assert sc.setup_kind(UNIVERSE["GC"]) == "gold" and sc.setup_kind(UNIVERSE["ES"]) == "a_only"
    assert sc.setup_kind(UNIVERSE["WTI"]) == "a_only" and sc.setup_kind(UNIVERSE["USDCAD"]) == "major"
    assert "A setups only" in sc.grade_setup(gr("1256"), "a_only")[2]
    assert "no location" in sc.grade_setup(gr("156"), "major")[2]
    assert "static rule 1" in sc.grade_setup(gr("2345", True, True), "major")[2]
    assert "minor pair" in sc.grade_setup(gr("125"), "minor")[2]


def test_fib_plan_stop_and_targets():
    p = sc.fib_plan({"A": 1.1000, "B": 1.1200}, CFG["features"])     # long impulse of 200 pips
    assert p["stop_786"] == pytest.approx(1.10428) and p["stop_890"] == pytest.approx(1.1022)
    assert p["tp1"] == pytest.approx(1.1254) and p["tp2"] == pytest.approx(1.13236)
    assert sc.fib_plan(None, CFG["features"]) == {}


def test_structure_holding_c6():
    idx4 = pd.date_range("2026-09-01", periods=9, freq="4h", tz="UTC")
    df4 = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}, index=idx4)
    piv = [sc.Pivot(1, "L", 1.10, 3), sc.Pivot(3, "H", 1.13, 5), sc.Pivot(5, "L", 1.11, 7)]   # higher low 1.11
    idx2 = pd.date_range(idx4[5], periods=8, freq="2h", tz="UTC")
    ok = pd.DataFrame({"close": [1.12, 1.115, 1.112, 1.118, 1.12, 1.121, 1.119, 1.12]}, index=idx2)
    assert sc.structure_holding(df4, piv, ok, "long")[0]
    broken = ok.assign(close=[1.12, 1.115, 1.108, 1.118, 1.12, 1.121, 1.119, 1.12])   # 2H closed below 1.11
    held, why = sc.structure_holding(df4, piv, broken, "long")
    assert not held and "compromised" in why
    lower = [sc.Pivot(1, "L", 1.10, 3), sc.Pivot(3, "H", 1.13, 5), sc.Pivot(5, "L", 1.09, 7)]
    assert not sc.structure_holding(df4, lower, ok, "long")[0]


def test_weekly_from_daily_drops_unfinished_week():
    # Friday session opens Thursday 17:00 New York after the MT5 NY+7 conversion.
    opens = pd.DatetimeIndex([
        "2026-09-06 17:00", "2026-09-07 17:00", "2026-09-08 17:00", "2026-09-09 17:00", "2026-09-10 17:00",
        "2026-09-13 17:00", "2026-09-14 17:00", "2026-09-15 17:00", "2026-09-16 17:00", "2026-09-17 17:00",
        "2026-09-20 17:00", "2026-09-21 17:00", "2026-09-22 17:00",
    ]).tz_localize("America/New_York").tz_convert("UTC")
    dfd = pd.DataFrame({"open": range(len(opens)), "high": range(1, len(opens) + 1), "low": range(len(opens)),
                        "close": range(len(opens))}, index=opens, dtype=float)
    wk = sc.weekly_from_daily(dfd)
    assert len(wk) == 2
    assert wk["open"].iloc[0] == 0 and wk["close"].iloc[0] == 4 and wk["high"].iloc[1] == 10


def mk(sym, d, section, tech, cot, total):
    r = sc.Row(sym, "FX", d)
    r.section, r.technical, r.cot_points, r.total = section, tech, cot, total
    r.grade = "B" if section == "qualified" else ""
    return r


def test_rank_qualified_first_ties_and_no_padding():
    rows = [mk("EURUSD", "long", "developing", 2, 2, 6), mk("GBPUSD", "long", "qualified", 3, 0, 3),
            mk("AUDUSD", "long", "qualified", 4, 0, 5), mk("NZDUSD", "long", "qualified", 3, 2, 5),
            mk("USDCAD", "long", "not shown", 1, 2, 5)]
    top = sc.rank(rows, 5)
    assert [r.symbol for r in top] == ["AUDUSD", "NZDUSD", "GBPUSD", "EURUSD"]
    assert [r.rank for r in top] == [1, 2, 3, 4]


def test_rank_higher_timeframe_reversal_wins_ties():
    a, b, c = (mk(x, "long", "qualified", 3, 0, 3) for x in ("AUDUSD", "EURUSD", "GBPUSD"))
    a.c4_tf_rank, b.c4_tf_rank, c.c4_tf_rank = 1, 3, 2      # 2H, Daily, 4H
    assert [r.symbol for r in sc.rank([a, b, c], 5)] == ["EURUSD", "GBPUSD", "AUDUSD"]


# --------------------------------------------------------------- chart patterns (C4, Daily and 4H)
CP = CFG["features"]["chart_patterns"]


def _path(points, shift=0.0, last_close=None):
    """Bars along straight segments between (bar, price) points; high/low = price +/- 5 pips."""
    px = []
    for (k0, p0), (k1, p1) in zip(points, points[1:]):
        px += [p0 + (p1 - p0) * (k - k0) / (k1 - k0) for k in range(k0, k1)]
    px.append(points[-1][1])
    px = np.array(px) + shift
    c = px.copy()
    if last_close is not None:
        c[-1] = last_close + shift
    o = np.r_[c[0], c[:-1]]
    return bars(np.maximum(px, c) + 0.0005, np.minimum(px, c) - 0.0005, o=o, c=c, freq="4h")


def _cp(df, direction):
    eu = UNIVERSE["EURUSD"]
    return sc.chart_pattern(df, swings(df, "internal", eu.tick), direction, eu, eu.psych_zone_hw, CP, sc.TF_4H)


# bottoms at 1.1000 (key level) and 1.1004, neckline high 1.1065, last 4H bar closes 1.1075
DOUBLE = [(0, 1.1100), (5, 1.1000), (10, 1.1060), (15, 1.1004), (19, 1.1056), (20, 1.1075)]


def test_double_bottom_needs_zone_and_neckline_close():
    assert _cp(_path(DOUBLE), sc.LONG).startswith("double bottom at ")
    assert _cp(_path(DOUBLE, shift=0.0100), sc.LONG) == ""               # bottoms 95 pips from any level
    wick_only = DOUBLE[:-1] + [(20, 1.1068)]                             # high pokes the neckline, close below
    assert _cp(_path(wick_only, last_close=1.1058), sc.LONG) == ""
    assert _cp(_path(DOUBLE), sc.SHORT) == ""


def test_double_bottom_touches_too_close_together():
    tight = [(0, 1.1100), (5, 1.1000), (7, 1.1040), (9, 1.1004), (12, 1.1050), (13, 1.1075)]
    assert _cp(_path(tight), sc.LONG) == ""                              # 4 bars apart: consolidation


def test_inverse_head_and_shoulders():
    ihs = [(0, 1.1100), (4, 1.1030), (8, 1.1070), (12, 1.1000), (16, 1.1072), (20, 1.1035), (24, 1.1068), (25, 1.1090)]
    assert _cp(_path(ihs), sc.LONG).startswith("inverse head and shoulders at ")
    shallow = [(0, 1.1100), (4, 1.1012), (8, 1.1070), (12, 1.1000), (16, 1.1072), (20, 1.1015), (24, 1.1068), (25, 1.1090)]
    assert _cp(_path(shallow), sc.LONG).startswith("double bottom")               # head only 12 pips lower: not an H&S


def test_same_underlying_flag():
    top = [mk("XAUUSD", "long", "qualified", 3, 0, 3), mk("GC", "long", "qualified", 3, 0, 3)]
    sc.mark_same_underlying(top, UNIVERSE)
    assert all(r.same_underlying for r in top)


# --------------------------------------------------------------- bars and schedule
def test_completed_and_resample_utc_anchor():
    idx = pd.date_range("2026-10-01 20:00", periods=10, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}, index=idx)
    r4 = sc.resample_utc(df, "4H")
    assert all(t.hour % 4 == 0 for t in r4.index)
    asof = pd.Timestamp("2026-10-02 04:05Z")
    done = sc.completed(r4, "4H", asof)
    assert done.index[-1] == pd.Timestamp("2026-10-02 00:00Z")


def test_resolve_run_daily_cutoff():
    rt, cut = sc.resolve_run("preny", pd.Timestamp("2026-10-02T12:05Z"))
    assert rt == "pre NY" and cut == pd.Timestamp("2026-10-02T00:05Z")
    rt, cut = sc.resolve_run("auto", pd.Timestamp("2026-10-03T00:05Z"))
    assert rt == "evening"


def test_roll_windows():
    rules = CFG["roll_rules"]
    assert sc.in_roll_window(pd.Timestamp("2026-09-15").date(), "es", rules)      # third Friday Sep 18
    assert not sc.in_roll_window(pd.Timestamp("2026-09-01").date(), "es", rules)
    assert sc.in_roll_window(pd.Timestamp("2026-09-25").date(), "gc", rules)      # Oct is active
    assert sc.in_roll_window(pd.Timestamp("2026-09-18").date(), "cl", rules)


def test_check_bars_flags_bad_ohlc():
    df = bars([1, 2], [0.5, 3])
    errs = sc.check_bars(df, 2)
    assert any("impossible" in e for e in errs)


def test_parse_rss():
    xml = """<rss><channel><item><title>Fed holds rates</title><link>http://x</link>
             <pubDate>Fri, 02 Oct 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
    hs = sc.parse_feed(xml, "fed")
    assert len(hs) == 1 and hs[0].title == "Fed holds rates"


def test_demo_end_to_end(tmp_path):
    paths = sc.run_scan(CFG, Path(__file__).resolve().parents[1], "preny", pd.Timestamp("2026-10-02T12:05Z"),
                        "tradingview", demo=True, out_dir=tmp_path)
    assert paths["html"].exists() and paths["json"].exists() and paths["csv"].exists()
    report = paths["html"].read_text(encoding="utf-8")
    assert all(f">C{i}</th>" in report for i in range(1, 7))
    assert "Developing setups (" in report and "Confluence definitions" in report
    assert all(name in report for name, _ in sc.CONFLUENCES.values())
    rows = json.loads(paths["json"].read_text(encoding="utf-8"))["rows"]
    assert all(isinstance(r[k], bool) for r in rows for k in sc.CONF_KEYS)   # no "True"/"False" text
    # gold rules apply to both directions (the zone lookup once overwrote the instrument kind)
    gold = [r for r in rows if r["symbol"] in ("XAUUSD", "GC")]
    assert gold and all(r["weekly"] for r in gold)
    # gold C1 = Weekly + Daily; the 4H is ignored
    assert all(r["c1"] == (r["daily_bias"] == r["direction"] == r["weekly"]) for r in gold)
    assert all("A setups only" in r["grade_note"] for r in rows if r["grade"] == "B" and r["symbol"] in ("SPX500", "ES", "WTI", "CL"))   # cfg-0.19.0: caution, not block
    assert all(r["grade"] in ("A", "B") for r in rows if r["section"] == "qualified")
    assert all((r["grade"] == "A" and r["c4"]) or "minor pair" in r["grade_note"] for r in rows if r["group"] == "FX cross" and r["section"] == "qualified")   # cfg-0.19.0: caution


# --------------------------------------------------------------- MT5 and journal (cfg-0.5.0)
def test_mt5_server_time_ny_close_summer_and_winter():
    # Server 00:00 = 17:00 New York the previous day: 21:00 UTC in summer, 22:00 UTC in winter
    summer = int(pd.Timestamp("2026-10-06 00:00").timestamp())
    winter = int(pd.Timestamp("2026-12-07 00:00").timestamp())
    out = sc.mt5_to_utc([summer, winter], "ny_close")
    assert out[0] == pd.Timestamp("2026-10-05 21:00", tz="UTC")
    assert out[1] == pd.Timestamp("2026-12-06 22:00", tz="UTC")
    assert sc.mt5_to_utc([summer], 3)[0] == pd.Timestamp("2026-10-05 21:00", tz="UTC")


class _FailingSource(sc.BarSource):
    name = "fail"

    def get(self, inst, tf):
        raise RuntimeError("terminal closed")


class _OkSource(sc.BarSource):
    name = "ok"

    def get(self, inst, tf):
        return bars([2, 2], [1, 1])


class _NamedSource(sc.BarSource):
    def __init__(self, label, n):
        self.label, self.n = label, n

    def get(self, inst, tf):
        df = bars([2] * self.n, [1] * self.n)
        df.attrs["label"] = self.label
        return df

    def provider(self, inst):
        return f"{self.label}:{inst.symbol}"


def test_routed_source_fx_from_mt5_others_from_tradingview_with_fallback():
    routed = sc.RoutedSource(_FailingSource(), _OkSource(), min_bars=1)
    assert len(routed.get(UNIVERSE["GC"], "D")) == 2 and "GC" not in routed.fallback
    assert len(routed.get(UNIVERSE["EURUSD"], "D")) == 2      # MT5 failed, TradingView used
    assert "EURUSD" in routed.fallback and "MT5 not used" in routed.provider(UNIVERSE["EURUSD"])


def test_routed_source_short_broker_history_takes_whole_pair_from_tradingview():
    deep = sc.RoutedSource(_NamedSource("mt5", 2000), _NamedSource("tv", 2000), min_bars=250)
    assert deep.get(UNIVERSE["EURUSD"], "1H").attrs["label"] == "mt5"
    assert deep.get(UNIVERSE["EURUSD"], "D").attrs["label"] == "mt5"
    shallow = sc.RoutedSource(_NamedSource("mt5", 90), _NamedSource("tv", 2000), min_bars=250)
    assert shallow.get(UNIVERSE["AUDJPY"], "1H").attrs["label"] == "tv"   # no mixing: 1H also from TradingView
    assert shallow.get(UNIVERSE["AUDJPY"], "D").attrs["label"] == "tv"
    assert "too short" in shallow.provider(UNIVERSE["AUDJPY"])


def _deal(pid, t, typ, entry, vol, price, profit=0.0, sym="EURUSD"):
    return {"ticket": pid * 10 + entry, "position_id": pid, "time": pd.Timestamp(t, tz="UTC"), "type": typ,
            "entry": entry, "symbol": sym, "mt5_symbol": sym, "volume": vol, "price": price, "profit": profit,
            "commission": -1.0, "swap": 0.0, "fee": 0.0, "comment": ""}


def test_build_trades_groups_deals_and_open_positions():
    deals = [_deal(1, "2026-10-06 13:00", 1, 0, 1.0, 190.0, sym="CHFJPY"),        # sell in
             _deal(1, "2026-10-06 18:00", 0, 1, 1.0, 189.5, 30.0, sym="CHFJPY"),  # buy out
             _deal(2, "2026-10-06 14:00", 0, 0, 0.5, 1.1260),                     # still open
             {**_deal(0, "2026-10-01 09:00", 2, 0, 0, 0, 1000.0), "commission": 0.0, "comment": "deposit"}]
    pos = [{"ticket": 2, "symbol": "EURUSD", "mt5_symbol": "EURUSD", "direction": "long", "volume": 0.5,
            "open_utc": "2026-10-06 14:00", "open_price": 1.1260, "profit": 5.0, "swap": 0.0, "comment": ""},
           {"ticket": 3, "symbol": "USDJPY", "mt5_symbol": "USDJPY", "direction": "short", "volume": 1.0,
            "open_utc": "2026-09-01 10:00", "open_price": 150.0, "profit": -2.0, "swap": -1.0, "comment": ""}]
    trades, cash = sc.build_trades(deals, pos)
    by = {t["position_id"]: t for t in trades}
    assert by[1]["direction"] == "short" and by[1]["status"] == "closed" and by[1]["exit_price"] == 189.5
    assert by[1]["net"] == pytest.approx(28.0)
    assert by[2]["status"] == "open" and by[2]["net"] == pytest.approx(4.0)
    assert by[3]["status"] == "open" and by[3]["net"] == pytest.approx(-3.0)   # opened before the window
    assert len(cash) == 1 and cash[0]["comment"] == "deposit"


def test_confluences_before_uses_last_scan_before_entry():
    def scan(t, total):
        return {"asof": pd.Timestamp(t, tz="UTC"), "file": f"scan_{total}.html", "run_type": "pre NY",
                "config_version": "x", "rows": {("CHFJPY", "short"): {"section": "qualified", "total": total}}}
    scans = [scan("2026-10-06 00:05", 2), scan("2026-10-06 12:05", 4), scan("2026-10-07 00:05", 5)]
    cf = sc.confluences_before(scans, "CHFJPY", "short", pd.Timestamp("2026-10-06 13:00", tz="UTC"))
    assert cf["total"] == 4 and cf["age_hours"] == pytest.approx(0.9)
    assert sc.confluences_before(scans, "CHFJPY", "long", pd.Timestamp("2026-10-06 13:00", tz="UTC")) is None
    assert sc.confluences_before(scans, "CHFJPY", "short", pd.Timestamp("2026-10-05 13:00", tz="UTC")) is None


def test_flag_reads_text_booleans_from_older_scans():
    assert sc.flag("False") is False and sc.flag("True") is True
    assert sc.flag(np.bool_(True)) is True and sc.flag(None) is False and sc.flag(0) is False


def test_setup_label_and_confluence_text():
    row = {"c1": True, "c2": False, "c3": False, "c4": True, "c5": "True", "c6": "False"}
    assert sc.setup_label(row) == "C1+C4+C5"
    assert sc.confluences_text(row) == "C1 Trend alignment; C4 Reversal at the zone; C5 2H EMA momentum"
    assert sc.confluences_text(row, met=False) == "C2 Key level zone; C3 Fibonacci zone; C6 Market structure"
    assert sc.setup_label({}) == "none"


def test_load_scan_history_fixes_text_c5(tmp_path):
    row = {"symbol": "EURUSD", "direction": "long", "section": "developing", "c1": True, "c2": True,
           "c3": False, "c4": False, "c5": "False", "c6": False}
    (tmp_path / "scan_20261006T1205Z_preNY.json").write_text(
        json.dumps({"meta": {"asof_utc": "2026-10-06 12:05"}, "rows": [row]}), encoding="utf-8")
    cf = sc.load_scan_history(tmp_path)[0]["rows"][("EURUSD", "long")]
    assert cf["c5"] is False and cf["setup"] == "C1+C2"


def test_setup_results_groups_closed_trades():
    def tr(net, setup_flags, section="qualified", status="closed"):
        cf = {k: k in setup_flags for k in sc.CONF_KEYS}
        cf.update(section=section, setup=sc.setup_label(cf))
        return {"net": net, "status": status, "confluences": cf}
    trades = [tr(50, {"c1", "c4", "c5"}), tr(-20, {"c1", "c4", "c5"}), tr(-10, {"c2", "c5"}, "developing"),
              tr(99, {"c1"}, status="open"), {"net": 5, "status": "closed", "confluences": None}]
    res = sc.setup_results(trades)
    assert res["closed"] == 3
    top = res["by_setup"][0]
    assert top["group"] == "C1+C4+C5" and top["trades"] == 2 and top["win_rate"] == 0.5 and top["net"] == 30
    c5 = next(c for c in res["by_check"] if c["check"] == "C5")
    assert c5["with"]["trades"] == 3 and c5["without"]["trades"] == 0
    c1 = next(c for c in res["by_check"] if c["check"] == "C1")
    assert c1["with"]["net"] == 30 and c1["without"]["net"] == -10
    assert "Results by setup" in sc.render_setup_results(res)


def test_journal_page_without_mt5(tmp_path):
    p = sc.write_journal(CFG, tmp_path, tmp_path / "out", None, pd.Timestamp("2026-10-06 15:00", tz="UTC"), "test")
    txt = p.read_text(encoding="utf-8")
    assert "Trading journal and balance" in txt and "MT5 account unavailable" in txt
    assert (tmp_path / "logs" / "trade_journal.csv").exists()


# --------------------------------------------------------------- schedule and alerts (cfg-0.9.0)
def test_schedule_every_two_hours_keeps_evening_and_preny():
    runs = sc.scheduled_runs(CFG)
    assert len(runs) == 12 and all(m == 5 for _, m, _ in runs)
    assert (0, 5, "evening") in runs and (12, 5, "preny") in runs and (14, 5, "intraday") in runs
    t, k = sc.next_scheduled(pd.Timestamp("2026-10-07 12:30", tz="UTC"), CFG)
    assert (t, k) == (pd.Timestamp("2026-10-07 14:05", tz="UTC"), "intraday")
    t, k = sc.next_scheduled(pd.Timestamp("2026-10-07 23:10", tz="UTC"), CFG)
    assert (t, k) == (pd.Timestamp("2026-10-08 00:05", tz="UTC"), "evening")
    assert sc.scheduled_runs({"runs": {"every_hours": 0}}) == [(0, 5, "evening"), (12, 5, "preny")]


def test_intraday_run_keeps_daily_bias_from_last_evening_run():
    assert sc.resolve_run("intraday", pd.Timestamp("2026-10-07 16:05", tz="UTC")) == \
        ("intraday", pd.Timestamp("2026-10-07 00:05", tz="UTC"))
    assert sc.resolve_run("intraday", pd.Timestamp("2026-10-07 00:01", tz="UTC"))[1] == pd.Timestamp("2026-10-06 00:05", tz="UTC")


def test_new_graded_only_new_or_upgraded():
    def row(sym, grade, total=4):
        r = sc.Row(sym, "FX", "long")
        r.grade, r.total = grade, total
        return r
    prev = {("EURUSD", "long"): "B", ("GBPUSD", "long"): "A", ("USDJPY", "long"): ""}
    rows = [row("EURUSD", "A"), row("GBPUSD", "B"), row("USDJPY", "B"), row("AUDUSD", ""), row("USDCAD", "B")]
    assert [r.symbol for r in sc.new_graded(prev, rows)] == ["EURUSD", "USDCAD", "USDJPY"]   # A first, then by total/symbol


def test_previous_grades_skips_demo_and_reads_newest(tmp_path):
    def scan(stamp, grade, demo=False):
        (tmp_path / f"scan_{stamp}_intraday.json").write_text(json.dumps(
            {"meta": {"demo": demo}, "rows": [{"symbol": "EURUSD", "direction": "long", "grade": grade}]}), encoding="utf-8")
    scan("20261007T1005Z", "B")
    scan("20261007T1205Z", "A", demo=True)
    name, grades = sc.previous_grades(tmp_path)
    assert name == "scan_20261007T1005Z_intraday.json" and grades == {("EURUSD", "long"): "B"}


def test_calendar_snapshot_reused_within_refresh(tmp_path):
    snap = tmp_path / "data" / "calendar_snapshots"
    snap.mkdir(parents=True)
    (snap / "ff_2026-W41_20261007T1005Z.json").write_text(json.dumps([{"title": "CPI"}]), encoding="utf-8")
    (snap / "ff_2026-W40_20261002T1005Z.json").write_text("[]", encoding="utf-8")
    t, evs = sc.latest_calendar_snapshot(snap, pd.Timestamp("2026-10-07 12:05", tz="UTC"))
    assert t == pd.Timestamp("2026-10-07 10:05", tz="UTC") and evs == [{"title": "CPI"}]
    cfg = {**CFG, "paths": {**CFG["paths"], "data_dir": "data"}}
    evs, status = sc.load_calendar(cfg, tmp_path, pd.Timestamp("2026-10-07 12:05", tz="UTC"), demo=False)
    assert evs == [{"title": "CPI"}] and status.startswith("snapshot from")       # no network call
    assert sc.latest_calendar_snapshot(snap, pd.Timestamp("2026-10-12 08:00", tz="UTC")) is None   # new week


def test_prune_only_old_intraday_html_and_csv(tmp_path):
    for name in ("scan_20260901T1405Z_intraday.html", "scan_20260901T1405Z_intraday.csv",
                 "scan_20260901T1405Z_intraday.json", "scan_20260901T1205Z_preNY.html",
                 "scan_20261006T1405Z_intraday.html"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert sc.prune_outputs(tmp_path, pd.Timestamp("2026-10-07 12:05", tz="UTC"), 14) == 2
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["scan_20260901T1205Z_preNY.html", "scan_20260901T1405Z_intraday.json", "scan_20261006T1405Z_intraday.html"]


# --------------------------------------------------------------- Weekly/Daily structure (cfg-0.10.0)
@pytest.mark.parametrize(
    "weekly,daily,direction,c1,phrase",
    [
        ("long", "long", "long", True, "look for buys, high confidence"),
        ("short", "short", "short", True, "look for sells"),
        ("long", "short", "long", False, "wait for a Daily higher low and reversal, then buy"),
        ("long", "short", "short", False, "Against the Weekly"),          # no shorting a bullish Weekly
        ("short", "long", "long", False, "small bounce possible but risky"),
        ("short", "long", "short", False, "wait for a Daily lower high and reversal, then sell"),
        (None, "long", "long", False, "Weekly consolidating"),
        ("long", None, "long", False, "wait for the Daily to confirm"),
    ],
)
def test_weekly_daily_read(weekly, daily, direction, c1, phrase):
    ok, note = sc.weekly_daily_read(weekly, daily, direction)
    assert ok is c1 and phrase in note


@pytest.mark.parametrize(
    "daily,bias,h4,direction,status",
    [
        ("intact", "long", "intact", "long", "ok"),
        ("intact", "long", "broken", "long", "hold"),     # 4H broke, Daily intact: stay in
        ("broken", "long", "intact", "long", "exit"),     # Daily closed through the higher low: get out
        ("intact", "short", "intact", "long", "exit"),    # Daily bias turned against the trade
        ("none", "neutral", "intact", "long", "watch"),
    ],
)
def test_exit_check(daily, bias, h4, direction, status):
    assert sc.exit_check(daily, bias, h4, direction)[0] == status


def test_structure_check_reports_a_close_through_as_broken():
    idx4 = pd.date_range("2026-09-01", periods=9, freq="4h", tz="UTC")
    df4 = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}, index=idx4)
    lower = [sc.Pivot(1, "L", 1.10, 3), sc.Pivot(3, "H", 1.13, 5), sc.Pivot(5, "L", 1.09, 7)]
    idx2 = pd.date_range(idx4[5], periods=4, freq="2h", tz="UTC")
    held = pd.DataFrame({"close": [1.10, 1.11, 1.12, 1.11]}, index=idx2)
    assert sc.structure_check(df4, lower, held, "long")[0] == "none"        # lower low, nothing to hold
    through = held.assign(close=[1.10, 1.08, 1.12, 1.11])
    assert sc.structure_check(df4, lower, through, "long")[0] == "broken"


def test_exit_alert_once_per_violation(monkeypatch):
    sent = []
    monkeypatch.setattr(sc, "windows_toast", lambda title, body, link=None: sent.append(title) or True)
    rows = []
    for d in ("long", "short"):
        r = sc.Row("XAUUSD", "CFD", d)
        r.daily_struct, r.h4_struct, r.daily_bias = ("broken" if d == "long" else "none"), "intact", "neutral"
        rows.append(r)
    pos = [{"ticket": 7, "symbol": "XAUUSD", "direction": "long"}, {"ticket": 8, "symbol": "EURUSD", "direction": "long"}]
    sc.annotate_structure(pos, rows, UNIVERSE)
    assert pos[0]["structure"] == "exit" and "structure" not in pos[1]          # FX positions are not checked
    sc.alert_exits(CFG, pos, {}, Path("x.html"))
    sc.alert_exits(CFG, pos, {7: "exit"}, Path("x.html"))                       # already flagged last run
    assert sent == ["Scanner: EXIT 1 position"]


def test_demo_weekly_instruments_use_weekly_daily_and_daily_c6(tmp_path):
    paths = sc.run_scan(CFG, Path(__file__).resolve().parents[1], "preny", pd.Timestamp("2026-10-02T12:05Z"),
                        "tradingview", demo=True, out_dir=tmp_path)
    rows = json.loads(paths["json"].read_text(encoding="utf-8"))["rows"]
    wk = [r for r in rows if r["symbol"] in ("XAUUSD", "GC", "SPX500", "ES", "WTI", "CL")]
    assert len(wk) == 12 and all(r["weekly"] and r["htf_note"] for r in wk)
    assert all(r["c6"] == (r["daily_struct"] == "intact") for r in wk)
    fx = [r for r in rows if r["group"].startswith("FX")]
    assert all(not r["weekly"] and r["c6"] == (r["h4_struct"] == "intact") for r in fx)


@pytest.mark.parametrize("remote_newer", [False, True])
def test_distributed_cot_keeps_history_and_future_api_weeks(tmp_path, monkeypatch, remote_newer):
    path = tmp_path / "data/cot/cot_distributed.csv"
    path.parent.mkdir(parents=True)
    path.write_text("market,report_family,report_date,publication_ts,long,short,open_interest\n"
                    "EUR,TFF,2026-09-29,2026-10-02T19:30:00Z,20,5,100\n"
                    "EUR,TFF,2026-10-06,2026-10-09T19:30:00Z,30,5,100\n")
    dates = ["2026-10-06"] + (["2026-10-13"] if remote_newer else [])
    frame = pd.DataFrame({"report_date": pd.to_datetime(dates),
                          "publication_ts": pd.to_datetime(["2026-10-09T19:30Z"] + (["2026-10-16T19:30Z"] if remote_newer else [])),
                          "net": [999] + ([40] if remote_newer else []),
                          "open_interest": [100] * len(dates)})
    monkeypatch.setattr(sc.CotSource, "_load_api", lambda self: {"EUR": sc.CotSeries("EUR", "TFF", frame, "Euro FX")})
    result = sc.CotSource(CFG, tmp_path).load()["EUR"]
    assert len(result.frame) == (3 if remote_newer else 2)
    assert result.frame.loc[result.frame.report_date == pd.Timestamp("2026-10-06"), "net"].iloc[0] == 25
    assert result.frame.net.iloc[-1] == (40 if remote_newer else 25)
    assert result.market_name == "Euro FX"


def test_distributed_cot_works_when_api_returns_no_markets(tmp_path, monkeypatch):
    path = tmp_path / "data/cot/cot_distributed.csv"
    path.parent.mkdir(parents=True)
    path.write_text("market,report_family,report_date,publication_ts,long,short,open_interest\n"
                    "EUR,TFF,2026-10-06,2026-10-09T19:30:00Z,30,5,100\n")
    monkeypatch.setattr(sc.CotSource, "_load_api", lambda self: {})
    series = sc.CotSource(CFG, tmp_path).load()["EUR"]
    assert series.frame.net.iloc[-1] == 25
    asof = pd.Timestamp("2026-10-21T00:00Z")
    assert sc.cot_for_instrument(UNIVERSE["EURUSD"], {"EUR": series}, asof, CFG["cot"]).status in ("unavailable", "stale")


# --------------------------------------------------------------- cfg-0.19.0 Swaggy alignment
def _impulse_case():
    h = [10.5, 10.6, 10.7, 11.0, 10.7, 10.5, 10.2, 10.0, 10.3, 10.6, 11.0, 11.5, 12.0, 12.5, 13.0, 12.7, 12.6]
    l = [x - 0.4 for x in h]
    l[7] = 9.4
    c = [(a + b) / 2 for a, b in zip(h, l)]
    pre_h = [10.5 + 0.01 * (i % 3) for i in range(30)]
    df = bars(pre_h + h, [x - 0.4 for x in pre_h] + l, c=[x - 0.2 for x in pre_h] + c)
    a = sc.atr(df, 14)
    a[:] = 0.5
    return df, swings(df, "internal"), a


def _daily_after(df4, close, low=None):
    t = df4.index[-1].normalize()
    return pd.DataFrame({"open": [12.6], "high": [12.8], "low": [close if low is None else low], "close": [close]},
                        index=pd.DatetimeIndex([t], tz="UTC"))


def test_impulse_dies_on_daily_close_beyond_786_not_on_a_wick():
    df, piv, a = _impulse_case()                    # A 9.4, B 13.0: 78.6% = 10.1704
    f = CFG["features"]
    assert f["impulse"]["invalidate_daily_close_fib"] == 0.786 and not f["impulse"]["void_beyond_origin"]
    assert sc.select_impulse(df, piv, a, sc.LONG, f, _daily_after(df, 10.50, low=9.90))[0] is not None   # wick only
    imp, why = sc.select_impulse(df, piv, a, sc.LONG, f, _daily_after(df, 10.10))
    assert imp is None and "78.6" in why
    assert sc.select_impulse(df, piv, a, sc.LONG, f)[0] is not None          # no Daily bars: rule not applied


def test_c4_counts_at_the_fib_band_as_well_as_the_zone():
    df, atr2 = _candles(DOWN, [HAMMER], shift=0.0100)                       # hammer 100 pips above the key zone
    assert _c4(df, atr2, sc.LONG) == ""
    band = (1.1070, 1.1100)                                                  # Fib retracement band around the hammer low
    assert sc.candle_signal(df, atr2, UNIVERSE["EURUSD"], sc.LONG, CFG["features"]["candle"], ZL, ZH, band) == "hammer"


@pytest.mark.parametrize(
    "counter,kept,status",
    [(True, None, "tighten"), (False, 2, "exit"), (True, 3, "tighten"), (False, 3, "ok")],
)
def test_exit_check_lower_high_and_confluence_count(counter, kept, status):
    assert sc.exit_check("intact", "long", "intact", "long", counter, kept)[0] == status


def test_counter_swing_long_and_short():
    P = sc.Pivot
    seq = [P(1, "H", 1.20, 3), P(3, "L", 1.15, 5), P(5, "H", 1.18, 7)]
    assert sc.counter_swing(seq, sc.LONG) and not sc.counter_swing(seq, sc.SHORT)
    seq2 = [P(1, "L", 1.10, 3), P(3, "H", 1.15, 5), P(5, "L", 1.12, 7)]
    assert sc.counter_swing(seq2, sc.SHORT) and not sc.counter_swing(seq2, sc.LONG)


def test_confluences_standing_counts_losses_on_daily_close():
    entry = {"c1": True, "c2": True, "c3": True, "c5": True, "zone_low": 1.0985, "zone_high": 1.1015,
             "plan": {"stop_786": 1.0960}}
    now = sc.Row("EURUSD", "FX major", "long")
    now.daily_bias, now.h4_struct, now.c5, now.daily_close = "long", "intact", True, 1.1050
    assert sc.confluences_standing(entry, now, False)[0] == 4
    now.daily_close, now.c5 = 1.0970, False                                   # closed below the zone, above 78.6
    kept, lost, watch = sc.confluences_standing(entry, now, False)
    assert kept == 3 and lost == ["C2"] and watch
    now.daily_close = 1.0950                                                  # and below the 78.6
    assert sc.confluences_standing(entry, now, False)[:2] == (2, ["C2", "C3"])


def test_fx_positions_are_now_checked_and_use_the_entry_scan(tmp_path):
    scan = {"meta": {"asof_utc": "2026-11-10 00:05", "demo": False},
            "rows": [{"symbol": "EURUSD", "direction": "long", "c1": True, "c2": True, "c3": True,
                      "zone_low": 1.0985, "zone_high": 1.1015, "plan": {"stop_786": 1.0960}}]}
    (tmp_path / "scan_20261110_0005.json").write_text(json.dumps(scan), encoding="utf-8")
    r = sc.Row("EURUSD", "FX major", "long")
    r.daily_struct, r.h4_struct, r.daily_bias, r.daily_close = "intact", "intact", "long", 1.0970
    pos = [{"ticket": 9, "symbol": "EURUSD", "direction": "long", "open_utc": "2026-11-10 08:00",
            "open_price": 1.1000, "price": 1.0975}]
    sc.annotate_structure(pos, [r], UNIVERSE, tmp_path)
    assert pos[0]["structure"] == "exit" and pos[0]["confluences_standing"] == 2
    r.daily_close, r.daily_counter_swing, r.protect_level = 1.1030, True, 1.0990
    pos[0]["price"] = 1.1060
    sc.annotate_structure(pos, [r], UNIVERSE, tmp_path)
    assert pos[0]["structure"] == "tighten" and "suggested stop 1.1" in pos[0]["structure_note"]


def test_daily_close_before_entry_does_not_count_against_the_trade():
    entry = {"c1": True, "c2": True, "c3": True, "zone_low": 1.0985, "zone_high": 1.1015, "plan": {"stop_786": 1.0960}}
    now = sc.Row("EURUSD", "FX major", "long")
    now.daily_bias, now.h4_struct, now.daily_close = "long", "intact", 1.0950
    now.daily_close_utc = "2026-11-10 00:00:00+00:00"
    opened = pd.Timestamp("2026-11-10 08:00", tz="UTC")
    assert sc.confluences_standing(entry, now, False, opened)[0] == 3      # that close was before the entry
    assert sc.confluences_standing(entry, now, False, opened - pd.Timedelta(days=1))[0] == 1

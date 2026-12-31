"""ipt_profile.py (ipt-1): IPT workbook import and the display-only personality layer in the structure read."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ipt_profile as ipt  # noqa: E402
import market_structure as ms  # noqa: E402
import structure_read as sr  # noqa: E402
from test_structure_read import TICK, zigzag  # noqa: E402

WORKBOOK = Path(__file__).resolve().parents[3] / "data" / "personality" / "ipt" / "source" / \
    "IPT_personality_EURUSD_QDM_OPTIMIZED_v2.xlsx"


def _stat_rows(typ, count, med, p75, p90, group=None, share=None):
    r = [[group, typ, count, 1.0, share, "Median", *med]]
    r += [[None, None, None, None, None, "P75", *p75], [None, None, None, None, None, "P90", *p90],
          [None, None, None, None, None, "Mean", *med]]
    return r


def synthetic_profile():
    v = lambda atr, fib, bars: [atr * 70, atr * 700, atr, fib, bars, bars * 24]  # noqa: E731
    rows = [["Data 2013.01.01 00:00  to  2026.10.05 00:00"], ["1. Swing moves (consecutive main swings)"]]
    for typ in ("mLH → mLL", "mHL → mHH"):
        rows += _stat_rows(typ, 75, v(4, 1.7, 9), v(6, 2.5, 14), v(7.7, 3.0, 23), "Trend push" if typ[1] == "L" else None)
    for typ in ("mLL → mLH", "mHH → mHL"):
        rows += _stat_rows(typ, 80, v(2.9, 0.6, 6), v(3.6, 0.74, 9), v(4.8, 0.9, 11), "Pullback")
    rows += [["3. Structure breaks (close beyond the trend-flip level)"]]
    rows += _stat_rows("Bullish - true", 42, v(2, .5, 16), v(3, .9, 21), v(4, 1.5, 27), "Bullish", 0.79)
    rows += _stat_rows("Bullish - false", 11, v(1, .4, 14), v(2, .7, 20), v(4, 1.3, 28), None, 0.21)
    rows += _stat_rows("Bearish - true", 44, v(2, .6, 18), v(4, 1, 23), v(6, 1.9, 30), "Bearish", 0.83)
    rows += _stat_rows("Bearish - false", 9, v(.7, .4, 8), v(1.4, .6, 14), v(2.6, 1, 19), None, 0.17)
    rows += [["4. Failed break wick overshoot (trend-flip level)"]]
    rows += _stat_rows("Wick above protected high (downtrend)", 19, v(.16, .07, 2), v(.26, .1, 4), v(.47, .2, 4), "Downtrend")
    rows += _stat_rows("Wick below protected low (uptrend)", 17, v(.14, .05, 1), v(.21, .09, 2), v(.31, .12, 4), "Uptrend")
    rows += [["5. EMA runs (closes on one side of the 54 EMA, 2-candle buffer)"]]
    rows += _stat_rows("Rising (closes above EMA)", 90, v(2.3, .9, 11), v(4.5, 2.4, 30), v(8, 5.3, 51), "Above EMA")
    rows += _stat_rows("Falling (closes below EMA)", 89, v(2.1, .9, 11), v(3.9, 2.1, 25), v(8.1, 6.6, 68), "Below EMA")
    rows += [["6. EMA run net close move"]]
    rows += _stat_rows("Rising (closes above EMA)", 90, v(.5, 0, 0), v(1.6, 0, 0), v(3.4, 0, 0), "Above EMA")
    t = ipt.parse_sheet(rows)
    return {"version": ipt.PROFILE_VERSION, "symbol": "EURUSD", "source_symbol": "EURUSD_QDM", "source_file": "x.xlsx",
            "data_from": "2013.01.01", "data_to": "2026.10.06", "timeframes": {"D": t, "4H": t, "W": t}}


def test_parse_sheet_reads_counts_and_stats_and_keeps_duplicate_types_apart():
    t = synthetic_profile()["timeframes"]["D"]
    assert t["header"].startswith("Data 2013")
    r = t["types"]["Bullish - true"]
    assert r["count"] == 42 and r["share"] == 0.79 and r["group"] == "Bullish"
    assert r["stats"]["P90"]["atr"] == 4 and r["stats"]["Median"]["bars"] == 16
    assert t["types"]["Rising (closes above EMA)"]["section"].startswith("EMA runs")
    assert t["types"]["EMA run net close move: Rising (closes above EMA)"]["stats"]["Median"]["atr"] == 0.5


def test_norm_symbol():
    assert ipt.norm_symbol("EURUSD_QDM") == ipt.norm_symbol("eurusd") == ipt.norm_symbol("EURUSD.r") == "EURUSD"


def test_ema_run_needs_two_closes_on_the_other_side():
    c = np.r_[np.linspace(1.0, 2.0, 80), [1.0], np.linspace(2.0, 2.1, 5)]   # one-candle poke below is ignored
    r = ipt.ema_run(c)
    assert r["side"] == "above" and r["bars"] > 10
    c2 = np.r_[np.linspace(1.0, 2.0, 80), [0.5, 0.5, 0.5]]
    r2 = ipt.ema_run(c2)
    assert r2["side"] == "below" and r2["bars"] == 3   # the run starts at the first of the 2 closes below


def test_personality_never_changes_the_verdict_or_evidence():
    prof = synthetic_profile()
    for legs in ([0.02, -0.01] * 8, [-0.02, 0.01] * 8, [0.02, -0.01] * 6 + [-0.05]):
        df = zigzag(legs)
        args = ("D", df.open, df.high, df.low, df.close, list(df.index), TICK)
        a, b = sr.read_timeframe(*args), sr.read_timeframe(*args, profile=prof)
        assert "personality" not in a
        assert b.get("personality", {}).get("notes"), "a profile with this timeframe adds notes"
        for k in ("verdict", "verdict_text", "evidence", "looks_like", "structure", "levels", "bos"):
            assert a.get(k) == b.get(k)


def test_flip_break_base_rate_only_on_bos_against_structure():
    prof = synthetic_profile()
    df = zigzag([0.02, -0.01] * 6 + [-0.05])          # uptrend, then a close through the last higher low
    t = sr.read_timeframe("D", df.open, df.high, df.low, df.close, list(df.index), TICK, profile=prof)
    assert t["bos"]["kind"].startswith("against")
    fb = t["personality"]["facts"]["flip_break"]
    assert fb["side"] == "bear" and fb["n"] == 53 and abs(fb["true_rate"] - 44 / 53) < 1e-9
    up = zigzag([0.02, -0.01] * 8)
    t2 = sr.read_timeframe("D", up.open, up.high, up.low, up.close, list(up.index), TICK, profile=prof)
    assert "flip_break" not in t2["personality"]["facts"]


def test_swing_fib_matches_hand_calculation():
    prof = synthetic_profile()
    df = zigzag([0.02, -0.01] * 8)
    h, l, c = df.high.values, df.low.values, df.close.values
    t = sr.read_timeframe("D", df.open, h, l, c, list(df.index), TICK, profile=prof)
    seq = ms.alternating_upto(ms.find_swings(h, l, c, TICK, ms.level({}, "main")), len(c) - 1)
    last, prev = seq[-1], seq[-2]
    sw = t["personality"]["facts"]["swing"]
    if last.kind == "H":
        want = (last.price - l[last.k:].min()) / (last.price - prev.price)
    else:
        want = (h[last.k:].max() - last.price) / (prev.price - last.price)
    assert sw["fib"] == pytest.approx(want, abs=1e-3)


def test_instrument_without_a_profile_reads_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("IPT_PROFILE_DIR", str(tmp_path))
    df = zigzag([0.02, -0.01] * 8)
    rd = sr.read_instrument("GBPUSD", {"D": df, "4H": df}, TICK)
    assert rd["personality_profile"] is None
    assert all("personality" not in t for t in rd["timeframes"].values())


def test_profile_is_found_by_symbol(tmp_path, monkeypatch):
    monkeypatch.setenv("IPT_PROFILE_DIR", str(tmp_path))
    ipt.save(synthetic_profile(), tmp_path)
    df = zigzag([0.02, -0.01] * 8)
    rd = sr.read_instrument("EURUSD", {"D": df}, TICK)
    assert rd["personality_profile"].startswith("ipt-1")
    assert rd["timeframes"]["D"]["personality"]["notes"]
    assert "personality:" in sr.text_block(rd)


@pytest.mark.skipif(not WORKBOOK.exists(), reason="owner EURUSD workbook not in data/personality/ipt/source")
def test_real_eurusd_workbook_imports_to_the_published_numbers():
    p = ipt.import_workbook(WORKBOOK)
    assert p["symbol"] == "EURUSD" and set(p["timeframes"]) >= {"W", "D", "4H"}
    d = p["timeframes"]["D"]["types"]
    assert (d["Bullish - true"]["count"], d["Bullish - false"]["count"]) == (42, 11)       # 79.3% true
    assert (d["Bearish - true"]["count"], d["Bearish - false"]["count"]) == (44, 9)        # 83.0% true
    assert d["mHH → mHL"]["stats"]["Median"]["fib"] == pytest.approx(0.6235, abs=1e-4)    # pullback 62%
    assert d["Wick below protected low (uptrend)"]["stats"]["P90"]["atr"] == pytest.approx(0.31)
    assert d["Rising (closes above EMA)"]["stats"]["P90"]["bars"] == pytest.approx(51.1)

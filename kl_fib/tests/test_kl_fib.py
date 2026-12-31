"""KL-Fib v2.1.0: swing parity with market_structure.py, causality, and the MT5 feed contract."""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_structure as ms  # noqa: E402
from kl_fib import cli, engine  # noqa: E402


def ohlc(n, seed, scale=1.0, start="2024-01-01", freq="2h", tick=0.01, base=2000.0):
    rng = np.random.default_rng(seed)
    c = base + np.cumsum(rng.standard_t(3, n) * scale)
    c = np.round(c / tick) * tick
    o = np.r_[c[0], c[:-1]]
    hi = np.round((np.maximum(o, c) + np.abs(rng.normal(0, 0.6 * scale, n))) / tick) * tick
    lo = np.round((np.minimum(o, c) - np.abs(rng.normal(0, 0.6 * scale, n))) / tick) * tick
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c}, index=idx)


def nan_eq(a, b):
    return (math.isnan(a) and math.isnan(b)) or a == b


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("level", ["main", "internal"])
def test_structure_history_matches_alternating_sequence(seed, level):
    b = ohlc(1200, seed, scale=1 + seed * 0.5)
    lv = ms.SwingLevel.of(ms.DEFAULTS[level])
    st = engine.structure(b, 0.01, lv)
    h, l, c = b[["high", "low", "close"]].to_numpy(float).T
    piv = ms.find_swings(h, l, c, 0.01, lv, atr_arr=engine.atrn(h, l, c, 14))
    assert len(piv) > 50
    for j in range(len(b)):
        seq = ms.alternating_upto(piv, j)
        hs = [p.price for p in seq if p.kind == "H"][::-1] + [math.nan] * 3
        ls = [p.price for p in seq if p.kind == "L"][::-1] + [math.nan] * 3
        row = st.iloc[j]
        assert all(nan_eq(row[f"h{i+1}"], hs[i]) for i in range(3)), j
        assert all(nan_eq(row[f"l{i+1}"], ls[i]) for i in range(3)), j
        assert bool(row.nh) == any(p.kind == "H" and p.confirm == j for p in piv)
        assert bool(row.nl) == any(p.kind == "L" and p.confirm == j for p in piv)


def test_trend_uses_equal_tolerance():
    st = engine.structure(ohlc(800, 9), 0.01)
    tol = 5 * 0.01
    up = st.s == 1
    assert ((st.h1 - st.h2)[up] > tol).all() and ((st.l1 - st.l2)[up] > tol).all()
    dn = st.s == -1
    assert ((st.h2 - st.h1)[dn] > tol).all() and ((st.l2 - st.l1)[dn] > tol).all()


def test_impulse_endpoints_are_internal_swings():
    b = ohlc(3000, 3, scale=2.5)
    lv = ms.SwingLevel.of(ms.DEFAULTS["internal"])
    h, l, c = b[["high", "low", "close"]].to_numpy(float).T
    times = set((b.index.as_unit("ns").asi8 // 10**9)[[p.k for p in engine.swings(b, 0.01, lv)]].tolist())
    imp = engine.impulses(b, 100, 10, 0.1, 0.01)
    trend_up = imp.loc[imp.uk == 1, ["uat", "ubt"]].drop_duplicates()
    trend_dn = imp.loc[imp.dk == 1, ["dat", "dbt"]].drop_duplicates()
    assert len(trend_up) + len(trend_dn) > 0
    for col in ("uat", "ubt"):
        assert trend_up[col].isin(times).all()
    for col in ("dat", "dbt"):
        assert trend_dn[col].isin(times).all()


def synthetic_h1(n=24 * 400, seed=5):
    return ohlc(n, seed, scale=1.2, start="2024-01-01", freq="1h")


def test_prefix_causality():
    h1 = synthetic_h1()
    full = engine.simulate(h1, "XAUUSD")["signals"]
    assert len(full) > 0, "fixture should produce signals"
    cut = h1.index[int(len(h1) * 0.7)]
    part = engine.simulate(h1, "XAUUSD", stop_at=cut)["signals"]
    before = full.loc[pd.to_datetime(full.signal_at) < cut]
    key = ["signal_at", "side", "entry", "stop", "tp1", "conf"]
    assert part[key].reset_index(drop=True).equals(before[key].reset_index(drop=True))


def test_feed_contract(tmp_path):
    h1 = synthetic_h1()
    csv = tmp_path / "synthetic_xauusd_h1.csv"
    h1.rename_axis("time").reset_index().to_csv(csv, index=False)
    asof = (h1.index[-1] + pd.Timedelta(hours=1)).isoformat()
    feed, report = tmp_path / "kl_fib_setup.tsv", tmp_path / "report.json"
    rc = cli.main(["--h1", str(csv), "--symbol", "XAUUSD", "--output", str(report), "--mt5-feed", str(feed), "--asof", asof])
    assert rc == 0
    lines = feed.read_bytes().decode("utf-8").split("\r\n")  # bytes: the bridge needs CRLF exactly
    assert lines[0] == "\t".join(cli.COLUMNS) and lines[2] == ""
    row = dict(zip(cli.COLUMNS, lines[1].split("\t")))
    assert len(lines[1].split("\t")) == 26
    assert row["schema"] == "its-mt5-bridge-1" and row["strategy_id"] == "kl_fib_setup" and row["strategy_version"] == "2.1.0"
    assert row["status"] in ("SIGNAL", "FLAT") and (row["status"] == "SIGNAL") == (row["signal"] != "0")
    assert row["synthetic"] == "1" and row["replay"] == "1" and row["timeframe"] == "2H"
    opened, avail, gen, exp = (int(row[k]) for k in ("bar_open_utc", "available_utc", "generated_utc", "expires_utc"))
    assert avail >= opened + 7200 and avail <= gen < exp
    assert len(row["config_hash"]) == 64 and len(row["dataset_hash"]) == 64
    assert json.loads(row["payload_json"])["strategy_version"] == "2.1.0"
    assert json.loads(report.read_text())["latest"]["structure"] == "msema-1"


def test_feed_rejects_stale_live_data(tmp_path):
    h1 = synthetic_h1(24 * 120)
    csv = tmp_path / "bars.csv"
    h1.rename_axis("time").reset_index().to_csv(csv, index=False)
    feed = tmp_path / "f.tsv"
    rc = cli.main(["--h1", str(csv), "--symbol", "XAUUSD", "--output", str(tmp_path / "r.json"), "--mt5-feed", str(feed)])
    assert rc == 2
    assert "\tERROR\t" in feed.read_text(encoding="utf-8")

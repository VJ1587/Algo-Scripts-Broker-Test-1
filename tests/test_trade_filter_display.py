"""cfg-0.21.0 scan confidence column (Work/dev/shared/trade_filter): display only, never changes a row's checks."""
import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scanner as sc  # noqa: E402

CFG = sc.load_config(Path(__file__).resolve().parents[1] / "scanner_config.yaml")
UNIVERSE = {i.symbol: i for i in sc.build_universe(CFG)}


def _h1(n_days=420, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-06", periods=n_days * 24, freq="1h", tz="UTC")
    idx = idx[idx.day_of_week < 5]
    c = 1.10 * np.exp(np.cumsum(rng.normal(0, 0.0012, len(idx))))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.0006, len(idx))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.0006, len(idx))))
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, index=idx)


def _row(h1):
    t = h1.index[-1] + pd.Timedelta(hours=1)
    P = float(h1["close"].iloc[-1])
    A, B = P - 0.012, P + 0.006
    r = sc.Row("EURUSD", "FX major", sc.LONG, section="qualified", grade="B", c1=True, c3=True, c5=True, technical=3)
    r.ref_price, r.ref_time = P, str(t)
    r.impulse = {"A": A, "B": B, "A_time": str(t - pd.Timedelta(hours=40)), "B_time": str(t - pd.Timedelta(hours=16))}
    r.plan = sc.fib_plan(r.impulse, CFG["features"])
    return r


def test_column_is_display_only_and_flagged():
    h1 = _h1()
    r = _row(h1)
    before = copy.deepcopy(r.__dict__)
    sc.trade_filter_display([r], UNIVERSE["EURUSD"], h1, CFG)
    tf = r.trade_filter
    assert tf.get("display_only") is True
    assert tf["text"].startswith("conf TP1/TP2/TP3"), tf
    assert all(0 < tf["p"][k] < 1 for k in ("tp1", "tp2", "tp3"))
    if not all(tf["validated"].values()):
        assert "model not validated" in tf["text"]
    after = {k: v for k, v in r.__dict__.items() if k != "trade_filter"}
    assert after == {k: v for k, v in before.items() if k != "trade_filter"}


def test_failures_never_raise():
    h1 = _h1()
    r = _row(h1)
    cfg = copy.deepcopy(CFG)
    cfg["trade_filter"]["model"] = str(Path(__file__).parent / "no_such_model.json")
    sc.trade_filter_display([r], UNIVERSE["EURUSD"], h1, cfg)
    assert r.trade_filter["text"].startswith("conf n/a")
    r2 = _row(h1)
    sc.trade_filter_display([r2], UNIVERSE["EURUSD"], None, CFG)
    assert r2.trade_filter["text"].startswith("conf n/a")


def test_disabled_leaves_rows_alone():
    h1 = _h1()
    r = _row(h1)
    cfg = copy.deepcopy(CFG)
    cfg["trade_filter"]["enabled"] = False
    sc.trade_filter_display([r], UNIVERSE["EURUSD"], h1, cfg)
    assert r.trade_filter == {}


def test_render_shows_column():
    h1 = _h1()
    r = _row(h1)
    r.trade_plan = {"entry_low": 1.0, "entry_high": 1.001, "stop": 0.99, "stop_source": "Fib 78.6%", "tp1": 1.03,
                    "tp1_source": "Fib -27%", "risk": 0.01, "reward": 0.03, "rr": 3.0, "rr_grade": "A", "note": ""}
    sc.trade_filter_display([r], UNIVERSE["EURUSD"], h1, CFG)
    html = sc.render_trade_plans([r])
    assert "Scan confidence (display only)" in html and "conf TP1/TP2/TP3" in html

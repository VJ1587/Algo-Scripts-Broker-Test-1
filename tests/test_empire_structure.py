"""empire/levels.py market-made swing levels on structure msema-1: every committed swing of the chosen level,
known from the close of its confirming bar (no look-ahead), and nothing from the old 20-bar pivot rule."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import market_structure as ms  # noqa: E402
from empire import levels as lv  # noqa: E402

TICK = 0.00001
NO_MERGE = -1.0   # merge_within < 0 keeps every candidate level on its own


def daily(n=1500, seed=3):
    rng = np.random.default_rng(seed)
    c = 1.1 + np.cumsum(rng.standard_t(3, n)) * 0.004
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.003, n))
    lo = np.minimum(o, c) - np.abs(rng.normal(0, 0.003, n))
    idx = pd.bdate_range("2015-01-01", periods=n, tz="UTC")
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c}, index=idx)


@pytest.mark.parametrize("level", ["main", "internal"])
def test_swing_levels_are_msema_swings_known_at_confirm(level):
    b = daily()
    got = [x for x in lv.market_levels(b, level, NO_MERGE, TICK) if x[1].startswith("swing")]
    h, l, c = (b[k].to_numpy(float) for k in ("high", "low", "close"))
    piv = ms.find_swings(h, l, c, TICK, ms.level({}, level))
    want = sorted((float(p.price), b.index[p.confirm]) for p in piv)
    assert len(piv) > 20
    assert sorted((x[0], x[2]) for x in got) == want
    for p in piv:
        assert b.index[p.confirm] > b.index[p.k]


def test_prefix_gives_same_swing_levels():
    b = daily()
    full = {(x[0], x[2]) for x in lv.market_levels(b, "main", NO_MERGE, TICK) if x[1].startswith("swing")}
    cut = b.index[1000]
    part = {(x[0], x[2]) for x in lv.market_levels(b.loc[:cut], "main", NO_MERGE, TICK) if x[1].startswith("swing")}
    assert part == {x for x in full if x[1] <= cut}


def test_config_uses_swing_level():
    import yaml
    cfg = yaml.safe_load((ROOT / "personality_config.yaml").read_text(encoding="utf-8"))
    assert cfg["levels"]["swing_level"] in ("main", "internal") and "pivot_width" not in cfg["levels"]
    assert all(float(g["tick"]) > 0 for g in cfg["grids"].values())

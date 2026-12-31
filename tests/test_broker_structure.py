"""broker_v11_algo.py on structure msema-1: the per-bar tracker equals market_structure.py, and each role
reads the level the mapping gives it (main: structure, bias, exits, stops, trail; internal: impulse, trend line)."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import broker_v11_algo as bv  # noqa: E402
import market_structure as ms  # noqa: E402

TICK = 0.01


def series(n, seed):
    rng = np.random.default_rng(seed)
    c = np.round((2000 + np.cumsum(rng.standard_t(3, n) * (1 + seed % 3))) / TICK) * TICK
    o = np.r_[c[0], c[:-1]]
    h = np.round((np.maximum(o, c) + np.abs(rng.normal(0, 0.8, n))) / TICK) * TICK
    lo = np.round((np.minimum(o, c) - np.abs(rng.normal(0, 0.8, n))) / TICK) * TICK
    return o, h, lo, c


def feed(seed, n=1500):
    o, h, l, c = series(n, seed)
    levels = {k: ms.SwingLevel.of(ms.DEFAULTS[k]) for k in ("main", "internal")}
    tf = bv.TFState("H4", (), 14, levels, TICK, 5 * TICK)
    rows = []
    for j in range(n):
        emitted = tf.add_bar(o[j], h[j], l[j], c[j], h[j], l[j], j, j + 1)
        rows.append((tf.structure(), [(p.idx, p.kind) for p in tf.swings["main"].alt],
                     [(p.idx, p.kind) for p in tf.swings["internal"].alt], emitted))
    return (h, l, c), levels, tf, rows


@pytest.mark.parametrize("seed", range(4))
def test_tracker_history_matches_market_structure(seed):
    (h, l, c), levels, tf, rows = feed(seed)
    piv = {k: ms.find_swings(h, l, c, TICK, lv) for k, lv in levels.items()}
    assert len(piv["main"]) > 20 and len(piv["internal"]) > len(piv["main"])
    for j, (st, main_alt, int_alt, emitted) in enumerate(rows):
        seq_m = ms.alternating_upto(piv["main"], j)
        assert main_alt == [(p.k, p.kind) for p in seq_m], j
        assert int_alt == [(p.k, p.kind) for p in ms.alternating_upto(piv["internal"], j)], j
        assert st == ms.direction(seq_m, 5 * TICK), j
        assert [(p.idx, p.kind) for p, _ in emitted] == [(p.k, p.kind) for p in piv["main"] if p.confirm == j], j


def test_swing_confirm_times_and_atr():
    (h, l, c), levels, tf, _ = feed(1)
    want = ms.wilder_atr(h, l, c, 14)
    got = np.array(tf.swings["main"].atr)
    assert np.allclose(got[14:], want[14:]) and np.isnan(got[:14]).all()
    for p in tf.swings["main"].alt:
        assert p.confirm_idx >= p.idx + 4 and p.confirm_ns == p.confirm_idx + 1 and p.time_ns == p.idx


def test_roles_read_their_level():
    _, _, tf, _ = feed(2)
    assert tf.latest("H") == [p for p in tf.swings["main"].alt if p.kind == "H"][-1]
    assert tf.last_two("L", "internal") == [p for p in tf.swings["internal"].alt if p.kind == "L"][-2:]
    cfg = bv.StrategyConfig()
    assert cfg.structure_version == ms.STRUCTURE_VERSION and dict(cfg.swing_main) == ms.DEFAULTS["main"]
    assert not hasattr(cfg, "pivot_width")
    internal = {(p.idx, p.kind) for p in tf.swings["internal"].alt}
    for d in (1, -1):
        imp, _ = bv.find_impulse(tf, d, cfg)
        if imp:
            assert (imp.A.idx, imp.A.kind) in internal and (imp.B.idx, imp.B.kind) in internal

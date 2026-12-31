"""market_structure.py against a literal transcription of the MSEMA Recoil v1 structure block.

`_SourceEngine` follows the Pine source statement by statement (candidate detection, confirmation, the
committed arrays with pop / push, and the stateLast / statePrevious class bookkeeping). The engine under
test is organised differently (a stream of committed swings replayed by alternating_upto, classes taken from
the sequence), so agreeing on every bar is the evidence that the reorganisation changed nothing."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import market_structure as ms  # noqa: E402

SIDE_HIGH, SIDE_LOW = 1, -1


class _SourceEngine:
    """One structure level of the Pine source, run bar by bar on arrays (bar_index = j)."""

    def __init__(self, lv: ms.SwingLevel, tick: float, tol_ticks: int):
        self.lv, self.tick, self.tol = lv, tick, tol_ticks * tick
        self.sides, self.prices, self.indexes, self.classes = [], [], [], []
        self.hA = self.lA = False
        self.hP = self.hK = self.hD = self.lP = self.lK = self.lD = None
        self.lastH = self.prevH = self.lastL = self.prevL = None
        self.lastHC = self.lastLC = ""
        self.hCount = self.lCount = 0

    def _dist(self, a):
        lv, tick = self.lv, self.tick
        fixed = lv.fixed_ticks * tick
        atr_d = fixed if np.isnan(a) else a * lv.atr_mult
        if lv.mode == "ATR Only":
            r = atr_d if lv.use_atr else fixed
        elif lv.mode == "Fixed Only":
            r = fixed
        else:
            r = max(atr_d, fixed) if lv.use_atr else fixed
        return max(r, tick)

    def _class_high(self, price, prev):
        if prev is None:
            return "HH"
        if abs(price - prev) <= self.tol:
            return "EH"
        return "HH" if price > prev else "LH"

    def _class_low(self, price, prev):
        if prev is None:
            return "LL"
        if abs(price - prev) <= self.tol:
            return "EL"
        return "HL" if price > prev else "LL"

    def step(self, h, l, atr, j):
        L, R = self.lv.left_bars, self.lv.right_bars
        cand_h = cand_l = False
        if j >= L + R:
            p = h[j - R]
            cand_h = all(p > h[j - R - i] for i in range(1, L + 1)) and all(p >= h[j - R + i] for i in range(1, R + 1))
            q = l[j - R]
            cand_l = all(q < l[j - R - i] for i in range(1, L + 1)) and all(q <= l[j - R + i] for i in range(1, R + 1))
        last_idx = self.indexes[-1] if self.indexes else None
        if cand_h:
            nk = j - R
            if last_idx is None or nk > last_idx:
                if not self.hA or h[nk] >= self.hP:
                    self.hA, self.hP, self.hK, self.hD = True, h[nk], nk, self._dist(atr[nk])
        if cand_l:
            nk = j - R
            if last_idx is None or nk > last_idx:
                if not self.lA or l[nk] <= self.lP:
                    self.lA, self.lP, self.lK, self.lD = True, l[nk], nk, self._dist(atr[nk])
        # high confirmation
        invalid = self.hA and h[j] > self.hP
        confirm = self.hA and not invalid and l[j] <= self.hP - self.hD
        if invalid:
            self.hA = False
        if confirm:
            price, idx, commit, replaced = self.hP, self.hK, True, False
            if self.sides and self.sides[-1] == SIDE_HIGH:
                if price > self.prices[-1]:
                    replaced = True
                    for arr in (self.sides, self.prices, self.indexes, self.classes):
                        arr.pop()
                else:
                    commit = False
            if commit:
                cls = self._class_high(price, self.prevH if replaced else self.lastH)
                self.sides.append(SIDE_HIGH), self.prices.append(price), self.indexes.append(idx), self.classes.append(cls)
                if replaced:
                    self.lastH, self.lastHC = price, cls
                else:
                    self.prevH, self.lastH, self.lastHC = self.lastH, price, cls
                    self.hCount += 1
                if self.lA and self.lK <= idx:
                    self.lA = False
            self.hA = False
        # low confirmation
        invalid = self.lA and l[j] < self.lP
        confirm = self.lA and not invalid and h[j] >= self.lP + self.lD
        if invalid:
            self.lA = False
        if confirm:
            price, idx, commit, replaced = self.lP, self.lK, True, False
            if self.sides and self.sides[-1] == SIDE_LOW:
                if price < self.prices[-1]:
                    replaced = True
                    for arr in (self.sides, self.prices, self.indexes, self.classes):
                        arr.pop()
                else:
                    commit = False
            if commit:
                cls = self._class_low(price, self.prevL if replaced else self.lastL)
                self.sides.append(SIDE_LOW), self.prices.append(price), self.indexes.append(idx), self.classes.append(cls)
                if replaced:
                    self.lastL, self.lastLC = price, cls
                else:
                    self.prevL, self.lastL, self.lastLC = self.lastL, price, cls
                    self.lCount += 1
                if self.hA and self.hK <= idx:
                    self.hA = False
            self.lA = False

    def state(self):
        if self.hCount >= 2 and self.lCount >= 2:
            if self.lastHC == "HH" and self.lastLC == "HL":
                return "Uptrend"
            if self.lastHC == "LH" and self.lastLC == "LL":
                return "Downtrend"
            return "Range"
        return "Not Set"


def _series(seed, n, vol, start=1.2, grid=0.00001):
    rng = np.random.default_rng(seed)
    c = start + np.cumsum(rng.normal(0, vol, n))
    h = c + np.abs(rng.normal(0, vol / 2, n))
    l = c - np.abs(rng.normal(0, vol / 2, n))
    # quantize to the tick so equal highs / lows and the equal tolerance actually occur
    q = lambda x: np.round(x / grid) * grid  # noqa: E731
    return q(h), q(l), q(c)


LEVELS = {
    "internal": ms.SwingLevel.of(ms.DEFAULTS["internal"]),
    "main": ms.SwingLevel.of(ms.DEFAULTS["main"]),
    "fixed_only": ms.SwingLevel(3, 1, True, 14, 1.0, 20, "Fixed Only"),
    "atr_only": ms.SwingLevel(1, 3, True, 10, 0.5, 0, "ATR Only"),
}


@pytest.mark.parametrize("name", list(LEVELS))
@pytest.mark.parametrize("seed,vol,grid", [(1, 0.002, 0.00001), (2, 0.0004, 0.0001), (3, 0.01, 0.001)])
def test_engine_matches_the_source_on_every_bar(name, seed, vol, grid):
    lv = LEVELS[name]
    tick = grid
    h, l, c = _series(seed, 1500, vol, grid=grid)
    atr = ms.wilder_atr(h, l, c, lv.atr_length)
    src = _SourceEngine(lv, tick, 5)
    events = ms.find_swings(h, l, c, tick, lv)
    tol = 5 * tick
    for j in range(len(h)):
        src.step(h, l, atr, j)
        seq = ms.alternating_upto(events, j)
        assert [(1 if p.kind == "H" else -1, p.price, p.k) for p in seq] == \
            list(zip(src.sides, src.prices, src.indexes)), f"sequence differs at bar {j}"
        assert ms.labels(seq, tol) == src.classes, f"classes differ at bar {j}"
        assert ms.state(seq, tol) == src.state(), f"state differs at bar {j}"
    assert len(src.sides) > 5

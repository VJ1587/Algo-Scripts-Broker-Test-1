"""
Main and internal market structure (structure definition msema-1)
=================================================================

The one Python definition of swing structure for the Daily Instrument Scanner (scanner.py) and the Dynamic
Structure layer (dynamics.py). The Pine template (pine/daily_scanner/daily_template.pine.txt) and the MT5
template (mt5/templates/daily.mql) port this file line for line; change them together.

Extracted from the structure block of "MSEMA Recoil v1" (Pine v6, chart-timeframe structure labels). Only
the swing and structure rules were taken; its EMA, fib, entry, stop and target logic were not.

Rules, applied once per completed bar j, in this order:

1. Candidate. Bar k = j - right is a candidate high when High[k] is strictly above each of the `left` bars
   before it and at or above each of the `right` bars after it (needs j >= left + right). Lows mirror it.
   A candidate is only taken when k is after the last committed swing. A new candidate replaces the active
   one of its side when it is at least as extreme (ties move to the newer bar). Its confirmation distance is
   fixed when it is taken, from ATR at bar k:
       ATR Only          ATR[k] x atr_mult (fixed ticks when ATR is not yet available or use_atr is off)
       Fixed Only        fixed_ticks x tick
       Max of ATR/Fixed  max(ATR[k] x atr_mult, fixed_ticks x tick)
   never less than one tick.
2. High candidate. Cancelled when High[j] trades above it. Otherwise confirmed when Low[j] <= price - distance.
3. Low candidate, after the high. Cancelled when Low[j] trades below it. Otherwise confirmed when
   High[j] >= price + distance.
4. Commit. A confirmed high after a committed low (or as the first swing) is pushed. A confirmed high after a
   committed high replaces it when strictly higher and is dropped otherwise (lows mirror it). A commit cancels
   the other side's active candidate when that candidate's bar is at or before the committed swing's bar.
5. A committed swing is usable from the close of bar j (its `confirm`). It can still be replaced by a more
   extreme swing of the same side until the other side commits; `alternating_upto` replays that.

Class of a swing (vs the previous swing of its side): within equal_tolerance_ticks x tick -> EH / EL, else
HH / LH (HL / LL). The first high is HH, the first low LL. Structure needs two highs and two lows:
HH + HL = up (+1), LH + LL = down (-1), anything else (including EH / EL) = range (0).

Two levels run side by side, each with its own parameters:
    internal  2 / 2 bars, ATR14 x 1.0, 5 ticks, Max of ATR/Fixed
    main      4 / 4 bars, ATR14 x 1.5, 10 ticks, Max of ATR/Fixed
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

STRUCTURE_VERSION = "msema-1"
MODES = ("ATR Only", "Fixed Only", "Max of ATR/Fixed")

DEFAULTS = {
    "equal_tolerance_ticks": 5,
    "internal": {"left_bars": 2, "right_bars": 2, "use_atr": True, "atr_length": 14, "atr_mult": 1.0,
                 "fixed_ticks": 5, "mode": "Max of ATR/Fixed"},
    "main": {"left_bars": 4, "right_bars": 4, "use_atr": True, "atr_length": 14, "atr_mult": 1.5,
             "fixed_ticks": 10, "mode": "Max of ATR/Fixed"},
}


@dataclass
class Pivot:
    k: int          # bar index of the swing extreme
    kind: str       # "H" or "L"
    price: float
    confirm: int    # bar index at whose close the swing is committed (usable from then on)


@dataclass(frozen=True)
class SwingLevel:
    left_bars: int
    right_bars: int
    use_atr: bool
    atr_length: int
    atr_mult: float
    fixed_ticks: int
    mode: str

    @staticmethod
    def of(d: dict) -> "SwingLevel":
        lv = SwingLevel(int(d["left_bars"]), int(d["right_bars"]), bool(d["use_atr"]), int(d["atr_length"]),
                        float(d["atr_mult"]), int(d["fixed_ticks"]), str(d["mode"]))
        if lv.left_bars < 1 or lv.right_bars < 1 or lv.atr_length < 1 or lv.mode not in MODES:
            raise ValueError(f"invalid structure level {d}")
        return lv


def structure_cfg(cfg: dict) -> dict:
    """The `structure` block of scanner_config.yaml merged over DEFAULTS."""
    s = cfg.get("structure") or {}
    return {"equal_tolerance_ticks": int(s.get("equal_tolerance_ticks", DEFAULTS["equal_tolerance_ticks"])),
            "internal": {**DEFAULTS["internal"], **(s.get("internal") or {})},
            "main": {**DEFAULTS["main"], **(s.get("main") or {})}}


def level(cfg: dict, name: str) -> SwingLevel:
    return SwingLevel.of(structure_cfg(cfg)[name])


def equal_tolerance(cfg: dict, tick: float) -> float:
    return structure_cfg(cfg)["equal_tolerance_ticks"] * tick


def wilder_atr(high, low, close, n: int) -> np.ndarray:
    """Wilder ATR, seeded with the mean of the first n true ranges (TR needs a previous close): the same
    series as scanner.atr()."""
    h, l, c = (np.asarray(x, float) for x in (high, low, close))
    out = np.full(len(c), np.nan)
    if len(c) < n + 1:
        return out
    pc = c[:-1]
    tr = np.maximum.reduce([h[1:] - l[1:], np.abs(h[1:] - pc), np.abs(l[1:] - pc)])
    out[n] = float(np.mean(tr[:n]))
    for t in range(n + 1, len(c)):
        out[t] = ((n - 1) * out[t - 1] + tr[t - 1]) / n
    return out


def confirmation_distance(atr_at_pivot: float, lv: SwingLevel, tick: float) -> float:
    fixed = lv.fixed_ticks * tick
    atr_d = fixed if (atr_at_pivot is None or not np.isfinite(atr_at_pivot)) else atr_at_pivot * lv.atr_mult
    if lv.mode == "ATR Only":
        r = atr_d if lv.use_atr else fixed
    elif lv.mode == "Fixed Only":
        r = fixed
    else:
        r = max(atr_d, fixed) if lv.use_atr else fixed
    return max(r, tick)


def find_swings(high, low, close, tick: float, lv: SwingLevel, atr_arr=None) -> list[Pivot]:
    """Every committed swing in bar order (rules 1-4 above). Feed the list to alternating_upto(t) for the
    sequence as it stood at the close of bar t; a later same-side swing in the list replaces the earlier one
    exactly as the engine did. `atr_arr` defaults to Wilder ATR(atr_length)."""
    h, l = np.asarray(high, float), np.asarray(low, float)
    n = len(h)
    a = wilder_atr(high, low, close, lv.atr_length) if atr_arr is None else np.asarray(atr_arr, float)
    L, R = lv.left_bars, lv.right_bars
    out: list[Pivot] = []
    last_kind: Optional[str] = None
    last_price = float("nan")
    last_k = -1
    hA = lA = False
    hP = hD = lP = lD = 0.0
    hK = lK = -1

    def commit(k: int, kind: str, price: float, j: int) -> bool:
        nonlocal last_kind, last_price, last_k
        if last_kind == kind:
            better = price > last_price if kind == "H" else price < last_price
            if not better:
                return False
        out.append(Pivot(int(k), kind, float(price), int(j)))
        last_kind, last_price, last_k = kind, float(price), int(k)
        return True

    for j in range(n):
        if j >= L + R:
            k = j - R
            if k > last_k:
                ph, pl = h[k], l[k]
                is_h = all(ph > h[k - i] for i in range(1, L + 1)) and all(ph >= h[k + i] for i in range(1, R + 1))
                is_l = all(pl < l[k - i] for i in range(1, L + 1)) and all(pl <= l[k + i] for i in range(1, R + 1))
                if is_h and (not hA or ph >= hP):
                    hA, hP, hK, hD = True, float(ph), k, confirmation_distance(a[k], lv, tick)
                if is_l and (not lA or pl <= lP):
                    lA, lP, lK, lD = True, float(pl), k, confirmation_distance(a[k], lv, tick)
        if hA:
            if h[j] > hP:
                hA = False
            elif l[j] <= hP - hD:
                if commit(hK, "H", hP, j) and lA and lK <= hK:
                    lA = False
                hA = False
        if lA:
            if l[j] < lP:
                lA = False
            elif h[j] >= lP + lD:
                if commit(lK, "L", lP, j) and hA and hK <= lK:
                    hA = False
                lA = False
    return out


def add_alternating(seq: list[Pivot], p: Pivot) -> None:
    """Same side in a row keeps the more extreme one; equal prices keep the earlier (rule 4)."""
    if seq and seq[-1].kind == p.kind:
        last = seq[-1]
        if (p.kind == "H" and p.price > last.price) or (p.kind == "L" and p.price < last.price):
            seq[-1] = p
        return
    seq.append(p)


def alternating_upto(pivots: list[Pivot], t: int) -> list[Pivot]:
    seq: list[Pivot] = []
    for p in pivots:
        if p.confirm <= t:
            add_alternating(seq, p)
    return seq


def classify(price: float, previous: Optional[float], kind: str, tol: float) -> str:
    """HH / LH / EH for a high, HL / LL / EL for a low, against the previous swing of the same side."""
    if previous is None:
        return "HH" if kind == "H" else "LL"
    if abs(price - previous) <= tol:
        return "EH" if kind == "H" else "EL"
    if kind == "H":
        return "HH" if price > previous else "LH"
    return "HL" if price > previous else "LL"


def labels(seq: list[Pivot], tol: float) -> list[str]:
    """Class of every swing in an alternating sequence (the chart labels)."""
    last = {"H": None, "L": None}
    out = []
    for p in seq:
        out.append(classify(p.price, last[p.kind], p.kind, tol))
        last[p.kind] = p.price
    return out


def direction(seq: list[Pivot], tol: float) -> int:
    """+1 up (HH + HL), -1 down (LH + LL), 0 range or not enough structure (fewer than two highs or lows)."""
    hs = [p.price for p in seq if p.kind == "H"][-2:]
    ls = [p.price for p in seq if p.kind == "L"][-2:]
    if len(hs) < 2 or len(ls) < 2:
        return 0
    ch, cl = classify(hs[1], hs[0], "H", tol), classify(ls[1], ls[0], "L", tol)
    if ch == "HH" and cl == "HL":
        return 1
    if ch == "LH" and cl == "LL":
        return -1
    return 0


def state(seq: list[Pivot], tol: float) -> str:
    """Uptrend / Downtrend / Range / Not Set, as the source script names them."""
    hs = sum(p.kind == "H" for p in seq)
    ls = sum(p.kind == "L" for p in seq)
    if hs < 2 or ls < 2:
        return "Not Set"
    return {1: "Uptrend", -1: "Downtrend"}.get(direction(seq, tol), "Range")

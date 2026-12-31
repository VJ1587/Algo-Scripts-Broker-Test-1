"""
Instrument personality profiles (ipt-1) for the structure read
==============================================================

Owner, 2026-11-20: the IPT personality workbook (MSEMA Recoil main structure, 4/4 bars, 1.5 x ATR(14), plus a
54 EMA per timeframe) is the framework for each instrument's personality. EURUSD
(IPT_personality_EURUSD_QDM_OPTIMIZED_v2.xlsx) is the first one and the template for the rest.

This module
  * imports a workbook with that layout into a JSON profile (`python ipt_profile.py import <xlsx>`), and
  * places the current structure read for one timeframe inside that instrument's history: the base rate of a
    trend-flip break, how far a failed-break wick normally overshoots, how deep this pullback (or how long this
    push) is against past ones, and how long this 54 EMA run is against past runs.

DISPLAY ONLY, like the structure read itself. The numbers are in-sample descriptions of 2013+ history from the
workbook's own data feed. They are not forward-tested, and SFT-1 found that structure flips travel like a
shuffled null. Nothing here grades, qualifies, blocks or sizes a trade, and nothing changes the read's verdict
or evidence score.

Mapping to the structure read (sread):
  * workbook "structure break" (close through the trend-flip level: the last mHL in an uptrend, the last mLH in a
    downtrend) = sread BOS "against structure". Continuation BOS has no base rate in the workbook.
  * workbook "failed break wick" (wick through the trend-flip level, no close) = sread "rejected" on the protected
    swing (last swing low in an uptrend, last swing high in a downtrend). Overshoot here is in units of the
    CURRENT ATR(14); the workbook uses ATR at the event's start bar, so the comparison is approximate.
  * swing Fib % = this swing / the swing before it, as in the workbook's section 1.
  * EMA runs: closes on one side of the 54 EMA; a run ends after 2 consecutive closes on the other side.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

import numpy as np

PROFILE_VERSION = "ipt-1"
TF_SHEETS = {"W": "W1", "D": "D1", "4H": "H4", "2H": "H2", "1H": "H1", "15m": "M15", "10m": "M10", "5m": "M5"}
STATS = ("Median", "P75", "P90", "Mean")
COLS = ("pips", "points", "atr", "fib", "bars", "hours")
SMALL_SAMPLE = 30
EMA_LEN = 54

_HERE = Path(__file__).resolve().parent
DEFAULT_DIR = _HERE.parents[1] / "data" / "personality" / "ipt"   # Development/data/personality/ipt


def profile_dir() -> Path:
    return Path(os.environ.get("IPT_PROFILE_DIR") or DEFAULT_DIR)


def norm_symbol(symbol: str) -> str:
    """EURUSD_QDM, eurusd, EURUSD.r -> EURUSD."""
    s = re.split(r"[_.\s-]", str(symbol).upper())[0]
    return re.sub(r"[^A-Z0-9]", "", s)


# ---------------------------------------------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------------------------------------------
def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def parse_sheet(rows: list) -> dict:
    """Detail tables of one timeframe sheet -> {"header": str, "types": {type: {...}}}.
    rows: the sheet's rows as tuples of cell values (computed values, not formulas)."""
    out: dict = {"header": "", "types": {}}
    section, group, typ = None, None, None
    for row in rows:
        row = list(row) + [None] * 12
        a, b, cnt, per_year, share, stat = row[0], row[1], row[2], row[3], row[4], row[5]
        if isinstance(a, str) and a.startswith("Data "):
            out["header"] = a
        if isinstance(a, str) and re.match(r"^\d+\.\s", a):
            section = a.split(".", 1)[1].strip()
            group, typ = None, None
            continue
        if stat not in STATS:
            continue
        if isinstance(a, str) and a.strip():
            group = a.strip()
        if isinstance(b, str) and b.strip():
            typ = b.strip()
            key = typ if typ not in out["types"] else f"{section}: {typ}"
            out["types"][key] = {"section": section, "group": group, "count": _num(cnt), "per_year": _num(per_year),
                                 "share": _num(share), "stats": {}}
            cur = key
        if typ is None:
            continue
        out["types"][cur]["stats"][stat] = {c: _num(v) for c, v in zip(COLS, row[6:12])}
    return out


def import_workbook(path: str | Path) -> dict:
    import openpyxl  # only needed to import
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    summary = [list(r) for r in wb["Summary"].iter_rows(values_only=True, max_row=12)] if "Summary" in wb.sheetnames else []
    meta = {str(r[0]): r[1] for r in summary if r and isinstance(r[0], str) and len(r) > 1 and r[1] is not None}
    raw_symbol = meta.get("Symbol") or Path(path).stem
    prof = {"version": PROFILE_VERSION, "symbol": norm_symbol(raw_symbol), "source_symbol": raw_symbol,
            "source_file": Path(path).name, "data_from": meta.get("Data from"), "data_to": meta.get("Data to"),
            "source": meta.get("Source"), "structure": "MSEMA Recoil main structure (4/4 bars, 1.5 x ATR(14)) + 54 EMA",
            "timeframes": {}}
    for tf, sheet in TF_SHEETS.items():
        if sheet not in wb.sheetnames:
            continue
        t = parse_sheet(list(wb[sheet].iter_rows(values_only=True)))
        if t["types"]:
            prof["timeframes"][tf] = t
    if not prof["timeframes"]:
        raise ValueError(f"{path}: no IPT detail tables found (layout changed?)")
    return prof


def save(prof: dict, folder: Optional[Path] = None) -> Path:
    folder = Path(folder or profile_dir())
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{prof['symbol'].lower()}.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(prof, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


_CACHE: dict = {}


def load(symbol: str, folder: Optional[Path] = None) -> Optional[dict]:
    """The profile for a symbol, or None when there is none yet (the read then has no personality layer)."""
    p = Path(folder or profile_dir()) / f"{norm_symbol(symbol).lower()}.json"
    try:
        m = p.stat().st_mtime
    except OSError:
        return None
    hit = _CACHE.get(str(p))
    if hit and hit[0] == m:
        return hit[1]
    try:
        prof = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    _CACHE[str(p)] = (m, prof)
    return prof


# ---------------------------------------------------------------------------------------------------------------
# Context for one structure-read timeframe
# ---------------------------------------------------------------------------------------------------------------
def _ema(c: np.ndarray, n: int) -> np.ndarray:
    a = 2.0 / (n + 1)
    out = np.empty(len(c))
    out[0] = c[0]
    for i in range(1, len(c)):
        out[i] = a * c[i] + (1 - a) * out[i - 1]
    return out


def ema_run(c: np.ndarray, n: int = EMA_LEN) -> Optional[dict]:
    """Current run of closes on one side of the n EMA; a run ends only after 2 consecutive closes on the other side."""
    c = np.asarray(c, float)
    if len(c) < n + 3:
        return None
    e = _ema(c, n)
    side = 1 if c[n] > e[n] else -1
    start, other = n, 0
    for i in range(n + 1, len(c)):
        s = 1 if c[i] > e[i] else -1 if c[i] < e[i] else side
        if s == side:
            other = 0
            continue
        other += 1
        if other == 2:
            side, start, other = s, i - 1, 0
    return {"side": "above" if side == 1 else "below", "bars": int(len(c) - start), "start": int(start)}


def _place(x: float, st: dict, col: str) -> str:
    """Where x sits in a Median / P75 / P90 distribution."""
    md, p75, p90 = (st.get(k, {}).get(col) for k in ("Median", "P75", "P90"))
    if md is None or p90 is None:
        return "no history"
    if x > p90:
        return "beyond P90 (rarer than 1 in 10)"
    if p75 is not None and x > p75:
        return "between P75 and P90"
    if x > md:
        return "between median and P75"
    return "at or below the median"


def _row(tf: dict, typ: str) -> Optional[dict]:
    return (tf.get("types") or {}).get(typ)


def _n(r: dict) -> str:
    c = r.get("count")
    s = f"n={int(c)}" if c is not None else "n=?"
    return s + (", small sample" if c is not None and c < SMALL_SAMPLE else "")


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def context(read_tf: dict, prof: dict, tf: str, h, l, c, seq: list) -> Optional[dict]:
    """Personality notes for one timeframe of a structure read. read_tf = sread.read_timeframe output; seq = the
    alternating main swings (msema-1) used by that read; h/l/c = the same completed bars."""
    t = (prof.get("timeframes") or {}).get(tf)
    if not t or "levels" not in read_tf:
        return None
    h, l, c = (np.asarray(x, float) for x in (h, l, c))
    a = read_tf.get("atr") or 0.0
    overall = read_tf.get("structure")
    notes: list[str] = []
    facts: dict = {}

    # 1. Trend-flip break base rate (sread BOS against structure)
    bos = read_tf.get("bos")
    if bos and str(bos.get("kind", "")).startswith("against"):
        side = "Bullish" if bos["side"] == "bull" else "Bearish"
        tr, fr = _row(t, f"{side} - true"), _row(t, f"{side} - false")
        if tr and fr and tr.get("count") is not None and fr.get("count") is not None:
            n = tr["count"] + fr["count"]
            rate = tr["count"] / n if n else None
            fmed = (fr["stats"].get("Median") or {}).get("bars")
            facts["flip_break"] = {"side": bos["side"], "true_rate": rate, "n": n, "false_median_bars": fmed}
            notes.append(f"Trend-flip break: {_pct(rate)} of {side.lower()} breaks on this timeframe were true "
                         f"({int(tr['count'])} of {int(n)}{', small sample' if n < SMALL_SAMPLE else ''}); a false one "
                         f"closed back through within a median {fmed:.0f} bars." if fmed is not None else
                         f"Trend-flip break: {_pct(rate)} of {side.lower()} breaks were true ({int(tr['count'])} of {int(n)}).")

    # 2. Failed-break wick on the protected swing
    prot = None
    if overall == "Uptrend":
        prot, typ = ("last swing low", "Wick below protected low (uptrend)")
    elif overall == "Downtrend":
        prot, typ = ("last swing high", "Wick above protected high (downtrend)")
    if prot:
        lv = next((x for x in read_tf["levels"] if x["name"] == prot), None)
        r = _row(t, typ)
        if lv and r and str(lv.get("behaviour", "")).startswith("rejected") and a > 0:
            w = 5
            over = (lv["price"] - float(np.min(l[-w:]))) if overall == "Uptrend" else (float(np.max(h[-w:])) - lv["price"])
            oa = over / a
            p90 = (r["stats"].get("P90") or {}).get("atr")
            facts["failed_wick"] = {"overshoot_atr": round(oa, 2), "p90_atr": p90}
            notes.append(f"Failed-break wick through the protected {'low' if overall == 'Uptrend' else 'high'}: "
                         f"{oa:.2f} ATR past it, {_place(oa, r['stats'], 'atr')} of past failed wicks "
                         f"(median {(r['stats'].get('Median') or {}).get('atr')}, P90 {p90} ATR; {_n(r)}).")

    # 3. Current swing against the one before it (pullback depth or push extension)
    if len(seq) >= 3 and overall in ("Uptrend", "Downtrend"):
        last, prev, prev2 = seq[-1], seq[-2], seq[-3]
        since = slice(last.k, len(c))
        if overall == "Uptrend" and last.kind == "H":        # pulling back from the last mHH
            cur = last.price - float(np.min(l[since])); ref = last.price - prev.price; typ = "mHH → mHL"; what = "pullback"
        elif overall == "Uptrend":                            # pushing from the last mHL
            cur = float(np.max(h[since])) - last.price; ref = prev.price - last.price; typ = "mHL → mHH"; what = "push"
        elif last.kind == "L":                                # downtrend, pulling back from the last mLL
            cur = float(np.max(h[since])) - last.price; ref = prev.price - last.price; typ = "mLL → mLH"; what = "pullback"
        else:                                                 # downtrend, pushing from the last mLH
            cur = last.price - float(np.min(l[since])); ref = last.price - prev.price; typ = "mLH → mLL"; what = "push"
        r = _row(t, typ)
        if r and ref > 0:
            f = cur / ref
            md, p90 = ((r["stats"].get(k) or {}).get("fib") for k in ("Median", "P90"))
            facts["swing"] = {"what": what, "type": typ, "fib": round(f, 3), "median": md, "p90": p90}
            notes.append(f"Current {what} so far: {_pct(f)} of the prior swing; past {typ} swings ran a median "
                         f"{_pct(md)}, P90 {_pct(p90)} ({_n(r)}). So far it is {_place(f, r['stats'], 'fib')}.")

    # 4. 54 EMA run
    run = ema_run(c)
    if run:
        typ = "Rising (closes above EMA)" if run["side"] == "above" else "Falling (closes below EMA)"
        r = _row(t, typ)
        if r:
            md, p90 = ((r["stats"].get(k) or {}).get("bars") for k in ("Median", "P90"))
            facts["ema_run"] = {**run, "median_bars": md, "p90_bars": p90}
            notes.append(f"54 EMA: {run['bars']} closes {run['side']} it; past runs lasted a median {md:.0f}, P90 "
                         f"{p90:.0f} bars ({_n(r)}). This run is {_place(run['bars'], r['stats'], 'bars')}."
                         if md is not None and p90 is not None else f"54 EMA: {run['bars']} closes {run['side']} it.")

    if not notes:
        return None
    return {"version": PROFILE_VERSION, "symbol": prof.get("symbol"), "tf": tf,
            "basis": f"{prof.get('source_symbol')} {prof.get('data_from', '')[:10]} to {prof.get('data_to', '')[:10]}, "
                     "in-sample history, not forward-tested",
            "notes": notes, "facts": facts}


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "import":
        for p in argv[1:]:
            prof = import_workbook(p)
            out = save(prof)
            n = {tf: len(t["types"]) for tf, t in prof["timeframes"].items()}
            print(f"{prof['symbol']}: {out} ({prof['data_from']} to {prof['data_to']}); types per timeframe {n}")
        return 0
    print("usage: python ipt_profile.py import <IPT_personality_*.xlsx> [...]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""
Structure read (sread-1): what the market is doing now, per timeframe and per instrument
========================================================================================

Owner frame of reference (Vince, 2026-11-17, Work/frameworks/price-structure-read_framework.md). It reads
current price against recent price action and the overall structure, using three elements:

  1. BOS (break of structure): the latest CLOSE through the last confirmed main swing high / low.
  2. Reject / respect of the levels that matter (last main swing high, last main swing low, the BOS level).
  3. Overall structure: main swings (overall) vs internal swings (recent price action).

Then it answers, in plain words: what does price need to do to go higher / lower, what would a bullish and a
bearish market do at this area, which one the price action looks like, and the verdict: the direction to
look for on this timeframe, or none.

DISPLAY ONLY. This module never qualifies, grades, blocks or sizes anything in the scanner or KL-Fib. It is
a reading frame, not a tested edge (see research SFT-1: structure flips travel like a shuffled null).

Swings are structure msema-1 (market_structure.py), the same main and internal levels the scanner and KL-Fib
use. Only completed bars may be passed in; the read uses the last bar as "now".
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

import market_structure as ms

READ_VERSION = "sread-2"   # sread-2 (2026-11-20): + instrument personality layer (ipt_profile.py, display only); sread-1: frame

DEFAULTS = {
    "level_window": 5,        # completed bars checked for a reject / respect / break of each level
    "touch_atr": 0.25,        # within this many ATRs of a level counts as a test
    "momentum_body": 0.6,     # body / range at or above this = momentum close
    "wick_share": 0.5,        # wick / range at or above this = rejection wick
    "indecision_body": 0.25,  # body / range at or below this = indecision
    "change_max_bars": 10,    # a BOS against structure older than this no longer overrides the structure verdict
    "fresh_bos_bars": 3,      # a with-trend BOS this recent reads as "fresh BOS: look for the retest"
}

UP, DOWN, RANGE, NOT_SET = "Uptrend", "Downtrend", "Range", "Not Set"


def _digits(tick: float) -> int:
    return max(0, int(round(-math.log10(tick)))) if tick and tick > 0 else 5


def _fmt(x: Optional[float], d: int) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x:.{d}f}"


def _t(times, k: int) -> str:
    try:
        return str(times[k])[:16]
    except Exception:  # noqa: BLE001
        return str(k)


def candle_read(o, h, l, c, cfg: dict) -> str:
    """Behaviour of the last completed candle, against the one before it."""
    if len(c) < 2:
        return "not enough bars"
    o0, h0, l0, c0 = o[-1], h[-1], l[-1], c[-1]
    o1, h1, l1, c1 = o[-2], h[-2], l[-2], c[-2]
    rng = h0 - l0
    if not rng > 0:
        return "no range"
    body, up_w, lo_w = abs(c0 - o0), h0 - max(o0, c0), min(o0, c0) - l0
    if c0 > o0 and c1 < o1 and c0 >= o1 and o0 <= c1:
        return "bullish engulfing"
    if c0 < o0 and c1 > o1 and c0 <= o1 and o0 >= c1:
        return "bearish engulfing"
    if lo_w >= cfg["wick_share"] * rng:
        return "lower rejection wick (buyers defended)"
    if up_w >= cfg["wick_share"] * rng:
        return "upper rejection wick (sellers defended)"
    if body >= cfg["momentum_body"] * rng:
        return "bullish momentum close" if c0 > o0 else "bearish momentum close"
    if h0 <= h1 and l0 >= l1:
        return "inside bar (compression)"
    if body <= cfg["indecision_body"] * rng:
        return "indecision"
    return "small bullish close" if c0 > o0 else "small bearish close" if c0 < o0 else "flat close"


def find_bos(c, pivots: list, tol: float) -> list[dict]:
    """Every first close through the last confirmed swing high (bull BOS) or swing low (bear BOS), with the
    structure that stood before the break. Uses the sequence as known at the PREVIOUS bar's close."""
    events: list[dict] = []
    seq: list = []
    pi, broken = 0, set()
    for t in range(1, len(c)):
        while pi < len(pivots) and pivots[pi].confirm <= t - 1:
            ms.add_alternating(seq, pivots[pi])
            pi += 1
        hs = [p for p in seq if p.kind == "H"]
        ls = [p for p in seq if p.kind == "L"]
        before = ms.direction(seq, tol)
        if hs:
            H = hs[-1]
            if (H.k, "H") not in broken and c[t] > H.price and c[t - 1] <= H.price:
                broken.add((H.k, "H"))
                events.append({"t": t, "side": "bull", "level": H.price, "swing_k": H.k, "before": before})
        if ls:
            L = ls[-1]
            if (L.k, "L") not in broken and c[t] < L.price and c[t - 1] >= L.price:
                broken.add((L.k, "L"))
                events.append({"t": t, "side": "bear", "level": L.price, "swing_k": L.k, "before": before})
    return events


def level_behaviour(price: float, o, h, l, c, band: float, window: int) -> str:
    """How the last `window` completed bars treated one level: rejected / respected / broken / reclaimed /
    not tested. A level above the close is resistance, below it is support."""
    n = len(c)
    lo = max(0, n - window)
    above = price > c[-1]
    closes_through = [(c[t] > price) if above else (c[t] < price) for t in range(lo, n)]
    if any(closes_through):
        return ("broke above, then closed back below" if above else "broke below, then closed back above")
    pierced = any((h[t] > price) if above else (l[t] < price) for t in range(lo, n))
    touched = any((h[t] >= price - band) if above else (l[t] <= price + band) for t in range(lo, n))
    if pierced:
        return "rejected (wick through, closed back)"
    if touched:
        return "respected (tested and held)"
    return "not tested"


def read_timeframe(name: str, o, h, l, c, times, tick: float, cfg: Optional[dict] = None,
                   rcfg: Optional[dict] = None, profile: Optional[dict] = None) -> dict:
    """The structure read for one timeframe of completed bars (oldest first)."""
    cfg = cfg or {}
    r = {**DEFAULTS, **((cfg.get("structure_read") or {}) if isinstance(cfg, dict) else {}), **(rcfg or {})}
    o, h, l, c = (np.asarray(x, float) for x in (o, h, l, c))
    d = _digits(tick)
    out: dict = {"tf": name, "bars": int(len(c))}
    if len(c) < 30:
        out.update(structure=NOT_SET, verdict="none", verdict_text=f"{name}: not enough bars for a read")
        return out
    tol = ms.equal_tolerance(cfg, tick)
    main = ms.find_swings(h, l, c, tick, ms.level(cfg, "main"))
    inner = ms.find_swings(h, l, c, tick, ms.level(cfg, "internal"))
    seq = ms.alternating_upto(main, len(c) - 1)
    iseq = ms.alternating_upto(inner, len(c) - 1)
    overall, recent = ms.state(seq, tol), ms.state(iseq, tol)
    atr = ms.wilder_atr(h, l, c, 14)
    a = float(atr[-1]) if np.isfinite(atr[-1]) else float(np.nanmean(h[-14:] - l[-14:]))
    price = float(c[-1])
    labs = ms.labels(seq, tol)
    last4 = [f"{lb} {_fmt(p.price, d)}" for lb, p in list(zip(labs, seq))[-4:]]
    hs = [p for p in seq if p.kind == "H"]
    ls = [p for p in seq if p.kind == "L"]
    sh = hs[-1].price if hs else None
    sl = ls[-1].price if ls else None
    out.update(structure=overall, recent=recent, close=price, last_bar=_t(times, len(c) - 1), atr=a, swings=last4,
               swing_high=sh, swing_low=sl, candle=candle_read(o, h, l, c, r))

    # 1. BOS
    ev = find_bos(c, main, tol)
    bos = None
    if ev:
        e = ev[-1]
        with_trend = (e["side"] == "bull" and e["before"] == 1) or (e["side"] == "bear" and e["before"] == -1)
        against = (e["side"] == "bull" and e["before"] == -1) or (e["side"] == "bear" and e["before"] == 1)
        holding = price > e["level"] if e["side"] == "bull" else price < e["level"]
        bos = {"side": e["side"], "level": e["level"], "time": _t(times, e["t"]), "bars_ago": int(len(c) - 1 - e["t"]),
               "kind": "continuation" if with_trend else "against structure (possible change)" if against
               else "out of a range", "holding": bool(holding)}
        out["bos"] = bos
        out["bos_text"] = (f"{'Bullish' if e['side'] == 'bull' else 'Bearish'} BOS {bos['kind']}: close "
                           f"{'above' if e['side'] == 'bull' else 'below'} {_fmt(e['level'], d)} on the bar closing {bos['time']} "
                           f"({bos['bars_ago']} bars ago), "
                           + ("still holding" if holding else "price has closed back through it (failed so far)"))
    else:
        out["bos_text"] = "No BOS in the data"

    # 2. Reject / respect
    band = r["touch_atr"] * a
    lv = []
    if sh is not None:
        lv.append(("last swing high", sh))
    if sl is not None:
        lv.append(("last swing low", sl))
    if bos and all(abs(bos["level"] - x) > 1e-12 for _, x in lv):
        lv.append(("BOS level", bos["level"]))
    levels = []
    for nm, x in lv:
        beh = level_behaviour(x, o, h, l, c, band, int(r["level_window"]))
        levels.append({"name": nm, "price": x, "role": "resistance" if x > price else "support",
                       "distance_atr": round((x - price) / a, 2) if a > 0 else None, "behaviour": beh})
    out["levels"] = levels

    # 3. Bull and bear paths
    shs, sls = _fmt(sh, d), _fmt(sl, d)
    if overall == DOWN:
        up_need = f"close above the last lower high {shs} (breaks the downtrend); first hold {sls}"
        dn_need = f"keep making lower highs below {shs} and close below {sls} (continuation)"
    elif overall == UP:
        up_need = f"hold the last higher low {sls} and close above {shs} (continuation)"
        dn_need = f"close below the last higher low {sls} (breaks the uptrend)"
    else:
        up_need = f"close above the range high / last swing high {shs}"
        dn_need = f"close below the range low / last swing low {sls}"
    # Price already beyond a swing (broken, no new swing confirmed yet): the trigger has happened, so say what
    # keeps it going and what undoes it, with the extreme of the move since that swing as the next reference.
    if sl is not None and price < sl:
        k0 = ls[-1].k
        move_low = float(np.min(l[k0:]))
        dn_need = (f"already closed below the swing low {sls}; stay below it (old support, now resistance) and "
                   f"make a new low under {_fmt(move_low, d)}")
        up_need = f"reclaim {sls} with a close back above it first, then close above {shs}"
    if sh is not None and price > sh:
        k0 = hs[-1].k
        move_high = float(np.max(h[k0:]))
        up_need = (f"already closed above the swing high {shs}; stay above it (old resistance, now support) and "
                   f"make a new high over {_fmt(move_high, d)}")
        dn_need = f"lose {shs} with a close back below it first, then close below {sls}"
    for x in levels:
        x["flipped"] = (x["name"] == "last swing low" and x["role"] == "resistance") or \
                       (x["name"] == "last swing high" and x["role"] == "support")
        if x["flipped"]:
            x["name"] += " (broken, role flipped)"
    out["to_go_higher"], out["to_go_lower"] = up_need, dn_need
    sup = min((x for x in levels if x["role"] == "support"), key=lambda z: abs(z["distance_atr"] or 9e9), default=None)
    res = min((x for x in levels if x["role"] == "resistance"), key=lambda z: abs(z["distance_atr"] or 9e9), default=None)
    sup_s = f"{sup['name']} {_fmt(sup['price'], d)}" if sup else "the nearest support"
    res_s = f"{res['name']} {_fmt(res['price'], d)}" if res else "the nearest resistance"
    out["bullish_market_here"] = f"hold {sup_s} with lower wicks / bullish closes, then push through {res_s}"
    out["bearish_market_here"] = f"reject {res_s} with upper wicks / bearish closes, then break {sup_s}"

    # Evidence score (+ bull, - bear): which market the price action looks like
    sc, why = 0, []
    sc += {UP: 1, DOWN: -1}.get(overall, 0)
    sc += {UP: 1, DOWN: -1}.get(recent, 0)
    if bos and bos["holding"]:
        sc += 1 if bos["side"] == "bull" else -1
        why.append(f"{bos['side']} BOS holding")
    for x in levels:
        b = x["behaviour"]
        if x["role"] == "support" and b.startswith(("rejected", "respected", "broke below, then")):
            sc += 1
            why.append(f"support {x['name']} {b.split(' (')[0]}")
        if x["role"] == "resistance" and b.startswith(("rejected", "respected", "broke above, then")):
            sc -= 1
            why.append(f"resistance {x['name']} {b.split(' (')[0]}")
    cd = out["candle"]
    if cd.startswith(("bullish", "lower rejection", "small bullish")):
        sc += 1 if not cd.startswith("small") else 0
        why.append(cd)
    elif cd.startswith(("bearish", "upper rejection", "small bearish")):
        sc -= 1 if not cd.startswith("small") else 0
        why.append(cd)
    out["evidence"] = int(sc)
    out["looks_like"] = "bullish" if sc >= 2 else "bearish" if sc <= -2 else "mixed"

    # Recent vs overall
    if overall in (UP, DOWN) and recent == overall:
        rv = "recent price action agrees with the overall structure"
    elif overall in (UP, DOWN) and recent in (UP, DOWN):
        rv = f"recent price action is against the overall structure (pullback or early change)"
    elif overall in (UP, DOWN):
        rv = "recent price action is ranging inside the overall structure"
    else:
        rv = f"overall structure is {overall.lower()}; recent is {recent.lower()}"
    out["recent_vs_overall"] = rv

    # Verdict
    if bos and bos["kind"].startswith("against") and bos["holding"] and bos["bars_ago"] <= int(r["change_max_bars"]):
        side = "long" if bos["side"] == "bull" else "short"
        verdict, txt = "watch", (f"Possible change: {bos['side']} BOS against the {overall.lower()} at "
                                 f"{_fmt(bos['level'], d)}. Wait for the retest of that level to be respected before "
                                 f"looking for {side}s.")
    elif (bos and bos["holding"] and bos["bars_ago"] <= int(r["fresh_bos_bars"])
          and ((overall == UP and bos["side"] == "bull") or (overall == DOWN and bos["side"] == "bear"))):
        side = "long" if bos["side"] == "bull" else "short"
        verdict, txt = side, (f"{'Up' if side == 'long' else 'Down'}, fresh {bos['side']} BOS at {_fmt(bos['level'], d)}: "
                              f"look for {side}s on a retest of {_fmt(bos['level'], d)} that is respected or rejected "
                              f"from {'above' if side == 'long' else 'below'}; a close back through it is a failed break.")
    elif overall == UP:
        if recent == UP:
            verdict, txt = "long", f"Up and recent agrees: look for longs; a close below {sls} ends it."
        else:
            verdict, txt = "long", (f"Up, pulling back: look for longs only once the pullback holds {sls} "
                                    f"(a close below it breaks the structure).")
    elif overall == DOWN:
        if recent == DOWN:
            verdict, txt = "short", f"Down and recent agrees: look for shorts; a close above {shs} ends it."
        else:
            verdict, txt = "short", (f"Down, pulling back: look for shorts only once the rally fails below {shs} "
                                     f"(a close above it breaks the structure).")
    elif sl is not None and price < sl:
        verdict, txt = "none", (f"No direction yet: price has closed below the range low {sls}. It turns down once a "
                                f"lower high confirms under {shs}; a close back above {sls} puts it back in the range.")
    elif sh is not None and price > sh:
        verdict, txt = "none", (f"No direction yet: price has closed above the range high {shs}. It turns up once a "
                                f"higher low confirms over {sls}; a close back below {shs} puts it back in the range.")
    else:
        verdict, txt = "none", f"No direction: wait for a close above {shs} or below {sls}."
    out["verdict"], out["verdict_text"] = verdict, f"{name}: {txt}"
    out["evidence_notes"] = why

    # sread-2: instrument personality (IPT profile). Context lines only: never changes verdict or evidence.
    if profile:
        try:
            import ipt_profile
            p = ipt_profile.context(out, profile, name, h, l, c, seq)
            if p:
                out["personality"] = p
        except Exception as exc:  # noqa: BLE001  the personality layer must never stop a read
            out["personality"] = {"error": str(exc)}
    return out


def read_instrument(symbol: str, frames: dict, tick: float, cfg: Optional[dict] = None,
                    direction_tf: str = "D", bar_delta: Optional[dict] = None) -> dict:
    """frames: {"W": df, "D": df, "4H": df} of completed bars (columns open/high/low/close, oldest first).
    direction_tf sets the timeframe that gives the direction (Daily for the scanner; the Weekly assets keep
    the Daily too here, the Weekly is context). bar_delta {"D": Timedelta, ...} turns bar-open index times into
    bar-close times for the text; without it the index times are shown as they are."""
    try:
        import ipt_profile
        profile = ipt_profile.load(symbol)
    except Exception:  # noqa: BLE001
        profile = None
    tfs = {}
    for name in ("W", "D", "4H"):
        df = frames.get(name)
        if df is None or not len(df):
            continue
        tfs[name] = read_timeframe(name, df["open"].values, df["high"].values, df["low"].values,
                                   df["close"].values,
                                   list(df.index + bar_delta[name]) if bar_delta and name in bar_delta else list(df.index),
                                   tick, cfg, profile=profile)
    base = tfs.get(direction_tf, {})
    v = base.get("verdict", "none")
    lower = tfs.get("4H", {})
    upper = tfs.get("W", {})
    if v in ("long", "short"):
        want = "bullish" if v == "long" else "bearish"
        if lower.get("looks_like") == want:
            align = f"4H looks {want}: lower timeframe is with the {direction_tf} direction"
        elif lower.get("looks_like") in ("bullish", "bearish"):
            align = f"4H looks {lower['looks_like']}: lower timeframe is against it, wait for it to turn"
        else:
            align = "4H is mixed: setup still forming"
        if upper.get("verdict") in ("long", "short"):
            align += "; Weekly " + ("agrees" if upper["verdict"] == v else "disagrees")
        summary = f"{symbol}: look for {v}s ({direction_tf} {base.get('structure', '').lower()}). {align}."
    elif v == "watch":
        summary = f"{symbol}: {base.get('verdict_text', '')}"
    else:
        summary = f"{symbol}: no direction on the {direction_tf}. " + base.get("verdict_text", "").split(": ", 1)[-1]
    return {"version": READ_VERSION, "symbol": symbol, "direction_tf": direction_tf, "direction": v,
            "summary": summary, "timeframes": tfs,
            "personality_profile": (f"{profile.get('version')} {profile.get('source_file')}" if profile else None)}


def text_block(read: dict) -> str:
    """Plain-text report block (journal / daily report)."""
    if not read:
        return ""
    lines = [read["summary"]]
    for name, t in read.get("timeframes", {}).items():
        if "levels" not in t:
            lines.append(f"  {t.get('verdict_text', name)}")
            continue
        lv = "; ".join(f"{x['name']} {x['price']:.6g} {x['behaviour']}" for x in t["levels"])
        lines.append(f"  {name}: {t['structure']} (recent {t['recent']}), looks {t['looks_like']}. {t['bos_text']}. "
                     f"Levels: {lv}. Candle: {t['candle']}. Higher: {t['to_go_higher']}. Lower: {t['to_go_lower']}. "
                     f"{t['verdict_text'].split(': ', 1)[-1]}")
        for note in (t.get("personality") or {}).get("notes", []):
            lines.append(f"    personality: {note}")
    return "\n".join(lines)

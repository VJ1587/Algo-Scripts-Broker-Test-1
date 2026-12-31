"""KL-Fib position track pos-1.0.0 (owner rule 2026-12-09, Work/dev/decisions/0009).

The 2H engine (engine.py, v2.1.0) is the intraday / swing track and is unchanged. This module adds the
position-trading track: the same Fib pullback, drawn on a 4H or a Daily leg.

Leg (swing to swing, main msema-1 swings of that timeframe, alternating sequence):
  long  (Daily bias up):   B = the latest swing high, A = the swing low before it
  short (Daily bias down): B = the latest swing low,  A = the swing high before it
A leg is known only once B is committed (at its confirm bar's close); evaluation starts on the next bar.
No impulse-quality filter (ATR multiple, bar efficiency): the owner draws these legs swing to swing.

Rules, as KL-Fib v2.1.0 / scanner cfg-0.19.0 unless stated:
  - trigger: a completed bar of that timeframe that touches the 38.2 (FX 3 pip tolerance) or deeper; unlike the
    2H engine, an earlier touch does not carry over, so entry is never far above the zone;
  - any 3 confluences: Daily bias, fib zone, Weekly agreeing, key level box at the deepest level touched,
    a reversal candle on that bar in the zone; entry at that bar's close, which must be inside the stop;
  - stop beyond the leg's 78.6 (FX 5 pips), TP1 = -27, TP2 = -61.8; R:R below 1:3 is a caution flag only;
  - before entry [pos-1.1.0, owner 2026-12-09: no limit on the fib levels, only invalidation from structure]:
    a close beyond A (the leg's origin: a lower low / higher high) invalidates; a close beyond B means B broke
    before entry; a Daily bias change stops the setup until the bias returns. (pos-1.0.0 used a Daily close
    beyond the 78.6.)
  - in the trade, on that timeframe's bars: stop and TP1 on the same bar counts as the stop (conservative);
    TP1 moves the stop to entry; TP2 closes; a Daily close beyond the last Daily main swing against the
    trade is the Daily structure exit.
Research signals only: no orders, not a validated edge.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import engine
from .engine import NAN, valid

ms = engine.ms
POSITION_VERSION = "pos-1.1.0"
TRACKS = {"4H": "4h", "D": "1D"}
STATES = {0: "waiting for the 38.2 zone", 1: "in the fib zone", 2: "LIVE", 3: "LIVE, TP1 hit (stop at entry)",
          4: "TP2 hit", 5: "stopped (breakeven)", 6: "Daily structure exit",
          -1: "invalidated: structure broken (close beyond A)", -2: "stopped at 78.6", -4: "B broken before entry",
          -5: "Daily bias changed"}
DONE = (4, 5, 6, -1, -2, -4)


def bar_ends(b: pd.DataFrame, freq: str, session: str) -> np.ndarray:
    """End time (unix seconds) of each bar, on the same calendar as engine.security."""
    delta = pd.Timedelta(days=7) if freq == "W-MON" else pd.Timedelta(freq)
    if session == "utc":
        end = b.index + delta
    else:
        naive = b.index.tz_convert("America/New_York").tz_localize(None)
        end = (naive + delta).tz_localize("America/New_York", ambiguous=False,
                                          nonexistent="shift_forward").tz_convert("UTC")
    return end.as_unit("ns").asi8 // 10**9


def geometry(symbol):
    pip = .1 if symbol == "XAUUSD" else .01 if "JPY" in symbol else .0001
    mj = 100 if symbol == "XAUUSD" else 500 * pip
    half = 10 if symbol == "XAUUSD" else 15 * pip
    return dict(pip=pip, mid=mj / 2, half=half, tol=3 * pip, buf=5 * pip)


def leg_of(seq, d):
    """(A, B) pivots of the latest leg in direction d from the alternating sequence, or None."""
    want, other = ("H", "L") if d == 1 else ("L", "H")
    for i in range(len(seq) - 1, 0, -1):
        if seq[i].kind == want:
            return (seq[i - 1], seq[i]) if seq[i - 1].kind == other else None
    return None


def structure_check(d, a, b, close):
    """Pre-entry structure rule shared by the position track and fib_swing (owner 2026-12-09: invalidation
    only from structure). -1 = close beyond A (lower low / higher high), -4 = close beyond B, None = intact."""
    if (close < a) if d == 1 else (close > a):
        return -1
    if (close > b) if d == 1 else (close < b):
        return -4
    return None


def simulate_track(h1: pd.DataFrame, symbol: str, session: str = "utc", tf: str = "D", tick=None):
    """Replay one position track over completed bars. Returns signals, trades, setups and the latest state."""
    freq = TRACKS[tf]
    tick = engine.tick_for(symbol) if tick is None else tick
    g = geometry(symbol)
    tol, buf, half, mid = g["tol"], g["buf"], g["half"], g["mid"]
    if "spread_mean" not in h1:
        h1 = h1.assign(spread_mean=0.0)
    b = engine.aggregate(h1, freq, session)
    daily = engine.aggregate(h1, "1D", session)
    weekly = engine.aggregate(h1, "W-MON", session)
    empty = dict(tf=tf, signals=pd.DataFrame(), trades=pd.DataFrame(), setups=pd.DataFrame(), open_trades=[], latest=None)
    if len(b) < 30 or len(daily) < 30:
        return empty
    be, de, we = bar_ends(b, freq, session), bar_ends(daily, "1D", session), bar_ends(weekly, "W-MON", session)
    sd, sw = engine.structure(daily, tick), engine.structure(weekly, tick)
    ds, dl1, dh1, dc = sd.s.to_numpy(), sd.l1.to_numpy(), sd.h1.to_numpy(), daily.close.to_numpy()
    ws = sw.s.to_numpy()
    o, h, l, c = b[["open", "high", "low", "close"]].to_numpy().T
    bull, bear = engine.reversals(o, h, l, c)
    lv = ms.SwingLevel.of(ms.DEFAULTS["main"])
    piv = sorted(engine.swings(b, tick, lv), key=lambda p: (p.confirm, 0 if p.kind == "H" else 1))
    byconf = {}
    for p in piv:
        byconf.setdefault(p.confirm, []).append(p)
    nearest = lambda p: np.floor(p / mid + .5) * mid  # noqa: E731
    inkey = lambda p: valid(p) and abs(p - nearest(p)) <= half  # noqa: E731

    seq, signals, trades, setups = [], [], [], []
    leg = None          # the latest leg: armed until it signals or dies
    opens = []          # open trades; managed independently, so a new leg can arm while one is open
    traded = set()      # leg ids that already produced a trade (one trade per leg)
    dj_prev = -1
    for t in range(len(b)):
        for p in byconf.get(t, ()):
            ms.add_alternating(seq, p)
        dj = int(np.searchsorted(de, be[t], side="right")) - 1     # last Daily bar completed by this bar's close
        wj = int(np.searchsorted(we, be[t], side="right")) - 1
        bias = int(ds[dj]) if dj >= 0 and valid(ds[dj]) else 0
        week = int(ws[wj]) if wj >= 0 and valid(ws[wj]) else 0
        new_dailies = range(max(dj_prev + 1, 0), dj + 1)
        dj_prev = dj

        # 1. manage open trades (from the bar after entry)
        for tr in list(opens):
            if t <= tr["entry_t"]:
                continue
            d, lv_ = tr["d"], tr["lv"]
            stop = tr["entry"] if tr["fs"] == 3 else tr["sl"]
            stophit = (l[t] <= stop) if d == 1 else (h[t] >= stop)
            tp1hit = (h[t] >= lv_[-.27]) if d == 1 else (l[t] <= lv_[-.27])
            tp2hit = (h[t] >= lv_[-.618]) if d == 1 else (l[t] <= lv_[-.618])
            dexit = any(de[j] > be[tr["entry_t"]] and (valid(dl1[j]) and dc[j] < dl1[j] if d == 1
                                                         else valid(dh1[j]) and dc[j] > dh1[j]) for j in new_dailies)
            exit_px = reason = None
            if stophit:
                exit_px, reason = stop, ("stop" if tr["fs"] == 2 else "breakeven")
                tr["fs"] = -2 if tr["fs"] == 2 else 5
            elif dexit:
                exit_px, reason = c[t], "daily_structure"
                tr["fs"] = 6
            elif tr["fs"] == 2 and tp1hit:
                tr["fs"] = 4 if tp2hit else 3
                if tp2hit:
                    exit_px, reason = lv_[-.618], "tp2"
            elif tr["fs"] == 3 and tp2hit:
                exit_px, reason = lv_[-.618], "tp2"
                tr["fs"] = 4
            tr["tp1_seen"] = tr["tp1_seen"] or tp1hit
            if reason:
                s = tr["signal"]
                trades.append(dict(s, exit_at=pd.Timestamp(be[t], unit="s", tz="UTC").isoformat(),
                                   exit_price=float(exit_px), reason=reason,
                                   gross_r=float(d * (exit_px - s["entry"]) / s["risk"]), tp1_hit=int(tr["tp1_seen"])))
                opens.remove(tr)

        # 2. the armed leg: pre-entry checks on this bar (leg known since the previous bar's close)
        if leg is not None and leg["fs"] in (0, 1, -5) and t > leg["start"]:
            d, lv_ = leg["d"], leg["lv"]
            if bias != d:
                leg["fs"] = -5
            else:
                if leg["fs"] == -5:
                    leg.update(fs=1 if leg["zone"] else 0)
                brk = structure_check(d, leg["A"], leg["B"], c[t])   # pos-1.1.0: structure only
                if brk is not None:
                    leg["fs"] = brk
                else:
                    ext = l[t] if d == 1 else h[t]
                    touch_now = False
                    for r in (.382, .5, .618):
                        if (ext <= lv_[r] + tol) if d == 1 else (ext >= lv_[r] - tol):
                            leg.update(zone=True, fs=1, deep=max(leg["deep"], r))
                            touch_now = True
                    if touch_now:
                        lp = lv_[leg["deep"]] if leg["deep"] else NAN
                        candle = bull[t] if d == 1 else bear[t]
                        cz = bool(candle) and ((lv_[.786] - buf < ext <= lv_[.382] + tol) if d == 1
                                               else (lv_[.382] - tol <= ext < lv_[.786] + buf))
                        flags = dict(bias=True, zone=True, weekly=week == d, key=bool(inkey(lp)), candle=cz)
                        cnt = sum(flags.values())
                        leg["flags"], leg["conf"] = flags, cnt
                        if cnt >= 3 and ((c[t] > leg["sl"]) if d == 1 else (c[t] < leg["sl"])):
                            risk = abs(c[t] - leg["sl"])
                            row = dict(tf=tf, symbol=symbol, signal_at=pd.Timestamp(be[t], unit="s", tz="UTC").isoformat(),
                                       bar_at=b.index[t].isoformat(), side=d, entry=float(c[t]), stop=leg["sl"],
                                       tp1=lv_[-.27], tp2=lv_[-.618], risk=risk, planned_r=d * (lv_[-.27] - c[t]) / risk,
                                       conf=cnt, candle=candle, deep=leg["deep"], a=leg["A"], b=leg["B"],
                                       a_at=leg["a_at"], b_at=leg["b_at"], open_trades_before=len(opens),
                                       **{f"c_{k}": int(v) for k, v in flags.items()})
                            row["rr_caution"] = int(row["planned_r"] < 3)
                            signals.append(row)
                            tr = dict(fs=2, d=d, lv=lv_, sl=leg["sl"], entry=float(c[t]), entry_t=t, signal=row,
                                      tp1_seen=False)
                            opens.append(tr)
                            leg.update(fs=2, trade=tr)
                            traded.add(leg["id"])

        # 3. pick up the latest leg at this bar's close (usable from the next bar)
        if bias:
            ab = leg_of(seq, bias)
            if ab is not None:
                A, B = ab
                lid = (bias, A.k, B.k, A.price, B.price)
                if (leg is None or lid != leg["id"]) and lid not in traded:
                    a_, b_ = A.price, B.price
                    lv_ = {r: b_ - r * (b_ - a_) for r in (.382, .5, .618, .786, -.27, -.618)}
                    leg = dict(id=lid, d=bias, A=a_, B=b_, a_at=int(b.index[A.k].timestamp()),
                               b_at=int(b.index[B.k].timestamp()), b_end=int(be[B.k]), lv=lv_,
                               sl=lv_[.786] - bias * buf, fs=0, zone=False, deep=0.0, flags={}, conf=0, start=t)
                    # bars between B and its confirmation are history at this close: Daily closes beyond the
                    # 78.6 already invalidate; the deepest pullback so far already counts as the zone touch
                    if t > B.k and ((c[B.k + 1:t + 1] < a_) if bias == 1 else (c[B.k + 1:t + 1] > a_)).any():
                        leg["fs"] = -1
                    elif t > B.k:
                        ext = l[B.k + 1:t + 1].min() if bias == 1 else h[B.k + 1:t + 1].max()
                        for r in (.382, .5, .618):
                            if (ext <= lv_[r] + tol) if bias == 1 else (ext >= lv_[r] - tol):
                                leg.update(zone=True, fs=1, deep=max(leg["deep"], r))
                    if b.index[t] >= pd.Timestamp("2011-03-01", tz="UTC"):
                        setups.append(dict(tf=tf, time=pd.Timestamp(be[t], unit="s", tz="UTC").isoformat(), side=bias,
                                           a=a_, b=b_, a_at=leg["a_at"], b_at=leg["b_at"]))
    for tr in opens:
        trades.append(dict(tr["signal"], exit_at=None, exit_price=None, reason="open", gross_r=None,
                           tp1_hit=int(tr["tp1_seen"]), state_name=STATES[tr["fs"]]))
    return dict(tf=tf, signals=pd.DataFrame(signals), trades=pd.DataFrame(trades), setups=pd.DataFrame(setups),
                open_trades=[dict(tr["signal"], state_name=STATES[tr["fs"]]) for tr in opens],
                latest=latest_view(leg, float(h1.close.iloc[-1]), tol, b, be, tf, bias))


def latest_view(leg, price, tol, b, be, tf, bias):
    if leg is None:
        return {"tf": tf, "state_name": "no leg (Daily not trending or no swing pair yet)", "daily_bias": bias}
    d, lv_ = leg["d"], leg["lv"]
    lo, hi = sorted((lv_[.618], lv_[.382]))
    fs = leg["trade"]["fs"] if leg.get("trade") else leg["fs"]
    view = dict(tf=tf, side="long" if d == 1 else "short", state=fs, state_name=STATES.get(fs, str(fs)),
                a=leg["A"], b=leg["B"], a_at=pd.Timestamp(leg["a_at"], unit="s", tz="UTC").isoformat(),
                b_at=pd.Timestamp(leg["b_at"], unit="s", tz="UTC").isoformat(),
                levels={"38.2": lv_[.382], "50": lv_[.5], "61.8": lv_[.618], "78.6": lv_[.786],
                        "stop": leg["sl"], "TP1 -27": lv_[-.27], "TP2 -61.8": lv_[-.618]},
                price=price, price_in_zone=bool(lo - tol <= price <= hi + tol), deepest=leg["deep"] or None,
                confluences=leg["conf"], flags=leg["flags"], daily_bias=bias,
                last_bar=pd.Timestamp(be[-1], unit="s", tz="UTC").isoformat())
    if leg.get("trade"):
        s = leg["trade"]["signal"]
        view["signal"] = {k: s[k] for k in ("signal_at", "side", "entry", "stop", "tp1", "tp2", "planned_r", "conf", "rr_caution")}
        view["new_signal"] = leg["trade"]["entry_t"] == len(b) - 1
    return view


def summary_line(v):
    if not v or "side" not in v:
        return f"{v.get('tf', '?')}: {v.get('state_name', 'n/a')}" if v else "n/a"
    L = v["levels"]
    now_bias = {1: "up", -1: "down"}.get(v.get("daily_bias"), "ranging")
    stale = v.get("daily_bias") != (1 if v["side"] == "long" else -1)
    txt = (f"Daily {now_bias} now, no new {v['tf']} legs; last: " if stale else "") + (f"{v['tf']} {v['side']} leg {v['a']:.5g} -> {v['b']:.5g}: {v['state_name']}; 38.2 {L['38.2']:.5g} / "
           f"61.8 {L['61.8']:.5g} / stop {L['stop']:.5g}; price {v['price']:.5g}"
           + (" IN ZONE" if v["price_in_zone"] and v["state"] in (0, 1) else ""))
    if v.get("signal"):
        s = v["signal"]
        txt += (f"; {'NEW ' if v.get('new_signal') else ''}signal {s['signal_at'][:16]} entry {s['entry']:.5g} "
                f"SL {s['stop']:.5g} TP1 {s['tp1']:.5g} ({s['conf']} conf, R {s['planned_r']:.2f}"
                + (", CAUTION below 1:3" if s["rr_caution"] else "") + ")")
    return txt


def run(h1, symbol, session="utc", tick=None):
    """Both position tracks for the report. Raises nothing: an error is reported in place of the track."""
    out = {"version": POSITION_VERSION, "label": "RESEARCH: position track (4H / Daily legs); not a validated edge",
           "tracks": {}}
    for tf in TRACKS:
        try:
            r = simulate_track(h1, symbol, session, tf, tick)
            older = [o for o in r["open_trades"] if not (r["latest"] or {}).get("signal")
                     or o["signal_at"] != r["latest"]["signal"]["signal_at"]]
            summ = summary_line(r["latest"]) + "".join(
                f"; open from older leg: {'long' if o['side'] > 0 else 'short'} {o['signal_at'][:10]} entry {o['entry']:.5g} "
                f"SL {o['stop']:.5g} TP1 {o['tp1']:.5g} ({o['state_name']})" for o in older)
            out["tracks"][tf] = {"latest": r["latest"], "summary": summ, "open_trades": r["open_trades"],
                                 "signals": r["signals"].tail(10).to_dict("records") if len(r["signals"]) else [],
                                 "n_signals": int(len(r["signals"])),
                                 "trades": r["trades"].tail(10).to_dict("records") if len(r["trades"]) else []}
        except Exception as exc:  # noqa: BLE001  the 2H run must never fail because of this track
            out["tracks"][tf] = {"error": f"{type(exc).__name__}: {exc}", "summary": f"{tf}: error {exc}"}
    return out

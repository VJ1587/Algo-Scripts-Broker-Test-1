"""Fibonacci Confluence Swing/Position Setup, playbook fcs-1.0.0 (owner playbook 2026-12-09, decision 0010).

Swing / intraday track: legs and entries on the 1H, 2H (default) or 4H chart. Swing holds run days to 2 weeks.
The position track on 4H / Daily legs is kl_fib/position.py. Shared building blocks are kl_fib/engine.py
(msema-1 swings, structure, candles, bar grids). No orders: research signals only, not a validated edge.

Owner rules (playbook text, with the owner's standing rules in brackets):
  Daily bias     Daily main-swing structure (HH + HL up, LH + LL down). Required; ranging = no setup.
  Leg            swing to swing on the chart timeframe's main swings: long A = the swing low before B = the latest
                 swing high (shorts mirror). No minimum size [owner 2026-12-09: no limit on the fib levels].
  Zone           the pullback reaches the 50% or deeper (61.8, 78.6, beyond: no limit); touch tolerance = the
                 2H engine's 3 pips. The entry bar itself must reach the 50%, so entry is at the level.
  Invalidation   structure only [owner 2026-12-09]: a close beyond A (lower low / higher high) kills the leg.
                 A close beyond B means B broke before entry (a new leg forms when the next swing commits).
                 A Daily bias change pauses the leg until the bias returns.
  Confluences    any 3 of 5 [owner cfg-0.19.0: any 3, owner judges]: Fibonacci level (the 50%+ touch),
                 key support/resistance (a psychological grid box or an earlier main swing inside the 50-61.8
                 band), candlestick reversal on the entry bar, moving average bounce (a wick through EMA 20 or 50
                 within the last 3 bars, close back on the trend side), market structure break (close beyond the
                 pullback's last internal swing). The playbook's candle step is a confluence, not a gate.
  Entry          the chart bar's close (2H by default; 1H for prop evaluations, same confluences); the close must
                 be inside the stop, at least min_stop_atr (0.5) x ATR(14) of the chart timeframe away
                 [owner cfg-0.23.0: a closer stop is noise and inflates R; the leg stays armed for a later bar].
  Stop           below the 61.8% (above for shorts), plus the scanner's stop buffer (FX 3 pips).
  TP1            the nearer of the -27% extension and the next major psychological level beyond entry.
                 Partial (default 50%, playbook 50-75%) at TP1, stop to breakeven.
  TP2            the -61.8% extension for the rest.
  Structure exit after entry, a committed main swing high below the last one (uptrend: lower high) closes
                 the rest at that bar's close; shorts mirror with a higher low. A new higher high resets it.
  Same bar       stop and target on one bar = the stop (conservative).
Display-only notes: preferred symbol; session (EUR/GBP/USD pairs London + NY, JPY pairs Asia); news is
checked by the scanner (calendar), not here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from kl_fib import engine as kle
from kl_fib.engine import NAN, valid
from kl_fib.position import bar_ends, leg_of, structure_check

ms = kle.ms
PLAYBOOK = "Fibonacci Confluence Swing/Position Setup"
VERSION = "fcs-1.1.0"   # 1.1.0: stop must be >= min_stop_atr x ATR(14) from the entry close (cfg-0.23.0)
PREFERRED = ("EURUSD", "GBPUSD", "XAUUSD", "GBPAUD", "AUDUSD")
FREQ = {"1H": "1h", "2H": "2h", "4H": "4h"}
DEFAULTS = {"zone": 0.5, "stop_level": 0.618, "min_conf": 3, "partial": 0.5, "ema": (20, 50), "ema_lookback": 3,
            "min_stop_atr": 0.5}
STATES = {0: "waiting for the 50% zone", 1: "in the fib zone (50%+), waiting for 3 confluences", 2: "LIVE",
          3: "LIVE, TP1 hit (partial booked, stop at entry)", 4: "TP2 hit", 5: "stopped at breakeven",
          6: "structure exit (lower high / higher low)", -1: "invalidated: structure broken (close beyond A)",
          -2: "stopped below 61.8", -4: "B broken before entry (new leg forming)", -5: "Daily bias changed"}
CONF_NAMES = ("fib", "key_level", "candle", "ma_bounce", "structure_break")


def default_grid(symbol):
    s = symbol.upper()
    if "XAU" in s:
        return {"major": 100.0, "mid": 50.0, "hw": 10.0, "hw_mid": 8.0, "pip": .1, "stop_buffer": 1.0}
    if "JPY" in s:
        return {"major": 5.0, "mid": 2.5, "hw": .15, "hw_mid": None, "pip": .01, "stop_buffer": .03}
    return {"major": .05, "mid": .025, "hw": .0015, "hw_mid": None, "pip": .0001, "stop_buffer": .0003}


def session_of(ts: pd.Timestamp) -> str:
    h = ts.tz_convert("UTC").hour
    return "+".join(n for n, (a, b) in (("Asia", (0, 9)), ("London", (7, 16)), ("New York", (12, 21))) if a <= h < b) or "off-hours"


def session_ok(symbol: str, sess: str) -> bool:
    """Playbook note: JPY pairs move in Asia, EUR/USD (and other non-JPY pairs, gold) in London and New York."""
    return ("Asia" in sess) if "JPY" in symbol.upper() else ("London" in sess or "New York" in sess)


def _daily_frame(h1, session, daily):
    if daily is not None and len(daily):
        d = daily[["open", "high", "low", "close"]].astype(float)
        ends = (d.index + pd.Timedelta(days=1)).as_unit("ns").asi8 // 10**9
        return d, np.asarray(ends)
    d = kle.aggregate(h1, "1D", session)
    return d, bar_ends(d, "1D", session)


def simulate(h1: pd.DataFrame, symbol: str, session: str = "utc", tf: str = "2H", *, daily=None, grid=None,
             cfg=None, tick=None) -> dict:
    """Replay the playbook on completed bars of one chart timeframe. Returns signals, trades, setups, latest."""
    cfg = {**DEFAULTS, **(cfg or {})}
    g = {**default_grid(symbol), **(grid or {})}
    tick = kle.tick_for(symbol) if tick is None else tick
    pip, tol, buf = g["pip"], 3 * g["pip"], g["stop_buffer"]
    if "spread_mean" not in h1:
        h1 = h1.assign(spread_mean=0.0)
    freq = FREQ[tf]
    b = kle.aggregate(h1, freq, session)
    dly, de = _daily_frame(h1, session, daily)
    empty = dict(tf=tf, signals=pd.DataFrame(), trades=pd.DataFrame(), setups=pd.DataFrame(), open_trades=[], latest=None)
    if len(b) < 60 or len(dly) < 30:
        return empty
    be = bar_ends(b, freq, session)
    ds = kle.structure(dly, tick).s.to_numpy()
    o, h, l, c = b[["open", "high", "low", "close"]].to_numpy(float).T
    bull, bear = kle.reversals(o, h, l, c)
    emas = {p: kle.ema(c, p) for p in cfg["ema"]}
    atr = kle.atr14(h, l, c)
    stol = ms.DEFAULTS["equal_tolerance_ticks"] * tick
    mains = sorted(kle.swings(b, tick, ms.SwingLevel.of(ms.DEFAULTS["main"])), key=lambda p: (p.confirm, p.kind != "H"))
    ints = sorted(kle.swings(b, tick, ms.SwingLevel.of(ms.DEFAULTS["internal"])), key=lambda p: (p.confirm, p.kind != "H"))
    mby, iby = {}, {}
    for p in mains:
        mby.setdefault(p.confirm, []).append(p)
    for p in ints:
        iby.setdefault(p.confirm, []).append(p)

    def grid_levels(lo, hi):
        """Psychological levels (major + mid) whose box overlaps [lo, hi]."""
        out, step = [], g["mid"]
        k = np.floor((lo - g["hw"]) / step)
        while k * step <= hi + g["hw"]:
            lvl = round(k * step, 10)
            major = abs(lvl / g["major"] - round(lvl / g["major"])) < 1e-6
            hw = g["hw"] if major or not g.get("hw_mid") else g["hw_mid"]
            if lvl + hw >= lo and lvl - hw <= hi:
                out.append((lvl, "major" if major else "mid"))
            k += 1
        return out

    def next_major(price, d):
        m = g["major"]
        lvl = (np.floor(price / m) + 1) * m if d == 1 else (np.ceil(price / m) - 1) * m
        return float(lvl)


    def confluences(t, leg, d, lv, ext):
        """The playbook's five confluences on the entry bar t. Returns (flags, detail)."""
        lo, hi = sorted((lv[.5], lv[.618]))
        detail = {}
        # key support / resistance: a psychological box, or an earlier main swing, inside the 50-61.8 band
        lv_hits = grid_levels(lo, hi)
        prior = [p.price for p in seq if p.k < leg["Bk"] and p.price not in (leg["A"], leg["B"])][-8:]
        sw_hits = [x for x in prior if lo - g["hw"] <= x <= hi + g["hw"]]
        if lv_hits:
            detail["key_level"] = ", ".join(f"{k} {v:.5g}" for v, k in lv_hits)
        if sw_hits:
            detail["key_level"] = (detail.get("key_level", "") + ("; " if lv_hits else "") +
                                   "old swing " + ", ".join(f"{x:.5g}" for x in sw_hits))
        candle = bull[t] if d == 1 else bear[t]
        if candle:
            detail["candle"] = candle
        bounce = []
        for per, e_ in emas.items():
            k0 = max(0, t - cfg["ema_lookback"] + 1)
            touched = (l[k0:t + 1] <= e_[k0:t + 1]).any() if d == 1 else (h[k0:t + 1] >= e_[k0:t + 1]).any()
            if touched and ((c[t] > e_[t]) if d == 1 else (c[t] < e_[t])):
                bounce.append(f"EMA {per}")
        if bounce:
            detail["ma_bounce"] = ", ".join(bounce)
        # market structure break: close beyond the pullback's last internal swing (formed after B)
        want = "H" if d == 1 else "L"
        piv = [p for p in iseq if p.kind == want and p.k > leg["Bk"]]
        msb = bool(piv) and ((c[t] > piv[-1].price) if d == 1 else (c[t] < piv[-1].price))
        if msb:
            detail["structure_break"] = f"close beyond {piv[-1].price:.5g}"
        depth = d * (leg["B"] - ext) / (d * (leg["B"] - leg["A"]))
        detail["fib"] = f"{depth * 100:.1f}% retracement"
        flags = {"fib": True, "key_level": bool(lv_hits or sw_hits), "candle": bool(candle),
                 "ma_bounce": bool(bounce), "structure_break": msb}
        return flags, detail

    def signal_row(t, when, leg, d, lv, flags, detail, cnt):
        entry = float(c[t])
        risk = abs(entry - leg["sl"])
        ext27, nm = lv[-.27], next_major(entry, d)
        tp1, tp1_src = (nm, "next major level") if d * (nm - entry) > 0 and d * (nm - ext27) < 0 else (ext27, "-27% extension")
        sess = session_of(when - pd.Timedelta(seconds=1))
        row = dict(playbook=VERSION, tf=tf, symbol=symbol, signal_at=when.isoformat(), bar_at=b.index[t].isoformat(),
                   side=d, entry=entry, stop=leg["sl"], tp1=float(tp1), tp1_source=tp1_src, tp1_ext27=float(ext27),
                   tp1_next_major=nm, tp2=float(lv[-.618]), risk=risk, planned_r=d * (tp1 - entry) / risk,
                   planned_r_tp2=d * (lv[-.618] - entry) / risk, conf=cnt, deep=round(leg["deep"], 4),
                   a=leg["A"], b=leg["B"], a_at=leg["a_at"], b_at=leg["b_at"], session=sess,
                   session_ok=session_ok(symbol, sess), preferred=symbol.upper() in PREFERRED,
                   **{f"c_{k}": int(v) for k, v in flags.items()},
                   confluence_detail="; ".join(f"{k}: {v}" for k, v in detail.items() if flags.get(k)))
        row["rr_caution"] = int(row["planned_r"] < 3)
        return row

    seq, iseq, signals, trades, setups, opens, traded = [], [], [], [], [], [], set()
    leg = None
    for t in range(len(b)):
        for p in mby.get(t, ()):
            ms.add_alternating(seq, p)
            for tr in opens:   # structure exit reference: lower high (long) / higher low (short) after entry
                if p.k > tr["entry_k"] and p.kind == ("H" if tr["d"] == 1 else "L"):
                    worse = p.price < tr["ref"] - stol if tr["d"] == 1 else p.price > tr["ref"] + stol
                    if worse:
                        tr["lh"] = True
                    elif (p.price > tr["ref"]) if tr["d"] == 1 else (p.price < tr["ref"]):
                        tr["ref"] = p.price
        for p in iby.get(t, ()):
            ms.add_alternating(iseq, p)
        dj = int(np.searchsorted(de, be[t], side="right")) - 1
        bias = int(ds[dj]) if dj >= 0 and valid(ds[dj]) else 0
        when = pd.Timestamp(be[t], unit="s", tz="UTC")

        # 1. manage open trades from the bar after entry
        for tr in list(opens):
            if t <= tr["entry_t"]:
                tr["lh"] = False
                continue
            d, s = tr["d"], tr["signal"]
            stop = s["entry"] if tr["fs"] == 3 else s["stop"]
            stophit = (l[t] <= stop) if d == 1 else (h[t] >= stop)
            tp1hit = (h[t] >= s["tp1"]) if d == 1 else (l[t] <= s["tp1"])
            tp2hit = (h[t] >= s["tp2"]) if d == 1 else (l[t] <= s["tp2"])
            exit_px = reason = None
            if stophit:
                exit_px, reason = stop, ("stop_618" if tr["fs"] == 2 else "breakeven")
                tr["fs"] = -2 if tr["fs"] == 2 else 5
            elif tr["fs"] == 2 and tp1hit:
                tr["fs"], tr["tp1_at"] = 3, when.isoformat()
                if tp2hit:
                    exit_px, reason, tr["fs"] = s["tp2"], "tp2", 4
            elif tr["fs"] == 3 and tp2hit:
                exit_px, reason, tr["fs"] = s["tp2"], "tp2", 4
            if reason is None and tr["lh"]:
                exit_px, reason, tr["fs"] = c[t], "structure", 6
            if reason:
                r1 = d * (s["tp1"] - s["entry"]) / s["risk"]
                rx = d * (exit_px - s["entry"]) / s["risk"]
                part = cfg["partial"] if tr.get("tp1_at") else 0.0
                trades.append(dict(s, exit_at=when.isoformat(), exit_price=float(exit_px), reason=reason,
                                   tp1_at=tr.get("tp1_at"), gross_r=float(part * r1 + (1 - part) * rx)))
                opens.remove(tr)

        # 2. the armed leg: checks on this bar (leg known since the previous bar's close)
        if leg is not None and leg["fs"] in (0, 1, -5) and t > leg["start"]:
            d, lv = leg["d"], leg["lv"]
            if bias != d:
                leg["fs"] = -5
            else:
                if leg["fs"] == -5:
                    leg["fs"] = 1 if leg["zone"] else 0
                brk = structure_check(d, leg["A"], leg["B"], c[t])
                if brk is not None:
                    leg["fs"] = brk
                else:
                    ext = l[t] if d == 1 else h[t]
                    depth = d * (leg["B"] - ext) / (d * (leg["B"] - leg["A"]))
                    leg["deep"] = max(leg["deep"], depth)
                    at_zone = (ext <= lv[cfg["zone"]] + tol) if d == 1 else (ext >= lv[cfg["zone"]] - tol)
                    if at_zone:
                        leg.update(zone=True, fs=1)
                        flags, detail = confluences(t, leg, d, lv, ext)
                        cnt = sum(flags.values())
                        leg["flags"], leg["conf"], leg["detail"] = flags, cnt, detail
                        room = d * (c[t] - leg["sl"])
                        if cnt >= cfg["min_conf"] and room > 0 and not (room < cfg["min_stop_atr"] * atr[t]):
                            row = signal_row(t, when, leg, d, lv, flags, detail, cnt)
                            signals.append(row)
                            tr = dict(fs=2, d=d, entry_t=t, entry_k=t, signal=row, ref=leg["B"], lh=False)
                            opens.append(tr)
                            leg.update(fs=2, trade=tr)
                            traded.add(leg["id"])

        # 3. pick up the latest leg at this bar's close
        if bias:
            ab = leg_of(seq, bias)
            if ab is not None:
                A, B = ab
                lid = (bias, A.k, B.k, A.price, B.price)
                if (leg is None or lid != leg["id"]) and lid not in traded:
                    a_, b_ = A.price, B.price
                    lv = {r: b_ - r * (b_ - a_) for r in (.382, .5, .618, .786, -.27, -.618)}
                    leg = dict(id=lid, d=bias, A=a_, B=b_, Bk=B.k, a_at=b.index[A.k].isoformat(), b_at=b.index[B.k].isoformat(),
                               lv=lv, sl=lv[cfg["stop_level"]] - bias * buf, fs=0, zone=False, deep=0.0,
                               flags={}, conf=0, detail={}, start=t)
                    if t > B.k:
                        seg_c = c[B.k + 1:t + 1]
                        if ((seg_c < a_) if bias == 1 else (seg_c > a_)).any():
                            leg["fs"] = -1
                        else:
                            ext = l[B.k + 1:t + 1].min() if bias == 1 else h[B.k + 1:t + 1].max()
                            leg["deep"] = bias * (b_ - ext) / (bias * (b_ - a_))
                            if leg["deep"] >= cfg["zone"] - tol / abs(b_ - a_):
                                leg.update(zone=True, fs=1)
                    setups.append(dict(tf=tf, time=when.isoformat(), side=bias, a=a_, b=b_, a_at=leg["a_at"], b_at=leg["b_at"]))

    for tr in opens:
        trades.append(dict(tr["signal"], exit_at=None, exit_price=None, reason="open", tp1_at=tr.get("tp1_at"),
                           gross_r=None, state_name=STATES[tr["fs"]]))
    return dict(tf=tf, signals=pd.DataFrame(signals), trades=pd.DataFrame(trades), setups=pd.DataFrame(setups),
                open_trades=[dict(tr["signal"], state_name=STATES[tr["fs"]], tp1_at=tr.get("tp1_at")) for tr in opens],
                latest=latest_view(leg, float(h1.close.iloc[-1]), tf, bias, tol, cfg, len(b) - 1))




def latest_view(leg, price, tf, bias, tol, cfg, last_t=None):
    if leg is None:
        return {"tf": tf, "state_name": "no leg (Daily not trending or no swing pair yet)", "daily_bias": bias}
    d, lv = leg["d"], leg["lv"]
    fs = leg["trade"]["fs"] if leg.get("trade") else leg["fs"]
    lo, hi = sorted((lv[.5], lv[.618]))
    view = dict(tf=tf, side="long" if d == 1 else "short", state=fs, state_name=STATES.get(fs, str(fs)),
                a=leg["A"], b=leg["B"], a_at=leg["a_at"], b_at=leg["b_at"],
                levels={"38.2": lv[.382], "50": lv[.5], "61.8": lv[.618], "78.6": lv[.786], "stop": leg["sl"],
                        "-27": lv[-.27], "-61.8": lv[-.618]},
                price=price, price_in_zone=bool(lo - tol <= price <= hi + tol), deepest=round(leg["deep"], 4),
                confluences=leg["conf"], flags=leg["flags"], detail=leg["detail"], daily_bias=bias)
    if leg.get("trade"):
        s = leg["trade"]["signal"]
        view["signal"] = {k: s[k] for k in ("signal_at", "side", "entry", "stop", "tp1", "tp1_source", "tp2", "planned_r",
                                             "conf", "rr_caution", "session", "session_ok", "confluence_detail")}
        view["new_signal"] = leg["trade"]["entry_t"] == last_t
    return view


def summary_line(v, open_trades=()):
    if not v or "side" not in v:
        return f"{(v or {}).get('tf', '?')}: {(v or {}).get('state_name', 'n/a')}"
    L = v["levels"]
    now_bias = {1: "up", -1: "down"}.get(v.get("daily_bias"), "ranging")
    stale = v.get("daily_bias") != (1 if v["side"] == "long" else -1)
    txt = (f"Daily {now_bias} now, no new {v['tf']} legs; last: " if stale else "") + (f"{v['tf']} {v['side']} leg {v['a']:.5g} -> {v['b']:.5g}: {v['state_name']}; 50 {L['50']:.5g} / "
           f"61.8 {L['61.8']:.5g} / stop {L['stop']:.5g}; price {v['price']:.5g}"
           + (" IN ZONE" if v["price_in_zone"] and v["state"] in (0, 1) else ""))
    if v["state"] == 1 and v.get("flags"):
        txt += f"; {v['confluences']}/5 confluences now ({', '.join(k for k, x in v['flags'].items() if x)})"
    s = v.get("signal")
    if s:
        txt += (f"; signal {s['signal_at'][:16]} entry {s['entry']:.5g} SL {s['stop']:.5g} TP1 {s['tp1']:.5g} "
                f"({s['tp1_source']}) TP2 {s['tp2']:.5g}, {s['conf']}/5 [{s['confluence_detail']}], R {s['planned_r']:.2f}"
                + (", CAUTION R:R below 1:3" if s["rr_caution"] else "") + ("" if s["session_ok"] else f", outside active session ({s['session']})"))
    for o in open_trades:
        if not s or o["signal_at"] != s["signal_at"]:
            txt += (f"; open from older leg: {'long' if o['side'] > 0 else 'short'} {o['signal_at'][:16]} entry {o['entry']:.5g} "
                    f"SL {o['stop']:.5g} TP1 {o['tp1']:.5g} ({o['state_name']})")
    return txt


def run(h1, symbol, session="utc", tfs=("2H", "1H", "4H"), *, daily=None, grid=None, cfg=None, tick=None):
    """All requested chart timeframes for a report. An error is reported in place of that timeframe."""
    out = {"playbook": PLAYBOOK, "version": VERSION, "preferred": symbol.upper() in PREFERRED,
           "label": "RESEARCH: playbook signals; no orders; not a validated edge", "tracks": {}}
    for tf in tfs:
        try:
            r = simulate(h1, symbol, session, tf, daily=daily, grid=grid, cfg=cfg, tick=tick)
            out["tracks"][tf] = {"latest": r["latest"], "summary": summary_line(r["latest"], r["open_trades"]),
                                 "open_trades": r["open_trades"], "n_signals": int(len(r["signals"])),
                                 "signals": r["signals"].tail(10).to_dict("records") if len(r["signals"]) else [],
                                 "trades": r["trades"].tail(10).to_dict("records") if len(r["trades"]) else []}
        except Exception as exc:  # noqa: BLE001  never stops a scan
            out["tracks"][tf] = {"error": f"{type(exc).__name__}: {exc}", "summary": f"{tf}: error {exc}"}
    return out

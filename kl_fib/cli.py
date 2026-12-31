"""KL-Fib Setup v2.1.0 CLI: run the engine on completed H1 bars, write a JSON report and the read-only MT5 feed.

The report also carries the position track (position.py: 4H and Daily legs) and the swing playbook (fib_swing, fcs-1:
1H / 2H / 4H legs). The MT5 feed stays the 2H KL-Fib engine only.

Same feed contract as gold_es_scaling (schema its-mt5-bridge-1, one header + one decision row, atomic write).
No broker SDK, credentials or orders. Signals are research signals, not trade approvals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import STRATEGY_ID, VERSION
from . import engine
from . import position
from fib_swing import engine as fcs  # noqa: E402  (repo root is on sys.path via engine)

import structure_read as sread  # noqa: E402  (repo root is on sys.path via engine)

CHART_SECONDS = 7200
COLUMNS = (
    "schema", "strategy_id", "strategy_version", "broker_symbol", "instrument_id", "timeframe",
    "bar_open_utc", "available_utc", "generated_utc", "expires_utc", "synthetic", "replay", "status",
    "signal", "entry", "stop", "target", "trail_stop", "time_stop_bars", "exit_long", "exit_short",
    "grade", "reason", "payload_json", "config_hash", "dataset_hash",
)
STATE_NAMES = {0: "waiting for the 38.2 zone", 1: "in the fib zone", 2: "LIVE", 3: "LIVE, TP1 hit (stop at entry)",
               4: "TP2 hit", 5: "stopped (trail / breakeven)", 6: "Daily structure exit",
               7: "entry confluences below 3 exit", -1: "invalidated: Daily close beyond 78.6",
               -2: "stopped at 78.6", -3: "expired (v2.0.0 only)", -4: "B broken before entry", -5: "Daily bias changed"}
EXIT_STATES = (-2, 5, 6, 7)


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_feed(path, record):
    def text(v):
        return "" if v is None else str(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    atomic_text(path, "\t".join(COLUMNS) + "\r\n" + "\t".join(text(record.get(c, "")) for c in COLUMNS) + "\r\n")


def load_h1(path, timezone=None):
    """Completed H1 bars: time (bar open), open, high, low, close, optional spread_mean. Validated, UTC."""
    raw = pd.read_csv(path)
    raw.columns = [str(c).strip().lower() for c in raw.columns]
    stamp = next((c for c in ("time", "timestamp", "datetime", "date") if c in raw), None)
    if stamp is None:
        raise ValueError(f"{path}: time column missing")
    if pd.api.types.is_numeric_dtype(raw[stamp]):
        v = raw[stamp].to_numpy(float)
        idx = pd.DatetimeIndex(pd.to_datetime(v, unit="ms" if v.max() > 1e11 else "s", utc=True))
    else:
        idx = pd.DatetimeIndex(pd.to_datetime(raw[stamp], format="mixed"))
        if idx.tz is None:
            if not timezone:
                raise ValueError(f"{path}: naive timestamps require --timezone")
            idx = idx.tz_localize(timezone, ambiguous="raise", nonexistent="raise")
        idx = idx.tz_convert("UTC")
    cols = ["open", "high", "low", "close"] + (["spread_mean"] if "spread_mean" in raw else [])
    frame = raw[cols].astype(float)
    frame.index = idx
    frame.index.name = "time"
    if frame.empty or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("nonempty, sorted, unique H1 bars required")
    px = frame[["open", "high", "low", "close"]].to_numpy()
    if not np.isfinite(px).all() or (px <= 0).any():
        raise ValueError("OHLC prices must be finite and positive")
    if ((frame.high < frame[["open", "low", "close"]].max(axis=1)) | (frame.low > frame[["open", "high", "close"]].min(axis=1))).any():
        raise ValueError("invalid OHLC relationships")
    return frame


def dataset_hash(h1):
    h = hashlib.sha256()
    h.update(h1.index.asi8.tobytes())
    h.update(h1[["open", "high", "low", "close"]].to_numpy(dtype="<f8").tobytes())
    return h.hexdigest()


def config_of(symbol, session, tick):
    return {"strategy_version": VERSION, "structure": engine.STRUCTURE_VERSION, "symbol": symbol,
            "session": session, "tick": tick, "chart": "2H", "levels": engine.ms.DEFAULTS}


def config_hash(cfg):
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()


def grade(conf):
    return "A+" if conf >= 5 else "A" if conf == 4 else "B" if conf == 3 else ""


def feed_record(out, h1, *, symbol, broker_symbol, session, tick, now, synthetic=False, replay=False, ttl=300):
    if not broker_symbol or any(c in broker_symbol for c in "\t\r\n") or not 1 <= ttl <= 86400:
        raise ValueError("invalid broker symbol or TTL")
    states = out["states"]
    if states.empty:
        raise ValueError("no completed 2H bars")
    last = states.iloc[-1]
    start = pd.Timestamp(int(last.time), unit="s", tz="UTC")
    end = start + timedelta(seconds=CHART_SECONDS)
    now = pd.Timestamp(now)
    if now.tzinfo is None or end > now:
        raise ValueError("timezone-aware decision time must follow the completed 2H bar")
    if not replay and (now - end).total_seconds() > 2 * CHART_SECONDS:
        raise ValueError("latest 2H bar stale; update the H1 data or explicitly use --asof replay")
    sig, ev = out["signals"], out["events"]
    new = sig.loc[sig.bar_at == start.isoformat()] if len(sig) else sig
    primary = new.iloc[-1].to_dict() if len(new) else None
    bar_events = ev.loc[ev.time == end.isoformat()] if len(ev) else ev
    exits = bar_events.loc[bar_events.state_to.isin(EXIT_STATES)] if len(bar_events) else bar_events
    fs = int(last.state)
    lines = []
    if primary:
        lines.append(f"{'LONG' if primary['side'] > 0 else 'SHORT'} {grade(primary['conf'])} {primary['conf']} confluences, "
                     f"{primary['candle'] or 'no candle'}, entry {primary['entry']:.5g} SL {primary['stop']:.5g} TP1 {primary['tp1']:.5g}"
                     + (f", CAUTION R:R {primary['planned_r']:.2f} below 1:3" if primary.get('rr_caution') else ""))
    for _, e in bar_events.iterrows():
        lines.append(f"{'long' if e.side > 0 else 'short'} setup: {STATE_NAMES.get(int(e.state_from), e.state_from)} -> "
                     f"{STATE_NAMES.get(int(e.state_to), e.state_to)}")
    reason = "; ".join(lines) or "No new KL-Fib events; setup " + (
        f"{'long' if last.dir > 0 else 'short'} {STATE_NAMES.get(fs, fs)}" if last.dir else "none (Daily not trending or no impulse)")
    if lines:
        reason = "New York " + end.tz_convert("America/New_York").isoformat() + "; " + reason
    cfg = config_of(symbol, session, tick)
    payload = clean({
        "strategy_id": STRATEGY_ID, "strategy_version": VERSION, "structure": engine.STRUCTURE_VERSION,
        "latest_state": {k: last[k] for k in states.columns} | {"state_name": STATE_NAMES.get(fs, str(fs))},
        "new_signal": primary, "bar_events": bar_events.to_dict("records") if len(bar_events) else [],
        "recent_signals": sig.tail(5).to_dict("records") if len(sig) else [],
        "config": cfg,
        "label": "RESEARCH SIGNAL: KL-Fib v2.1.0 rules; no broker orders or capital authorization",
    })
    trail = float(last.trail) if np.isfinite(last.trail) else None
    return dict(
        schema="its-mt5-bridge-1", strategy_id=STRATEGY_ID, strategy_version=VERSION,
        broker_symbol=broker_symbol, instrument_id=symbol, timeframe="2H",
        bar_open_utc=int(start.timestamp()), available_utc=int(end.timestamp()),
        generated_utc=int(now.timestamp()), expires_utc=int((now + timedelta(seconds=ttl)).timestamp()),
        synthetic=int(synthetic), replay=int(replay),
        status="SIGNAL" if primary else "FLAT",
        signal=int(primary["side"]) if primary else 0,
        entry=primary["entry"] if primary else float(h1.close.iloc[-1]),
        stop=primary["stop"] if primary else None,
        target=primary["tp1"] if primary else None,
        trail_stop=trail if fs in (2, 3) else None,
        exit_long=int(bool(len(exits)) and bool((exits.side > 0).any())),
        exit_short=int(bool(len(exits)) and bool((exits.side < 0).any())),
        grade=grade(primary["conf"]) if primary else "",
        reason=reason,
        payload_json=json.dumps(payload, separators=(",", ":"), allow_nan=False),
        config_hash=config_hash(cfg), dataset_hash=dataset_hash(h1),
    )


def structure_read_for(h1, symbol, session, tick):
    """Owner structure read (sread-1) on completed W / D / 4H bars. Display only: no effect on signals."""
    try:
        if "spread_mean" not in h1.columns:
            h1 = h1.assign(spread_mean=np.nan)
        frames = {"W": engine.aggregate(h1, "W-MON", session), "D": engine.aggregate(h1, "1D", session),
                  "4H": engine.aggregate(h1, "4h", session)}
        return sread.read_instrument(symbol, frames, tick, {}, bar_delta={"W": pd.Timedelta(days=7), "D": pd.Timedelta(days=1),
                                                                        "4H": pd.Timedelta(hours=4)})
    except Exception as exc:  # noqa: BLE001  the read must never stop a run
        return {"version": sread.READ_VERSION, "error": str(exc)}


def scan_confidence_for(h1, out, symbol, session):
    """Scan confidence (SCF-1, Work/dev/shared/trade_filter) for the latest signal: calibrated P(TP1/TP2/TP3 before
    the stop) next to the training base rate. DISPLAY ONLY: no effect on signals, states or the MT5 feed; flagged
    "model not validated" unless its out-of-sample check passed. Trained on the UTC grid only."""
    try:
        sig = out["signals"]
        if sig is None or not len(sig):
            return {"text": "conf n/a (no signal)", "display_only": True}
        if session != "utc":
            return {"text": "conf n/a (model trained on the UTC grid)", "display_only": True}
        _here = Path(__file__).resolve()
        shared = str((_here.parents[6] if len(_here.parents) > 6 else _here.parent) / "shared")
        if shared not in sys.path:
            sys.path.append(shared)
        from trade_filter import api as tf_api, bars as tf_bars   # noqa: E402
        s = sig.iloc[-1]
        base = h1[["open", "high", "low", "close"]].copy()
        bs = tf_bars.BarSet(symbol, base, None, base_minutes=60)
        setup = {"sym": symbol, "scanner": "KL", "side": int(s["side"]), "t": pd.Timestamp(s["signal_at"]),
                 "entry": float(s["entry"]), "stop": float(s["stop"]), "tp1": float(s["tp1"]),
                 "tp2": float(s["b"] + 0.618 * (s["b"] - s["a"])), "A": float(s["a"]), "B": float(s["b"]),
                 "A_time": pd.Timestamp(float(s["a_at"]), unit="s", tz="UTC"),
                 "B_time": pd.Timestamp(float(s["b_at"]), unit="s", tz="UTC")}
        if symbol not in tf_api.load_model()["meta"]["instruments"]:
            return {"text": "conf n/a (instrument not in the training set)", "display_only": True}
        res = tf_api.predict_confidence(setup, bs)
        res["text"] = tf_api.display_text(res)
        res["signal_at"] = str(s["signal_at"])
        return res
    except Exception as exc:  # noqa: BLE001  display only, must never stop a run
        return {"text": f"conf n/a ({exc})", "display_only": True}


def main(argv=None):
    import sys as _motion_sys
    from pathlib import Path as _MotionPath
    _here = _MotionPath(__file__).resolve()
    _motion_dir = str((_here.parents[6] if len(_here.parents) > 6 else _here.parent) / "shared")
    if _motion_dir not in _motion_sys.path:
        _motion_sys.path.append(_motion_dir)
    try:
        from motion_context import context as _motion
    except ImportError:
        def _motion(*args):
            return {"status": "unavailable", "display_only": True, "text": "Motion unavailable"}
    p = argparse.ArgumentParser(description="KL-Fib Setup v2.1.0 (structure msema-1): Python engine and MT5 feed")
    p.add_argument("--h1", required=True, help="CSV of completed H1 bars (time = bar open)")
    p.add_argument("--symbol", required=True, help="Instrument, e.g. XAUUSD, EURUSD, USDJPY (sets pip, levels, tick)")
    p.add_argument("--broker-symbol", help="MT5 chart symbol the feed is for (default: --symbol)")
    p.add_argument("--session", choices=["utc", "ny17"], default="utc", help="2H/4H/D bar grid: UTC or 17:00 New York")
    p.add_argument("--tick", type=float, help="Structure tick override (default: scanner config tick)")
    p.add_argument("--timezone", help="Timezone for naive CSV timestamps")
    p.add_argument("--output", required=True, help="JSON report (signals, events, latest state)")
    p.add_argument("--mt5-feed", help="Optional TSV destination inside MQL5/Files")
    p.add_argument("--asof", help="Timezone-aware decision time; explicit replay mode")
    p.add_argument("--ttl", type=int, default=300)
    p.add_argument("--synthetic", action="store_true")
    a = p.parse_args(argv)
    broker = a.broker_symbol or a.symbol
    try:
        now = pd.Timestamp(a.asof) if a.asof else pd.Timestamp(datetime.now(UTC))
        if now.tzinfo is None:
            raise ValueError("--asof requires a UTC offset")
        h1 = load_h1(a.h1, a.timezone)
        h1 = h1.loc[h1.index + pd.Timedelta(hours=1) <= now]
        if h1.empty:
            raise ValueError("no completed H1 bars at the decision time")
        tick = a.tick or engine.tick_for(a.symbol)
        out = engine.simulate(h1, a.symbol, a.session, tick=tick)
        record = feed_record(out, h1, symbol=a.symbol, broker_symbol=broker, session=a.session, tick=tick, now=now,
                             synthetic=a.synthetic or "synthetic" in a.h1.lower() or "fixture" in a.h1.lower(),
                             replay=bool(a.asof), ttl=a.ttl)
        report = clean({"strategy_id": STRATEGY_ID, "strategy_version": VERSION, "replay": bool(a.asof),
                        "config": config_of(a.symbol, a.session, tick), "config_hash": record["config_hash"],
                        "dataset_hash": record["dataset_hash"], "latest": json.loads(record["payload_json"]),
                        "signals": out["signals"].to_dict("records"), "events": out["events"].to_dict("records"),
                        "setups": out["setups"].to_dict("records"),
                        "structure_read": structure_read_for(h1, a.symbol, a.session, tick),
                        "scan_confidence": scan_confidence_for(h1, out, a.symbol, a.session),
                        "position": position.run(h1, a.symbol, a.session, tick),
                        "swing": fcs.run(h1, a.symbol, a.session, tick=tick)})
        try:
            from yield_check import check as _rates
        except ImportError:
            report["yield_check"] = {"status":"UNAVAILABLE","text":"Yield check unavailable","display_only":True}
        else:
            side = record["signal"] or report["latest"]["latest_state"].get("dir")
            report["yield_check"] = (_rates(a.symbol, side, now) if not
                (a.synthetic or "synthetic" in a.h1.lower() or "fixture" in a.h1.lower()) else None)
        report["motion"] = _motion(a.symbol, now) if not a.synthetic else None
        atomic_text(a.output, json.dumps(report, indent=2, allow_nan=False, default=str) + "\n")
        if a.mt5_feed:
            write_feed(a.mt5_feed, record)
        print(f"{STRATEGY_ID} v{VERSION}: {len(out['states'])} closed 2H bars, {len(out['signals'])} signals; "
              f"latest {record['status']}: {record['reason']}")
        if report["yield_check"]:
            print(report["yield_check"]["text"])
        print(f"latest signal scan confidence (display only): {report.get('scan_confidence', {}).get('text', 'n/a')}")
        for tf, tr in report.get("swing", {}).get("tracks", {}).items():
            print(f"swing playbook {fcs.VERSION} {tr.get('summary', '')}")
        for tf, tr in report.get("position", {}).get("tracks", {}).items():
            print(f"position track {position.POSITION_VERSION} {tr.get('summary', '')}")
        if report.get("structure_read", {}).get("summary"):
            print(sread.text_block(report["structure_read"]))
        return 0
    except (ValueError, TypeError, OverflowError, OSError, KeyError) as exc:
        if a.mt5_feed:
            write_feed(a.mt5_feed, dict(schema="its-mt5-bridge-1", strategy_id=STRATEGY_ID, strategy_version=VERSION,
                                        broker_symbol=broker, status="ERROR", signal=0, reason=str(exc)))
        print(f"ERROR: {exc}")
        return 2

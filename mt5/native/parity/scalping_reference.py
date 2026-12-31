"""Per-bar parity reference for mt5/native/Scripts/Scalp_<method>_Native.mq5 (five scalping_system methods).

Spec: Development/planning/specs/three-language-parity_spec.md ("Parity check").
Python source mirrored: scalping_system/src/scalping (package instrument-adaptive-scalping 1.0.0,
strategy config version '1.0'). This file does not modify that package; it imports and drives it.

What it runs: the decision half of scalping.cli.run, unchanged except for the parts that are not
signal logic:
  - bars: scalping.data.load_bars on the fixture (1m opens, UTC), session calendar built from a fixed
    UTC window per calendar date that has bars (default 00:00-24:00, no breaks);
  - setup bars: scalping.data.closed_resample (5min) and scalping.indicators.compute_features_input;
  - per closed 1m bar: build_profile at each session change, compute_behavior_features +
    update_regime + resolve_policy on each new setup bar, the per-bar quality overlay of cli.run, and
    the real Strategy.evaluate state machine (preflight, arm, directional_confirmation, emit).
Not run (signal-only, no orders): the execution Simulator (so feature order_live is always False and
nothing is ever cancelled or filled), size_order, eligible(), quotes and FX conversion files (spread
comes from the constant cost model, pnl currency = account currency), reporting.

Output: one row per fixture bar inside the session window, ITS native reference format: time (1m bar
open, UTC 'YYYY-MM-DD HH:MM:SS'), direction (LONG|SHORT when the bar's decision is an accepted proposal,
NEUTRAL when the bar was evaluated without a proposal, NO_SIGNAL when cli.run would not evaluate the
bar), text columns compared exactly, numbers with 10 decimals, NaN/None as an empty cell.

Usage (from the Algo repo root; any Python with numpy 2.5 / pandas 3.0 / PyYAML 6, e.g. the ITS venv):
  python mt5/native/parity/scalping_reference.py --strategy trend --fixture mt5/native/fixtures/X_1m.csv
      [--mode legacy_static|fixed_atr|adaptive] [--tick-size 0.00001 --spread 0.00001 --slippage-ticks 0.1
      --fee 0 --multiplier 1 --volume-kind tick --asset-class fx --short-allowed 1]
      [--session-start-min 0 --session-end-min 1440] [--set coefficients.stop=0.6 --set expiry=10 ...]
      --out mt5/native/parity/ref/scalp_trend__X_1m.csv
"""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[3]
SCALP = REPO / "scalping_system"
sys.path.insert(0, str(SCALP / "src"))

from scalping.adaptation.features import compute_behavior_features  # noqa: E402
from scalping.adaptation.policy import resolve_policy  # noqa: E402
from scalping.adaptation.profile import build_profile  # noqa: E402
from scalping.adaptation.regime import update_regime, validate_config  # noqa: E402
from scalping.cli import REGISTRY  # noqa: E402
from scalping.contracts import AssetClass, Context, InstrumentSpec, OrderType, StrategyState, freeze  # noqa: E402
from scalping.data import closed_resample, load_bars  # noqa: E402
from scalping.indicators import compute_features_input  # noqa: E402
from scalping.strategy_support import load_config  # noqa: E402

INDICATORS = ("ema9", "ema15", "ema30", "ema65", "ema200", "atr", "rsi", "stoch", "vwap", "er", "slope")
EXTRA = {  # method-specific candidate evidence column
    "trend": None,
    "regular_ma": ("cand_level_name", "level", "text"),
    "far_ma": ("cand_mean", "mean", "num"),
    "base": ("cand_boundary", "boundary", "num"),
    "double": ("cand_neckline", "neckline", "num"),
}


def columns(strategy: str, coefficient_names: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(all columns in output order, numeric columns, exact columns)."""
    extra = EXTRA[strategy]
    exact = ["direction", "status", "phase", "reasons", "regime", "setup_time", "cand_expiry"]
    numeric = list(INDICATORS) + ["baseline", "volatility_ratio", "effective_atr", "confirmations", "hold_timeout"]
    numeric += [f"dist_{k}" for k in coefficient_names]
    numeric += ["cand_side", "cand_entry", "cand_structure", "cand_stop", "confirmation_count"]
    tail = ["signal_side", "signal_entry", "signal_stop", "target1", "target2"]
    order = ["time"] + exact[:6] + numeric + ["cand_expiry"] + ([extra[0]] if extra else []) + tail
    if extra:
        (exact if extra[2] == "text" else numeric).append(extra[0])
    return order, numeric + tail, exact


def parse_sets(items: list[str]) -> dict:
    out: dict = {}
    for item in items or []:
        key, _, value = item.partition("=")
        out[key.strip()] = yaml.safe_load(value)
    return out


def build_config(strategy_cls, strategy: str, mode: str | None, sets: dict):
    adaptation = validate_config(yaml.safe_load((SCALP / "configs" / "adaptation.yaml").read_text()))
    path = SCALP / "src" / "scalping" / "strategies" / strategy / "config.yaml"
    config = load_config(strategy_cls.Config, path, mode, adaptation)
    top, coef, adapt = {}, dict(config.coefficients), dict(config.adaptation)
    for key, value in sets.items():
        if key.startswith("coefficients."):
            coef[key.split(".", 1)[1]] = value
        elif key.startswith("adaptation."):
            adapt[key.split(".", 1)[1]] = value
        else:
            top[key] = value
    if sets:
        config = replace(config, coefficients=coef, adaptation=adapt, **top)  # re-runs Config validation
    return config


def make_instrument(args, calendar_path: Path) -> InstrumentSpec:
    tick = Decimal(str(args.tick_size))
    return InstrumentSpec(
        symbol="FIXTURE", venue="PARITY", asset_class=AssetClass(args.asset_class), tick_size=tick,
        quantity_step=Decimal(1), min_quantity=Decimal(1), max_quantity=Decimal(1000000),
        multiplier=Decimal(str(args.multiplier)), pnl_currency="USD", account_currency="USD", timezone="UTC",
        session_calendar_path=str(calendar_path), price_basis="mid", volume_kind=args.volume_kind,
        short_allowed=bool(args.short_allowed), supported_orders=(OrderType.MARKET, OrderType.LIMIT, OrderType.STOP),
        metadata_as_of="2026-01-01", synthetic=False, settlement="parity reference",
        cost_model=dict(spread=args.spread, slippage_ticks=args.slippage_ticks, fee_per_unit_per_side=args.fee),
        quantity_unit="units")


def write_inputs(fixture: Path, tmp: Path, start_min: int, end_min: int) -> tuple[Path, Path]:
    """Fixture -> load_bars CSV (aware timestamps) + session calendar YAML. Bars outside the window are dropped."""
    raw = pd.read_csv(fixture)
    ts = pd.to_datetime(raw["time"], format="%Y-%m-%d %H:%M:%S", utc=True)
    minute = ts.dt.hour * 60 + ts.dt.minute
    keep = (minute >= start_min) & (minute < end_min)
    raw, ts = raw[keep.to_numpy()].copy(), ts[keep.to_numpy()]
    raw.insert(0, "timestamp", ts.dt.strftime("%Y-%m-%dT%H:%M:%S+00:00"))
    raw = raw.drop(columns=["time"])
    bars_path = tmp / "bars.csv"
    raw.to_csv(bars_path, index=False)
    sessions = []
    for day in sorted(set(ts.dt.strftime("%Y-%m-%d"))):
        d0 = pd.Timestamp(day, tz="UTC")
        sessions.append(dict(id=day, start=(d0 + pd.Timedelta(minutes=start_min)).isoformat(),
                             end=(d0 + pd.Timedelta(minutes=end_min)).isoformat(), breaks=[]))
    cal_path = tmp / "sessions.yaml"
    cal_path.write_text(yaml.safe_dump(dict(timezone="UTC", sessions=sessions), sort_keys=False))
    return bars_path, cal_path


def fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    x = float(v)
    if not math.isfinite(x):
        return ""
    return f"{x:.10f}"


def run(args) -> list[dict]:
    from scalping.sessions import SessionCalendar

    strategy = REGISTRY[args.strategy]()
    config = build_config(strategy, args.strategy, args.mode, parse_sets(args.set))
    adaptation = dict(config.adaptation)
    with tempfile.TemporaryDirectory() as td:
        bars_path, cal_path = write_inputs(Path(args.fixture), Path(td), args.session_start_min, args.session_end_min)
        instrument = make_instrument(args, cal_path)
        calendar = SessionCalendar.load(cal_path)
        bars = load_bars(bars_path, instrument)
    bars["spread"] = float(instrument.cost_model["spread"])
    as_of = bars.available_at.max() if len(bars) else pd.Timestamp("1970-01-01", tz="UTC")
    setup = closed_resample(bars, config.setup_timeframe, as_of, calendar)
    expected_counts = {s.session_id: sum(all(s.active(t) for t in pd.date_range(o, o + pd.Timedelta(config.setup_timeframe), freq="min", inclusive="left"))
                                         and o + pd.Timedelta(config.setup_timeframe) <= s.end
                                         for o in pd.date_range(s.start, s.end, freq=config.setup_timeframe, inclusive="left"))
                       for s in calendar.sessions}
    setup["expected_session_bars"] = setup.session_id.map(expected_counts)
    inputs = compute_features_input(setup, config, instrument.volume_kind)

    state = StrategyState(args.strategy, config.version)
    regime = profile = session_id = last_setup = feature = None
    rows = []
    coef_names = list(config.coefficients)
    extra = EXTRA[args.strategy]
    for k, (opening, bar) in enumerate(bars.iterrows()):
        row = {"time": opening.strftime("%Y-%m-%d %H:%M:%S"), "direction": "NO_SIGNAL"}
        time = bar.close_time
        closed = inputs.loc[inputs.available_at <= time]
        if len(closed):
            last = closed.iloc[-1]
            row["setup_time"] = closed.index[-1].strftime("%Y-%m-%d %H:%M:%S")
            for name in INDICATORS:
                row[name] = last[name]
        evaluated = False
        policy = None
        decision = None
        if len(closed) and closed.session_id.iloc[-1] == bar.session_id:
            if session_id != bar.session_id:
                session_id = bar.session_id
                profile = build_profile(inputs, instrument, bar.session_start, adaptation)
            new_setup = closed.index[-1] != last_setup
            if new_setup:
                feature = compute_behavior_features(closed, profile, None, time)
                feature["conversion"] = None
                regime = update_regime(feature, regime, adaptation)
                last_setup = closed.index[-1]
            if new_setup or state.phase in ("ARMED", "CONFIRMING"):
                execution = bars.iloc[:k + 1].loc[lambda d: (d.available_at <= time) & d.complete]
                current = dict(feature)
                current["conversion"] = None
                current["quality_reasons"] = tuple(current.get("quality_reasons", ())) + (("MISSING_BAR",) if bar.missing_before else ())
                instant = replace(regime, quality_reasons=tuple(regime.quality_reasons) + current["quality_reasons"])
                policy = resolve_policy(args.strategy, current, profile, instant, config, instrument)
                current["order_live"] = False  # no simulator: signal-only
                ctx = Context(closed, execution, instrument, freeze(current), policy, config, time, bar.session_end)
                decision, state = strategy.evaluate(ctx, state)
                evaluated = True
                row["baseline"] = current.get("baseline")
                row["volatility_ratio"] = current.get("volatility_ratio")
        if regime is not None:
            row["regime"] = regime.label
        if evaluated:
            row["status"] = decision.status
            row["reasons"] = "|".join(decision.reasons)
            row["effective_atr"] = policy.effective_atr
            row["confirmations"] = policy.confirmation_bars
            row["hold_timeout"] = policy.hold_timeout
            for name in coef_names:
                row[f"dist_{name}"] = policy.distances.get(name)
            if decision.proposal is not None:
                p = decision.proposal
                row["direction"] = "LONG" if p.side == 1 else "SHORT"
                row["signal_side"] = p.side
                row["signal_entry"] = p.entry
                row["signal_stop"] = p.stop
                row["target1"], row["target2"] = p.targets
            else:
                row["direction"] = "NEUTRAL"
        row["phase"] = state.phase
        c = state.candidate
        if c:
            row["cand_side"] = c["side"]
            row["cand_entry"] = c["entry"]
            row["cand_structure"] = c["structure"]
            row["cand_stop"] = c["stop"]
            row["cand_expiry"] = pd.Timestamp(c["expiry"]).strftime("%Y-%m-%d %H:%M:%S")
            if extra:
                v = c.get(extra[1]) if extra[1] in c else c["evidence"].get(extra[1])
                row[extra[0]] = v
        row["confirmation_count"] = state.confirmation_count
        rows.append(row)
    return rows, coef_names


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategy", required=True, choices=sorted(REGISTRY))
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--mode", choices=("legacy_static", "fixed_atr", "adaptive"), default=None)
    ap.add_argument("--tick-size", type=float, default=0.00001)
    ap.add_argument("--spread", type=float, default=0.00001)
    ap.add_argument("--slippage-ticks", type=float, default=0.1)
    ap.add_argument("--fee", type=float, default=0.0)
    ap.add_argument("--multiplier", type=float, default=1.0)
    ap.add_argument("--volume-kind", choices=("traded", "tick", "unknown"), default="tick")
    ap.add_argument("--asset-class", choices=("fx", "future", "stock"), default="fx")
    ap.add_argument("--short-allowed", type=int, default=1)
    ap.add_argument("--session-start-min", type=int, default=0)
    ap.add_argument("--session-end-min", type=int, default=1440)
    ap.add_argument("--set", action="append", default=[], help="config override key=value (coefficients.x, adaptation.x, top-level)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if not 0 <= a.session_start_min < a.session_end_min <= 1440:
        ap.error("session window must satisfy 0 <= start < end <= 1440 (UTC minutes)")
    rows, coef_names = run(a)
    order, _, _ = columns(a.strategy, coef_names)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        f.write(",".join(order) + "\n")
        for r in rows:
            f.write(",".join(fmt(r.get(c)) for c in order) + "\n")
    signals = sum(r["direction"] in ("LONG", "SHORT") for r in rows)
    print(f"{a.strategy}: wrote {len(rows)} rows ({signals} signals) to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

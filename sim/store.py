"""Point-in-time CSV store; rejects bad instruments rather than repairing prices."""
from hashlib import sha256
import numpy as np
import pandas as pd


def utc(series):
    # Require explicit time zones: never silently assume broker time is UTC.
    if any(pd.Timestamp(v).tzinfo is None for v in series):
        raise ValueError("Timestamps require explicit UTC offsets")
    return pd.to_datetime(series, utc=True, errors="raise")


def fingerprint(frame):
    return sha256(frame.to_csv(index=False).encode()).hexdigest()


def validate_bars(frame, asof=None, session_calendar=None):
    required = {"instrument", "time", "open_time", "available_at", "open", "high", "low", "close", "spread", "commission", "swap_long", "swap_short", "swap_days"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Missing bar columns: {sorted(missing)}")
    frame = frame.copy()
    if frame.instrument.isna().any() or frame.instrument.astype(str).str.strip().eq("").any():
        raise ValueError("Bar instrument is required")
    frame["time"], frame["available_at"] = utc(frame.time), utc(frame.available_at)
    frame["open_time"] = utc(frame.open_time)
    if (frame.open_time >= frame.time).any():
        raise ValueError("Bar open_time must precede close time")
    if (frame.available_at < frame.time).any():
        raise ValueError("Availability cannot precede bar close time")
    if asof is not None:
        cutoff = pd.Timestamp(asof)
        if cutoff.tzinfo is None:
            raise ValueError("asof requires explicit UTC offset")
        frame = frame[(frame.time <= cutoff) & (frame.available_at <= cutoff)]
    good, excluded, warnings = [], {}, []
    for symbol, group in frame.groupby("instrument", sort=True):
        group = group.sort_values("time")
        reasons = []
        if (group.open_time.to_numpy()[1:] < group.time.to_numpy()[:-1]).any():
            reasons.append("overlapping bar sessions")
        cost_values = group[["commission", "swap_long", "swap_short", "swap_days"]].to_numpy(float)
        if not np.isfinite(cost_values).all() or (group.commission < 0).any() or (group.swap_days < 0).any():
            reasons.append("invalid recorded costs or swap day multiplier")
        values = group[["open", "high", "low", "close", "spread"]].to_numpy(float)
        if not np.isfinite(values).all() or (values <= 0).any():
            reasons.append("nonfinite/nonpositive price or spread")
        if group.time.duplicated().any():
            reasons.append("duplicate bar timestamp")
        if (group.time.dt.dayofweek >= 5).any():
            reasons.append("weekend daily bar")
        if ((group.high < group[["open", "close"]].max(axis=1)) |
            (group.low > group[["open", "close"]].min(axis=1)) |
            (group.low > group.high)).any():
            reasons.append("invalid OHLC geometry")
        previous = group.close.shift()
        tr = pd.concat([group.high - group.low, (group.high - previous).abs(),
                        (group.low - previous).abs()], axis=1).max(axis=1)
        prior_atr = tr.rolling(14, min_periods=14).mean().shift()
        if ((group.close - previous).abs() > 10 * prior_atr).any():
            reasons.append("price spike beyond 10 prior ATR")
        # Calendar holidays are not silently fabricated as missing prices.
        if len(group) > 1:
            if session_calendar is None:
                expected = pd.bdate_range(group.time.min().normalize(), group.time.max().normalize())
            else:
                sessions = session_calendar[session_calendar.instrument == symbol]
                stamps = utc(sessions.time)
                expected = pd.DatetimeIndex(stamps[(stamps >= group.time.min()) & (stamps <= group.time.max())].dt.normalize())
                if not len(expected):
                    reasons.append("no expected sessions supplied for instrument")
            absent = expected.difference(pd.DatetimeIndex(group.time.dt.normalize()))
            if len(absent):
                reasons.append(f"{len(absent)} missing weekdays (supply a complete session calendar adapter)")
            if group.time.dt.strftime("%H:%M:%S").nunique() > 1:
                warnings.append(f"{symbol}: varying UTC close time; verify exchange DST conversion")
        if ("asset_class" in group and (group.asset_class == "future").any()
                and "pnl_close" not in group):
            reasons.append("futures require roll-adjusted pnl_close plus unadjusted OHLC")
        if "pnl_close" in group:
            if not np.isfinite(group.pnl_close.to_numpy(float)).all():
                reasons.append("nonfinite futures pnl_close")
        if reasons:
            excluded[str(symbol)] = reasons
        else:
            good.append(group)
            if len(group) < 2520:
                warnings.append(f"{symbol}: fewer than 10 trading years")
    if not good:
        raise ValueError(f"No valid instruments: {excluded}")
    return pd.concat(good, ignore_index=True), {"excluded": excluded, "warnings": warnings}


def read_bars(path, asof=None, session_calendar=None):
    calendar = pd.read_csv(session_calendar) if session_calendar is not None else None
    return validate_bars(pd.read_csv(path), asof, calendar)


def read_trades(path):
    return validate_trades(pd.read_csv(path))


def validate_trades(frame):
    required = {"instrument", "entry_time", "exit_time", "direction", "gross_r",
                "spread_r", "commission_r", "swap_r"}
    if required - set(frame):
        raise ValueError(f"Missing trade columns: {sorted(required - set(frame))}")
    frame = frame.copy()
    frame.entry_time, frame.exit_time = utc(frame.entry_time), utc(frame.exit_time)
    if (frame.exit_time < frame.entry_time).any():
        raise ValueError("Trade exits before entry")
    if not frame.direction.isin([-1, 1]).all():
        raise ValueError("direction must be -1 or 1")
    if frame.instrument.isna().any() or frame.instrument.astype(str).str.strip().eq("").any():
        raise ValueError("instrument is required")
    numeric = frame[["gross_r", "spread_r", "commission_r", "swap_r"]].to_numpy(float)
    if not np.isfinite(numeric).all() or (frame[["spread_r", "commission_r"]] < 0).any().any():
        raise ValueError("Invalid R results or costs")
    if "regime" not in frame:
        frame["regime"] = "unknown"
    if "order_type" not in frame:
        frame["order_type"] = "market"
    frame["net_r"] = frame.gross_r - frame.spread_r - frame.commission_r - frame.swap_r
    return frame.sort_values(["entry_time", "instrument"]).reset_index(drop=True)


def known_at(frame, decision_time):
    """For COT/calendar/rates: callers must supply actual release availability."""
    cutoff = pd.Timestamp(decision_time)
    if cutoff.tzinfo is None:
        raise ValueError("decision time requires explicit UTC offset")
    stamps = utc(frame.available_at)
    return frame.loc[stamps <= cutoff].copy()

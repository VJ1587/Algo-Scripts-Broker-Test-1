"""Session bars on the 17:00 America/New_York close.

H1 (or finer) bars are rebuilt to 2H, 4H and Daily on that boundary. Weeks close
on Friday 17:00 New York. MT5 server time is New York + 7 hours.
"""
from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET_TZ = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")
NY_CLOSE_HOUR = 17
TF_RULE = {"2H": "2h", "4H": "4h", "H2": "2h", "H4": "4h", "D": "1D", "1D": "1D"}


class AmbiguousServerTime(ValueError):
    """Raised when a New York fall-back hour cannot be placed without guessing."""


def _as_utc_index(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(index)
    if idx.tz is None:
        return idx.tz_localize("UTC")
    return idx.tz_convert("UTC")


def mt5_server_to_utc(server_secs, server_time: Any = "ny_close") -> pd.DatetimeIndex:
    """Convert MT5 server stamps to UTC.

    ny_close: server clock = New York + 7h. The repeated fall-back hour is inferred
    from timestamp order. A lone ambiguous stamp is rejected instead of picking a side.
    """
    naive = pd.to_datetime(np.asarray(server_secs, dtype="int64"), unit="s")
    if server_time != "ny_close":
        return pd.DatetimeIndex(naive - pd.Timedelta(hours=float(server_time))).tz_localize("UTC")
    ny_naive = pd.DatetimeIndex(naive - pd.Timedelta(hours=7))
    localized = _localize_ny_without_guessing(ny_naive)
    return localized.tz_convert("UTC")


def _is_ambiguous_ny(ts: pd.Timestamp) -> bool:
    try:
        pd.DatetimeIndex([ts]).tz_localize(ET_TZ, ambiguous="raise")
        return False
    except Exception:
        return True


def _localize_ny_without_guessing(ny_naive: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Localize NY wall times. Repeated fall-back hours keep both sides; a lone one is rejected."""
    try:
        return ny_naive.tz_localize(ET_TZ, ambiguous="infer", nonexistent="shift_forward")
    except Exception:
        pass
    flags = []
    seen_first_fold = False
    prev = None
    saw_second_fold = False
    amb_count = 0
    for ts in ny_naive:
        if not _is_ambiguous_ny(ts):
            flags.append(False)
            prev = ts
            continue
        amb_count += 1
        second = seen_first_fold or (prev is not None and ts <= prev)
        flags.append(not second)
        if second:
            saw_second_fold = True
            seen_first_fold = False
        else:
            seen_first_fold = True
        prev = ts
    if amb_count and not saw_second_fold:
        raise AmbiguousServerTime(
            "MT5 fall-back hour is ambiguous; pass the ordered bar series so the "
            "repeated New York hour can be inferred, do not pick one side"
        )
    return ny_naive.tz_localize(ET_TZ, ambiguous=flags, nonexistent="shift_forward")


def _ny_session_open(ny: pd.Timestamp) -> pd.Timestamp:
    """Most recent 17:00 New York at or before this timestamp."""
    open_today = ny.replace(hour=NY_CLOSE_HOUR, minute=0, second=0, microsecond=0, nanosecond=0)
    if ny < open_today:
        prev = (ny.normalize() - pd.Timedelta(days=1)).replace(
            hour=NY_CLOSE_HOUR, minute=0, second=0, microsecond=0, nanosecond=0
        )
        return prev
    return open_today


def _bucket_open_utc(ts_utc: pd.Timestamp, tf: str) -> pd.Timestamp:
    ny = ts_utc.tz_convert(ET_TZ)
    session_open = _ny_session_open(ny)
    if tf in ("D", "1D"):
        return session_open.tz_convert("UTC")
    width = 4 if tf in ("4H", "H4") else 2 if tf in ("2H", "H2") else 1
    # Map by NY clock hour so 23h/25h DST days stay on the 17:00 grid.
    clock = ny.hour
    # Hours since 17:00 on the NY clock, wrapping midnight.
    since = (clock - NY_CLOSE_HOUR) % 24
    bucket = (since // width) * width
    open_hour = (NY_CLOSE_HOUR + bucket) % 24
    bucket_ny = ny.replace(hour=open_hour, minute=0, second=0, microsecond=0, nanosecond=0)
    if open_hour >= NY_CLOSE_HOUR and ny.hour < NY_CLOSE_HOUR:
        bucket_ny = (ny.normalize() - pd.Timedelta(days=1)).replace(
            hour=open_hour, minute=0, second=0, microsecond=0, nanosecond=0
        )
    elif open_hour < NY_CLOSE_HOUR and ny.hour >= NY_CLOSE_HOUR:
        bucket_ny = (ny.normalize() + pd.Timedelta(days=1)).replace(
            hour=open_hour, minute=0, second=0, microsecond=0, nanosecond=0
        )
    # Ambiguous fall-back bucket starts: keep the first occurrence (EDT) so both
    # copies of 01:00 stay in the same 4H bucket without dropping a side.
    try:
        return bucket_ny.tz_convert("UTC")
    except Exception:
        localized = pd.DatetimeIndex([bucket_ny.tz_localize(None)]).tz_localize(
            ET_TZ, ambiguous=True, nonexistent="shift_forward"
        )[0]
        return localized.tz_convert("UTC")


def _bucket_opens_utc(index: pd.DatetimeIndex, tf: str) -> pd.DatetimeIndex:
    """Vectorized 17:00 New York bucket opens for each bar timestamp."""
    ny = _as_utc_index(index).tz_convert(ET_TZ)
    naive = ny.tz_localize(None)
    session_day = naive.normalize()
    session_day = session_day.where(naive.hour >= NY_CLOSE_HOUR, session_day - pd.Timedelta(days=1))
    if tf in ("D", "1D"):
        bucket_naive = session_day + pd.Timedelta(hours=NY_CLOSE_HOUR)
    else:
        width = 4 if tf in ("4H", "H4") else 2 if tf in ("2H", "H2") else 1
        since = (naive.hour - NY_CLOSE_HOUR) % 24
        bucket_naive = session_day + pd.Timedelta(hours=NY_CLOSE_HOUR) + pd.to_timedelta((since // width) * width, unit="h")
    # 17:00 is never ambiguous. 01:00 bucket starts on the fall-back night use the first fold.
    localized = pd.DatetimeIndex(bucket_naive).tz_localize(ET_TZ, ambiguous=True, nonexistent="shift_forward")
    return localized.tz_convert("UTC")


def resample_ny_close(df: pd.DataFrame, tf: str, agg: dict | None = None) -> pd.DataFrame:
    """Aggregate bars onto the 17:00 New York session grid. Empty buckets are dropped."""
    if df.empty:
        return df.copy()
    src = df.sort_index().copy()
    src.index = _as_utc_index(src.index)
    src = src.assign(_bucket=_bucket_opens_utc(src.index, tf))
    if agg is None:
        grouped = src.groupby("_bucket", sort=True)
        out = pd.DataFrame({
            "open": grouped["open"].first(),
            "high": grouped["high"].max(),
            "low": grouped["low"].min(),
            "close": grouped["close"].last(),
        }).dropna(subset=["open", "close"])
    else:
        grouped = src.groupby("_bucket", sort=True)
        out = grouped.agg(agg).dropna()
    out.index = pd.DatetimeIndex(out.index, tz="UTC")
    out.index.name = df.index.name
    return out


def session_close_utc(open_utc: pd.Timestamp, tf: str) -> pd.Timestamp:
    """Closing timestamp of a session bar that opened at open_utc."""
    t = pd.Timestamp(open_utc)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    ny = t.tz_convert(ET_TZ)
    if tf in ("D", "1D"):
        close_ny = (ny + pd.Timedelta(hours=12)).normalize() + pd.Timedelta(hours=NY_CLOSE_HOUR)
        if close_ny <= ny:
            close_ny = close_ny + pd.Timedelta(days=1)
        # Friday session closes Friday 17:00; the next open is Sunday 17:00.
        return close_ny.tz_convert("UTC")
    hours = {"2H": 2, "H2": 2, "4H": 4, "H4": 4, "1H": 1}[tf]
    return (ny + pd.Timedelta(hours=hours)).tz_convert("UTC")


def weekly_from_daily_ny(dfd: pd.DataFrame) -> pd.DataFrame:
    """Weekly bars from Daily bars, bucketed on the New York close.

    After the MT5 NY+7 conversion a Friday session opens Thursday 17:00 New York,
    so Friday is recognized from the session close, not from dayofweek == 4 on the
    UTC open stamp. The current week is dropped until that Friday session is in.
    """
    if dfd.empty:
        return dfd
    d = dfd[["open", "high", "low", "close"]].copy()
    idx = _as_utc_index(d.index).tz_convert(ET_TZ)
    # Session date: 17:00 Thursday -> Friday session. Adding 7h lands on Friday 00:00.
    session = idx + pd.Timedelta(hours=7)
    dow = session.day_of_week.to_numpy()
    friday = pd.Series(dow == 4, index=d.index)
    # Week starts Sunday 17:00 NY = Monday 00:00 on the session clock.
    week_key = pd.DatetimeIndex(session - pd.to_timedelta(dow, unit="D")).normalize()
    grouped = d.assign(fri=friday.to_numpy(), week=week_key).groupby("week", sort=True)
    wk = grouped.agg({"open": "first", "high": "max", "low": "min", "close": "last", "fri": "max"})
    wk = wk.dropna(subset=["close"])
    if len(wk) and not bool(wk["fri"].iloc[-1]):
        wk = wk.iloc[:-1]
    idx = pd.DatetimeIndex(wk.index)
    if idx.tz is None:
        idx = idx.tz_localize(ET_TZ)
    wk.index = idx.tz_convert("UTC")
    return wk.drop(columns="fri")

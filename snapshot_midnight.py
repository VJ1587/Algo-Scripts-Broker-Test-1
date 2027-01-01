#!/usr/bin/env python3
"""Save balance and equity shortly after the MT5 server-day rollover.

Schedule this every few minutes around the rollover. The script saves only
when a fresh tick shows the server clock is within 0-10 minutes after midnight.
Windows Task Scheduler: see README.md, section "Midnight risk snapshot".
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

import risk_limits as risklim
import scanner as sc
import trade_gate as tg

BASE = Path(__file__).resolve().parent
STATE_VERSION = 2


def fresh_server_now(sess, acct, now) -> object:
    tick = sess.mt5.symbol_info_tick(next(iter(acct.symbols.values()), "EURUSD"))
    if not tick or not getattr(tick, "time", 0):
        return None
    server_secs = int(tick.time)
    candidates = [sess.client.server_time]
    if str(getattr(sess, "dst_rule", "")).lower() == "unconfirmed" and risklim.is_dst_mismatch(now):
        candidates = ["ny_close", 2]
    fresh = False
    for setting in candidates:
        tick_utc = sc.mt5_to_utc([server_secs], setting)[0]
        if abs((now - tick_utc).total_seconds()) <= 180:
            fresh = True
            break
    if not fresh:
        return None
    return pd.to_datetime(server_secs, unit="s")


def should_save(server_now) -> bool:
    if server_now is None:
        return False
    stamp = pd.Timestamp(server_now)
    return stamp.hour == 0 and stamp.minute < 10


def main() -> int:
    cfg = sc.load_config(BASE / "scanner_config.yaml")
    accounts, _settings = tg.load_accounts(BASE / "accounts.yaml")
    state_path = BASE / "logs" / "risk_day_state.json"
    try:
        state = tg.read_day_state(state_path)
    except ValueError as exc:
        print(str(exc))
        return 1
    rule = str((cfg.get("risk") or {}).get("server_dst_rule", "unconfirmed"))
    now = pd.Timestamp.now(tz="UTC")
    wrote = 0
    failed = False
    forexcom_needed = any(a.id == "forexcom" or a.risk_profile == "forexcom" for a in accounts)
    if forexcom_needed and (not os.environ.get("FOREXCOM_LOGIN", "").strip() or not os.environ.get("FOREXCOM_SERVER", "").strip()):
        print("FOREXCOM_LOGIN and FOREXCOM_SERVER are required")
        return 1
    for acct in accounts:
        if acct.platform != "mt5":
            continue
        sess = tg.Mt5Session(acct)
        if not sess.open():
            print(f"{acct.id}: terminal disconnected: {sess.error}")
            failed = True
            continue
        try:
            terminal = sess.mt5.terminal_info()
            if terminal is None or not bool(getattr(terminal, "connected", False)):
                print(f"{acct.id}: terminal is not connected")
                failed = True
                continue
            info = sess.mt5.account_info()
            if info is None or float(info.equity) <= 0:
                print(f"{acct.id}: equity unavailable or not positive")
                failed = True
                continue
            server_now = fresh_server_now(sess, acct, now)
            if server_now is None:
                print(f"{acct.id}: tick is stale or missing")
                failed = True
                continue
            if not should_save(server_now):
                print(f"{acct.id}: outside the 0-10 minute window after server midnight")
                failed = True
                continue
            day = str(risklim.server_day_id(now, dst_rule=rule, server_now=server_now))
            prev = state.get(acct.id) or {}
            if int(prev.get("state_version") or 0) == STATE_VERSION and prev.get("server_day") == day and (
                    prev.get("midnight_snapshot") or prev.get("typed_midnight_equity")):
                print(f"{acct.id}: midnight snapshot already saved for {day}")
                peak = max(float(prev.get("peak_equity") or 0), float(info.equity))
                if peak > float(prev.get("peak_equity") or 0):
                    prev["peak_equity"] = str(peak)
                    state[acct.id] = prev
                    wrote += 1
                continue
            peak = max(float(prev.get("peak_equity") or 0), float(info.equity))
            state[acct.id] = {
                "state_version": STATE_VERSION,
                "server_day": day,
                "day_start_balance": str(info.balance),
                "day_start_equity": str(info.equity),
                "midnight_snapshot": True,
                "typed_midnight_equity": False,
                "last_closed_trade": prev.get("last_closed_trade"),
                "peak_equity": str(peak),
            }
            wrote += 1
            print(f"{acct.id}: saved midnight snapshot for server day {day}")
        finally:
            sess.close()
    if wrote:
        tg.atomic_write(state_path, json.dumps(state))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

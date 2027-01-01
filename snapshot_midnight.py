#!/usr/bin/env python3
"""Save balance and equity at the MT5 server reset.

Run this at server midnight so the trade gate has a real day-start snapshot.
Windows Task Scheduler: see README.md, section "Midnight risk snapshot".
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

import risk_limits as risklim
import scanner as sc
import trade_gate as tg

BASE = Path(__file__).resolve().parent


def main() -> int:
    cfg = sc.load_config(BASE / "scanner_config.yaml")
    accounts, _settings = tg.load_accounts(BASE / "accounts.yaml")
    state_path = BASE / "logs" / "risk_day_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    except json.JSONDecodeError:
        print("risk_day_state.json is corrupt")
        return 1
    rule = str((cfg.get("risk") or {}).get("server_dst_rule", "unconfirmed"))
    wrote = 0
    for acct in accounts:
        if acct.platform != "mt5":
            continue
        sess = tg.Mt5Session(acct)
        if not sess.open():
            print(f"{acct.id}: {sess.error}")
            continue
        try:
            info = sess.mt5.account_info()
            if info is None:
                print(f"{acct.id}: account_info unavailable")
                continue
            tick = sess.mt5.symbol_info_tick(next(iter(acct.symbols.values()), "EURUSD"))
            server_now = pd.to_datetime(int(tick.time), unit="s") if tick and getattr(tick, "time", 0) else None
            day = str(risklim.server_day_id(pd.Timestamp.now(tz="UTC"), dst_rule=rule, server_now=server_now))
            prev = state.get(acct.id) or {}
            state[acct.id] = {
                "server_day": day,
                "day_start_balance": str(info.balance),
                "day_start_equity": str(info.equity),
                "midnight_snapshot": True,
                "typed_midnight_equity": False,
                "last_closed_trade": prev.get("last_closed_trade"),
                "peak_equity": str(info.equity),
            }
            wrote += 1
            print(f"{acct.id}: saved midnight snapshot for server day {day}")
        finally:
            sess.close()
    state_path.write_text(json.dumps(state), encoding="utf-8")
    return 0 if wrote else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""
Trade gate: the hold between the scanner and any order
======================================================

The scanner (scanner.py) evaluates whether a setup is enough to take a trade. This script is the
only path from a scanned setup to an order, and nothing reaches a broker without the owner's answer
to every question below:

    1. Take this trade?                       yes / no for each qualified setup in the latest scan
    2. Which account(s)?                      from accounts.yaml (MT5 accounts and manual-only accounts)
    3. What modifications?                    entries, stop, targets, lots, route; proposed from v1.0
    4. Who places it?                         algo (MT5 order sent by this script) or manual (you place it)
    5. Final ticket                           typed CONFIRM, otherwise nothing happens

Proposed levels and sizing reuse BROKER-v1.1 rules from broker_v11_algo.py so research and the gate
cannot drift apart: ladder 38.2 / 50 / 61.8 % of the impulse (weights 20 / 30 / 50), FX stop at the
89.3 % retracement, TP1 and TP2 at the 27 % and 61.8 % extensions, idea risk 2 % of min(balance,
equity) capped by 5 % portfolio risk, quantities rounded down.

Safety rules [OWNER gate-0.1.0]
    - Algo placement is off unless the account has allow_algo: true. Live (real money) accounts also
      need allow_live_algo: true at the top of accounts.yaml (demo first). Algo Trading must be on
      in the MT5 terminal. The terminal's logged in account must match the configured login.
    - Algo orders above the 2 % / 5 % risk ceilings are refused. Manual tickets above them need the
      word OVERRIDE and are logged as overrides.
    - Every request passes MT5 order_check before any order is sent; one failure sends nothing.
    - Every decision (skipped, cancelled, approved manual, sent, failed) is logged to
      logs/trade_decisions.csv and tickets/<ticket id>.json, and shows on output/journal.html.
    - The gate opens trades only. Trailing the stop and closing half at TP1 beyond the order split
      are not automated.

Usage
    python trade_gate.py                          # latest live scan, qualified setups
    python trade_gate.py --include-developing     # also list developing setups (2+ checks, not qualified)
    python trade_gate.py --scan output/scan_<stamp>_<run>.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import logging
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

import pandas as pd
import yaml

import broker_v11_algo as bv
import news as newsmod
import scanner as sc
import risk_limits as risklim
from risk_journal import RiskJournal, capture_ticket

GATE_VERSION = "0.3.0"
MAGIC = 5110001                 # marks every order this gate sends
CONFIRM_WORD = "CONFIRM"
OVERRIDE_WORD = "OVERRIDE"
RULES = bv.StrategyConfig()     # geometry; per-trade risk default is the owner 0.5%
# Owner risk: 0.5% per idea by default (adjustable in scanner_config.yaml risk.idea_risk_pct),
# 5% overall drawdown. Day-loss halt scales with the configured per-trade risk.
RISK_LIMITS = risklim.load_risk_limits()
OWNER_RISK = replace(RULES, idea_risk_pct=RISK_LIMITS.idea_risk_pct,
                     portfolio_risk_pct=RISK_LIMITS.open_risk_cap_pct)
MIN_COUNTED = 3                 # [OWNER gate-0.3.0] any 3+ of C1-C6, named by the owner before every ticket
LOG = logging.getLogger("trade_gate")
BASE = Path(__file__).resolve().parent

DECISION_FIELDS = ["time_utc", "ticket_id", "scan_stamp", "symbol", "direction", "section", "total",
                   "c1", "c2", "c3", "c4", "c5", "c6", "decision", "account", "mode", "route", "entries",
                   "lots", "stop", "tp1", "tp2", "risk", "allowed_risk", "currency", "modifications",
                   "orders", "notes"]


# =============================================================================
# Accounts
# =============================================================================

@dataclass
class Account:
    id: str
    label: str
    platform: str                                   # mt5 | manual
    login: Optional[int] = None
    server: str = ""
    terminal_path: Optional[str] = None
    allow_algo: bool = False
    currency: str = "USD"
    commission_per_lot_rt: float = 0.0              # account currency per lot, round trip
    slippage_ticks: int = 0                         # expected stop slippage, in ticks
    symbols: dict = field(default_factory=dict)     # scanner symbol -> broker symbol
    instruments: list = field(default_factory=list) # scanner symbols this account trades; empty = all
    value_per_point: dict = field(default_factory=dict)  # manual: account ccy per 1.0 price move per lot
    risk_profile: str = ""                         # prop-specific accounts bypass the legacy 2%/5% gate

    def trades(self, symbol: str) -> bool:
        return not self.instruments or symbol in self.instruments

    def venue_symbol(self, symbol: str) -> str:
        return self.symbols.get(symbol, symbol)


def load_accounts(path: Path) -> tuple[list[Account], dict]:
    if not path.exists():
        raise SystemExit(f"{path.name} not found. Copy accounts.example.yaml to accounts.yaml and fill it in.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings = {"allow_live_algo": bool(raw.get("allow_live_algo", False)),
                "max_scan_age_hours": float(raw.get("max_scan_age_hours", 12)),
                "ladder_expiry_hours": float(raw.get("ladder_expiry_hours", 24)),
                "max_quote_age_seconds": float(raw.get("max_quote_age_seconds", 30))}
    accts = []
    for a in raw.get("accounts", []):
        if a.get("platform") not in ("mt5", "manual"):
            raise ValueError(f"account {a.get('id')}: platform must be mt5 or manual")
        fields = {k: v for k, v in a.items() if k in Account.__dataclass_fields__}
        if str(a.get("id")) == "forexcom" or str(a.get("risk_profile")) == "forexcom":
            fields.pop("login", None)
            fields.pop("server", None)
            login = os.environ.get("FOREXCOM_LOGIN", "").strip()
            server = os.environ.get("FOREXCOM_SERVER", "").strip()
            fields["login"] = int(login) if login.isdigit() else None
            fields["server"] = server
        accts.append(Account(**fields))
    if not accts:
        raise SystemExit(f"{path.name} lists no accounts")
    return accts, settings


def algo_permission(acct: Account, settings: dict, account_mode: Optional[str],
                    terminal_algo_on: Optional[bool]) -> tuple[bool, str]:
    """[OWNER gate-0.1.0] Demo first: live algo orders need two explicit switches plus the terminal's."""
    if acct.platform != "mt5":
        return False, "manual-only account"
    if not acct.allow_algo:
        return False, "allow_algo is off for this account in accounts.yaml"
    if account_mode is None:
        return False, "MT5 account not connected"
    if account_mode != "demo" and not settings.get("allow_live_algo", False):
        return False, f"{account_mode} account: live algo orders are off until allow_live_algo: true (demo first)"
    if not terminal_algo_on:
        return False, "Algo Trading is switched off in the MT5 terminal"
    return True, ""


# =============================================================================
# Scan
# =============================================================================

def latest_scan(out_dir: Path) -> Path:
    for p in sorted(out_dir.glob("scan_*.json"), reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not d.get("meta", {}).get("demo"):
            return p
    raise SystemExit(f"no live scan found in {out_dir}; run scanner.py first")


def candidates(scan: dict, include_developing: bool) -> list[dict]:
    keep = ("qualified", "developing") if include_developing else ("qualified",)
    rows = [r for r in scan.get("rows", []) if r.get("section") in keep]
    return sorted(rows, key=lambda r: ({"A": 0, "B": 1}.get(r.get("grade") or "", 2), r.get("rank") or 99,
                                       -r.get("total", 0)))


# =============================================================================
# Levels and sizing  [v1.0 Sections 5 to 7 via broker_v11_algo]
# =============================================================================

def tick_of(inst: sc.Instrument) -> Decimal:
    return bv.D(inst.tick)


def propose_levels(row: dict, inst: sc.Instrument) -> tuple[list[Decimal], Optional[Decimal], Optional[Decimal],
                                                             Optional[Decimal], list[str]]:
    """Ladder entries, stop, TP1 and TP2 from the impulse the scanner logged. Same formulas as
    broker_v11_algo.Backtester._plan. Missing pieces come back as None with a note."""
    notes: list[str] = []
    imp = row.get("impulse") or {}
    if "A" not in imp or "B" not in imp:
        return [], None, None, None, ["scan logged no impulse: enter entries, stop and targets yourself"]
    d = 1 if row["direction"] == sc.LONG else -1
    tick = tick_of(inst)
    A, B = bv.D(imp["A"]), bv.D(imp["B"])
    rng = B - A
    toward_entry = "down" if d == 1 else "up"
    entries = [bv.round_price(B - r * rng, tick, toward_entry) for r in RULES.ladder_ratios]
    tp1 = bv.round_price(B + RULES.tp1_extension * rng, tick, toward_entry)
    tp2 = bv.round_price(B + RULES.tp2_extension * rng, tick, toward_entry)
    if inst.asset == "fx":
        stop = bv.round_price(B - RULES.fx_stop_ratio * rng, tick, "nearest")
    else:
        stop = None
        notes.append("v1.0 stop for gold, S&P and oil is structural (last 4H pivot beyond the zone minus "
                     "0.10 x 4H ATR); the scan does not carry it, so enter the stop")
    if d == -1 and inst.symbol in RULES.long_only_symbols:
        notes.append(f"v1.0 trades {inst.symbol} long only; this short is the short-test experiment")
    return entries, stop, tp1, tp2, notes


def validate_levels(direction: str, entries: list[Decimal], stop: Optional[Decimal], tp1: Optional[Decimal],
                    tp2: Optional[Decimal], min_stop: Decimal = Decimal(0)) -> list[str]:
    d = 1 if direction == sc.LONG else -1
    errs = []
    if not entries or any(e <= 0 for e in entries):
        errs.append("no entry price" if not entries else "an entry price is missing (0)")
    if stop is None:
        errs.append("no stop")
    if tp1 is None:
        errs.append("no TP1")
    if errs:
        return errs
    for e in entries:
        if (e - stop) * d <= 0:
            errs.append(f"stop {stop} is not beyond entry {e}")
        elif abs(e - stop) < min_stop:
            errs.append(f"entry {e} is closer to the stop than the broker minimum {min_stop}")
        if (tp1 - e) * d <= 0:
            errs.append(f"TP1 {tp1} is not beyond entry {e}")
    if tp2 is not None and (tp2 - tp1) * d < 0:
        errs.append("TP2 is closer than TP1")
    return errs


@dataclass
class SizeSpec:
    value_per_point: Optional[Decimal]   # account currency per 1.0 price move per lot
    vol_min: Decimal = Decimal("0.01")
    vol_max: Decimal = Decimal("100")
    vol_step: Decimal = Decimal("0.01")
    min_stop: Decimal = Decimal(0)
    source: str = ""


def cost_per_lot(acct: Account, spec: SizeSpec, tick: Decimal) -> Decimal:
    if spec.value_per_point is None:
        return Decimal(0)
    return bv.D(acct.commission_per_lot_rt) + Decimal(acct.slippage_ticks) * tick * spec.value_per_point


def plan_risk(entries: list[Decimal], lots: list[Decimal], stop: Decimal, spec: SizeSpec, cost: Decimal,
              spread: Decimal = Decimal(0)) -> Optional[Decimal]:
    if spec.value_per_point is None or stop is None:
        return None
    # Ladder stop distance includes the spread, so a stop fill is not understated.
    return sum((q * bv.loss_per_lot(e, stop, spec.value_per_point, cost) + q * spread * spec.value_per_point
                for e, q in zip(entries, lots)), Decimal(0))


def size_lots(entries: list[Decimal], weights: list[Decimal], stop: Decimal, spec: SizeSpec, cost: Decimal,
              allowed: Decimal, spread: Decimal = Decimal(0)) -> tuple[list[Decimal], str]:
    """v1.0 sizing: lots = allowed risk / weighted loss per lot, split by weight, each rounded DOWN."""
    if spec.value_per_point is None:
        return [], "no contract value for this account and symbol: enter lots yourself"
    venue = SimpleNamespace(qty_step=spec.vol_step, min_qty=spec.vol_min, max_qty=spec.vol_max)
    # Widen the stop distance by the spread so sized risk matches plan_risk.
    stop_for_size = stop
    if spread and entries:
        direction = 1 if stop < entries[0] else -1
        stop_for_size = stop - direction * spread
    res = bv.size_ladder(entries, weights, stop_for_size, spec.value_per_point, cost, allowed, venue)
    if spec.vol_min >= 1 and entries and stop is not None:
        one = bv.loss_per_lot(entries[0], stop, spec.value_per_point, cost)
        if one > allowed:
            return [], "one futures contract risks more than the per-trade limit"
    return res.quantities, ("" if res.ok else res.reason)


def split_for_targets(lots: Decimal, step: Decimal, vol_min: Decimal) -> list[tuple[Decimal, str]]:
    """[v1.0 6] Half the leg closes at TP1, the rest runs to TP2. MT5 holds one TP per order, so each
    leg is sent as two orders. A leg too small to split goes as one order at TP1."""
    first = bv.round_qty_down(lots * RULES.tp1_close_fraction, step)
    rest = lots - first
    if first < vol_min or rest < vol_min:
        return [(lots, "tp1")]
    return [(first, "tp1"), (rest, "tp2")]


# =============================================================================
# Prompting (injectable so the flow is testable)
# =============================================================================

class Prompter:
    def __init__(self, input_fn: Callable[[str], str] = input, print_fn: Callable[[str], None] = print):
        self.input, self.say = input_fn, print_fn

    def ask(self, q: str, default: str = "") -> str:
        try:
            a = self.input(f"{q}{f' [{default}]' if default else ''}: ").strip()
        except EOFError:
            a = ""
        return a or default

    def yes(self, q: str) -> bool:
        return self.ask(f"{q} (y/N)").lower() in ("y", "yes")


def fmt_levels(xs) -> str:
    return ", ".join(str(x) for x in xs) if xs else "-"


# =============================================================================
# Broker connection per account
# =============================================================================

class Mt5Session:
    """One MT5 terminal per account. Verifies the terminal is logged in to the configured login."""

    def __init__(self, acct: Account):
        self.acct = acct
        rule = "unconfirmed"
        try:
            rule = str(sc.load_config(BASE / "scanner_config.yaml").get("risk", {}).get("server_dst_rule", "unconfirmed"))
        except Exception:  # noqa: BLE001
            rule = "unconfirmed"
        self.dst_rule = rule
        server_time = risklim.server_time_setting(rule, pd.Timestamp.now(tz="UTC"))
        if str(rule).lower() == "unconfirmed" and risklim.is_dst_mismatch(pd.Timestamp.now(tz="UTC")):
            server_time = "ny_close"
        self.client = sc.Mt5Client({"mt5": {"terminal_path": acct.terminal_path, "server_time": server_time,
                                            "symbol_map": acct.symbols}})
        self.mode: Optional[str] = None
        self.algo_on: Optional[bool] = None
        self.error = ""

    def open(self) -> bool:
        if not self.client.connect():
            self.error = self.client.status
            return False
        m = self.client.mt5
        info = m.account_info()
        forexcom = self.acct.id == "forexcom" or self.acct.risk_profile == "forexcom"
        if forexcom and (not self.acct.login or not self.acct.server):
            self.error = "FOREXCOM_LOGIN and FOREXCOM_SERVER are required"
            self.client.shutdown()
            return False
        if forexcom and not str(getattr(info, "server", "") or "").strip():
            self.error = "terminal server is empty"
            self.client.shutdown()
            return False
        if self.acct.login and info.login != int(self.acct.login):
            self.error = f"terminal is logged in to {info.login}, not {self.acct.login}"
            self.client.shutdown()
            return False
        if self.acct.server and getattr(info, "server", "") and str(info.server) != str(self.acct.server):
            self.error = "terminal server does not match the configured server"
            self.client.shutdown()
            return False
        self.mode = {0: "demo", 1: "contest", 2: "real"}.get(info.trade_mode, "real")
        self.algo_on = bool(m.terminal_info().trade_allowed)
        return True

    def close(self) -> None:
        self.client.shutdown()

    @property
    def mt5(self):
        return self.client.mt5

    def size_spec(self, symbol: str) -> SizeSpec:
        s = self.mt5.symbol_info(self.acct.venue_symbol(symbol))
        if s is None:
            raise ValueError(f"{self.acct.venue_symbol(symbol)} not offered on {self.acct.label}")
        self.mt5.symbol_select(s.name, True)
        return SizeSpec(value_per_point=bv.D(s.trade_tick_value) / bv.D(s.trade_tick_size),
                        vol_min=bv.D(s.volume_min), vol_max=bv.D(s.volume_max), vol_step=bv.D(s.volume_step),
                        min_stop=bv.D(s.trade_stops_level) * bv.D(s.point), source=f"MT5 {s.name}")

    def capital(self) -> tuple[Decimal, Decimal, list[str]]:
        """Return (K = min(balance, equity), risk already open or pending, warnings)."""
        a = self.mt5.account_info()
        warns, used = [], Decimal(0)
        for p in list(self.mt5.positions_get() or []) + list(self.mt5.orders_get() or []):
            sym = p.symbol
            price = getattr(p, "price_open", 0.0)
            vol = getattr(p, "volume", None) or getattr(p, "volume_current", 0.0)
            if not p.sl:
                raise ValueError(f"{sym} #{p.ticket} has no stop: risk snapshot cannot be built")
            s = self.mt5.symbol_info(sym)
            v = bv.D(s.trade_tick_value) / bv.D(s.trade_tick_size)
            used += abs(bv.D(price) - bv.D(p.sl)) * v * bv.D(vol)
        return bv.capital_base(bv.D(a.balance), bv.D(a.equity)), used, warns

    def risk_snapshot(self) -> dict:
        """Balance, equity, day-start values, peak, realized loss, open stop risk, inactivity."""
        a = self.mt5.account_info()
        if a is None:
            raise ValueError("MT5 account_info unavailable")
        balance, equity = bv.D(a.balance), bv.D(a.equity)
        open_risk = Decimal(0)
        open_by_symbol = {}
        for p in list(self.mt5.positions_get() or []) + list(self.mt5.orders_get() or []):
            if not getattr(p, "sl", 0):
                raise ValueError(f"{p.symbol} #{p.ticket} has no stop")
            info = self.mt5.symbol_info(p.symbol)
            if info is None:
                raise ValueError(f"no symbol info for {p.symbol}")
            v = bv.D(info.trade_tick_value) / bv.D(info.trade_tick_size)
            vol = getattr(p, "volume", None) or getattr(p, "volume_current", 0.0)
            risk = abs(bv.D(getattr(p, "price_open", 0.0)) - bv.D(p.sl)) * v * bv.D(vol)
            open_risk += risk
            key = risklim.normalize_symbol(p.symbol)
            open_by_symbol[key] = open_by_symbol.get(key, Decimal(0)) + risk
        now = pd.Timestamp.now(tz=sc.UTC)
        server_now = None
        try:
            tick = self.mt5.symbol_info_tick(next(iter(self.acct.symbols.values()), "EURUSD"))
            if tick and getattr(tick, "time", 0):
                if not risklim.unconfirmed_mismatch(self.dst_rule, now):
                    tick_utc = self.client.ts(int(tick.time))
                    if abs((now - tick_utc).total_seconds()) <= 180:
                        server_now = pd.to_datetime(int(tick.time), unit="s")
        except Exception:  # noqa: BLE001
            server_now = None
        try:
            dst_rule = str(sc.load_config(Path(__file__).resolve().parent / "scanner_config.yaml").get("risk", {}).get("server_dst_rule", "unconfirmed"))
        except Exception:  # noqa: BLE001
            dst_rule = "unconfirmed"
        # Unconfirmed mismatch weeks stay on the later 18:00 NY boundary, whatever the tick says.
        day_server = None if risklim.unconfirmed_mismatch(dst_rule, now) else server_now
        day = str(risklim.server_day_id(now, dst_rule=dst_rule, server_now=day_server))
        server_offset = None
        if server_now is not None:
            server_offset = pd.Timestamp(server_now) - now.tz_convert("UTC").tz_localize(None)
        state_path = Path(__file__).resolve().parent / "logs" / "risk_day_state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state = read_day_state(state_path)
        acct_state = state.get(self.acct.id) or {}
        deals = self.client.deals(31) if hasattr(self.client, "deals") else []
        if not deals and not acct_state.get("last_closed_trade"):
            raise ValueError("deal history unavailable: day start and inactivity cannot be established")
        since = []
        realized = Decimal(0)
        last_close = None
        opened_day = {}
        for d in deals:
            ts = pd.Timestamp(d["time"])
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            if d.get("server_time") and risklim.unconfirmed_mismatch(dst_rule, now):
                deal_today = False
                deal_day = None
                for setting, rule in (("ny_close", "ny_plus_7"), (2, "eu")):
                    converted = sc.mt5_to_utc([int(d["server_time"])], setting)[0]
                    this_day = str(risklim.server_day_id(converted, dst_rule=rule))
                    deal_day = deal_day or this_day
                    if this_day == str(risklim.server_day_id(now, dst_rule=rule)):
                        deal_today = True
                        deal_day = this_day
            elif server_offset is not None:
                deal_day = str((ts.tz_convert("UTC").tz_localize(None) + server_offset).date())
                deal_today = deal_day == day
            else:
                deal_day = str(risklim.server_day_id(ts, dst_rule=dst_rule, server_now=None))
                deal_today = deal_day == day
            if int(d.get("entry", 0)) == 0:
                opened_day[d.get("position_id")] = deal_today
            if deal_today:
                since.append(d)
                if int(d.get("entry", 0)) == 1:
                    realized += max(Decimal(0), -bv.D(d.get("profit", 0)))
            close_ts = ts
            if d.get("server_time") and risklim.unconfirmed_mismatch(dst_rule, now):
                converted = [sc.mt5_to_utc([int(d["server_time"])], setting)[0] for setting in ("ny_close", 2)]
                close_ts = min(converted)
            if int(d.get("entry", 0)) == 1 and (last_close is None or close_ts > last_close):
                last_close = close_ts
        day_start_balance = risklim.day_start_balance_from_history(balance, since)
        carried_stop = Decimal(0)
        carried_closed_loss = Decimal(0)
        carried = False

        def _position_carried(raw_time) -> bool:
            raw = int(raw_time or 0)
            if not raw:
                return True
            if risklim.unconfirmed_mismatch(dst_rule, now):
                for setting, rule in (("ny_close", "ny_plus_7"), (2, "eu")):
                    converted = sc.mt5_to_utc([raw], setting)[0]
                    if str(risklim.server_day_id(converted, dst_rule=rule)) != str(risklim.server_day_id(now, dst_rule=rule)):
                        return True
                return False
            if server_now is not None:
                return str(pd.to_datetime(raw, unit="s").date()) != day
            opened = pd.Timestamp(raw, unit="s", tz="UTC")
            return str(risklim.server_day_id(opened, dst_rule=dst_rule)) != day

        for p in list(self.mt5.positions_get() or []):
            if _position_carried(getattr(p, "time", 0)):
                carried = True
                info = self.mt5.symbol_info(p.symbol)
                if info is None or not getattr(p, "sl", 0):
                    raise ValueError(f"{p.symbol} #{p.ticket} carried position has no stop")
                v = bv.D(info.trade_tick_value) / bv.D(info.trade_tick_size)
                vol = getattr(p, "volume", None) or getattr(p, "volume_current", 0.0)
                carried_stop += abs(bv.D(getattr(p, "price_open", 0.0)) - bv.D(p.sl)) * v * bv.D(vol)
        for d in since:
            if int(d.get("entry", 0)) == 1 and not opened_day.get(d.get("position_id"), False):
                carried = True
                net = bv.D(d.get("profit", 0)) + bv.D(d.get("commission", 0)) + bv.D(d.get("swap", 0)) + bv.D(d.get("fee", 0))
                carried_closed_loss += max(Decimal(0), -net)
        if int(acct_state.get("state_version") or 0) != 2:
            acct_state = {}
        unsafe_clock = risklim.unconfirmed_mismatch(dst_rule, now)
        persisted = acct_state.get("server_day") == day and (
            acct_state.get("typed_midnight_equity") or (acct_state.get("midnight_snapshot") and not unsafe_clock))
        near_reset = bool(
            not unsafe_clock and server_now is not None
            and pd.Timestamp(server_now).hour == 0 and pd.Timestamp(server_now).minute < 5)
        midnight_snapshot = False
        typed_midnight = False
        if persisted:
            day_start_balance = bv.D(acct_state["day_start_balance"])
            day_start_equity = bv.D(acct_state["day_start_equity"])
            midnight_snapshot = bool(acct_state.get("midnight_snapshot"))
            typed_midnight = bool(acct_state.get("typed_midnight_equity"))
        elif near_reset:
            day_start_equity = equity
            midnight_snapshot = True
        elif not carried and not unsafe_clock:
            day_start_equity = day_start_balance
        else:
            # No real midnight snapshot and a position was carried. Do not estimate equity.
            typed = getattr(self, "typed_midnight_equity", None)
            if typed is None:
                raise MidnightEquityRequired(day_start_balance)
            day_start_equity = bv.D(typed)
            typed_midnight = True
        if last_close is None and acct_state.get("last_closed_trade"):
            last_close = pd.Timestamp(acct_state["last_closed_trade"])
        if last_close is None:
            raise ValueError("no closed trade in 31 days of history: inactivity days unknown")
        acct_state = {"state_version": 2, "server_day": day, "day_start_balance": str(day_start_balance),
                      "day_start_equity": str(day_start_equity),
                      "midnight_snapshot": midnight_snapshot,
                      "typed_midnight_equity": typed_midnight,
                      "last_closed_trade": str(last_close),
                      "peak_equity": str(max(bv.D(acct_state.get("peak_equity") or equity), equity))}
        state[self.acct.id] = acct_state
        atomic_write(state_path, json.dumps(state))
        days = int((now - last_close).total_seconds() // 86400)
        peak = bv.D(acct_state["peak_equity"])
        return {
            "balance": balance, "equity": equity,
            "day_start_balance": bv.D(acct_state["day_start_balance"]),
            "day_start_equity": bv.D(acct_state["day_start_equity"]),
            "starting_balance": bv.D(acct_state.get("starting_balance") or 0),
            "peak_equity": peak,
            "realized_loss_today": realized,
            "open_stop_risk": open_risk,
            "open_risk_by_symbol": open_by_symbol,
            "days_since_closed_trade": days,
        }

    def quote(self, symbol: str) -> tuple[Optional[Decimal], Optional[Decimal], float]:
        tk = self.mt5.symbol_info_tick(self.acct.venue_symbol(symbol))
        if not tk or not tk.bid:
            return None, None, float("inf")
        age = (pd.Timestamp.now(tz=sc.UTC) - self.client.ts(tk.time)).total_seconds()
        return bv.D(tk.bid), bv.D(tk.ask), age


# =============================================================================
# Ticket
# =============================================================================

@dataclass
class Ticket:
    ticket_id: str
    scan_stamp: str
    row: dict
    account: Account
    route: str = "L"                      # L = 3 leg limit ladder, M = market now
    entries: list = field(default_factory=list)
    weights: list = field(default_factory=list)
    stop: Optional[Decimal] = None
    tp1: Optional[Decimal] = None
    tp2: Optional[Decimal] = None
    lots: list = field(default_factory=list)
    lots_manual: bool = False
    risk: Optional[Decimal] = None
    allowed: Optional[Decimal] = None
    capital: Optional[Decimal] = None
    mode: str = "manual"
    notes: list = field(default_factory=list)
    modifications: list = field(default_factory=list)
    orders: list = field(default_factory=list)
    holds_overnight_or_weekend: Optional[bool] = None
    idea_pct: Decimal = Decimal("0.005")
    open_cap_pct: Decimal = Decimal("0.015")

    @property
    def symbol(self) -> str:
        return self.row["symbol"]

    @property
    def direction(self) -> str:
        return self.row["direction"]

    def lines(self) -> list[str]:
        cur = self.account.currency
        out = [f"Ticket {self.ticket_id}  {self.symbol} {self.direction.upper()}  account {self.account.label}  "
               f"route {'ladder (3 limits)' if self.route == 'L' else 'market now'}",
               f"  entries {fmt_levels(self.entries)}   weights {fmt_levels(self.weights)}",
               f"  stop {self.stop}   TP1 {self.tp1}   TP2 {self.tp2}",
               f"  lots {fmt_levels(self.lots)}{' (entered by you)' if self.lots_manual else ''}"]
        if self.risk is not None:
            out.append(f"  risk at stop {self.risk:,.2f} {cur}   allowed {self.allowed:,.2f} {cur} "
                       f"({self.idea_pct * 100:g}% of {self.capital:,.2f}, within the {self.open_cap_pct * 100:g}% open-risk cap)"
                       if self.allowed is not None and self.capital is not None else f"  risk at stop {self.risk:,.2f} {cur}")
        out += [f"  note: {n}" for n in self.notes]
        if self.modifications:
            out.append(f"  your changes: {'; '.join(self.modifications)}")
        return out

    def over_risk(self) -> bool:
        return self.risk is not None and self.allowed is not None and self.risk > self.allowed + Decimal("0.005")


def decision_row(t: Ticket, decision: str, now: pd.Timestamp) -> dict:
    r = t.row
    return {"time_utc": now.strftime("%Y-%m-%d %H:%M:%S"), "ticket_id": t.ticket_id, "scan_stamp": t.scan_stamp,
            "symbol": t.symbol, "direction": t.direction, "section": sc.section_label(r), "total": r.get("total"),
            **{k: int(sc.flag(r.get(k))) for k in sc.CONF_KEYS},
            "decision": decision, "account": t.account.id, "mode": t.mode, "route": t.route,
            "entries": fmt_levels(t.entries), "lots": fmt_levels(t.lots), "stop": t.stop, "tp1": t.tp1, "tp2": t.tp2,
            "risk": None if t.risk is None else round(float(t.risk), 2),
            "allowed_risk": None if t.allowed is None else round(float(t.allowed), 2),
            "currency": t.account.currency, "modifications": "; ".join(t.modifications),
            "orders": "; ".join(str(o) for o in t.orders), "notes": "; ".join(t.notes)}


def log_decision(base: Path, row: dict, ticket: Optional[Ticket] = None) -> None:
    log_dir = base / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    p = log_dir / "trade_decisions.csv"
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=DECISION_FIELDS)
        if new:
            wr.writeheader()
        wr.writerow(row)
    if ticket is not None:
        tdir = base / "tickets"
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / f"{ticket.ticket_id}.json").write_text(json.dumps(
            {**row, "gate_version": GATE_VERSION, "confluences_logged": ticket.row}, indent=1, default=str), encoding="utf-8")


# =============================================================================
# Modifications
# =============================================================================

MOD_HELP = ("Change values as field=value, several at once, e.g.  stop=1.1180 tp1=1.1650 e1=1.1310 "
            "lots=0.10,0.15,0.25 route=M\n  fields: e1 e2 e3 (entries), stop, tp1, tp2, lots, route (L or M). "
            "'resize' recomputes lots from the risk budget. Enter alone keeps the ticket.")


def apply_mods(t: Ticket, text: str, tick: Decimal) -> list[str]:
    """Apply field=value edits; return errors. Prices are rounded to the instrument tick."""
    errs = []
    for tok in text.split():
        if tok.lower() == "resize":
            t.lots_manual = False
            t.modifications.append("lots resized from risk budget")
            continue
        if "=" not in tok:
            errs.append(f"'{tok}' is not field=value")
            continue
        k, v = (x.strip() for x in tok.split("=", 1))
        k = k.lower()
        try:
            if k == "route":
                v = v.upper()
                if v not in ("L", "M"):
                    raise ValueError("route is L or M")
                if v != t.route:
                    t.modifications.append(f"route {t.route} -> {v}")
                    t.route = v
                    t.lots_manual = False
            elif k == "lots":
                lots = [bv.D(x) for x in v.split(",")]
                if len(lots) != len(t.entries):
                    raise ValueError(f"give {len(t.entries)} lot sizes, one per entry")
                t.modifications.append(f"lots {fmt_levels(t.lots)} -> {fmt_levels(lots)}")
                t.lots, t.lots_manual = lots, True
            elif k in ("stop", "tp1", "tp2"):
                new = bv.round_price(bv.D(v), tick, "nearest")
                t.modifications.append(f"{k} {getattr(t, k)} -> {new}")
                setattr(t, k, new)
            elif k in ("e1", "e2", "e3"):
                i = int(k[1]) - 1
                if i >= len(t.entries):
                    raise ValueError(f"this route has {len(t.entries)} entr{'y' if len(t.entries) == 1 else 'ies'}")
                new = bv.round_price(bv.D(v), tick, "nearest")
                t.modifications.append(f"{k} {t.entries[i]} -> {new}")
                t.entries[i] = new
            else:
                raise ValueError(f"unknown field {k}")
        except (ValueError, ArithmeticError) as exc:
            errs.append(f"{tok}: {exc}")
    return errs


# =============================================================================
# The gate
# =============================================================================

class Gate:
    def __init__(self, accounts: list[Account], settings: dict, cfg: dict, base: Path = BASE,
                 prompter: Optional[Prompter] = None, session_factory: Callable[[Account], Mt5Session] = Mt5Session,
                 news_loader: Optional[Callable[[], pd.DataFrame]] = None):
        self.accounts, self.settings, self.cfg, self.base = accounts, settings, cfg, base
        self.p = prompter or Prompter()
        self.universe = {i.symbol: i for i in sc.build_universe(cfg)}
        self.session_factory = session_factory
        self.sessions: dict[str, Mt5Session] = {}
        self.news_loader = news_loader
        self._news: Optional[pd.DataFrame] = None
        self.news_status = ""

    def now(self) -> pd.Timestamp:
        return pd.Timestamp.now(tz=sc.UTC)

    # ----------------------------------------------------------------- news [OWNER cfg-0.6.0]
    def news(self) -> pd.DataFrame:
        """Forex Factory red-folder events, fetched fresh once per gate run (decision time, not scan time)."""
        if self._news is None:
            try:
                if self.news_loader:
                    self._news = self.news_loader()
                else:
                    now = self.now()
                    events, self.news_status = sc.load_calendar(self.cfg, self.base, now, False)
                    snap = self.base / self.cfg["paths"]["data_dir"] / "calendar_snapshots"
                    self._news = newsmod.load_archive(snap, events or None, now)
            except Exception as exc:  # noqa: BLE001
                self.news_status = f"calendar unavailable: {exc}"
                self._news = newsmod.parse_events([], self.now())
        return self._news

    def news_check(self, inst: sc.Instrument, t: Ticket) -> Optional[str]:
        """Show red events for the trade's currencies; return a blackout reason inside the v1.0 window."""
        ccfg = self.cfg.get("calendar", {})
        impacts = tuple(ccfg.get("impacts_tracked", ["High"]))
        window = float(ccfg.get("news_window_minutes", 30))
        df, now, ccys = self.news(), self.now(), inst.calendar_currencies
        if df.empty:
            t.notes.append(f"news not checked ({self.news_status or 'no calendar data'}): check forexfactory.com/calendar")
            return None
        horizon = self.settings["ladder_expiry_hours"] if t.route == "L" else 4
        soon = newsmod.red(df, impacts)
        soon = soon[soon["currency"].isin(ccys) & (soon["event_time"] >= now - pd.Timedelta(minutes=window))
                    & (soon["event_time"] <= now + pd.Timedelta(hours=max(horizon, 48)))]
        for _, e in soon.iterrows():
            hrs = (e["event_time"] - now).total_seconds() / 3600
            self.p.say(f"    red news: {e['currency']} {e['title']} {'NOW' if abs(hrs) * 60 <= window else f'in {hrs:.1f}h'}"
                       f" (forecast {e['forecast'] or '-'}, previous {e['previous'] or '-'})")
        near = newsmod.events_near(df, ccys, now, window, impacts)
        if not near.empty:
            e = near.iloc[0]
            why = f"v1.0 news blackout: {e['currency']} {e['title']} within {window:.0f} min"
            t.notes.append(why)
            return why
        during = soon[(soon["event_time"] > now) & (soon["event_time"] <= now + pd.Timedelta(hours=horizon))]
        if t.route == "L" and not during.empty:
            e = during.iloc[0]
            t.notes.append(f"red event {e['currency']} {e['title']} falls inside the ladder's {horizon:.0f}h life: v1.0 "
                           "cancels pending legs in a blackout; the gate does not, so cancel them by hand if unfilled")
        return None

    def session(self, acct: Account) -> Optional[Mt5Session]:
        if acct.platform != "mt5":
            return None
        if acct.id not in self.sessions:
            for s in self.sessions.values():   # one terminal attached at a time
                s.close()
            s = self.session_factory(acct)
            if not s.open():
                self.p.say(f"  ! {acct.label}: MT5 not available ({s.error})")
            self.sessions = {acct.id: s}
        s = self.sessions[acct.id]
        return s if s.mode else None

    def close(self) -> None:
        for s in self.sessions.values():
            s.close()
        self.sessions = {}

    # ----------------------------------------------------------------- flow
    def run(self, scan_path: Path, include_developing: bool = False) -> list[Ticket]:
        scan = json.loads(scan_path.read_text(encoding="utf-8"))
        meta = scan["meta"]
        asof = pd.Timestamp(meta["asof_utc"], tz=sc.UTC)
        age_h = (self.now() - asof).total_seconds() / 3600
        say = self.p.say
        say(f"\nTrade gate {GATE_VERSION}. Scan {meta['asof_utc']} UTC ({meta['run_type']}, config "
            f"{meta['config_version']}), {age_h:.1f}h old. Nothing is sent without CONFIRM.")
        if age_h > self.settings["max_scan_age_hours"]:
            say(f"Scan is older than {self.settings['max_scan_age_hours']:.0f}h. Blocked.")
            return []
        cands = candidates(scan, include_developing)
        if not cands:
            say("No A or B setups in this scan. Nothing to decide.")
            return []
        done: list[Ticket] = []
        for row in cands:
            done += self.review(row, meta)
        self.close()
        return done

    def review(self, row: dict, meta: dict) -> list[Ticket]:
        say, inst = self.p.say, self.universe.get(row["symbol"])
        checks = " ".join(f"{k.upper()}{'+' if sc.flag(row.get(k)) else '-'}" for k in sc.CONF_KEYS)
        say(f"\n=== {row['symbol']} {row['direction'].upper()}  {sc.section_label(row)}"
            f"{' #' + str(row['rank']) if row.get('rank') else ''}  total {row.get('total')}  {checks}")
        say(f"    has: {sc.confluences_text(row) or 'none'}")
        say(f"    missing: {sc.confluences_text(row, met=False) or 'none'}")
        if row.get("c3_levels") or row.get("stacked"):
            say(f"    Fib hit: {row.get('c3_levels') or 'none'}{'  STACKED in the key level zone' if sc.flag(row.get('stacked')) else ''}")
        if row.get("grade_note"):
            say(f"    {row['grade_note']}")
        say(f"    zone {row.get('zone_level')} ({row.get('zone_low')} to {row.get('zone_high')})  "
            f"reversal: {row.get('candle') or 'none yet'}  price at scan {row.get('ref_price')}")
        cal = row.get("calendar") or {}
        if cal.get("event"):
            say(f"    next event: {cal.get('currency')} {cal['event']} in {cal.get('hours')}h"
                f"{'  << EVENT RISK' if cal.get('event_risk') else ''}")
        if row.get("flags"):
            say(f"    flags: {'; '.join(row['flags'])}")
        if row["section"] != "qualified":
            say("    NOTE: developing, not an A or B setup. The scanner says this is not enough to take a trade yet.")
        stamp = meta["stamp"]
        if inst is None:
            say("    not in the scanner universe; skipped")
            return []
        if not self.p.yes("Take this trade?"):
            t = Ticket(uuid.uuid4().hex[:10], stamp, row, Account("-", "-", "manual"))
            log_decision(self.base, decision_row(t, "skipped", self.now()))
            return []
        # [OWNER gate-0.3.0] pre-trade log: the owner names the 3+ checks being counted and the reason
        counted = self.ask_counted(row)
        if counted is None:
            t = Ticket(uuid.uuid4().hex[:10], stamp, row, Account("-", "-", "manual"))
            log_decision(self.base, decision_row(t, f"skipped (fewer than {MIN_COUNTED} checks named)", self.now()))
            return []
        why = self.p.ask("Why this trade, and where is the idea wrong? (one line)")
        unmet = [k.upper() for k in counted if not sc.flag(row.get(k))]
        self._pretrade = [f"counted: {' '.join(k.upper() for k in counted)}", f"why: {why or '(blank)'}"] + (
            [f"owner read, scanner shows not met: {' '.join(unmet)}"] if unmet else [])
        accts = [a for a in self.accounts if a.trades(row["symbol"])]
        if not accts:
            say("    no account in accounts.yaml trades this instrument")
            return []
        for i, a in enumerate(accts, 1):
            say(f"    {i}. {a.label} ({a.platform}{', algo allowed' if a.allow_algo else ''})")
        picks = self.p.ask("Which account(s)? numbers, comma separated (blank = none)")
        chosen = []
        for x in picks.replace(" ", "").split(","):
            if x.isdigit() and 1 <= int(x) <= len(accts) and accts[int(x) - 1] not in chosen:
                chosen.append(accts[int(x) - 1])
        if not chosen:
            say("    no account chosen; nothing done")
            t = Ticket(uuid.uuid4().hex[:10], stamp, row, Account("-", "-", "manual"))
            log_decision(self.base, decision_row(t, "skipped (no account)", self.now()))
            return []
        return [t for t in (self.ticket_for(row, stamp, inst, a) for a in chosen) if t]

    def ask_counted(self, row: dict) -> Optional[list]:
        """[OWNER gate-0.3.0] Which 3+ of C1-C6 the owner is counting. Up to 3 tries; None = not enough named."""
        met = " ".join(k[1] for k in sc.CONF_KEYS if sc.flag(row.get(k)))
        for _ in range(3):
            a = self.p.ask(f"Which {MIN_COUNTED}+ checks are you counting? numbers 1-6 (scanner shows met: {met or 'none'})", met)
            ks = []
            for x in a.replace(",", " ").replace("C", " ").replace("c", " ").split():
                if x.isdigit() and 1 <= int(x) <= 6 and f"c{x}" not in ks:
                    ks.append(f"c{x}")
            if len(ks) >= MIN_COUNTED:
                return sorted(ks)
            self.p.say(f"    need at least {MIN_COUNTED} different checks")
        return None

    def ticket_for(self, row: dict, stamp: str, inst: sc.Instrument, acct: Account) -> Optional[Ticket]:
        say = self.p.say
        if acct.id == "blaze_100k_manual" or acct.risk_profile == "blaze":
            say(f"  {acct.label}: use blaze_manual.py with fresh account/quote inputs. "
                "The legacy sizing, ladder, override and order paths are disabled for this tagged account.")
            return None
        tick = tick_of(inst)
        t = Ticket(uuid.uuid4().hex[:10], stamp, row, acct)
        entries, stop, tp1, tp2, notes = propose_levels(row, inst)
        t.entries, t.stop, t.tp1, t.tp2, t.notes = entries, stop, tp1, tp2, list(getattr(self, "_pretrade", [])) + notes
        t.weights = list(RULES.ladder_weights) if entries else []
        sess = self.session(acct)
        # risk budget and contract value
        spec = SizeSpec(None)
        if sess:
            try:
                spec = sess.size_spec(row["symbol"])
                K, used, warns = sess.capital()
                t.notes += warns
            except Exception as exc:  # noqa: BLE001
                say(f"  ! {acct.label}: {exc}")
                return self.finish(t, "failed", f"MT5 read failed: {exc}")
        else:
            if acct.platform == "mt5":
                t.notes.append("MT5 not connected: manual only for this ticket")
            vpp = acct.value_per_point.get(row["symbol"])
            futures = getattr(inst, "asset", "") in ("gold", "spx", "oil", "ndx") or row["symbol"] in ("GC", "ES", "CL", "NQ")
            spec = SizeSpec(None if vpp is None else bv.D(vpp),
                            vol_min=Decimal(1) if futures else Decimal("0.01"),
                            vol_max=Decimal(100),
                            vol_step=Decimal(1) if futures else Decimal("0.01"),
                            source="accounts.yaml")
            K = self.ask_decimal(f"{acct.label}: equity to size from ({acct.currency}), blank = enter lots yourself")
            used = None
            if K:
                raw_used = self.p.ask(f"{acct.label}: risk already open on this account ({acct.currency})", "0")
                try:
                    used = parse_typed_number(raw_used or "0", "risk already open", allow_zero=True)
                except ValueError as exc:
                    say(f"  ! {exc}")
                    return self.finish(t, "blocked", str(exc))
        if K is not None and K <= 0:
            t.notes.append(f"{acct.label} balance/equity is {K}: no risk budget, so lots cannot be sized; "
                           "fund the account or enter lots yourself")
            t.capital, t.allowed = K, Decimal(0)
        elif K:
            t.capital = K
            limits = risklim.load_risk_limits(self.cfg)
            dst_rule = str((self.cfg.get("risk") or {}).get("server_dst_rule", "unconfirmed"))
            if risklim.unconfirmed_mismatch(dst_rule, self.now()):
                why = "set server_dst_rule (eu or ny_plus_7) before trading this week"
                say(f"  ! {why}")
                return self.finish(t, "blocked", why)
            if not sess:
                try:
                    snap = self.typed_snapshot(acct, K)
                except Exception as exc:  # noqa: BLE001
                    say(f"  ! risk snapshot cannot be built: {exc}")
                    return self.finish(t, "blocked", f"risk snapshot cannot be built: {exc}")
            elif not hasattr(sess, "risk_snapshot"):
                say("  ! risk snapshot cannot be built")
                return self.finish(t, "blocked", "risk snapshot cannot be built")
            else:
                snap = None
            try:
                if snap is None:
                    snap = sess.risk_snapshot()
            except MidnightEquityRequired as exc:
                try:
                    typed = self.ask_midnight_equity(acct, limits, exc.day_start_balance)
                except ValueError as bad:
                    say(f"  ! {bad}")
                    return self.finish(t, "blocked", str(bad))
                if typed is None:
                    say("  ! midnight equity is required when a position was carried and no midnight snapshot exists")
                    return self.finish(t, "blocked", "midnight equity is required")
                sess.typed_midnight_equity = typed
                try:
                    snap = sess.risk_snapshot()
                except Exception as retry_exc:  # noqa: BLE001
                    say(f"  ! risk snapshot cannot be built: {retry_exc}")
                    return self.finish(t, "blocked", f"risk snapshot cannot be built: {retry_exc}")
            except Exception as exc:  # noqa: BLE001
                say(f"  ! risk snapshot cannot be built: {exc}")
                return self.finish(t, "blocked", f"risk snapshot cannot be built: {exc}")
            if not snap:
                say("  ! risk snapshot cannot be built")
                return self.finish(t, "blocked", "risk snapshot cannot be built")
            halt = load_halt(self.base, risklim.account_key_of(acct))
            if halt:
                say(f"  ! halt still active: {halt}. Clear it with: python trade_gate.py --clear-halt {risklim.account_key_of(acct)}")
                return self.finish(t, "blocked", halt)
            if limits.limits_scope == "combined":
                say("  ! not implemented")
                return self.finish(t, "blocked", "not implemented")
            if limits.limits_scope != "per_account":
                return self.finish(t, "blocked", f"unknown limits_scope {limits.limits_scope}")
            key = risklim.account_key_of(acct)
            rules = limits.account_rules.get(key) or {}
            if key not in limits.account_rules:
                say(f"  ! {key or acct.id} is not under risk.accounts")
                return self.finish(t, "blocked", "account is not under risk.accounts")
            if rules.get("account_size") is None:
                return self.finish(t, "blocked", "configured account_size is missing")
            if rules.get("account_size_confirmed") is False:
                warn = f"{key} account_size {rules['account_size']} is unconfirmed"
                say(f"  ! {warn}")
                t.notes.append(warn)
            snap = dict(snap)
            snap["starting_balance"] = Decimal(str(rules["account_size"]))
            if getattr(self, "_typed_daily_floor", None) is not None:
                snap["daily_floor"] = self._typed_daily_floor
                if Decimal(str(snap["equity"])) <= self._typed_daily_floor:
                    why = "equity is at or below the typed daily-loss floor"
                    persist_halt(self.base, key, why)
                    say(f"  ! {why}")
                    return self.finish(t, "blocked", why)
            block = risklim.new_trade_block_reason(
                symbol=row["symbol"],
                new_risk=Decimal(0),
                capital=K,
                equity=Decimal(str(snap["equity"])),
                peak_equity=Decimal(str(snap["starting_balance"])),
                realized_loss_today=Decimal(str(snap.get("realized_loss_today", 0))),
                account_key=risklim.account_key_of(acct),
                open_risk_by_symbol=snap.get("open_risk_by_symbol") or {},
                limits=limits,
            )
            if not block:
                block = risklim.daily_projection_block(snap, Decimal(0), risklim.account_key_of(acct), limits)
            if block:
                if _limit_halt(block):
                    persist_halt(self.base, risklim.account_key_of(acct), block)
                say(f"  ! {block}")
                return self.finish(t, "blocked", block)
            fp_rules = limits.account_rules.get(risklim.account_key_of(acct)) or {}
            if risklim.account_key_of(acct) == "fundingpips":
                fp_rules = risklim.fundingpips_rules(limits)
                snap = dict(snap)
                snap.setdefault("equity", K)
                snap.setdefault("balance", snap.get("balance", K))
                for warn in risklim.fundingpips_warnings(fp_rules, snap):
                    say(f"  ! {warn}")
                    t.notes.append(warn)
                news_block = risklim.master_news_block(
                    fp_rules, self.news(), inst.calendar_currencies, self.now())
                if news_block:
                    say(f"  ! {news_block}")
                    return self.finish(t, "blocked", news_block)
                if str(fp_rules.get("phase")) == "master" and not bool(fp_rules.get("swing_addon", False)):
                    hold = self.p.ask("Will this trade be held overnight or over the weekend? y/n", "")
                    t.holds_overnight_or_weekend = hold.lower() not in ("n", "no")
                    snap["holds_overnight_or_weekend"] = t.holds_overnight_or_weekend
                fp_block = risklim.fundingpips_block_reason(fp_rules, snap, Decimal(0))
                if fp_block:
                    if _limit_halt(fp_block):
                        persist_halt(self.base, "fundingpips", fp_block)
                    say(f"  ! {fp_block}")
                    return self.finish(t, "blocked", fp_block)
            owner = replace(OWNER_RISK, idea_risk_pct=limits.idea_pct_for(key),
                            portfolio_risk_pct=limits.open_risk_cap_for(key))
            t.idea_pct = limits.idea_pct_for(key)
            t.open_cap_pct = limits.open_risk_cap_for(key)
            t.allowed = bv.allowed_idea_risk(K, used or Decimal(0), owner)
            if (risklim.account_key_of(acct) == "fundingpips"
                    and str(fp_rules.get("phase")) == "master"
                    and str(fp_rules.get("reward_cycle")) == "on_demand"):
                size = Decimal(str(fp_rules.get("account_size", K)))
                cap = size * Decimal(str(fp_rules.get("master_idea_risk_pct", "0.01")))
                # Stay strictly below the 1% on-demand warning.
                t.allowed = min(t.allowed, cap - Decimal("0.01"))
            if risklim.bucket_name(row["symbol"], limits):
                room = limits.trade_risk_amount(K, key) - risklim.bucket_open_risk(
                    row["symbol"], snap.get("open_risk_by_symbol") or {}, limits)
                t.allowed = min(t.allowed, max(Decimal(0), room))
        cost = cost_per_lot(acct, spec, tick)
        if not t.entries:
            # No impulse: v1.0 defines no ladder, stop or targets, so start from a market entry and the
            # owner sets stop and targets. Lots still follow the 2 % / 5 % sizing once a stop exists.
            t.route, t.entries, t.weights = "M", [Decimal(0)], [Decimal(1)]
            t.notes = [n for n in t.notes if "no impulse" not in n]
            t.notes.append("no v1.0 levels without an impulse: route M at the live price; set stop, tp1, tp2")
            say(f"  {MOD_HELP}")
        # modification loop
        while True:
            self.reprice_route(t, sess, inst)
            spread = Decimal(0)
            if sess:
                bid, ask, _age = sess.quote(row["symbol"])
                if bid is not None and ask is not None:
                    spread = abs(ask - bid)
            if not t.lots_manual and t.stop is not None and t.allowed is not None and t.entries:
                t.lots, why = size_lots(t.entries, t.weights, t.stop, spec, cost, t.allowed, spread)
                if why:
                    t.notes = [n for n in t.notes if not n.startswith("sizing:")] + [f"sizing: {why}"]
            t.risk = plan_risk(t.entries, t.lots, t.stop, spec, cost, spread) if t.lots else None
            errs = validate_levels(t.direction, t.entries, t.stop, t.tp1, t.tp2, spec.min_stop)
            if not t.lots:
                errs.append("no lot sizes")
            say("")
            for line in t.lines():
                say(line)
            for e in errs:
                say(f"  ! {e}")
            text = self.p.ask(f"Modifications? ({'fix the errors above, ' if errs else ''}Enter keeps, 'help', 'cancel')")
            if text.lower() == "cancel":
                return self.finish(t, "cancelled", "")
            if text.lower() == "help":
                say(f"  {MOD_HELP}")
                continue
            if not text:
                if errs:
                    say("  the ticket has errors; change the values or type cancel")
                    continue
                break
            for e in apply_mods(t, text, tick):
                say(f"  ! {e}")
        if t.risk is not None:
            limits = risklim.load_risk_limits(self.cfg)
            try:
                if sess and hasattr(sess, "risk_snapshot"):
                    snap = sess.risk_snapshot()
                elif not sess:
                    snap = self.typed_snapshot(acct, t.capital or Decimal(0), reuse=True)
                else:
                    snap = None
            except Exception as exc:  # noqa: BLE001
                return self.finish(t, "blocked", f"risk snapshot cannot be built: {exc}")
            if not snap:
                return self.finish(t, "blocked", "risk snapshot cannot be built")
            snap = dict(snap)
            rules = limits.account_rules.get(risklim.account_key_of(acct)) or {}
            if rules.get("account_size") is not None:
                snap["starting_balance"] = Decimal(str(rules["account_size"]))
            if getattr(self, "_typed_daily_floor", None) is not None:
                snap["daily_floor"] = self._typed_daily_floor
            if t.holds_overnight_or_weekend is not None:
                snap["holds_overnight_or_weekend"] = t.holds_overnight_or_weekend
            start = Decimal(str(snap.get("starting_balance") or 0))
            open_stop = Decimal(str(snap.get("open_stop_risk") or 0))
            equity_now = Decimal(str(snap["equity"]))
            if risklim.overall_drawdown_breached(start, equity_now, limits, risklim.account_key_of(acct)):
                why = f"overall drawdown cap {limits.overall_pct_for(risklim.account_key_of(acct)) * 100:g}% reached"
                persist_halt(self.base, risklim.account_key_of(acct), why)
                say(f"  ! {why}")
                return self.finish(t, "blocked", why)
            if risklim.account_key_of(acct) == "fundingpips":
                current_fp = risklim.fundingpips_block_reason(risklim.fundingpips_rules(limits), snap, Decimal(0))
                if current_fp and _limit_halt(current_fp):
                    persist_halt(self.base, "fundingpips", current_fp)
                    say(f"  ! {current_fp}")
                    return self.finish(t, "blocked", current_fp)
            daily_block = risklim.daily_projection_block(snap, t.risk, risklim.account_key_of(acct), limits)
            if daily_block:
                if _limit_halt(daily_block):
                    persist_halt(self.base, risklim.account_key_of(acct), daily_block)
                say(f"  ! {daily_block}")
                return self.finish(t, "blocked", daily_block)
            projected_equity = equity_now - open_stop - t.risk
            if risklim.overall_drawdown_breached(start, projected_equity, limits, risklim.account_key_of(acct)):
                why = f"overall drawdown cap {limits.overall_pct_for(risklim.account_key_of(acct)) * 100:g}%: this trade could breach the overall limit"
                if risklim.overall_drawdown_breached(start, Decimal(str(snap["equity"])), limits, risklim.account_key_of(acct)):
                    why = f"overall drawdown cap {limits.overall_pct_for(risklim.account_key_of(acct)) * 100:g}% reached"
                    persist_halt(self.base, risklim.account_key_of(acct), why)
                say(f"  ! {why}")
                return self.finish(t, "blocked", why)
            if not risklim.bucket_allows(row["symbol"], t.risk, snap.get("open_risk_by_symbol") or {}, t.capital or Decimal(0), limits, risklim.account_key_of(acct)):
                why = "correlation bucket already holds one trade of risk"
                say(f"  ! {why}")
                return self.finish(t, "blocked", why)
            if risklim.account_key_of(acct) == "fundingpips":
                fp_block = risklim.fundingpips_block_reason(risklim.fundingpips_rules(limits), snap, t.risk)
                if fp_block:
                    if _limit_halt(fp_block):
                        persist_halt(self.base, "fundingpips", fp_block)
                    say(f"  ! {fp_block}")
                    return self.finish(t, "blocked", fp_block)
            if spec.vol_min >= 1:
                if any(q != q.to_integral_value() for q in t.lots):
                    return self.finish(t, "blocked", "futures lots must be whole contracts")
                if t.risk > (t.capital or Decimal(0)) * limits.idea_pct_for(risklim.account_key_of(acct)):
                    return self.finish(t, "blocked", "one futures contract risks more than the per-trade limit")
        # news at decision time [OWNER cfg-0.6.0]
        blackout = self.news_check(inst, t)
        if blackout:
            say(f"  ! {blackout}. A manual ticket is allowed but v1.0 would not enter now.")
        # who places it
        ok, why = algo_permission(acct, self.settings, sess.mode if sess else None, sess.algo_on if sess else None)
        if ok and t.over_risk():
            ok, why = False, (f"risk is above the {OWNER_RISK.idea_risk_pct * 100:g}% / {OWNER_RISK.portfolio_risk_pct * 100:g}% "
                                  "ceiling; algo orders must stay inside it")
        if ok and blackout:
            ok, why = False, blackout
        choice = self.p.ask(f"Who places it? m = manual (you place it), a = algo{'' if ok else ' (unavailable: ' + why + ')'}", "m")
        t.mode = "algo" if choice.lower().startswith("a") and ok else "manual"
        if choice.lower().startswith("a") and not ok:
            say(f"  algo not allowed: {why}. Ticket stays manual.")
        if t.over_risk():
            say(f"  ! risk {t.risk:,.2f} is above the allowed {t.allowed:,.2f}")
            return self.finish(t, "blocked", "risk above ceiling")
        # final confirm
        say("\nFINAL TICKET")
        for line in t.lines():
            say(line)
        n_orders = sum(len(split_for_targets(q, spec.vol_step, spec.vol_min)) for q in t.lots) if t.mode == "algo" else 0
        act = (f"send {n_orders} order(s) to {acct.label} ({sess.mode})" if t.mode == "algo"
               else "record this as approved; you place it yourself")
        if self.p.ask(f"Type {CONFIRM_WORD} to {act}. Anything else cancels") != CONFIRM_WORD:
            return self.finish(t, "cancelled", "not confirmed")
        try:
            capture_ticket(RiskJournal(self.base / "logs" / "original_risk.sqlite"), t, spec, self.now())
        except (ValueError, OSError, ArithmeticError, sqlite3.Error) as exc:
            return self.finish(t, "failed (nothing sent)", f"original-risk snapshot failed: {exc}")
        if t.mode == "manual":
            say("  Approved. Place it on your platform; it is logged and will show on the journal page.")
            return self.finish(t, "approved (manual)", "")
        return self.send(t, sess, spec, inst)

    def ask_midnight_equity(self, acct: Account, limits, day_start_balance: Decimal) -> Optional[Decimal]:
        """Carried position and no midnight snapshot: take the dashboard equity or the firm's floor."""
        equity = self.p.ask(f"{acct.label}: midnight equity from the dashboard", "")
        if equity:
            return parse_typed_number(equity, "midnight equity", positive=True)
        floor = self.p.ask(f"{acct.label}: firm's current daily-loss floor", "")
        if not floor:
            return None
        floor_value = parse_typed_number(floor, "daily-loss floor", positive=True)
        self._typed_daily_floor = floor_value
        pct = limits.firm_daily_pct(risklim.account_key_of(acct))
        if pct >= 1:
            return None
        # Convert with the firm's own daily percent, not the tighter personal halt.
        return floor_value / (Decimal(1) - pct)

    def typed_snapshot(self, acct: Account, equity: Decimal, reuse: bool = False) -> dict:
        """Disconnected MT5 or a manual account: day start, realized loss and open risk are required."""
        if reuse and getattr(self, "_typed_snap", None):
            return self._typed_snap

        def need(label):
            raw = self.p.ask(f"{acct.label}: {label}", "")
            if raw == "":
                raise ValueError(f"{label} is required when MT5 is not connected")
            allow_zero = label in ("today's realized loss", "open stop risk", "days since last closed trade")
            return parse_typed_number(raw, label, positive=not allow_zero, allow_zero=allow_zero)

        snap = {
            "balance": equity, "equity": equity,
            "day_start_balance": need("day-start balance"),
            "day_start_equity": need("day-start equity"),
            "starting_balance": Decimal(0),
            "peak_equity": equity,
            "realized_loss_today": need("today's realized loss"),
            "open_stop_risk": need("open stop risk"),
            "open_risk_by_symbol": self._typed_symbol_risk(acct),
            "days_since_closed_trade": int(need("days since last closed trade")),
        }
        self._typed_snap = snap
        return snap

    def _typed_symbol_risk(self, acct: Account) -> dict:
        raw = self.p.ask(f"{acct.label}: open risk by symbol, SYMBOL=amount comma separated, or none", "")
        if raw == "":
            raise ValueError("open risk by symbol is required when MT5 is not connected")
        if raw.strip().lower() == "none":
            return {}
        out = {}
        for part in raw.split(","):
            if "=" not in part:
                raise ValueError("open risk by symbol must look like GBPUSD=40 or none")
            sym, amount = part.split("=", 1)
            value = Decimal(amount.strip())
            if value < 0:
                raise ValueError("open risk by symbol cannot be negative")
            out[risklim.normalize_symbol(sym)] = value
        return out

    def ask_decimal(self, q: str, default: str = "") -> Optional[Decimal]:
        while True:
            v = self.p.ask(q, default)
            if not v:
                return None
            try:
                return bv.D(v.replace(",", ""))
            except ArithmeticError:
                self.p.say("  ! enter a number")

    def reprice_route(self, t: Ticket, sess: Optional[Mt5Session], inst: sc.Instrument) -> None:
        """Route M: one entry at the live price (MT5) or at e1. Route L: three legs."""
        if t.route == "M":
            if len(t.entries) != 1:
                t.entries, t.weights = t.entries[:1] or [Decimal(0)], [Decimal(1)]
                t.lots_manual = False
            if sess:
                bid, ask, _ = sess.quote(t.symbol)
                if bid is not None:
                    t.entries = [ask if t.direction == sc.LONG else bid]
        elif len(t.entries) != 3:
            entries, *_ = propose_levels(t.row, inst)
            if entries:
                t.entries, t.weights, t.lots_manual = entries, list(RULES.ladder_weights), False
            else:   # no impulse: a ladder has no v1.0 levels; the owner sets e1 to e3
                t.entries, t.weights, t.lots_manual = (t.entries * 3)[:3], list(RULES.ladder_weights), False
                t.notes.append("ladder without an impulse: set e1, e2 and e3 yourself")

    def finish(self, t: Ticket, decision: str, note: str) -> Optional[Ticket]:
        if note:
            t.notes.append(note)
        log_decision(self.base, decision_row(t, decision, self.now()), t)
        self.p.say(f"  logged: {decision} ({t.ticket_id})")
        return t if decision.startswith(("approved", "sent")) else None

    # ----------------------------------------------------------------- orders
    def build_requests(self, t: Ticket, sess: Mt5Session, spec: SizeSpec) -> tuple[list[dict], list[str]]:
        m, sym = sess.mt5, t.account.venue_symbol(t.symbol)
        info = m.symbol_info(sym)
        bid, ask, age = sess.quote(t.symbol)
        problems = []
        if bid is None:
            return [], [f"no live quote for {sym}"]
        if age > self.settings["max_quote_age_seconds"]:
            problems.append(f"last {sym} quote is {age:.0f}s old (market closed or feed stalled)")
        long_ = t.direction == sc.LONG
        gap = bv.D(info.trade_stops_level) * bv.D(info.point)
        reqs = []
        expiry_ok = bool(info.expiration_mode & 4)   # SYMBOL_EXPIRATION_SPECIFIED
        exp_secs = int(m.symbol_info_tick(sym).time + self.settings["ladder_expiry_hours"] * 3600)
        fill = m.ORDER_FILLING_FOK if info.filling_mode & 1 else (m.ORDER_FILLING_IOC if info.filling_mode & 2 else m.ORDER_FILLING_RETURN)
        for i, (e, q) in enumerate(zip(t.entries, t.lots), 1):
            if t.route == "L":
                if long_ and e >= ask - gap:
                    problems.append(f"leg {i} buy limit {e} is not below the ask {ask}")
                if not long_ and e <= bid + gap:
                    problems.append(f"leg {i} sell limit {e} is not above the bid {bid}")
            for vol, which in split_for_targets(q, spec.vol_step, spec.vol_min):
                tp = t.tp1 if which == "tp1" or t.tp2 is None else t.tp2
                r = {"symbol": sym, "volume": float(vol), "price": float(e), "sl": float(t.stop), "tp": float(tp),
                     "magic": MAGIC, "comment": f"gate {t.ticket_id} L{i} {which}"}
                if t.route == "L":
                    r.update(action=m.TRADE_ACTION_PENDING, type=m.ORDER_TYPE_BUY_LIMIT if long_ else m.ORDER_TYPE_SELL_LIMIT,
                             type_filling=m.ORDER_FILLING_RETURN,
                             type_time=m.ORDER_TIME_SPECIFIED if expiry_ok else m.ORDER_TIME_GTC)
                    if expiry_ok:
                        r["expiration"] = exp_secs
                else:
                    r.update(action=m.TRADE_ACTION_DEAL, type=m.ORDER_TYPE_BUY if long_ else m.ORDER_TYPE_SELL,
                             type_filling=fill, type_time=m.ORDER_TIME_GTC, deviation=int(self.cfg.get("gate_deviation_points", 10)))
                reqs.append(r)
        if t.route == "L" and not expiry_ok:
            t.notes.append(f"broker does not take an expiry: cancel unfilled legs after {self.settings['ladder_expiry_hours']:.0f}h by hand")
        return reqs, problems

    def send(self, t: Ticket, sess: Mt5Session, spec: SizeSpec, inst: sc.Instrument) -> Optional[Ticket]:
        m, say = sess.mt5, self.p.say
        reqs, problems = self.build_requests(t, sess, spec)
        for r in reqs:   # every request must pass the broker's check before anything is sent
            chk = m.order_check(r)
            if chk is None or chk.retcode != 0:
                problems.append(f"order_check {r['comment']}: {getattr(chk, 'comment', m.last_error())}")
        if problems:
            for pr in problems:
                say(f"  ! {pr}")
            return self.finish(t, "failed (nothing sent)", "; ".join(problems))
        placed = []
        for r in reqs:
            res = m.order_send(r)
            if res is None or res.retcode not in (m.TRADE_RETCODE_DONE, m.TRADE_RETCODE_PLACED):
                why = getattr(res, "comment", None) or str(m.last_error())
                say(f"  ! {r['comment']} rejected: {why}")
                t.orders = placed
                if placed and t.route == "L" and self.p.yes(f"{len(placed)} order(s) already placed. Remove them?"):
                    for o in placed:
                        rr = m.order_send({"action": m.TRADE_ACTION_REMOVE, "order": o})
                        say(f"    remove {o}: {getattr(rr, 'comment', m.last_error())}")
                    t.notes.append("placed legs removed after a rejection")
                return self.finish(t, "failed (partly sent)" if placed else "failed (nothing sent)", why)
            placed.append(res.order)
            say(f"  sent {r['comment']}: order {res.order} {r['volume']} lots @ {r['price']}")
        t.orders = placed
        t.notes.append("trailing the stop after TP1 is not automated: manage it on the platform")
        return self.finish(t, "sent (algo)", "")


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def parse_typed_number(raw: str, label: str, positive: bool = False, allow_zero: bool = False) -> Decimal:
    try:
        value = Decimal(str(raw).strip())
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{label} is not a number") from exc
    if not value.is_finite():
        raise ValueError(f"{label} must be a finite number")
    if positive and value <= 0:
        raise ValueError(f"{label} must be greater than zero")
    if allow_zero and value < 0:
        raise ValueError(f"{label} cannot be negative")
    if not positive and not allow_zero and value < 0:
        raise ValueError(f"{label} cannot be negative")
    return value


def read_day_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("risk_day_state.json is corrupt") from exc
    if not isinstance(state, dict):
        raise ValueError("risk_day_state.json is corrupt")
    return state


class MidnightEquityRequired(ValueError):
    def __init__(self, day_start_balance: Decimal):
        super().__init__("midnight equity is required")
        self.day_start_balance = day_start_balance


def _halt_path(base: Path) -> Path:
    return Path(base) / "logs" / "risk_halts.json"


def manual_snapshot(base: Path, acct: Account, equity: Decimal) -> dict:
    raise ValueError("manual snapshot requires typed day-start balance, day-start equity, realized loss and open stop risk")


def _limit_halt(reason: str) -> bool:
    text = (reason or "").lower()
    if "could" in text:
        return False
    if any(word in text for word in ("news", "speech", "bucket", "overnight", "weekend", "hold")):
        return False
    return any(word in text for word in ("daily", "overall", "drawdown", "halt", "inactivity", "max loss", "per-trade", "floor"))


def load_halt(base: Path, account_key: str) -> Optional[str]:
    path = _halt_path(base)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "risk_halts.json is corrupt"
    if not isinstance(data, dict):
        return "risk_halts.json is corrupt"
    return (data.get(account_key) or {}).get("reason")


def persist_halt(base: Path, account_key: str, reason: str) -> None:
    path = _halt_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[account_key] = {"reason": reason}
    atomic_write(path, json.dumps(data))


def clear_halt(base: Path, account_key: str) -> str:
    """Clear a persisted halt on purpose. Command: python trade_gate.py --clear-halt ACCOUNT_KEY"""
    path = _halt_path(base)
    if not path.exists():
        return f"no halt file for {account_key}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise json.JSONDecodeError("not an object", path.read_text(encoding="utf-8"), 0)
    except json.JSONDecodeError:
        backup = path.with_name("risk_halts.json.corrupt")
        atomic_write(backup, path.read_text(encoding="utf-8"))
        atomic_write(path, "{}")
        return f"risk_halts.json is corrupt; backup saved to {backup.name} and the halt file was reset"
    data.pop(account_key, None)
    atomic_write(path, json.dumps(data))
    return f"cleared halt for {account_key}"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Trade gate: owner approval before any order")
    ap.add_argument("--scan", help="scan JSON to review (default: latest live scan in output/)")
    ap.add_argument("--accounts", default=str(BASE / "accounts.yaml"))
    ap.add_argument("--config", default=str(BASE / "scanner_config.yaml"))
    ap.add_argument("--include-developing", action="store_true", help="also list developing setups")
    ap.add_argument("--clear-halt", metavar="ACCOUNT_KEY",
                    help="clear a persisted risk halt on purpose: python trade_gate.py --clear-halt fundingpips")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    if a.clear_halt:
        message = clear_halt(BASE, a.clear_halt)
        print(message)
        return 1 if "corrupt" in message else 0
    cfg = sc.load_config(Path(a.config))
    accounts, settings = load_accounts(Path(a.accounts))
    if any(acct.id == "forexcom" or acct.risk_profile == "forexcom" for acct in accounts):
        if not os.environ.get("FOREXCOM_LOGIN", "").strip() or not os.environ.get("FOREXCOM_SERVER", "").strip():
            print("FOREXCOM_LOGIN and FOREXCOM_SERVER are required")
            return 1
    scan = Path(a.scan) if a.scan else latest_scan(BASE / cfg["paths"]["output_dir"])
    gate = Gate(accounts, settings, cfg)
    try:
        done = gate.run(scan, a.include_developing)
    finally:
        gate.close()
    print(f"\n{len(done)} ticket(s) approved or sent. Decisions: logs/trade_decisions.csv. "
          "Run 'python scanner.py --journal' to refresh the journal page.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

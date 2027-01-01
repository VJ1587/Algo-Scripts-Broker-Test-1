"""Trading Desk re-review scenarios for PR #3."""
import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news as newsmod  # noqa: E402
import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
CFG = json.loads(json.dumps(CFG))
CFG["risk"]["accounts"]["f"] = {"account_size": 200000, "account_size_confirmed": True}
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}


def healthy(**over):
    snap = {
        "balance": Decimal("10000"), "equity": Decimal("10000"),
        "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
        "starting_balance": Decimal("9600"), "peak_equity": Decimal("10000"),
        "realized_loss_today": Decimal(0), "open_stop_risk": Decimal(0),
        "open_risk_by_symbol": {}, "days_since_closed_trade": 1,
    }
    snap.update(over)
    return snap


class Sess:
    def __init__(self, acct, snap):
        self.acct, self.mode, self.algo_on, self.error = acct, "demo", True, ""
        self.snap = snap
        self.mt5 = type("M", (), {"sent": []})()

    def open(self):
        return True

    def close(self):
        pass

    def size_spec(self, symbol):
        return tg.SizeSpec(Decimal("1000"), Decimal("0.01"), Decimal("100"), Decimal("0.01"), Decimal("0.00001"), "fake")

    def capital(self):
        return Decimal("10000"), Decimal(0), []

    def quote(self, symbol):
        return Decimal("1.1350"), Decimal("1.1351"), 1.0

    def risk_snapshot(self):
        return dict(self.snap)


def scan(tmp_path, symbol="EURUSD", price=1.126, zone=1.125, a=1.10, b=1.15):
    row = {"symbol": symbol, "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": zone, "zone_low": zone - 0.001, "zone_high": zone + 0.001,
           "candle": "2H hammer", "ref_price": price, "flags": [], "calendar": {},
           "impulse": {"A": a, "B": b}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": "2026-10-06 12:05", "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "20261006T1205Z", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def run_fp(tmp_path, snap, answers, phase=None):
    cfg = json.loads(json.dumps(CFG))
    if phase:
        cfg["risk"]["accounts"]["fundingpips"]["phase"] = phase
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    said = []
    it = iter(answers)
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), said.append),
                   session_factory=lambda a: Sess(a, snap),
                   news_loader=lambda: newsmod.parse_events([{
                       "title": "Quiet", "country": "JPY", "date": "2026-10-06T01:00:00+00:00", "impact": "Low",
                   }], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    return log.iloc[-1]["decision"], said


def test_first_run_at_9600_uses_configured_start_not_current_balance(tmp_path):
    # 5% of the real 10000 start is 9500. A start wrongly captured at 9600 would allow 9490.
    snap = healthy(balance=Decimal("9490"), equity=Decimal("9490"),
                   day_start_balance=Decimal("9600"), day_start_equity=Decimal("9600"),
                   starting_balance=Decimal("9600"))
    decision, said = run_fp(tmp_path, snap, ["y", "", "test reason", "1"])
    assert decision == "blocked"
    assert any("overall" in s or "drawdown" in s or "5%" in s for s in said)


def test_manual_blank_day_start_blocks(tmp_path):
    acct = tg.Account("f", "Futures", "manual", value_per_point={"EURUSD": "100000"})
    answers = ["y", "", "test reason", "1", "200000", "0", ""]  # blank day-start balance
    it = iter(answers)
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), lambda s: None),
                   session_factory=lambda a: None,
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"


def test_missing_master_hold_flag_is_treated_as_a_hold(tmp_path):
    snap = healthy()
    snap.pop("holds_overnight_or_weekend", None)
    decision, said = run_fp(tmp_path, snap, ["y", "", "test reason", "1", ""], phase="master")
    assert decision == "blocked"
    assert any("overnight" in s or "weekend" in s for s in said)


def test_limit_halt_is_persisted_on_the_first_block(tmp_path):
    snap = healthy(equity=Decimal("9900"), realized_loss_today=Decimal("100"))
    decision, _ = run_fp(tmp_path, snap, ["y", "", "test reason", "1"])
    assert decision == "blocked"
    assert tg.load_halt(tmp_path, "fundingpips")


def test_typed_half_es_contract_is_rejected(tmp_path):
    acct = tg.Account("f", "Futures", "manual", value_per_point={"ES": "50"})
    answers = ["y", "1 2 4 5", "test reason", "1", "200000", "0",
               "200000", "200000", "0", "0", "none", "1",
               "stop=4960 lots=0.5,0.5,0.5", "", "m", "CONFIRM"]
    it = iter(answers)
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), lambda s: None),
                   session_factory=lambda a: None,
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path, symbol="ES", price=5000, zone=4990, a=4900, b=5100))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"
    assert "0.5" in str(log.iloc[-1]["lots"])


def test_day_start_balance_comes_from_deal_history_not_the_first_seen_balance():
    start = rl.day_start_balance_from_history(Decimal("9600"), [{"profit": -400, "commission": 0, "swap": 0, "fee": 0}])
    assert start == Decimal("10000")


def test_inactivity_history_window_is_at_least_31_days():
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "deals(31)" in src


def test_limits_scope_defaults_to_per_account_pending_confirmation():
    assert CFG["risk"]["limits_scope"] == "per_account"
    assert CFG["risk"]["limits_scope_confirmed"] is False
    assert CFG["risk"]["server_dst_rule"] == "unconfirmed"


def test_mt5_server_time_sets_the_day_boundary():
    # Server clock just before midnight stays on the previous server date.
    assert rl.server_day_id("2026-03-15 21:30", server_now="2026-03-15 23:30:00") != rl.server_day_id(
        "2026-03-15 22:30", server_now="2026-03-16 00:30:00")

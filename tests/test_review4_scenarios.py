"""Trading Desk fourth-review scenarios for PR #3."""
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news as newsmod  # noqa: E402
import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}


def healthy():
    return {
        "balance": Decimal("10000"), "equity": Decimal("10000"),
        "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
        "starting_balance": Decimal("10000"), "peak_equity": Decimal("10000"),
        "realized_loss_today": Decimal(0), "open_stop_risk": Decimal(0),
        "open_risk_by_symbol": {}, "days_since_closed_trade": 1,
    }


class CarrySession:
    def __init__(self, acct):
        self.acct, self.mode, self.algo_on, self.error = acct, "demo", True, ""
        self.mt5 = type("M", (), {"sent": []})()
        self.typed_midnight_equity = None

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
        if self.typed_midnight_equity is None:
            raise tg.MidnightEquityRequired(Decimal("10000"))
        snap = healthy()
        snap["day_start_equity"] = Decimal(str(self.typed_midnight_equity))
        return snap


def scan(tmp_path):
    row = {"symbol": "EURUSD", "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": 1.125, "zone_low": 1.1235, "zone_high": 1.1265, "candle": "2H hammer",
           "ref_price": 1.126, "flags": [], "calendar": {}, "impulse": {"A": 1.1000, "B": 1.1500}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": "2026-10-06 12:05", "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "20261006T1205Z", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def test_carried_position_blocks_when_midnight_equity_is_not_typed(tmp_path):
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    it = iter(["y", "", "test reason", "1", "", ""])
    said = []
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), said.append),
                   session_factory=lambda a: CarrySession(a),
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"
    assert any("midnight equity" in s for s in said)


def test_typed_midnight_equity_lets_a_carried_position_continue(tmp_path):
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    answers = ["y", "", "test reason", "1", "10000", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"]
    it = iter(answers)
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), lambda s: None),
                   session_factory=lambda a: CarrySession(a),
                   news_loader=lambda: newsmod.parse_events([{
                       "title": "Quiet", "country": "JPY", "date": "2026-10-06T01:00:00+00:00", "impact": "Low",
                   }], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "approved (manual)"


def test_forexcom_halt_and_open_cap_stay_prop_until_confirmed():
    limits = rl.load_risk_limits(CFG)
    assert limits.day_halt_for("forexcom")[0] is True
    assert limits.open_risk_cap_for("forexcom") == Decimal("0.015")
    cfg = json.loads(json.dumps(CFG))
    assert cfg["risk"]["accounts"]["forexcom"]["proposed_limits_confirmed"] is False
    cfg["risk"]["accounts"]["forexcom"]["proposed_limits_confirmed"] = True
    confirmed = rl.load_risk_limits(cfg)
    assert confirmed.day_halt_for("forexcom")[0] is False
    assert confirmed.open_risk_cap_for("forexcom") == Decimal("0.04")


def test_clear_halt_backs_up_a_corrupt_file(tmp_path):
    path = tmp_path / "logs" / "risk_halts.json"
    path.parent.mkdir()
    path.write_text("{bad", encoding="utf-8")
    message = tg.clear_halt(tmp_path, "fundingpips")
    assert "corrupt" in message
    assert (tmp_path / "logs" / "risk_halts.json.corrupt").read_text(encoding="utf-8") == "{bad"
    assert path.read_text(encoding="utf-8") == "{}"


def test_shipped_config_has_no_test_account_ids():
    accounts = CFG["risk"]["accounts"]
    assert "d" not in accounts and "l" not in accounts and "f" not in accounts
    text = (ROOT / "scanner_config.yaml").read_text(encoding="utf-8")
    assert "Forex.com-Live 536" not in text
    example = (ROOT / "accounts.example.yaml").read_text(encoding="utf-8")
    assert "Forex.com-Live 536" not in example


def test_negative_typed_symbol_risk_is_rejected():
    gate = tg.Gate([], SETTINGS, CFG, base=ROOT, prompter=tg.Prompter(lambda q: "USDCAD=-500", lambda s: None))
    acct = tg.Account("fundingpips", "FundingPips", "manual", risk_profile="fundingpips")
    try:
        gate._typed_symbol_risk(acct)
    except ValueError as exc:
        assert "negative" in str(exc)
    else:
        raise AssertionError("negative symbol risk was accepted")


def test_ticket_line_prints_the_account_allowance():
    ticket = tg.Ticket("x", "s", {"symbol": "EURUSD", "direction": "long"},
                       tg.Account("forexcom", "FOREX.com", "mt5", risk_profile="forexcom"))
    ticket.risk = Decimal("20")
    ticket.allowed = Decimal("40")
    ticket.capital = Decimal("10000")
    ticket.idea_pct = Decimal("0.02")
    ticket.open_cap_pct = Decimal("0.04")
    text = "\n".join(ticket.lines())
    assert "2.00%" in text and "4.00%" in text
    assert "0.5%" not in text and "0.500%" not in text


def test_corrupt_day_state_blocks_with_a_clear_message(tmp_path):
    path = tmp_path / "risk_day_state.json"
    path.write_text("{nope", encoding="utf-8")
    try:
        tg.read_day_state(path)
    except ValueError as exc:
        assert str(exc) == "risk_day_state.json is corrupt"
    else:
        raise AssertionError("corrupt day state was accepted")


def test_forexcom_login_and_server_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("FOREXCOM_LOGIN", "555001")
    monkeypatch.setenv("FOREXCOM_SERVER", "Example-Server")
    path = tmp_path / "accounts.yaml"
    path.write_text(yaml.safe_dump({"accounts": [{
        "id": "forexcom", "label": "FOREX.com", "platform": "mt5",
        "login": 1, "server": "file-server", "risk_profile": "forexcom",
    }]}), encoding="utf-8")
    accounts, _ = tg.load_accounts(path)
    assert accounts[0].login == 555001
    assert accounts[0].server == "Example-Server"
    assert os.environ["FOREXCOM_LOGIN"] == "555001"


def test_midnight_snapshot_script_and_scheduler_notes_exist():
    assert (ROOT / "snapshot_midnight.py").exists()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Task Scheduler" in readme and "snapshot_midnight.py" in readme

"""Follow-up checks after PR #3 approval."""
import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news as newsmod  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}
WHY = "set server_dst_rule (eu or ny_plus_7) before trading this week"


class Sess:
    def __init__(self, acct):
        self.acct, self.mode, self.algo_on, self.error = acct, "demo", True, ""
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
        return {
            "balance": Decimal("10000"), "equity": Decimal("10000"),
            "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
            "starting_balance": Decimal("10000"), "peak_equity": Decimal("10000"),
            "realized_loss_today": Decimal(0), "open_stop_risk": Decimal(0),
            "open_risk_by_symbol": {}, "days_since_closed_trade": 1,
        }


def scan(tmp_path, asof):
    row = {"symbol": "EURUSD", "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": 1.125, "zone_low": 1.1235, "zone_high": 1.1265, "candle": "2H hammer",
           "ref_price": 1.126, "flags": [], "calendar": {}, "impulse": {"A": 1.1000, "B": 1.1500}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": asof, "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "scan", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def ny(text):
    return pd.Timestamp(text, tz="America/New_York").tz_convert("UTC")


def test_ticket_started_before_transition_is_blocked_at_confirmation(tmp_path):
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["server_dst_rule"] = "unconfirmed"
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    clock = {"now": ny("2026-03-07 12:00")}
    answers = iter(["y", "", "test reason", "1", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"])

    def ask(question):
        if "Who places it" in question:
            clock["now"] = ny("2026-03-08 12:00")
        return next(answers, "")

    said = []
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(ask, said.append),
                   session_factory=lambda a: Sess(a),
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-03-07", tz="UTC")))
    gate.now = lambda: clock["now"]
    gate.run(scan(tmp_path, "2026-03-07 17:00"))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"
    assert any(WHY in s for s in said)
    assert tg.load_halt(tmp_path, "fundingpips") is None


def test_mt5_session_reads_the_gate_config():
    cfg = {"risk": {"server_dst_rule": "eu"}}
    sess = tg.Mt5Session(tg.Account("fundingpips", "FundingPips", "mt5"), cfg)
    assert sess.dst_rule == "eu"
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "Mt5Session(acct, self.cfg)" in src


def test_blank_equity_still_runs_the_mismatch_block(tmp_path):
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["server_dst_rule"] = "unconfirmed"
    acct = tg.Account("fundingpips", "FundingPips", "manual", risk_profile="fundingpips",
                      value_per_point={"EURUSD": "100000"})
    answers = iter(["y", "", "test reason", "1", ""])  # blank equity
    said = []
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(answers, ""), said.append),
                   session_factory=lambda a: None,
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-03-16", tz="UTC")))
    gate.now = lambda: ny("2026-03-16 12:00")
    gate.run(scan(tmp_path, "2026-03-16 16:00"))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"
    assert any(WHY in s for s in said)


def test_either_clock_union_is_removed():
    gate = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    limits = (ROOT / "risk_limits.py").read_text(encoding="utf-8")
    assert "deal_counts_as_today" not in gate and "deal_counts_as_today" not in limits
    assert '("ny_close", "ny_plus_7"), (2, "eu")' not in gate

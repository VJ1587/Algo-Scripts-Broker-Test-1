"""Last-round check: unconfirmed mismatch weeks block new trades."""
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


def healthy(**over):
    snap = {
        "balance": Decimal("10000"), "equity": Decimal("10010"),
        "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
        "starting_balance": Decimal("10000"), "peak_equity": Decimal("10200"),
        "realized_loss_today": Decimal(0), "open_stop_risk": Decimal("200"),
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


def scan(tmp_path, asof):
    row = {"symbol": "EURUSD", "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": 1.125, "zone_low": 1.1235, "zone_high": 1.1265, "candle": "2H hammer",
           "ref_price": 1.126, "flags": [], "calendar": {}, "impulse": {"A": 1.1000, "B": 1.1500}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": asof, "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "20260316T2135Z", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def run(tmp_path, when, rule, snap=None):
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["server_dst_rule"] = rule
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    said = []
    it = iter(["y", "", "test reason", "1", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"])
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), said.append),
                   session_factory=lambda a: Sess(a, snap or healthy()),
                   news_loader=lambda: newsmod.parse_events([{
                       "title": "Quiet", "country": "JPY", "date": "2026-03-16T01:00:00+00:00", "impact": "Low",
                   }], pd.Timestamp("2026-03-16", tz="UTC")))
    now = pd.Timestamp(when, tz="America/New_York").tz_convert("UTC")
    gate.now = lambda: now
    gate.run(scan(tmp_path, now.strftime("%Y-%m-%d %H:%M")))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    return log.iloc[-1]["decision"], said


def test_unconfirmed_mismatch_week_blocks_the_1730_repro(tmp_path):
    # NY+7 server, +$200 close at 16:30 NY, carried -$200 at the 17:00 rollover.
    # True base 10200, floor 10149. Equity 10010 at 17:30 NY must not be approved.
    decision, said = run(tmp_path, "2026-03-16 17:30", "unconfirmed")
    assert decision == "blocked"
    assert any(WHY in s for s in said)
    assert tg.load_halt(tmp_path, "fundingpips") is None


def test_normal_week_still_approves_when_rule_is_unconfirmed(tmp_path):
    decision, said = run(tmp_path, "2026-01-15 12:00", "unconfirmed",
                         snap=healthy(equity=Decimal("10000"), open_stop_risk=Decimal(0)))
    assert decision == "approved (manual)"
    assert not any(WHY in s for s in said)


def test_confirmed_eu_rule_is_not_blocked_by_the_mismatch_message(tmp_path):
    decision, said = run(tmp_path, "2026-03-16 17:30", "eu",
                         snap=healthy(equity=Decimal("10000"), open_stop_risk=Decimal(0),
                                      day_start_balance=Decimal("10000"), day_start_equity=Decimal("10000")))
    assert not any(WHY in s for s in said)
    assert decision == "approved (manual)"

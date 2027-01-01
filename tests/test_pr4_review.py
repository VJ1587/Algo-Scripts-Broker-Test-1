"""PR #4 review: one config source, and a DST check after CONFIRM."""
import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news as newsmod  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}
WHY = "set server_dst_rule (eu or ny_plus_7) before trading this week"


class Sess:
    def __init__(self, acct, mode="demo"):
        self.acct, self.mode, self.algo_on, self.error = acct, mode, True, ""
        self.mt5 = type("M", (), {"sent": []})()

    def open(self):
        return self.mode is not None

    def close(self):
        pass

    def size_spec(self, symbol):
        return tg.SizeSpec(Decimal("1000"), Decimal("0.01"), Decimal("100"), Decimal("0.01"), Decimal("0.00001"), "fake")

    def capital(self):
        return Decimal("100000"), Decimal(0), []

    def quote(self, symbol):
        return Decimal("1.1350"), Decimal("1.1351"), 1.0

    def risk_snapshot(self):
        return {
            "balance": Decimal("100000"), "equity": Decimal("100000"),
            "day_start_balance": Decimal("100000"), "day_start_equity": Decimal("100000"),
            "starting_balance": Decimal("100000"), "peak_equity": Decimal("100000"),
            "realized_loss_today": Decimal(0), "open_stop_risk": Decimal(0),
            "open_risk_by_symbol": {}, "days_since_closed_trade": 1,
        }


def ny(text):
    return pd.Timestamp(text, tz="America/New_York").tz_convert("UTC")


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


def test_snapshot_uses_the_session_config_not_the_default_file(tmp_path):
    default = sc.load_config(ROOT / "scanner_config.yaml")
    assert default["risk"]["server_dst_rule"] == "unconfirmed"
    other = json.loads(json.dumps(default))
    other["risk"]["server_dst_rule"] = "ny_plus_7"
    path = tmp_path / "ny.yaml"
    path.write_text(__import__("yaml").safe_dump(other), encoding="utf-8")
    loaded = sc.load_config(path)
    sess = tg.Mt5Session(tg.Account("fundingpips", "FundingPips", "mt5"), loaded)
    assert sess.dst_rule == "ny_plus_7"
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    snap = src.split("def risk_snapshot")[1].split("def quote")[0]
    assert "self.dst_rule" in snap
    assert "scanner_config.yaml" not in snap


CASES = [
    ("connected", "2026-03-07 12:00", "2026-03-08 12:00"),
    ("manual", "2026-03-07 12:00", "2026-03-08 12:00"),
    ("disconnected", "2026-03-07 12:00", "2026-03-08 12:00"),
    ("connected", "2026-10-24 12:00", "2026-10-25 12:00"),
    ("manual", "2026-10-24 12:00", "2026-10-25 12:00"),
    ("disconnected", "2026-10-24 12:00", "2026-10-25 12:00"),
]


@pytest.mark.parametrize("kind,before,after", CASES)
def test_transition_while_confirm_is_open_blocks(tmp_path, kind, before, after):
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["server_dst_rule"] = "unconfirmed"
    cfg["risk"]["accounts"]["f"] = {"account_size": 100000, "account_size_confirmed": True}
    cfg["risk"]["accounts"]["fundingpips"]["account_size"] = 100000
    if kind == "manual":
        acct = tg.Account("f", "Manual", "manual", risk_profile="fundingpips",
                          value_per_point={"EURUSD": "100000"})
    else:
        acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    clock = {"now": ny(before)}
    if kind == "connected":
        answers = ["y", "", "test reason", "1", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"]
    else:
        answers = ["y", "", "test reason", "1", "100000", "0",
                   "100000", "100000", "0", "0", "none", "1",
                   "lots=0.01,0.01,0.01", "", "m", "CONFIRM"]
    it = iter(answers)

    def ask(question):
        if "CONFIRM" in question:
            clock["now"] = ny(after)
        return next(it, "")

    def factory(acct):
        if kind == "disconnected":
            sess = Sess(acct)
            sess.mode = None
            sess.open = lambda: False
            sess.error = "offline"
            return sess
        return Sess(acct)

    said = []
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(ask, said.append),
                   session_factory=factory,
                   news_loader=lambda: newsmod.parse_events([], ny(before)))
    gate.now = lambda: clock["now"]
    gate.run(scan(tmp_path, ny(before).strftime("%Y-%m-%d %H:%M")))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"
    assert any(WHY in s for s in said)
    assert tg.load_halt(tmp_path, "fundingpips") is None

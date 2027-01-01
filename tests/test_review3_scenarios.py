"""Trading Desk third-review scenarios for PR #3."""
import json
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news as newsmod  # noqa: E402
import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}


def healthy(**over):
    snap = {
        "balance": Decimal("10000"), "equity": Decimal("10000"),
        "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
        "starting_balance": Decimal("10000"), "peak_equity": Decimal("10000"),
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


def scan(tmp_path, symbol="EURUSD"):
    row = {"symbol": symbol, "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": 1.125, "zone_low": 1.1235, "zone_high": 1.1265, "candle": "2H hammer",
           "ref_price": 1.126, "flags": [], "calendar": {}, "impulse": {"A": 1.1000, "B": 1.1500}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": "2026-10-06 12:05", "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "20261006T1205Z", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def run_fp(tmp_path, snap, answers, phase=None, cfg=None):
    cfg = json.loads(json.dumps(cfg or CFG))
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


def test_carried_position_uses_stop_risk_fallback_not_a_block():
    equity = rl.day_start_equity_from_fallback(Decimal("10000"), None, Decimal("40"))
    assert equity == Decimal("10040")
    known = rl.day_start_equity_from_fallback(Decimal("10000"), Decimal("-15"), Decimal("40"))
    assert known == Decimal("9985")
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "day-start equity cannot be established" not in src


def test_master_no_hold_survives_the_post_edit_recheck(tmp_path):
    decision, said = run_fp(
        tmp_path, healthy(),
        ["y", "", "test reason", "1", "n", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"],
        phase="master",
    )
    assert decision == "approved (manual)"
    assert not any("overnight" in s for s in said)
    assert tg.load_halt(tmp_path, "fundingpips") is None


def test_news_and_hold_blocks_do_not_persist_a_halt(tmp_path):
    decision, _ = run_fp(tmp_path, healthy(), ["y", "", "test reason", "1", "y"], phase="master")
    assert decision == "blocked"
    assert tg.load_halt(tmp_path, "fundingpips") is None


def test_corrupt_halt_file_blocks_cleanly(tmp_path):
    path = tmp_path / "logs" / "risk_halts.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    decision, said = run_fp(tmp_path, healthy(), ["y", "", "test reason", "1"])
    assert decision == "blocked"
    assert any("corrupt" in s for s in said)


def test_account_outside_risk_accounts_is_blocked(tmp_path):
    acct = tg.Account("unknown_demo", "Unknown", "mt5", risk_profile="unknown_demo")
    it = iter(["y", "", "test reason", "1"])
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), lambda s: None),
                   session_factory=lambda a: Sess(a, healthy()),
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan(tmp_path))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    assert log.iloc[-1]["decision"] == "blocked"


def test_dst_mismatch_matches_zoneinfo_for_2025_through_2030():
    for year in range(2025, 2031):
        day = date(year, 1, 1)
        while day.year == year:
            noon = datetime(day.year, day.month, day.day, 12, tzinfo=ZoneInfo("America/New_York"))
            athens = noon.astimezone(ZoneInfo("Europe/Athens"))
            expected = (athens.utcoffset() - noon.utcoffset()) != timedelta(hours=7)
            assert rl.is_dst_mismatch(pd.Timestamp(noon)) is expected
            day += timedelta(days=1)
    assert rl.is_dst_mismatch(pd.Timestamp("2026-03-23 12:00", tz="America/New_York"))
    assert rl.is_dst_mismatch(pd.Timestamp("2026-11-01 00:30", tz="America/New_York"))


def test_confirmed_brokerage_daily_limit_allows_a_1_2_percent_loss():
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["accounts"]["forexcom"]["proposed_limits_confirmed"] = True
    limits = rl.load_risk_limits(cfg)
    assert limits.personal_daily_for("forexcom") == Decimal("0.04")
    assert limits.idea_pct_for("forexcom") == Decimal("0.02")
    snap = {
        "equity": Decimal("98800"), "day_start_balance": Decimal("100000"),
        "day_start_equity": Decimal("100000"), "open_stop_risk": Decimal(0),
    }
    assert rl.daily_projection_block(snap, Decimal(0), "forexcom", limits) is None
    unconfirmed = rl.load_risk_limits(CFG)
    assert unconfirmed.personal_daily_for("forexcom") == Decimal("0.01")
    assert rl.daily_projection_block(snap, Decimal(0), "forexcom", unconfirmed)


def test_manual_bucket_sees_typed_symbol_risk(tmp_path):
    acct = tg.Account("f", "Futures", "manual", value_per_point={"EURUSD": "100000"})
    answers = ["200000", "200000", "0", "40", "GBPUSD=40", "1"]
    it = iter(answers)
    said = []
    gate = tg.Gate([acct], SETTINGS, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it, ""), said.append),
                   session_factory=lambda a: None,
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    # EURUSD is outside the USD bucket; the prompt itself must be required and parsed.
    snap = gate.typed_snapshot(acct, Decimal("200000"))
    assert snap["open_risk_by_symbol"]["GBPUSD"] == Decimal("40")


def test_unconfirmed_account_size_warns_and_combined_scope_blocks(tmp_path):
    decision, said = run_fp(tmp_path, healthy(), ["y", "", "test reason", "1", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"])
    assert decision == "approved (manual)"
    assert any("unconfirmed" in s for s in said)
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["limits_scope"] = "combined"
    other = tmp_path / "combined"
    other.mkdir()
    decision, said = run_fp(other, healthy(), ["y", "", "test reason", "1"], cfg=cfg)
    assert decision == "blocked"
    assert any("not implemented" in s for s in said)

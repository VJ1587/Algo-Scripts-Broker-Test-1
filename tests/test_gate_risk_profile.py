"""End-to-end gate checks for a risk_profile account with a fake MT5 snapshot."""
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
SETTINGS = {"allow_live_algo": False, "max_scan_age_hours": 1e9, "ladder_expiry_hours": 24, "max_quote_age_seconds": 30}


def healthy_snap(**over):
    snap = {
        "balance": Decimal("10000"), "equity": Decimal("10000"),
        "day_start_balance": Decimal("10000"), "day_start_equity": Decimal("10000"),
        "starting_balance": Decimal("10000"), "peak_equity": Decimal("10000"),
        "realized_loss_today": Decimal(0), "open_stop_risk": Decimal(0),
        "open_risk_by_symbol": {}, "days_since_closed_trade": 1,
        "holds_overnight_or_weekend": False,
    }
    snap.update(over)
    return snap


class SnapSession:
    def __init__(self, acct, snap=None, fail=False):
        self.acct, self.mode, self.algo_on, self.error = acct, "demo", True, ""
        self.snap = snap or healthy_snap()
        self.fail = fail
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
        if self.fail:
            raise ValueError("terminal closed")
        return dict(self.snap)


def scan_file(tmp_path, symbol="EURUSD"):
    row = {"symbol": symbol, "direction": "long", "section": "qualified", "rank": 1, "total": 4,
           "c1": True, "c2": True, "c3": False, "c4": True, "c5": True, "c6": False,
           "zone_level": 1.125, "zone_low": 1.1235, "zone_high": 1.1265, "candle": "2H hammer",
           "ref_price": 1.126, "flags": [], "calendar": {},
           "impulse": {"A": 1.1000, "B": 1.1500}}
    p = tmp_path / "scan.json"
    p.write_text(json.dumps({"meta": {"asof_utc": "2026-10-06 12:05", "run_type": "pre NY",
                                      "config_version": "cfg-0.23.1", "stamp": "20261006T1205Z", "demo": False},
                             "rows": [row]}), encoding="utf-8")
    return p


def run(tmp_path, snap=None, fail=False, answers=None, news_df=None, phase=None, symbol="EURUSD"):
    cfg = json.loads(json.dumps(CFG))
    if phase:
        cfg["risk"]["accounts"]["fundingpips"]["phase"] = phase
    acct = tg.Account("fundingpips", "FundingPips", "mt5", allow_algo=True, risk_profile="fundingpips")
    said = []
    answers = answers or ["y", "", "test reason", "1", "lots=0.01,0.01,0.01", "", "m", "CONFIRM"]
    it = iter(answers)
    gate = tg.Gate([acct], SETTINGS, cfg, base=tmp_path,
                   prompter=tg.Prompter(lambda q: next(it), said.append),
                   session_factory=lambda a: SnapSession(a, snap, fail),
                   news_loader=lambda: news_df if news_df is not None else newsmod.parse_events([{
                       "title": "Quiet", "country": "JPY", "date": "2026-10-06T01:00:00+00:00", "impact": "Low",
                   }], pd.Timestamp("2026-10-06", tz="UTC")))
    gate.run(scan_file(tmp_path, symbol))
    log = pd.read_csv(tmp_path / "logs" / "trade_decisions.csv")
    return log.iloc[-1]["decision"], said


def test_risk_profile_account_is_not_diverted_to_blaze(tmp_path):
    decision, said = run(tmp_path)
    assert decision == "approved (manual)"
    assert not any("blaze_manual" in s for s in said)


def test_snapshot_failure_blocks(tmp_path):
    decision, _ = run(tmp_path, fail=True, answers=["y", "", "test reason", "1"])
    assert decision == "blocked"


def test_daily_projection_blocks_when_stop_risk_would_cross_floor(tmp_path):
    # Personal/halt floor is the lowest daily limit. Equity already down, open stop risk finishes the breach.
    snap = healthy_snap(equity=Decimal("9960"), open_stop_risk=Decimal("40"))
    decision, said = run(tmp_path, snap=snap, answers=["y", "", "test reason", "1"])
    assert decision == "blocked"
    assert any("daily" in s or "halt" in s for s in said)


def test_overall_five_percent_from_starting_balance_blocks(tmp_path):
    snap = healthy_snap(equity=Decimal("9400"), balance=Decimal("9400"),
                        day_start_balance=Decimal("10000"), day_start_equity=Decimal("10000"))
    decision, _ = run(tmp_path, snap=snap, answers=["y", "", "test reason", "1"])
    assert decision == "blocked"


def test_missing_inactivity_or_day_start_blocks(tmp_path):
    snap = healthy_snap()
    snap["days_since_closed_trade"] = None
    decision, _ = run(tmp_path, snap=snap, answers=["y", "", "test reason", "1"])
    assert decision == "blocked"


def test_master_news_and_empty_calendar_block(tmp_path):
    now = pd.Timestamp.now(tz="UTC")
    events = newsmod.parse_events([{
        "title": "CPI", "country": "USD", "date": now.isoformat(), "impact": "High",
    }], now)
    decision, _ = run(tmp_path, phase="master", news_df=events, answers=["y", "", "test reason", "1"])
    assert decision == "blocked"
    empty = tmp_path / "empty"
    empty.mkdir()
    decision, _ = run(empty, phase="master", news_df=newsmod.parse_events([], now),
                      answers=["y", "", "test reason", "1"])
    assert decision == "blocked"


def test_master_weekend_hold_without_swing_blocks(tmp_path):
    snap = healthy_snap(holds_overnight_or_weekend=True)
    decision, _ = run(tmp_path, snap=snap, phase="master", answers=["y", "", "test reason", "1"])
    assert decision == "blocked"


def test_bucket_suffix_counts_as_the_same_symbol():
    limits = rl.load_risk_limits(CFG)
    assert rl.bucket_name("GBPUSD.r", limits) == "usd"
    assert not rl.bucket_allows("USDJPY", Decimal("20"), {"GBPUSD.r": Decimal("40")}, Decimal("10000"), limits)


def test_one_loss_halt_off_does_not_halt_at_zero():
    limits = rl.load_risk_limits({"risk": {"day_halt_enabled": False, "day_halt_ideas": 0, "idea_risk_pct": 0.005}})
    assert not rl.day_loss_halted(Decimal("0"), Decimal("10000"), limits)


def test_idea_risk_above_ceiling_is_rejected():
    try:
        rl.load_risk_limits({"risk": {"idea_risk_pct": 0.01}})
    except ValueError as exc:
        assert "ceiling" in str(exc)
    else:
        raise AssertionError("ceiling not enforced")


def test_dst_mismatch_weeks_keep_server_midnight_at_1700_new_york():
    # 2026: US clocks change Mar 8 and Nov 1. EU clocks change Mar 29 and Oct 25.
    # During the mismatch weeks the NY+7 server still rolls at 17:00 New York.
    # UTC of that boundary follows US daylight time only: 21:00 UTC while New York is on EDT,
    # 22:00 UTC while New York is on EST. EU local time is not the boundary.
    samples = [
        ("2026-03-15 16:59", "2026-03-15 17:00"),  # US already EDT, EU still winter
        ("2026-10-28 16:59", "2026-10-28 17:00"),  # EU already winter, US still EDT
    ]
    for before, after in samples:
        b = pd.Timestamp(before, tz="America/New_York")
        a = pd.Timestamp(after, tz="America/New_York")
        assert rl.server_day_id(b) != rl.server_day_id(a)
        assert a.tz_convert("UTC").hour == 21


def test_stale_scan_is_blocked(tmp_path):
    settings = dict(SETTINGS, max_scan_age_hours=0)
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    gate = tg.Gate([acct], settings, CFG, base=tmp_path,
                   prompter=tg.Prompter(lambda q: "y", lambda s: None),
                   session_factory=lambda a: SnapSession(a),
                   news_loader=lambda: newsmod.parse_events([], pd.Timestamp("2026-10-06", tz="UTC")))
    assert gate.run(scan_file(tmp_path)) == []


def test_persisted_halt_survives_and_clears_on_command(tmp_path):
    tg.persist_halt(tmp_path, "fundingpips", "daily loss")
    assert tg.load_halt(tmp_path, "fundingpips") == "daily loss"
    tg.clear_halt(tmp_path, "fundingpips")
    assert tg.load_halt(tmp_path, "fundingpips") is None
    assert tg.main(["--clear-halt", "fundingpips"]) == 0

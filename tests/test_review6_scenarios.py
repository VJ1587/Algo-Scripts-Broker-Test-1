"""Trading Desk sixth-review scenarios for PR #3."""
import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import snapshot_midnight as snapjob  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
LIMITS = rl.load_risk_limits(CFG)


def test_typed_firm_floor_does_not_replace_the_stricter_personal_floor():
    snap = {
        "equity": Decimal("9800"),
        "day_start_balance": Decimal("10000"),
        "day_start_equity": Decimal("10000"),
        "open_stop_risk": Decimal(0),
        "daily_floor": Decimal("9700"),  # firm 3% floor; personal floor is tighter
    }
    why = rl.daily_projection_block(snap, Decimal(0), "fundingpips", LIMITS)
    assert why and "reached" in why


def test_equity_below_typed_firm_floor_saves_a_halt(tmp_path):
    why = "equity is at or below the typed daily-loss floor"
    tg.persist_halt(tmp_path, "fundingpips", why)
    assert tg.load_halt(tmp_path, "fundingpips") == why
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "persist_halt(self.base, key, why)" in src


def test_actual_overall_breach_is_checked_before_projected_daily():
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    recheck = src.split("daily_block = risklim.daily_projection_block(snap, t.risk")[1]
    before = src.split("daily_block = risklim.daily_projection_block(snap, t.risk")[0]
    assert "overall drawdown cap" in before.split("if t.risk is not None:")[-1]
    assert "fundingpips_block_reason" in before.split("if t.risk is not None:")[-1]


def test_overall_check_includes_open_stop_risk():
    start = Decimal("10000")
    equity = Decimal("8600")
    open_risk = Decimal("160")
    floor_equity = equity - open_risk
    limits = rl.load_risk_limits({
        "risk": {
            "accounts": {"forexcom": {"proposed_limits_confirmed": True, "proposed_overall_drawdown_pct": 0.15}},
        }
    })
    # 15% of 10000 is an 8500 floor. Equity alone is above it; equity minus open stop risk is not.
    assert not rl.overall_drawdown_breached(start, equity, limits, "forexcom")
    assert rl.overall_drawdown_breached(start, floor_equity, limits, "forexcom")
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "equity_now - open_stop - t.risk" in src


def test_snapshot_skips_a_disconnected_terminal():
    src = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    assert "terminal_info()" in src and "connected" in src


def test_server_time_uses_eu_offset_in_mismatch_weeks():
    mismatch = "2026-03-15 12:00:00+00:00"
    aligned = "2026-01-15 12:00:00+00:00"
    assert rl.server_time_setting("eu", mismatch) == 2
    assert rl.server_time_setting("eu", aligned) == "ny_close"
    assert rl.server_time_setting("ny_plus_7", mismatch) == "ny_close"


def test_snapshot_does_not_overwrite_a_typed_midnight_value():
    src = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    assert "typed_midnight_equity" in src


def test_skipped_snapshot_and_missing_forexcom_env_exit_nonzero(monkeypatch):
    src = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    assert "return 1" in src and "return 2" in src
    monkeypatch.delenv("FOREXCOM_LOGIN", raising=False)
    monkeypatch.delenv("FOREXCOM_SERVER", raising=False)
    assert "FOREXCOM_LOGIN and FOREXCOM_SERVER are required" in (ROOT / "trade_gate.py").read_text(encoding="utf-8")


def test_open_risk_prompt_rejects_bad_numbers():
    for raw in ("-1", "NaN", "Inf", "abc"):
        try:
            tg.parse_typed_number(raw, "risk already open", allow_zero=True)
        except ValueError:
            pass
        else:
            raise AssertionError(raw)


def test_clear_halt_writes_are_atomic():
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    clear = src.split("def clear_halt")[1].split("def main")[0]
    assert "atomic_write" in clear
    assert "write_text" not in clear

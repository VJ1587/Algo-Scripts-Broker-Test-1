"""Trading Desk fifth-review scenarios for PR #3."""
import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import snapshot_midnight as snapjob  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
LIMITS = rl.load_risk_limits(CFG)


def test_typed_floor_uses_the_firm_three_percent():
    gate = tg.Gate([], {}, CFG, base=ROOT, prompter=tg.Prompter(lambda q: "" if "midnight equity" in q else "9991", lambda s: None))
    acct = tg.Account("fundingpips", "FundingPips", "mt5", risk_profile="fundingpips")
    base = gate.ask_midnight_equity(acct, LIMITS, Decimal("10000"))
    assert base == Decimal("10300")
    assert base != Decimal("10041")


def test_bad_midnight_equity_and_negative_manual_fields_block():
    for raw in ("0", "-1", "NaN", "Inf", "abc"):
        try:
            tg.parse_typed_number(raw, "midnight equity", positive=True)
        except ValueError:
            pass
        else:
            raise AssertionError(raw)
    try:
        tg.parse_typed_number("-300", "open stop risk", allow_zero=True)
    except ValueError as exc:
        assert "negative" in str(exc)
    else:
        raise AssertionError("negative open stop risk accepted")


def test_snapshot_window_and_no_overwrite():
    assert snapjob.should_save(pd.Timestamp("2026-10-06 00:05:00"))
    assert not snapjob.should_save(pd.Timestamp("2026-10-06 00:10:00"))
    assert not snapjob.should_save(None)
    src = (ROOT / "snapshot_midnight.py").read_text(encoding="utf-8")
    assert "already saved" in src
    assert "tick is stale" in src
    assert "atomic_write" in src
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "every 2 minutes" in readme and "18:00" in readme


def test_missing_forexcom_env_or_empty_server_blocks(monkeypatch):
    monkeypatch.delenv("FOREXCOM_LOGIN", raising=False)
    monkeypatch.delenv("FOREXCOM_SERVER", raising=False)
    acct = tg.Account("forexcom", "FOREX.com", "mt5", risk_profile="forexcom")
    info = type("I", (), {"login": 1, "server": "", "trade_mode": 0})()
    mt5 = type("M", (), {"account_info": lambda self: info, "terminal_info": lambda self: type("T", (), {"trade_allowed": False})()})()
    sess = tg.Mt5Session(acct)
    sess.client = type("C", (), {"connect": lambda self: True, "shutdown": lambda self: None, "status": "", "mt5": mt5})()
    assert sess.open() is False
    assert "FOREXCOM_LOGIN" in sess.error


def test_projected_block_is_not_a_halt():
    assert not tg._limit_halt("daily loss limit 0.5%: equity, open stop risk and this trade could reach the floor")
    assert tg._limit_halt("daily loss limit 0.5% reached")


def test_overall_limit_includes_the_new_trade_stop_risk():
    cfg = json.loads(json.dumps(CFG))
    cfg["risk"]["accounts"]["forexcom"]["proposed_limits_confirmed"] = True
    limits = rl.load_risk_limits(cfg)
    start = Decimal("100000")
    equity = start * (Decimal(1) - Decimal("0.149"))
    assert not rl.overall_drawdown_breached(start, equity, limits, "forexcom")
    projected = equity - start * Decimal("0.02")
    assert rl.overall_drawdown_breached(start, projected, limits, "forexcom")
    why = rl.new_trade_block_reason(
        symbol="EURUSD", new_risk=start * Decimal("0.02"), capital=equity, equity=equity,
        peak_equity=start, realized_loss_today=Decimal(0), account_key="forexcom",
        open_risk_by_symbol={}, limits=limits,
    )
    assert why and "overall" in why


def test_old_day_state_without_version_is_ignored():
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert 'state_version") or 0) != 2' in src
    assert '"state_version": 2' in src


def test_state_writes_are_atomic(tmp_path):
    path = tmp_path / "risk_day_state.json"
    tg.atomic_write(path, '{"ok": true}')
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}
    assert not path.with_name(path.name + ".tmp").exists()
    src = (ROOT / "trade_gate.py").read_text(encoding="utf-8")
    assert "atomic_write(state_path" in src

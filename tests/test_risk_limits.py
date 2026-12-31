"""Owner risk defaults and every halt / cap / bucket rule."""
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import broker_v11_algo as bv  # noqa: E402
import risk_limits as rl  # noqa: E402
import scanner as sc  # noqa: E402
import trade_gate as tg  # noqa: E402

CFG = sc.load_config(ROOT / "scanner_config.yaml")
LIMITS = rl.load_risk_limits(CFG)


def test_default_per_trade_risk_is_half_percent_and_adjustable():
    assert LIMITS.idea_risk_pct == Decimal("0.005")
    assert tg.OWNER_RISK.idea_risk_pct == Decimal("0.005")
    assert bv.StrategyConfig().idea_risk_pct == Decimal("0.005")
    custom = rl.load_risk_limits({"risk": {"idea_risk_pct": 0.01}})
    assert custom.idea_risk_pct == Decimal("0.01")
    assert custom.day_halt_pct == Decimal("0.01")


def test_day_loss_halt_scales_with_configured_risk():
    capital = Decimal("100000")
    assert not rl.day_loss_halted(Decimal("499"), capital, LIMITS)
    assert rl.day_loss_halted(Decimal("500"), capital, LIMITS)  # 0.5% of 100k
    wider = rl.load_risk_limits({"risk": {"idea_risk_pct": 0.01}})
    assert not rl.day_loss_halted(Decimal("500"), capital, wider)
    assert rl.day_loss_halted(Decimal("1000"), capital, wider)


def test_trade_prime_and_fundingpips_daily_caps_use_config_keys():
    capital_tp = Decimal("100000")
    capital_fp = Decimal("10000")
    assert LIMITS.daily_cap_pct("trade_prime") == Decimal("0.02")
    assert LIMITS.daily_cap_pct("fundingpips") == Decimal("0.03")
    assert rl.daily_cap_breached(Decimal("2000"), capital_tp, "trade_prime", LIMITS)
    assert not rl.daily_cap_breached(Decimal("1999"), capital_tp, "trade_prime", LIMITS)
    assert rl.daily_cap_breached(Decimal("300"), capital_fp, "fundingpips", LIMITS)
    assert not rl.daily_cap_breached(Decimal("299"), capital_fp, "fundingpips", LIMITS)
    # Login numbers are not account keys.
    assert LIMITS.daily_cap_pct("12345678") is None
    acct = tg.Account("trade_prime", "Trade Prime", "mt5", login=999001, risk_profile="trade_prime")
    assert rl.account_key_of(acct) == "trade_prime"


def test_overall_drawdown_cap_is_five_percent_on_both_accounts():
    assert LIMITS.overall_drawdown_pct == Decimal("0.05")
    assert bv.StrategyConfig().portfolio_risk_pct == Decimal("0.05")
    assert rl.overall_drawdown_breached(Decimal("100000"), Decimal("95000"), LIMITS)
    assert not rl.overall_drawdown_breached(Decimal("100000"), Decimal("95001"), LIMITS)
    assert rl.overall_drawdown_breached(Decimal("10000"), Decimal("9500"), LIMITS)


def test_usd_bucket_shares_one_trade_of_risk():
    capital = Decimal("100000")
    open_risk = {"GBPUSD": Decimal("300")}
    assert rl.bucket_name("USDCAD", LIMITS) == "usd"
    assert rl.bucket_name("USDJPY", LIMITS) == "usd"
    assert not rl.bucket_allows("USDJPY", Decimal("250"), open_risk, capital, LIMITS)
    assert rl.bucket_allows("USDJPY", Decimal("200"), open_risk, capital, LIMITS)
    assert rl.bucket_allows("EURUSD", Decimal("500"), open_risk, capital, LIMITS)


def test_macro_bucket_includes_aliases_and_shares_one_trade_of_risk():
    capital = Decimal("100000")
    for sym in ("ES", "CL", "XAUUSD", "GC", "SPX500"):
        assert rl.bucket_name(sym, LIMITS) == "macro"
    open_risk = {"XAUUSD": Decimal("400")}
    assert not rl.bucket_allows("GC", Decimal("150"), open_risk, capital, LIMITS)
    assert rl.bucket_allows("ES", Decimal("100"), open_risk, capital, LIMITS)


def test_block_reason_covers_each_rule():
    capital = Decimal("100000")
    base = dict(symbol="EURUSD", new_risk=Decimal("100"), capital=capital, equity=capital,
                peak_equity=capital, realized_loss_today=Decimal("0"), account_key="trade_prime",
                open_risk_by_symbol={}, limits=LIMITS)
    assert rl.new_trade_block_reason(**base) is None
    assert "day-loss halt" in rl.new_trade_block_reason(**{**base, "realized_loss_today": Decimal("500")})
    # Day halt is one trade of risk (0.5%), tighter than the 2% Trade Prime daily cap.
    assert rl.daily_cap_breached(Decimal("2000"), capital, "trade_prime", LIMITS)
    assert "drawdown" in rl.new_trade_block_reason(**{**base, "equity": Decimal("94000")})
    blocked = rl.new_trade_block_reason(**{**base, "symbol": "GBPUSD", "new_risk": Decimal("200"),
                                           "open_risk_by_symbol": {"USDJPY": Decimal("400")}})
    assert blocked and "usd bucket" in blocked

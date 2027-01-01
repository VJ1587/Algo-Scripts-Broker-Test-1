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
    custom = rl.load_risk_limits({"risk": {"idea_risk_pct": 0.004}})
    assert custom.idea_risk_pct == Decimal("0.004")
    assert custom.day_halt_pct == Decimal("0.004")


def test_day_loss_halt_scales_with_configured_risk():
    capital = Decimal("100000")
    assert not rl.day_loss_halted(Decimal("499"), capital, LIMITS)
    assert rl.day_loss_halted(Decimal("500"), capital, LIMITS)  # 0.5% of 100k
    wider = rl.load_risk_limits({"risk": {"idea_risk_pct": 0.004}})
    assert not rl.day_loss_halted(Decimal("399"), capital, wider)
    assert rl.day_loss_halted(Decimal("400"), capital, wider)


def test_trade_prime_and_fundingpips_daily_caps_use_config_keys():
    capital_tp = Decimal("100000")
    capital_fp = Decimal("10000")
    assert LIMITS.daily_cap_pct("trade_prime") == Decimal("0.02")
    assert LIMITS.daily_cap_pct("fundingpips") == Decimal("0.03")
    # Lowest of personal 1%, firm cap, and the 0.5% one-loss halt.
    assert LIMITS.effective_daily_pct("trade_prime") == Decimal("0.005")
    assert rl.daily_cap_breached(Decimal("500"), capital_tp, "trade_prime", LIMITS)
    assert not rl.daily_cap_breached(Decimal("499"), capital_tp, "trade_prime", LIMITS)
    assert rl.daily_cap_breached(Decimal("50"), capital_fp, "fundingpips", LIMITS)
    assert not rl.daily_cap_breached(Decimal("49"), capital_fp, "fundingpips", LIMITS)
    # Login numbers are not account keys.
    assert LIMITS.daily_cap_pct("12345678") is None
    acct = tg.Account("trade_prime", "Trade Prime", "mt5", login=999001, risk_profile="trade_prime")
    assert rl.account_key_of(acct) == "trade_prime"


def test_overall_drawdown_cap_is_five_percent_on_both_accounts():
    assert LIMITS.overall_drawdown_pct == Decimal("0.05")
    assert bv.StrategyConfig().portfolio_risk_pct == Decimal("0.05")
    assert rl.overall_drawdown_breached(Decimal("100000"), Decimal("95000"), LIMITS, "trade_prime")
    assert not rl.overall_drawdown_breached(Decimal("100000"), Decimal("95001"), LIMITS, "trade_prime")
    assert rl.overall_drawdown_breached(Decimal("0"), Decimal("9500"), LIMITS, "trade_prime")
    assert LIMITS.overall_pct_for("trade_prime") == Decimal("0.05")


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


def test_fundingpips_config_matches_official_rules_and_vi_buffer():
    rules = rl.fundingpips_rules(LIMITS)
    assert rules["max_loss_pct"] == 0.06
    assert rules["daily_loss_pct"] == 0.03
    assert rules["daily_loss_base"] == "max_start_balance_equity"
    assert rules["daily_reset"] == "server_midnight"
    assert rules["equity_based"] is True
    assert rules["overall_drawdown_pct"] == 0.05
    assert rules["phase"] == "evaluation"
    assert LIMITS.account_rules["trade_prime"]["rules_status"] == "pending official rules"
    assert LIMITS.account_rules["trade_prime"]["daily_loss_pct"] == 0.02
    assert LIMITS.idea_risk_pct == Decimal("0.005")


def test_fundingpips_daily_floor_uses_higher_start_and_equity():
    # Official example: balance 105k, equity 107k, 3% of 107k, floor 103,790.
    assert rl.daily_loss_base(105000, 107000) == Decimal("107000")
    assert rl.fundingpips_daily_floor(105000, 107000, "0.03") == Decimal("103790.00")
    rules = rl.fundingpips_rules(LIMITS)
    rules = {**rules, "account_size": 100000}
    snap = {"balance": 105000, "equity": 103790, "day_start_balance": 105000, "day_start_equity": 107000,
            "days_since_closed_trade": 1}
    assert "daily loss" in rl.fundingpips_block_reason(rules, snap, 0)
    snap_ok = {**snap, "equity": 103791}
    assert rl.fundingpips_block_reason(rules, snap_ok, 0) is None


def test_fundingpips_blocks_when_stop_risk_plus_floating_could_breach():
    rules = {**rl.fundingpips_rules(LIMITS), "account_size": 10000}
    # Equity already includes floating loss. Daily floor is 9,700. A stop that would land on it is blocked.
    snap = {"balance": 10000, "equity": 9800, "day_start_balance": 10000, "day_start_equity": 10000,
            "days_since_closed_trade": 1}
    assert rl.fundingpips_block_reason(rules, snap, Decimal("100")) is not None
    assert rl.fundingpips_block_reason(rules, snap, Decimal("50")) is None


def test_fundingpips_static_max_and_vi_five_percent_buffer():
    rules = {**rl.fundingpips_rules(LIMITS), "account_size": 10000}
    assert rl.fundingpips_max_floor(10000, "0.06") == Decimal("9400.00")
    assert rl.fundingpips_buffer_floor(10000, "0.05") == Decimal("9500.00")
    snap = {"balance": 9500, "equity": 9500, "day_start_balance": 9500, "day_start_equity": 9500,
            "days_since_closed_trade": 1}
    assert "5% static floor" in rl.fundingpips_block_reason(rules, snap, 0)
    # Official 6% floor is 9400; vi's 5% buffer trips first.
    snap_official = {"balance": 9400, "equity": 9400, "day_start_balance": 10000, "day_start_equity": 10000,
                     "days_since_closed_trade": 1}
    assert rl.fundingpips_block_reason(rules, snap_official, 0) is not None


def test_fundingpips_inactivity_warns_at_25_and_blocks_at_30():
    rules = rl.fundingpips_rules(LIMITS)
    snap = {"balance": 10000, "equity": 10000, "day_start_balance": 10000, "day_start_equity": 10000,
            "days_since_closed_trade": 25}
    assert any("inactivity" in w for w in rl.fundingpips_warnings(rules, snap))
    assert rl.fundingpips_block_reason(rules, snap, 0) is None
    snap30 = {**snap, "days_since_closed_trade": 30}
    assert "inactivity" in rl.fundingpips_block_reason(rules, snap30, 0)


def test_fundingpips_master_news_blocks_evaluation_does_not():
    import pandas as pd
    import news as newsmod
    now = pd.Timestamp("2026-10-06 12:00", tz="UTC")
    events = newsmod.parse_events([{
        "title": "Non-Farm Employment Change", "country": "USD",
        "date": (now + pd.Timedelta(minutes=3)).isoformat(), "impact": "High",
    }], now)
    evaluation = {**rl.fundingpips_rules(LIMITS), "phase": "evaluation"}
    master = {**evaluation, "phase": "master"}
    assert rl.master_news_block(evaluation, events, ["USD"], now) is None
    assert "Master news window" in rl.master_news_block(master, events, ["USD"], now)


def test_fundingpips_master_on_demand_caps_idea_below_one_percent():
    rules = {**rl.fundingpips_rules(LIMITS), "phase": "master", "reward_cycle": "on_demand", "account_size": 10000}
    snap = {"balance": 10000, "equity": 10000, "day_start_balance": 10000, "day_start_equity": 10000,
            "days_since_closed_trade": 1, "holds_overnight_or_weekend": False}
    assert "below 1%" in rl.fundingpips_block_reason(rules, snap, Decimal("100"))
    assert rl.fundingpips_block_reason(rules, snap, Decimal("50")) is None


def test_server_midnight_reset_is_1700_new_york():
    import pandas as pd
    before = pd.Timestamp("2026-07-06 16:59", tz="America/New_York")
    after = pd.Timestamp("2026-07-06 17:00", tz="America/New_York")
    assert rl.server_day_id(before) != rl.server_day_id(after)
    winter_before = pd.Timestamp("2026-12-07 16:59", tz="America/New_York")
    winter_after = pd.Timestamp("2026-12-07 17:00", tz="America/New_York")
    assert rl.server_day_id(winter_before) != rl.server_day_id(winter_after)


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

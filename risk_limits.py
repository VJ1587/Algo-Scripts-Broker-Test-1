"""Owner risk limits shared by the trade gate and the broker sizer.

Per-trade risk defaults to 0.5% and is read from config so it stays adjustable.
The day-loss halt is one configured trade of risk, not a hard-coded percent.
USD and macro buckets each share one per-trade risk unit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterable, Mapping, Optional

DEFAULT_IDEA_RISK_PCT = Decimal("0.005")
DEFAULT_OVERALL_DD_PCT = Decimal("0.05")
DEFAULT_DAY_HALT_IDEAS = Decimal("1")

USD_BUCKET = ("GBPUSD", "USDCAD", "USDJPY")
MACRO_BUCKET = ("ES", "CL", "XAUUSD", "GC", "SPX500")

# Config keys only. Never match accounts by login number.
DEFAULT_ACCOUNT_DAILY_CAPS = {
    "trade_prime": Decimal("0.02"),
    "fundingpips": Decimal("0.03"),
}


def D(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


@dataclass(frozen=True)
class RiskLimits:
    idea_risk_pct: Decimal = DEFAULT_IDEA_RISK_PCT
    overall_drawdown_pct: Decimal = DEFAULT_OVERALL_DD_PCT
    day_halt_ideas: Decimal = DEFAULT_DAY_HALT_IDEAS
    account_daily_caps: dict = field(default_factory=lambda: dict(DEFAULT_ACCOUNT_DAILY_CAPS))
    account_rules: dict = field(default_factory=dict)
    usd_bucket: tuple = USD_BUCKET
    macro_bucket: tuple = MACRO_BUCKET

    @property
    def day_halt_pct(self) -> Decimal:
        return self.idea_risk_pct * self.day_halt_ideas

    def trade_risk_amount(self, capital: Decimal) -> Decimal:
        return D(capital) * self.idea_risk_pct

    def daily_cap_pct(self, account_key: str) -> Optional[Decimal]:
        if not account_key:
            return None
        return self.account_daily_caps.get(str(account_key))


def load_risk_limits(cfg: Optional[Mapping] = None) -> RiskLimits:
    raw = dict((cfg or {}).get("risk") or {})
    caps = dict(DEFAULT_ACCOUNT_DAILY_CAPS)
    rules = {}
    for key, spec in (raw.get("accounts") or {}).items():
        if isinstance(spec, Mapping):
            rules[str(key)] = dict(spec)
            if "daily_loss_pct" in spec:
                caps[str(key)] = D(spec["daily_loss_pct"])
        else:
            caps[str(key)] = D(spec)
    buckets = raw.get("buckets") or {}
    return RiskLimits(
        idea_risk_pct=D(raw.get("idea_risk_pct", DEFAULT_IDEA_RISK_PCT)),
        overall_drawdown_pct=D(raw.get("overall_drawdown_pct", DEFAULT_OVERALL_DD_PCT)),
        day_halt_ideas=D(raw.get("day_halt_ideas", DEFAULT_DAY_HALT_IDEAS)),
        account_daily_caps=caps,
        account_rules=rules,
        usd_bucket=tuple(buckets.get("usd") or USD_BUCKET),
        macro_bucket=tuple(buckets.get("macro") or MACRO_BUCKET),
    )


def bucket_name(symbol: str, limits: RiskLimits) -> Optional[str]:
    sym = (symbol or "").upper()
    if sym in {s.upper() for s in limits.usd_bucket}:
        return "usd"
    if sym in {s.upper() for s in limits.macro_bucket}:
        return "macro"
    return None


def bucket_open_risk(symbol: str, open_risk_by_symbol: Mapping[str, Decimal], limits: RiskLimits) -> Decimal:
    name = bucket_name(symbol, limits)
    if name is None:
        return Decimal(0)
    members = limits.usd_bucket if name == "usd" else limits.macro_bucket
    wanted = {s.upper() for s in members}
    total = Decimal(0)
    for sym, risk in open_risk_by_symbol.items():
        if str(sym).upper() in wanted:
            total += D(risk)
    return total


def day_loss_halted(realized_loss: Decimal, capital: Decimal, limits: RiskLimits) -> bool:
    """Halt once realized loss reaches one configured trade of risk."""
    if capital <= 0:
        return True
    return D(realized_loss) >= limits.trade_risk_amount(capital) * limits.day_halt_ideas


def daily_cap_breached(realized_loss: Decimal, capital: Decimal, account_key: str, limits: RiskLimits) -> bool:
    cap = limits.daily_cap_pct(account_key)
    if cap is None or capital <= 0:
        return False
    return D(realized_loss) >= D(capital) * cap


def overall_drawdown_breached(peak_equity: Decimal, equity: Decimal, limits: RiskLimits) -> bool:
    peak = D(peak_equity)
    if peak <= 0:
        return False
    dd = (peak - D(equity)) / peak
    return dd >= limits.overall_drawdown_pct


def bucket_allows(symbol: str, new_risk: Decimal, open_risk_by_symbol: Mapping[str, Decimal],
                  capital: Decimal, limits: RiskLimits) -> bool:
    """A USD or macro bucket may not hold more than one per-trade risk unit."""
    if bucket_name(symbol, limits) is None:
        return True
    combined = bucket_open_risk(symbol, open_risk_by_symbol, limits) + D(new_risk)
    return combined <= limits.trade_risk_amount(capital)


def new_trade_block_reason(
    *,
    symbol: str,
    new_risk: Decimal,
    capital: Decimal,
    equity: Decimal,
    peak_equity: Decimal,
    realized_loss_today: Decimal,
    account_key: str,
    open_risk_by_symbol: Mapping[str, Decimal],
    limits: RiskLimits,
) -> Optional[str]:
    if day_loss_halted(realized_loss_today, capital, limits):
        pct = limits.day_halt_pct * 100
        return f"day-loss halt: realized loss reached one trade of risk ({pct:g}%)"
    if daily_cap_breached(realized_loss_today, capital, account_key, limits):
        cap = limits.daily_cap_pct(account_key) * 100
        return f"daily loss cap {cap:g}% reached for account {account_key}"
    if overall_drawdown_breached(peak_equity, equity, limits):
        return f"overall drawdown cap {limits.overall_drawdown_pct * 100:g}% reached"
    if not bucket_allows(symbol, new_risk, open_risk_by_symbol, capital, limits):
        name = bucket_name(symbol, limits)
        return f"{name} bucket already holds one trade of risk ({limits.idea_risk_pct * 100:g}%)"
    return None


def fundingpips_rules(limits: RiskLimits) -> dict:
    return dict(limits.account_rules.get("fundingpips") or {})


def server_day_id(ts) -> object:
    """MT5 server midnight. Server clock is New York + 7h, so the day rolls at 17:00 New York."""
    import pandas as pd
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    ny = t.tz_convert("America/New_York")
    return (ny + pd.Timedelta(hours=7)).date()


def daily_loss_base(day_start_balance, day_start_equity) -> Decimal:
    """FundingPips daily limit uses the higher of that day's starting balance or equity."""
    return max(D(day_start_balance), D(day_start_equity))


def fundingpips_daily_floor(day_start_balance, day_start_equity, daily_loss_pct) -> Decimal:
    base = daily_loss_base(day_start_balance, day_start_equity)
    return base - base * D(daily_loss_pct)


def fundingpips_max_floor(account_size, max_loss_pct) -> Decimal:
    size = D(account_size)
    return size - size * D(max_loss_pct)


def fundingpips_buffer_floor(account_size, overall_pct) -> Decimal:
    """vi's 5% overall buffer, measured from the static starting size."""
    size = D(account_size)
    return size - size * D(overall_pct)


def projected_equity(equity, new_risk) -> Decimal:
    return D(equity) - max(D(new_risk), Decimal(0))


def fundingpips_warnings(rules: Mapping, snap: Mapping) -> list[str]:
    warns = []
    size = D(rules.get("account_size", 0) or 0)
    equity = D(snap.get("equity", size or 0))
    balance = D(snap.get("balance", equity))
    if size <= 0:
        return warns
    day_bal = snap.get("day_start_balance", balance)
    day_eq = snap.get("day_start_equity", equity)
    daily_floor = fundingpips_daily_floor(day_bal, day_eq, rules.get("daily_loss_pct", "0.03"))
    buffer_floor = fundingpips_buffer_floor(size, rules.get("overall_drawdown_pct", "0.05"))
    daily_room = equity - daily_floor
    daily_limit = daily_loss_base(day_bal, day_eq) * D(rules.get("daily_loss_pct", "0.03"))
    if daily_limit > 0 and daily_room <= daily_limit * Decimal("0.20"):
        warns.append(f"FundingPips daily loss is close: equity {equity} , floor {daily_floor}")
    if equity - buffer_floor <= size * Decimal("0.01"):
        warns.append(f"FundingPips overall buffer is close: equity {equity}, vi floor {buffer_floor}")
    days = snap.get("days_since_closed_trade")
    warn_days = int(rules.get("inactivity_warn_days", 25))
    if days is not None and int(days) >= warn_days:
        warns.append(f"FundingPips inactivity: no fully closed trade in {int(days)} days (warn at {warn_days}, breach at {int(rules.get('inactivity_breach_days', 30))})")
    if str(rules.get("phase", "evaluation")) == "master" and not bool(rules.get("swing_addon", False)):
        warns.append("FundingPips Master without Swing add-on: overnight and weekend positions are auto-closed")
    return warns


def fundingpips_block_reason(rules: Mapping, snap: Mapping, new_risk=0) -> Optional[str]:
    """Block when stop risk plus current floating loss could touch the daily or max limit.

    vi's 5% overall buffer is checked before the official 6% static max loss.
    """
    if not rules:
        return None
    size = D(rules.get("account_size", 0) or 0)
    if size <= 0:
        return "FundingPips account_size is missing"
    equity = D(snap.get("equity", size))
    balance = D(snap.get("balance", equity))
    risk = max(D(new_risk), Decimal(0))
    day_bal = snap.get("day_start_balance", balance)
    day_eq = snap.get("day_start_equity", equity)
    daily_pct = D(rules.get("daily_loss_pct", "0.03"))
    daily_floor = fundingpips_daily_floor(day_bal, day_eq, daily_pct)
    # Touching the floor is a breach, so equality blocks.
    if equity <= daily_floor or projected_equity(equity, risk) <= daily_floor:
        return "FundingPips daily loss limit: equity including floating loss and this stop could reach the 3% floor"
    buffer = D(rules.get("overall_drawdown_pct", "0.05"))
    buffer_floor = fundingpips_buffer_floor(size, buffer)
    if min(equity, balance) <= buffer_floor or projected_equity(min(equity, balance), risk) <= buffer_floor:
        return "vi overall buffer: equity or balance could reach the 5% static floor"
    official_floor = fundingpips_max_floor(size, rules.get("max_loss_pct", "0.06"))
    if min(equity, balance) <= official_floor or projected_equity(min(equity, balance), risk) <= official_floor:
        return "FundingPips max loss: equity or balance could reach the static 6% floor"
    days = snap.get("days_since_closed_trade")
    breach_days = int(rules.get("inactivity_breach_days", 30))
    if days is not None and int(days) >= breach_days:
        return f"FundingPips inactivity: no fully closed trade in {int(days)} days"
    if str(rules.get("phase")) == "master" and str(rules.get("reward_cycle", "")) == "on_demand":
        cap = size * D(rules.get("master_idea_risk_pct", "0.01"))
        if risk >= cap:
            return "FundingPips Master on-demand: this trade idea's risk is not below 1% of account size"
    return None


def master_news_block(rules: Mapping, events, currencies, now) -> Optional[str]:
    """Block Master entries from 5 minutes before to 5 minutes after high-impact news or speeches."""
    if str(rules.get("phase", "evaluation")) != "master":
        return None
    if events is None or getattr(events, "empty", True):
        return None
    import news as newsmod
    window = float(rules.get("master_news_window_minutes", 5))
    near = newsmod.events_near(events, list(currencies or []), now, window, impacts=("High",))
    if near.empty:
        return None
    e = near.iloc[0]
    return f"FundingPips Master news window: {e['currency']} {e['title']} within {window:.0f} min"


def account_key_of(account) -> str:
    """Identify an account by config key / id / risk_profile. Never by login."""
    for attr in ("risk_profile", "id", "account_id"):
        value = getattr(account, attr, None)
        if value:
            return str(value)
    if isinstance(account, Mapping):
        for key in ("risk_profile", "id", "account_id"):
            if account.get(key):
                return str(account[key])
    return ""

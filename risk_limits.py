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
    for key, spec in (raw.get("accounts") or {}).items():
        if isinstance(spec, Mapping):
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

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
IDEA_RISK_CEILING = Decimal("0.005")
DEFAULT_PERSONAL_DAILY_PCT = Decimal("0.01")
DEFAULT_OPEN_RISK_CAP_PCT = Decimal("0.015")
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
    personal_daily_loss_pct: Decimal = DEFAULT_PERSONAL_DAILY_PCT
    open_risk_cap_pct: Decimal = DEFAULT_OPEN_RISK_CAP_PCT
    overall_drawdown_pct: Decimal = DEFAULT_OVERALL_DD_PCT
    day_halt_enabled: bool = True
    day_halt_ideas: Decimal = DEFAULT_DAY_HALT_IDEAS
    account_daily_caps: dict = field(default_factory=lambda: dict(DEFAULT_ACCOUNT_DAILY_CAPS))
    account_rules: dict = field(default_factory=dict)
    usd_bucket: tuple = USD_BUCKET
    macro_bucket: tuple = MACRO_BUCKET
    idea_risk_ceiling_pct: Decimal = IDEA_RISK_CEILING
    limits_scope: str = "per_account"

    @property
    def day_halt_pct(self) -> Decimal:
        return self.idea_risk_pct * self.day_halt_ideas

    def _spec(self, account_key: str) -> dict:
        return dict(self.account_rules.get(str(account_key)) or {})

    def _confirmed_proposed(self, account_key: str) -> bool:
        return bool(self._spec(account_key).get("proposed_limits_confirmed", False))

    def idea_pct_for(self, account_key: str = "") -> Decimal:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_idea_risk_pct" in spec:
            return D(spec["proposed_idea_risk_pct"])
        if "idea_risk_pct" in spec:
            return D(spec["idea_risk_pct"])
        return self.idea_risk_pct

    def ceiling_for(self, account_key: str = "") -> Decimal:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_idea_risk_ceiling_pct" in spec:
            return D(spec["proposed_idea_risk_ceiling_pct"])
        if "idea_risk_ceiling_pct" in spec:
            return D(spec["idea_risk_ceiling_pct"])
        return self.idea_risk_ceiling_pct

    def personal_daily_for(self, account_key: str = "") -> Decimal:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_personal_daily_loss_pct" in spec:
            return D(spec["proposed_personal_daily_loss_pct"])
        if "personal_daily_loss_pct" in spec:
            return D(spec["personal_daily_loss_pct"])
        return self.personal_daily_loss_pct

    def day_halt_for(self, account_key: str = "") -> tuple:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_day_halt_enabled" in spec:
            enabled = bool(spec["proposed_day_halt_enabled"])
            ideas = D(spec.get("proposed_day_halt_ideas", self.day_halt_ideas))
            return enabled and ideas > 0, ideas
        enabled = self.day_halt_enabled if "day_halt_enabled" not in spec else bool(spec["day_halt_enabled"])
        ideas = self.day_halt_ideas if "day_halt_ideas" not in spec else D(spec["day_halt_ideas"])
        return enabled and ideas > 0, ideas

    def open_risk_cap_for(self, account_key: str = "") -> Decimal:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_open_risk_cap_pct" in spec:
            return D(spec["proposed_open_risk_cap_pct"])
        if "open_risk_cap_pct" in spec:
            return D(spec["open_risk_cap_pct"])
        return self.open_risk_cap_pct

    def trade_risk_amount(self, capital: Decimal, account_key: str = "") -> Decimal:
        return D(capital) * self.idea_pct_for(account_key)

    def daily_cap_pct(self, account_key: str) -> Optional[Decimal]:
        if not account_key:
            return None
        return self.account_daily_caps.get(str(account_key))

    def firm_daily_pct(self, account_key: str) -> Decimal:
        """The firm's own daily percent, not the tighter personal or one-loss halt."""
        spec = self._spec(account_key)
        if "daily_loss_pct" in spec:
            return D(spec["daily_loss_pct"])
        firm = self.daily_cap_pct(account_key)
        if firm is not None:
            return firm
        return self.personal_daily_for(account_key)

    def overall_pct_for(self, account_key: str) -> Decimal:
        spec = self._spec(account_key)
        if self._confirmed_proposed(account_key) and "proposed_overall_drawdown_pct" in spec:
            return D(spec["proposed_overall_drawdown_pct"])
        if "overall_drawdown_pct" in spec:
            return D(spec["overall_drawdown_pct"])
        return self.overall_drawdown_pct

    def effective_daily_pct(self, account_key: str) -> Optional[Decimal]:
        """Lowest of the personal daily limit, the firm daily cap, and the one-loss halt when enabled."""
        caps = [self.personal_daily_for(account_key)]
        firm = self.daily_cap_pct(account_key)
        if firm is not None:
            caps.append(firm)
        halt_on, ideas = self.day_halt_for(account_key)
        if halt_on:
            caps.append(self.idea_pct_for(account_key) * ideas)
        return min(caps)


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
    idea = D(raw.get("idea_risk_pct", DEFAULT_IDEA_RISK_PCT))
    ceiling = D(raw.get("idea_risk_ceiling_pct", IDEA_RISK_CEILING))
    if idea > ceiling:
        raise ValueError(f"idea_risk_pct {idea} is above the hard ceiling {ceiling}")
    for key, spec in rules.items():
        acct_idea = D(spec["idea_risk_pct"]) if "idea_risk_pct" in spec else idea
        acct_ceil = D(spec["idea_risk_ceiling_pct"]) if "idea_risk_ceiling_pct" in spec else ceiling
        if spec.get("proposed_limits_confirmed") and "proposed_idea_risk_pct" in spec:
            acct_idea = D(spec["proposed_idea_risk_pct"])
            acct_ceil = D(spec.get("proposed_idea_risk_ceiling_pct", spec["proposed_idea_risk_pct"]))
        if acct_idea > acct_ceil:
            raise ValueError(f"{key} idea_risk_pct {acct_idea} is above the hard ceiling {acct_ceil}")
    halt_ideas = D(raw.get("day_halt_ideas", DEFAULT_DAY_HALT_IDEAS))
    halt_on = bool(raw.get("day_halt_enabled", True)) and halt_ideas > 0
    scope = str(raw.get("limits_scope", "per_account"))
    return RiskLimits(
        idea_risk_pct=idea,
        personal_daily_loss_pct=D(raw.get("personal_daily_loss_pct", DEFAULT_PERSONAL_DAILY_PCT)),
        open_risk_cap_pct=D(raw.get("open_risk_cap_pct", DEFAULT_OPEN_RISK_CAP_PCT)),
        overall_drawdown_pct=D(raw.get("overall_drawdown_pct", DEFAULT_OVERALL_DD_PCT)),
        day_halt_enabled=halt_on,
        day_halt_ideas=halt_ideas,
        account_daily_caps=caps,
        account_rules=rules,
        usd_bucket=tuple(buckets.get("usd") or USD_BUCKET),
        macro_bucket=tuple(buckets.get("macro") or MACRO_BUCKET),
        idea_risk_ceiling_pct=ceiling,
        limits_scope=scope,
    )


def normalize_symbol(symbol: str) -> str:
    """Drop broker suffixes such as GBPUSD.r or XAUUSD.a."""
    sym = (symbol or "").upper().strip()
    if "." in sym:
        sym = sym.split(".", 1)[0]
    return sym


def bucket_name(symbol: str, limits: RiskLimits) -> Optional[str]:
    sym = normalize_symbol(symbol)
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
        if normalize_symbol(sym) in wanted:
            total += D(risk)
    return total


def day_loss_halted(realized_loss: Decimal, capital: Decimal, limits: RiskLimits, account_key: str = "") -> bool:
    """Halt once realized loss reaches one configured trade of risk. Off when the switch is disabled."""
    halt_on, ideas = limits.day_halt_for(account_key)
    if not halt_on:
        return False
    if capital <= 0:
        return True
    return D(realized_loss) >= limits.trade_risk_amount(capital, account_key) * ideas


def daily_cap_breached(realized_loss: Decimal, capital: Decimal, account_key: str, limits: RiskLimits) -> bool:
    if not account_key or capital <= 0:
        return True
    cap = limits.effective_daily_pct(account_key)
    if cap is None:
        return True
    return D(realized_loss) >= D(capital) * cap


def overall_drawdown_breached(starting_balance: Decimal, equity: Decimal, limits: RiskLimits,
                              account_key: str = "") -> bool:
    """Loss from the starting balance, measured on equity. Missing reference fails closed."""
    start = D(starting_balance)
    if start <= 0:
        return True
    pct = limits.overall_pct_for(account_key) if account_key else limits.overall_drawdown_pct
    return (start - D(equity)) / start >= pct


def bucket_allows(symbol: str, new_risk: Decimal, open_risk_by_symbol: Mapping[str, Decimal],
                  capital: Decimal, limits: RiskLimits, account_key: str = "") -> bool:
    """A USD or macro bucket may not hold more than one per-trade risk unit."""
    spec = limits.account_rules.get(str(account_key)) or {}
    buckets = spec.get("buckets")
    if buckets:
        scoped = RiskLimits(
            idea_risk_pct=limits.idea_risk_pct,
            account_rules=limits.account_rules,
            usd_bucket=tuple(buckets.get("usd") or limits.usd_bucket),
            macro_bucket=tuple(buckets.get("macro") or limits.macro_bucket),
        )
    else:
        scoped = limits
    if bucket_name(symbol, scoped) is None:
        return True
    combined = bucket_open_risk(symbol, open_risk_by_symbol, scoped) + D(new_risk)
    return combined <= limits.trade_risk_amount(capital, account_key)


def daily_projection_block(snap: Mapping, new_risk, account_key: str, limits: RiskLimits) -> Optional[str]:
    """Equity already includes floating P&L. Add open stop risk and the new trade's stop risk."""
    needed = ("equity", "day_start_balance", "day_start_equity", "open_stop_risk")
    if any(snap.get(k) is None for k in needed):
        return "daily risk snapshot is incomplete"
    equity = D(snap["equity"])
    base = daily_loss_base(snap["day_start_balance"], snap["day_start_equity"])
    if base <= 0:
        return "daily loss base is missing"
    pct = limits.effective_daily_pct(account_key)
    if pct is None:
        return "unknown account key"
    personal_floor = base - base * pct
    firm_floor = D(snap["daily_floor"]) if snap.get("daily_floor") is not None else personal_floor
    floor = max(personal_floor, firm_floor)
    projected = equity - D(snap["open_stop_risk"]) - max(D(new_risk), Decimal(0))
    if equity <= floor:
        return f"daily loss limit {pct * 100:g}% reached"
    if projected <= floor:
        return f"daily loss limit {pct * 100:g}%: equity, open stop risk and this trade could reach the floor"
    return None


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
    if not account_key:
        return "unknown account key"
    if day_loss_halted(realized_loss_today, capital, limits, account_key):
        _on, ideas = limits.day_halt_for(account_key)
        pct = limits.idea_pct_for(account_key) * ideas * 100
        return f"day-loss halt: realized loss reached one trade of risk ({pct:g}%)"
    if daily_cap_breached(realized_loss_today, capital, account_key or "mt5_demo", limits):
        cap = (limits.effective_daily_pct(account_key) or limits.personal_daily_for(account_key)) * 100
        return f"daily loss cap {cap:g}% reached for account {account_key}"
    start = peak_equity  # caller passes starting balance in this argument after the review fix
    projected = D(equity) - max(D(new_risk), Decimal(0))
    if overall_drawdown_breached(start, equity, limits, account_key):
        return f"overall drawdown cap {limits.overall_pct_for(account_key) * 100:g}% reached"
    if overall_drawdown_breached(start, projected, limits, account_key):
        return f"overall drawdown cap {limits.overall_pct_for(account_key) * 100:g}%: this trade could breach the overall limit"
    if not bucket_allows(symbol, new_risk, open_risk_by_symbol, capital, limits, account_key):
        name = bucket_name(symbol, limits)
        return f"{name} bucket already holds one trade of risk ({limits.idea_pct_for(account_key) * 100:g}%)"
    return None


def fundingpips_rules(limits: RiskLimits) -> dict:
    return dict(limits.account_rules.get("fundingpips") or {})


def unconfirmed_mismatch(rule: str, now) -> bool:
    """Unconfirmed DST rule during a US/EU mismatch week. Do not trust either clock."""
    return str(rule or "").lower() == "unconfirmed" and is_dst_mismatch(now)


def server_time_setting(rule: str, now) -> object:
    """MT5 conversion rule. EU servers sit at UTC+2 during the US/EU mismatch weeks."""
    if str(rule or "").lower() == "eu" and is_dst_mismatch(now):
        return 2
    return "ny_close"


def is_dst_mismatch(ts) -> bool:
    """True when America/New_York to Europe/Athens is not the usual 7 hours."""
    import pandas as pd
    from zoneinfo import ZoneInfo
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    ny = t.tz_convert("America/New_York").to_pydatetime()
    athens = ny.astimezone(ZoneInfo("Europe/Athens"))
    return (athens.utcoffset() - ny.utcoffset()) != pd.Timedelta(hours=7).to_pytimedelta()


def _mismatch_week(ny) -> bool:
    return is_dst_mismatch(ny)


def server_day_id(ts, dst_rule: str = "ny_plus_7", server_now=None) -> object:
    """Server day id.

    ny_plus_7: midnight is 17:00 New York.
    eu: during US/EU mismatch weeks, midnight is 18:00 New York.
    unconfirmed: outside mismatch weeks use NY+7; inside them use the later boundary.
    If MT5 server time is supplied, the day is the server clock's calendar date.
    """
    import pandas as pd
    if server_now is not None:
        s = pd.Timestamp(server_now)
        if s.tzinfo is not None:
            s = s.tz_convert("UTC").tz_localize(None)
        return s.date()
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    ny = t.tz_convert("America/New_York")
    ny_day = (ny + pd.Timedelta(hours=7)).date()
    eu_day = (ny + pd.Timedelta(hours=6)).date()  # 18:00 NY boundary during mismatch
    rule = (dst_rule or "unconfirmed").lower()
    if rule == "eu" and _mismatch_week(ny):
        return eu_day
    if rule == "unconfirmed" and _mismatch_week(ny):
        # Later boundary: the server day that has already started under NY+7 may not have
        # started under EU time. Use the earlier calendar id so the day does not roll early.
        return min(ny_day, eu_day)
    return ny_day


def day_start_equity_from_fallback(day_start_balance, midnight_open_profit=None, carried_stop_risk=0) -> Decimal:
    """Midnight equity. Unknown open profit uses carried stop risk. Never max(balance, current equity)."""
    if midnight_open_profit is not None:
        return D(day_start_balance) + D(midnight_open_profit)
    return D(day_start_balance) + D(carried_stop_risk)


def clocks_for_rule(dst_rule: str, now) -> tuple:
    """Clocks to consult. Unconfirmed mismatch weeks use both NY+7 and EU."""
    if unconfirmed_mismatch(dst_rule, now):
        return ("ny_plus_7", "eu")
    return (dst_rule or "ny_plus_7",)


def deal_counts_as_today(ts, now, dst_rule: str) -> bool:
    """True if the deal falls on today's server day under any clock required by the rule."""
    for rule in clocks_for_rule(dst_rule, now):
        if str(server_day_id(ts, dst_rule=rule)) == str(server_day_id(now, dst_rule=rule)):
            return True
    return False


def day_start_balance_from_history(balance, deals_since_midnight) -> Decimal:
    """Current balance minus net deal results since server midnight."""
    net = Decimal(0)
    for d in deals_since_midnight:
        net += D(d.get("profit", 0)) + D(d.get("commission", 0)) + D(d.get("swap", 0)) + D(d.get("fee", 0))
    return D(balance) - net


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
    if snap.get("day_start_balance") is None or snap.get("day_start_equity") is None:
        return "FundingPips day-start balance or equity is missing"
    day_bal = snap.get("day_start_balance")
    day_eq = snap.get("day_start_equity")
    daily_pct = D(rules.get("daily_loss_pct", "0.03"))
    daily_floor = fundingpips_daily_floor(day_bal, day_eq, daily_pct)
    # Touching the floor is a breach, so equality blocks.
    if equity <= daily_floor:
        return "FundingPips daily loss limit reached"
    if projected_equity(equity, risk) <= daily_floor:
        return "FundingPips daily loss limit: equity including floating loss and this stop could reach the 3% floor"
    buffer = D(rules.get("overall_drawdown_pct", "0.05"))
    buffer_floor = fundingpips_buffer_floor(size, buffer)
    if min(equity, balance) <= buffer_floor:
        return "vi overall buffer reached: 5% static floor"
    if projected_equity(min(equity, balance), risk) <= buffer_floor:
        return "vi overall buffer: equity or balance could reach the 5% static floor"
    official_floor = fundingpips_max_floor(size, rules.get("max_loss_pct", "0.06"))
    if min(equity, balance) <= official_floor:
        return "FundingPips max loss reached"
    if projected_equity(min(equity, balance), risk) <= official_floor:
        return "FundingPips max loss: equity or balance could reach the static 6% floor"
    days = snap.get("days_since_closed_trade")
    if days is None:
        return "FundingPips inactivity days are missing"
    breach_days = int(rules.get("inactivity_breach_days", 30))
    if int(days) >= breach_days:
        return f"FundingPips inactivity: no fully closed trade in {int(days)} days"
    if str(rules.get("phase")) == "master" and str(rules.get("reward_cycle", "")) == "on_demand":
        cap = size * D(rules.get("master_idea_risk_pct", "0.01"))
        idea_loss = D(snap.get("idea_closed_loss", 0)) + D(snap.get("idea_floating_loss", 0)) + risk
        if idea_loss >= cap:
            return "FundingPips Master on-demand: closed plus floating loss on this idea is not below 1%"
    if str(rules.get("phase")) == "master" and not bool(rules.get("swing_addon", False)):
        # A missing hold flag is treated as a hold.
        if snap.get("holds_overnight_or_weekend", True):
            return "FundingPips Master without Swing add-on: overnight and weekend holds are blocked"
    return None


def master_news_block(rules: Mapping, events, currencies, now) -> Optional[str]:
    """Block Master entries from 5 minutes before to 5 minutes after high-impact news or speeches."""
    if str(rules.get("phase", "evaluation")) != "master":
        return None
    if events is None or getattr(events, "empty", True):
        return "FundingPips Master news calendar is empty"
    import news as newsmod
    window = float(rules.get("master_news_window_minutes", 5))
    near = newsmod.events_near(events, list(currencies or []), now, window, impacts=("High",))
    if not near.empty:
        e = near.iloc[0]
        return f"FundingPips Master news window: {e['currency']} {e['title']} within {window:.0f} min"
    # Speeches stay blocked until 5 minutes after they end. With no end time, assume 60 minutes.
    import pandas as pd
    high = newsmod.red(events, ("High",))
    for _, e in high.iterrows():
        title = str(e.get("title", "")).lower()
        if not any(word in title for word in ("speech", "speaks", "testimony", "remarks")):
            continue
        if currencies and e.get("currency") not in list(currencies):
            continue
        start = pd.Timestamp(e["event_time"])
        end = pd.Timestamp(e["end_time"]) if "end_time" in e and pd.notna(e.get("end_time")) else start + pd.Timedelta(minutes=60)
        if start - pd.Timedelta(minutes=window) <= now <= end + pd.Timedelta(minutes=window):
            return f"FundingPips Master speech window: {e['currency']} {e['title']}"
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

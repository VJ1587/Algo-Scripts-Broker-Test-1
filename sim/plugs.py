"""Causal strategy adapters: decisions at close, fills at next open."""
from dataclasses import dataclass
from typing import Callable
import numpy as np
import pandas as pd
from .costs import Costs
from .store import validate_trades


@dataclass(frozen=True)
class Order:
    direction: int
    stop_distance: float
    target_multiple: float = 2.0
    holding_bars: int = 10
    order_type: str = "market"
    limit_price: float | None = None

    def __post_init__(self):
        if self.direction not in (-1, 1) or not np.isfinite(self.stop_distance) or self.stop_distance <= 0:
            raise ValueError("Order needs direction +/-1 and positive stop distance")
        if not np.isfinite(self.target_multiple) or self.target_multiple <= 0 or self.holding_bars < 1:
            raise ValueError("Invalid target or holding period")
        if self.order_type not in ("market", "limit"):
            raise ValueError("Order type must be market or limit")
        if self.order_type == "limit" and (self.limit_price is None or self.limit_price <= 0):
            raise ValueError("Limit order needs positive limit_price")


def atr(history, lookback=14):
    previous = history.close.shift()
    tr = pd.concat([history.high - history.low, (history.high - previous).abs(),
                    (history.low - previous).abs()], axis=1).max(axis=1)
    return float(tr.tail(lookback).mean())


def replay(bars, rule: Callable, costs=Costs(), seed=42, fixed_exit=False):
    """One position per instrument. Callback sees only already available rows.

    Synthetic paths must be supplied as their own complete histories. No global
    scanner imports or terminal calls are performed by the simulator.
    """
    rng, rows = np.random.default_rng(seed), []
    for symbol, group in bars.groupby("instrument", sort=True):
        group = group.sort_values("time").reset_index(drop=True)
        # Unadjusted futures OHLC cannot be combined with adjusted close fills.
        if "asset_class" in group and (group.asset_class == "future").any():
            raise ValueError("Futures replay needs a contract/roll-aware adapter; trade-list mode is supported")
        i = 0
        while i < len(group) - 1:
            decision_time = group.iloc[i].time
            history = group.iloc[:i+1]
            history = history[history.available_at <= decision_time].copy()
            order = rule(history)
            if order is None or bool(group.iloc[i+1].get("halted", False)):
                i += 1
                continue
            start = i + 1
            entry_bar = group.iloc[start]
            entry = float(entry_bar.open)
            if order.order_type == "limit":
                if not entry_bar.low <= order.limit_price <= entry_bar.high or rng.random() < costs.missed_fill_rate:
                    i += 1
                    continue
                entry = float(order.limit_price)
            stop = entry - order.direction * order.stop_distance
            target = entry + order.direction * order.stop_distance * order.target_multiple
            end = min(start + order.holding_bars - 1, len(group)-1)
            exit_price, swap = float(group.iloc[end].close), 0.0
            for j in range(start, end+1):
                bar = group.iloc[j]
                # Recorded swap per holding night, signed in price units.
                if j > start:
                    previous_bar = group.iloc[j-1]
                    rate = previous_bar.get("swap_long" if order.direction == 1 else "swap_short", 0.0)
                    swap += float(rate) * float(previous_bar.get("swap_days", 1.0))
                if fixed_exit:
                    continue
                stop_hit = bar.low <= stop if order.direction == 1 else bar.high >= stop
                target_hit = bar.high >= target if order.direction == 1 else bar.low <= target
                if stop_hit:
                    # Stops gap adversely. A limit fill cannot precede the open.
                    exit_price = min(stop, bar.open) if order.direction == 1 else max(stop, bar.open)
                    if j == start and order.order_type == "limit":
                        exit_price = stop
                    end = j
                    break
                if target_hit:
                    exit_price, end = target, j
                    break
            spread_r = float(entry_bar.spread) / order.stop_distance
            commission_r = float(entry_bar.get("commission", 0.0)) / order.stop_distance
            swap_r = swap / order.stop_distance
            rows.append({"instrument": symbol, "entry_time": entry_bar.get("open_time", group.iloc[i].time),
                         "exit_time": group.iloc[end].time, "direction": order.direction,
                         "gross_r": order.direction * (exit_price-entry)/order.stop_distance,
                         "spread_r": spread_r * costs.spread_multiple,
                         "commission_r": commission_r + 2*spread_r*costs.slippage_spreads,
                         "swap_r": swap_r, "regime": history.iloc[-1].get("regime", "unknown") if len(history) else "unknown",
                         "order_type": order.order_type, "entry_index": start,
                         "exit_index": end, "stop_distance": order.stop_distance,
                         "target_multiple": order.target_multiple,
                         "holding_bars": order.holding_bars})
            i = end
    if not rows:
        return pd.DataFrame(columns=["instrument", "entry_time", "exit_time", "direction", "gross_r",
                                     "spread_r", "commission_r", "swap_r", "net_r", "regime", "order_type"])
    return validate_trades(pd.DataFrame(rows))


def momentum_rule(lookback=20, stop_atr=1.5, target=2.0, holding=10):
    """Example rule for engineering checks, not a BROKER strategy substitute."""
    def rule(history):
        if len(history) < max(lookback+1, 14):
            return None
        direction = int(np.sign(history.close.iloc[-1] - history.close.iloc[-lookback-1]))
        return Order(direction, atr(history)*stop_atr, target, holding) if direction else None
    return rule


def indicator_rule(signals, holding=10, stop_atr=1.5, target=2.0):
    from .store import utc
    signals = signals.copy()
    signals.time, signals.available_at = utc(signals.time), utc(signals.available_at)
    if not signals.direction.isin([-1, 0, 1]).all() or signals.duplicated(["instrument", "time"]).any():
        raise ValueError("Signals require unique instrument/time and direction -1, 0, 1")
    if (signals.available_at < signals.time).any():
        raise ValueError("Signal availability precedes signal time")
    def rule(history):
        if len(history) < 14:
            return None
        last = history.iloc[-1]
        matches = signals[(signals.instrument == last.instrument) &
                          (signals.time == last.time) & (signals.available_at <= last.time)]
        if matches.empty or not int(matches.iloc[-1].direction):
            return None
        return Order(int(matches.iloc[-1].direction), atr(history)*stop_atr, target, holding)
    return rule

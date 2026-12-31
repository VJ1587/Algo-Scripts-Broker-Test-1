"""Causal five-minute NY opening-range / VWAP strategy. Standard library only."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')


@dataclass(frozen=True)
class Config:
    atr_length: int = 14
    stop_atr: float = 1.0
    buffer_atr: float = 0.1
    quantity: float = 1.0
    point_value: float = 1.0
    fee_per_unit_side: float = 0.0

    def __post_init__(self):
        if self.atr_length < 1 or any(not math.isfinite(x) or x <= 0 for x in
                (self.stop_atr, self.quantity, self.point_value)):
            raise ValueError('ATR length, stop, quantity and point value must be positive')
        if any(not math.isfinite(x) or x < 0 for x in (self.buffer_atr, self.fee_per_unit_side)):
            raise ValueError('Buffer and fees must be nonnegative')


@dataclass(frozen=True)
class Bar:
    time: datetime  # timezone-aware BAR OPEN timestamp
    open: float
    high: float
    low: float
    close: float
    volume: float


def load_bars(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        return [Bar(datetime.fromisoformat(r['time'].replace('Z', '+00:00')),
                    *(float(r[k]) for k in ('open', 'high', 'low', 'close', 'volume')))
                for r in csv.DictReader(f)]


class Strategy:
    def __init__(self, config=Config()):
        self.c = config
        self.previous = None
        self.atr = None
        self.seed = []
        self.day = None
        self.position = None
        self.trades = []
        self.events = []
        self.last_time = None
        self.reset()

    def reset(self):
        self.pv = self.vol = 0.0
        self.vwap = None
        self.or_high = -math.inf
        self.or_low = math.inf
        self.or_count = 0
        self.direction = 0
        self.pending = None
        self.extreme = None
        self.rearm = False
        self.below = self.above = 0
        self.regime_wait = 0
        self.regime = 'neutral'

    def event(self, b, kind, **values):
        self.events.append(dict(time=b.time.isoformat(), event=kind, **values))

    def close_position(self, b, price, reason):
        p = self.position
        gross = (price - p['entry']) * p['direction'] * self.c.quantity * self.c.point_value
        self.trades.append(dict(**p, exit_time=(b.time + timedelta(minutes=5)).isoformat(),
                                exit=price, reason=reason, gross=gross,
                                net=gross - 2*self.c.fee_per_unit_side*self.c.quantity))
        self.position = None
        self.pending = None
        self.direction = 0
        self.rearm = True
        self.event(b, 'exit', reason=reason, price=price)

    def check_exit(self, b, just_entered=False):
        p = self.position
        d = p['direction']
        stop_hit = b.low <= p['stop'] if d == 1 else b.high >= p['stop']
        target_hit = b.high >= p['target'] if d == 1 else b.low <= p['target']
        # Stop-first if both hit. Entry-bar target is deliberately deferred:
        # an OHLC high/low may have occurred before the entry touch.
        if stop_hit:
            price = p['stop']
            if not just_entered:
                price = min(price, b.open) if d == 1 else max(price, b.open)
            self.close_position(b, price, 'stop')
        elif target_hit and not just_entered:
            self.close_position(b, p['target'], 'target')

    def step(self, b: Bar):
        if b.time.tzinfo is None or b.time.utcoffset() is None:
            raise ValueError('Timestamps must include timezone offsets')
        values = (b.open, b.high, b.low, b.close, b.volume)
        if any(not math.isfinite(v) for v in values) or b.volume < 0:
            raise ValueError('Nonfinite OHLCV or negative volume')
        if b.low > min(b.open, b.close) or b.high < max(b.open, b.close) or b.low > b.high:
            raise ValueError('Invalid OHLC bounds')
        if self.last_time and b.time <= self.last_time:
            raise ValueError('Bars must be strictly chronological')
        t = b.time.astimezone(NY)
        if t.second or t.microsecond or t.minute % 5:
            raise ValueError('Expected aligned five-minute bar-open timestamps')
        minute = t.hour*60+t.minute
        active = 570 <= minute < 960
        prior_atr = self.atr
        prior_close = self.previous
        tr = b.high-b.low if prior_close is None else max(b.high-b.low, abs(b.high-prior_close), abs(b.low-prior_close))
        if self.atr is None:
            self.seed.append(tr)
            if len(self.seed) == self.c.atr_length:
                self.atr = sum(self.seed)/self.c.atr_length
        else:
            self.atr = (self.atr*(self.c.atr_length-1)+tr)/self.c.atr_length
        if active:
            if self.day != t.date():
                if self.day is not None and self.session_last_minute != 955:
                    raise ValueError('Previous session missing 15:55 liquidation bar')
                if minute != 570:
                    raise ValueError('Session must begin with 09:30 Eastern bar')
                self.reset()
                self.day = t.date()
            elif self.last_time and b.time-self.last_time != timedelta(minutes=5):
                raise ValueError('Missing five-minute bars inside NY session')
            if b.volume <= 0:
                raise ValueError('Positive actual or tick volume required during session')
            self.session_last_minute = minute
            # Existing orders use levels known BEFORE this candle opened.
            if self.position:
                self.check_exit(b)
            elif self.pending and prior_atr is not None:
                d, limit, extreme = self.pending
                touched = b.low <= limit if d == 1 else b.high >= limit
                if touched:
                    entry = min(b.open, limit) if d == 1 else max(b.open, limit)
                    target = extreme-d*self.c.buffer_atr*prior_atr
                    self.pending = None
                    self.direction = 0
                    self.rearm = True
                    if d*(target-entry) > 0:
                        self.position = dict(direction=d, entry_time=b.time.isoformat(),
                                             entry=entry, atr=prior_atr,
                                             stop=entry-d*self.c.stop_atr*prior_atr, target=target)
                        self.event(b, 'entry', **self.position)
                        self.check_exit(b, just_entered=True)
                    else:
                        self.event(b, 'rejected_target')
            self.pv += (b.high+b.low+b.close)/3*b.volume
            self.vol += b.volume
            self.vwap = self.pv/self.vol
            old_below, old_above = self.below, self.above
            # Retest must be on a later bar than the third qualifying close.
            if self.regime_wait == -1 and b.high >= self.vwap and b.close < self.vwap:
                self.regime = 'sellers'
                self.regime_wait = 0
                self.event(b, 'regime', regime=self.regime)
            elif self.regime_wait == 1 and b.low <= self.vwap and b.close > self.vwap:
                self.regime = 'buyers'
                self.regime_wait = 0
                self.event(b, 'regime', regime=self.regime)
            self.below = old_below+1 if b.close < self.vwap else 0
            self.above = old_above+1 if b.close > self.vwap else 0
            if self.below == 3:
                self.regime_wait = -1
            elif self.above == 3:
                self.regime_wait = 1
            if self.regime_wait == -1 and b.close > self.vwap:
                self.regime_wait = 0
            elif self.regime_wait == 1 and b.close < self.vwap:
                self.regime_wait = 0
            if minute < 600:
                self.or_high = max(self.or_high, b.high)
                self.or_low = min(self.or_low, b.low)
                self.or_count += 1
            elif minute == 955:
                if self.position:
                    self.close_position(b, b.close, 'session_end')
                self.pending = None
                self.direction = 0
            elif not self.position and self.or_count == 6 and self.or_high > self.or_low:
                if self.rearm:
                    # Complete a return inside the OR before a NEW breakout.
                    if self.or_low <= b.close <= self.or_high:
                        self.rearm = False
                else:
                    if self.direction == 0 and prior_close is not None:
                        up = prior_close <= self.or_high and b.high > self.or_high
                        down = prior_close >= self.or_low and b.low < self.or_low
                        if up != down:
                            self.direction = 1 if up else -1
                            self.extreme = b.high if up else b.low
                            self.event(b, 'breakout', direction=self.direction)
                    d = self.direction
                    if d:
                        self.extreme = max(self.extreme, b.high) if d == 1 else min(self.extreme, b.low)
                        adverse = d*(b.close-self.vwap) < 0
                        if adverse and self.pending is None:
                            self.direction = 0
                            self.rearm = True
                            self.event(b, 'qualification_failed')
                        else:
                            width = self.or_high-self.or_low
                            extended = self.extreme >= self.or_high+width if d == 1 else self.extreme <= self.or_low-width
                            if extended and self.atr is not None:
                                if self.pending is None:
                                    self.event(b, 'qualified', direction=d)
                                self.pending = (d, self.vwap, self.extreme)
        self.previous = b.close
        self.last_time = b.time

    def snapshot(self, symbol):
        status = 'open' if self.position else 'qualified' if self.pending else 'developing' if self.direction else 'waiting'
        d = self.position['direction'] if self.position else self.direction
        return dict(symbol=symbol, direction='long' if d == 1 else 'short' if d == -1 else 'neutral',
                    status=status, time=self.last_time.isoformat() if self.last_time else None,
                    vwap=self.vwap, atr=self.atr, regime=self.regime,
                    opening_high=self.or_high if self.or_count else None,
                    opening_low=self.or_low if self.or_count else None,
                    limit=self.pending[1] if self.pending else None,
                    zone=self.pending[1] if self.pending else self.position['entry'] if self.position else None,
                    detail=f'NY VWAP ORB; regime={self.regime}; ATR={self.atr}; fixed ATR risk',
                    position=self.position)


def run(bars, config=Config(), complete=True):
    engine = Strategy(config)
    for b in bars:
        engine.step(b)
    if engine.last_time is None:
        raise ValueError('No bars supplied')
    if complete and engine.day is not None:
        if engine.session_last_minute != 955:
            raise ValueError('Backtest ends before session liquidation; use scan for partial sessions')
    return engine


def live_snapshot(engine, symbol, now=None):
    """Historical or future data must never become a fresh monitor signal."""
    result = engine.snapshot(symbol)
    now = now or datetime.now(timezone.utc)
    t = now.astimezone(NY)
    age = (now-(engine.last_time+timedelta(minutes=5))).total_seconds()
    if age < 0 or age > 900 or t.weekday() >= 5 or not 570 <= t.hour*60+t.minute < 960:
        result['status'] = 'stale'
    return result


def write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, indent=2, allow_nan=False)
    # A monitor must never read half a JSON document.
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     suffix='.tmp', delete=False) as f:
        temporary = f.name
        f.write(encoded)
    try:
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['backtest', 'scan'])
    p.add_argument('--data', action='append', required=True, help='SYMBOL=path.csv; repeat to scan a universe')
    p.add_argument('--output', required=True)
    p.add_argument('--atr-length', type=int, default=14)
    p.add_argument('--stop-atr', type=float, default=1.0)
    p.add_argument('--buffer-atr', type=float, default=0.1)
    p.add_argument('--quantity', type=float, default=1)
    p.add_argument('--point-value', type=float, default=1)
    p.add_argument('--fee-per-unit-side', type=float, default=0)
    args = p.parse_args()
    config = Config(**{k: getattr(args, k) for k in asdict(Config())})
    results = []
    snapshots = []
    for item in args.data:
        symbol, path = item.split('=', 1)
        e = run(load_bars(path), config, complete=args.mode == 'backtest')
        snapshots.append(live_snapshot(e, symbol))
        results.append(dict(symbol=symbol, trades=e.trades, events=e.events,
                            summary=dict(trades=len(e.trades), net=sum(t['net'] for t in e.trades),
                                         wins=sum(t['net'] > 0 for t in e.trades))))
    out = snapshots if args.mode == 'scan' else dict(config=asdict(config), results=results)
    write_json(args.output, out)


if __name__ == '__main__':
    main()

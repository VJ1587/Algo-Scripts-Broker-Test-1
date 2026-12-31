"""Read-only broker history capture; deliberately not a cost-complete backtest feed."""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import pandas as pd
import yaml

MINUTES = {'M1':1, 'M5':5, 'M15':15, 'H1':60, 'H2':120, 'H4':240,
           'D1':1440, 'W1':10080}

def utc(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise ValueError('Dates must include a UTC offset')
    return stamp.tz_convert('UTC').to_pydatetime()

def normalize(rates, symbol, timeframe, point, end, clock='utc'):
    if point <= 0:
        raise ValueError('Broker point must be positive')
    frame = pd.DataFrame(rates)
    if frame.empty:
        return frame
    frame = frame.drop_duplicates('time').sort_values('time').copy()
    frame['raw_epoch'] = frame['time']
    frame['raw_time_utc'] = pd.to_datetime(frame['time'], unit='s', utc=True)
    if clock == 'ny_close':
        naive = pd.to_datetime(frame['time'], unit='s') - pd.Timedelta(hours=7)
        frame['open_time'] = naive.dt.tz_localize('America/New_York', ambiguous='raise', nonexistent='raise').dt.tz_convert('UTC')
    elif clock == 'utc':
        frame['open_time'] = frame['raw_time_utc']
    else:
        raise ValueError('Unsupported broker clock convention')
    frame['time'] = frame['open_time'] + pd.Timedelta(minutes=MINUTES[timeframe])
    frame = frame.loc[frame['time'] <= pd.Timestamp(end)].copy()
    frame['available_at'] = frame['time']
    frame['instrument'] = symbol
    frame['spread_points'] = frame.pop('spread')
    frame['spread'] = frame['spread_points'] * point
    frame['spread_known'] = frame['spread_points'] > 0
    frame['commission_known'] = False
    frame['historical_swap_known'] = False
    frame['timeframe'] = timeframe
    return frame

def capture(api, config, output, start, end, timeframes, clock='utc'):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    symbols = list(dict.fromkeys(config['fx']['majors'] + config['fx']['crosses']))
    manifest = {'start':start.isoformat(), 'end':end.isoformat(), 'symbols':symbols,
                'timestamp_convention':clock,
                'scanner_clock_setting':config.get('mt5', {}).get('server_time'),
                'costs_complete':False, 'missing_costs':['historical commission','historical swap','slippage'],
                'spread_semantics':'bar spread in points times current symbol point; not bid/ask tick history',
                'requests':[]}
    path = output / 'manifest.json'
    def save():
        path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    terminal = config.get('mt5', {}).get('terminal_path')
    connected = api.initialize(terminal) if terminal else api.initialize()
    if not connected:
        manifest['connection_error'] = str(api.last_error())
        save()
        return manifest
    try:
        for symbol in symbols:
            broker = config.get('mt5', {}).get('symbol_map', {}).get(symbol, symbol)
            info = api.symbol_info(broker)
            for tf in timeframes:
                row = {'instrument':symbol, 'broker_symbol':broker, 'timeframe':tf}
                manifest['requests'].append(row)
                try:
                    if info is None or not api.symbol_select(broker, True):
                        raise ValueError('Symbol unavailable: ' + str(api.last_error()))
                    chunks = []
                    # Query padding includes pseudo-UTC broker epochs; filter using converted UTC.
                    cursor = start - timedelta(days=1)
                    query_end = end + timedelta(days=1)
                    while cursor < query_end:
                        stop = min(query_end, cursor + timedelta(days=3660 if tf in {'D1','W1'} else 30))
                        rates = api.copy_rates_range(broker, getattr(api, 'TIMEFRAME_'+tf), cursor, stop)
                        if rates is None:
                            raise ValueError('copy_rates_range: ' + str(api.last_error()))
                        if len(rates):
                            chunks.append(pd.DataFrame(rates))
                        cursor = stop
                    if not chunks:
                        raise ValueError('No history returned; check terminal Max bars/history availability')
                    frame = normalize(pd.concat(chunks), symbol, tf, info.point, end, clock)
                    frame = frame.loc[frame.open_time >= pd.Timestamp(start)].copy()
                    if frame.empty:
                        raise ValueError('No closed bars in requested interval')
                    invalid = ((frame.high < frame[['open','close','low']].max(axis=1)) |
                               (frame.low > frame[['open','close','high']].min(axis=1)) |
                               (frame[['open','high','low','close']] <= 0).any(axis=1))
                    if invalid.any():
                        raise ValueError(f'Invalid OHLC: {int(invalid.sum())} bars')
                    target = output / f'{symbol}_{tf}.csv'
                    frame.to_csv(target, index=False)
                    row.update(status='CAPTURED', bars=len(frame), first_open=frame.open_time.iloc[0].isoformat(),
                               last_close=frame.time.iloc[-1].isoformat(), unknown_spreads=int((~frame.spread_known).sum()),
                               point=float(info.point), digits=int(info.digits), file=target.name,
                               sha256=sha256(target.read_bytes()).hexdigest(),
                               coverage='observed bounds only; session gaps not certified')
                except Exception as exc:
                    row.update(status='MISSING', error=str(exc))
                save()
    finally:
        api.shutdown()
    return manifest

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('scanner_config.yaml'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--start', type=utc)
    parser.add_argument('--end', type=utc)
    parser.add_argument('--timeframes', nargs='+', choices=list(MINUTES), default=['M5','M15','H1','H2','H4','D1','W1'])
    parser.add_argument('--clock', choices=['utc','ny_close'], default='utc', help='Explicit broker timestamp convention; audit before selecting')
    args = parser.parse_args()
    import MetaTrader5 as mt5
    end = args.end or datetime.now(timezone.utc)
    start = args.start or end - timedelta(days=90)
    if start >= end:
        parser.error('start must precede end')
    result = capture(mt5, yaml.safe_load(args.config.read_text(encoding='utf-8-sig')), args.output, start, end, args.timeframes, args.clock)
    successes = sum(r['status']=='CAPTURED' for r in result['requests'])
    print(json.dumps({'captured':successes, 'requested':len(result['requests']), 'connection_error':result.get('connection_error'), 'manifest':str(args.output/'manifest.json')}))
    return 0 if successes == len(result['symbols'])*len(args.timeframes) else 1

if __name__ == '__main__':
    raise SystemExit(main())

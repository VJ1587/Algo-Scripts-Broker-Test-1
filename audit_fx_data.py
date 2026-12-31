"""Read-only audit of every configured FX feed; saves a bounded tick snapshot."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yaml

from scanner import Mt5Client, Mt5Source, build_universe, load_instrument_bars


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parent
    parser.add_argument('--config', type=Path, default=root / 'scanner_config.yaml')
    parser.add_argument('--output', type=Path, default=root / 'output/fx_data_audit')
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text(encoding='utf-8-sig'))
    instruments = [i for i in build_universe(cfg) if i.asset == 'fx']
    symbols = [i.symbol for i in instruments]
    if len(symbols) != 28 or len(set(symbols)) != 28:
        raise ValueError(f'Expected 28 distinct configured FX pairs, got {len(symbols)}')
    args.output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=15)
    report = {'checked_at_utc': now.isoformat(), 'tick_start_utc': start.isoformat(),
              'tick_end_utc': now.isoformat(), 'expected_pairs': 28,
              'scope': '15 minute tick snapshot and configured scanner bar windows; not complete historical tick coverage',
              'pairs': []}
    client = Mt5Client(cfg)
    try:
        if not client.connect():
            raise RuntimeError(client.status)
        api = client.mt5
        terminal = api.terminal_info()
        report['broker_connected'] = bool(terminal and terminal.connected)
        report['clock_note'] = client.clock_note
        source = Mt5Source(client, cfg)
        clock_hours = (pd.Timestamp(now).tz_convert('America/New_York').utcoffset().total_seconds()/3600 + 7
                       if client.server_time == 'ny_close' else float(client.server_time))
        broker_offset = timedelta(hours=clock_hours)
        for inst in instruments:
            row = {'symbol': inst.symbol, 'broker_symbol': client.mt5_symbol(inst.symbol), 'errors': []}
            report['pairs'].append(row)
            try:
                if not api.symbol_select(row['broker_symbol'], True):
                    raise RuntimeError(f'Symbol unavailable: {api.last_error()}')
                tick = api.symbol_info_tick(row['broker_symbol'])
                if tick is None or tick.bid <= 0 or tick.ask < tick.bid:
                    raise RuntimeError(f'Invalid or missing bid/ask: {api.last_error()}')
                tick_utc = client.ts(tick.time) + pd.Timedelta(milliseconds=tick.time_msc % 1000)
                row.update(bid=tick.bid, ask=tick.ask, raw_tick_time_msc=tick.time_msc,
                           tick_time_utc=tick_utc.isoformat(),
                           tick_age_seconds=round((pd.Timestamp.now(tz='UTC')-tick_utc).total_seconds(), 3))
                if not -5 <= row['tick_age_seconds'] <= 300:
                    row['errors'].append('Latest tick is stale or ahead of configured UTC clock')
                ticks = api.copy_ticks_range(row['broker_symbol'], start+broker_offset, now+broker_offset, api.COPY_TICKS_ALL)
                if ticks is None or not len(ticks):
                    raise RuntimeError(f'No ticks in requested 15 minutes: {api.last_error()}')
                frame = pd.DataFrame(ticks)
                frame['time_utc'] = client.to_utc(frame['time'].to_numpy()) + pd.to_timedelta(frame.time_msc.to_numpy() % 1000, unit='ms')
                frame = frame.loc[(frame.time_utc >= pd.Timestamp(start)) & (frame.time_utc <= pd.Timestamp(now))]
                if frame.empty:
                    raise RuntimeError('No ticks after conversion to requested UTC window')
                row['tick_count'] = len(frame)
                row['invalid_quote_ticks'] = int(((frame.bid <= 0) | (frame.ask < frame.bid)).sum())
                if row['invalid_quote_ticks']:
                    row['errors'].append('Tick history contains invalid quotes')
                frame.to_csv(args.output / f'{inst.symbol}_ticks.csv', index=False)
                bars, errors = load_instrument_bars(source, inst, cfg, pd.Timestamp(now), pd.Timestamp(now))
                row['errors'].extend(errors)
                row['bars'] = {tf: {'count': len(df), 'first_open': df.index[0].isoformat() if len(df) else None,
                                    'last_open': df.index[-1].isoformat() if len(df) else None}
                               for tf, df in bars.items()}
                full_daily = max(v['count'] for k, v in row['bars'].items() if 'D' in k)
                if full_daily < cfg['bars']['n_bars_daily'] - 1:
                    row['errors'].append(f'Daily history short of configured {cfg["bars"]["n_bars_daily"]}-bar pull')
            except Exception as exc:
                row['errors'].append(str(exc))
            row['status'] = 'PASS' if not row['errors'] and report['broker_connected'] else 'FAIL'
            print(json.dumps(row), flush=True)
    finally:
        client.shutdown()
        report['passed'] = sum(r.get('status') == 'PASS' for r in report['pairs'])
        (args.output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f"Passed {report['passed']}/28; report: {args.output / 'report.json'}")
    return 0 if report['passed'] == 28 else 1


if __name__ == '__main__':
    raise SystemExit(main())

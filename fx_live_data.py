"""Read-only rolling MT5 FX bar feed. Run with --loop for recurring refresh."""
import argparse
import json
import os
from pathlib import Path
import time

import pandas as pd
import yaml

MINUTES = {'M1': 1, 'M5': 5, 'M15': 15}

CFD_ALIASES = {'XAUUSD': ['XAUUSD', 'GOLD'],
               'SPX500': ['SPX500', 'US500', 'SP500', 'SPX500USD'],
               'WTI': ['WTI', 'USOIL', 'XTIUSD', 'WTICOUSD'],
               'XCUUSD': ['XCUUSD', 'COPPER', 'COPPERUSD', 'XCU']}


def discover_cfds(client, cfg):
    """Match broker CFDs conservatively; never treat imported custom history as live."""
    found, missing = {}, {}
    api = client.mt5 if client else None
    available = list(api.symbols_get() or []) if api else []
    for instrument in cfg.get('other_instruments', []):
        if instrument.get('group') != 'CFD':
            continue
        symbol = instrument['symbol']
        explicit = cfg.get('mt5', {}).get('symbol_map', {}).get(symbol)
        aliases = [explicit] if explicit else CFD_ALIASES.get(symbol, [symbol])
        matches = [s for s in available if not s.custom and s.name.upper() in [a.upper() for a in aliases]]
        if len(matches) == 1:
            found[symbol] = matches[0].name
        else:
            missing[symbol] = ('Ambiguous broker symbols; set mt5.symbol_map' if matches else
                               'No matching non-custom broker CFD; set mt5.symbol_map if broker uses another name')
    return found, missing


def atomic_write(path, content):
    # Unique temporary names also permit a scanner run alongside the feed process.
    temp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    temp.write_text(content, encoding='utf-8')
    temp.replace(path)


def capture(client, cfg, base):
    from scanner import check_bars
    options = cfg['fx_live']
    tf = options['timeframe']
    if tf not in MINUTES:
        raise ValueError('fx_live.timeframe must be M15, M5 or M1')
    output = Path(base) / options['output_dir']
    output.mkdir(parents=True, exist_ok=True)
    symbols = list(dict.fromkeys(cfg['fx']['majors'] + cfg['fx']['crosses']))
    cfd_map, unavailable = discover_cfds(client, cfg) if options.get('include_cfds', False) else ({}, {})
    symbols += [s for s in cfd_map if s not in symbols]
    report = {'checked_at_utc': pd.Timestamp.now(tz='UTC').isoformat(),
              'timeframe': tf, 'source': 'MT5', 'ready': 0, 'pairs': []}
    for symbol, reason in unavailable.items():
        report['pairs'].append({'symbol': symbol, 'group': 'CFD', 'status': 'UNAVAILABLE', 'errors': [reason]})
    for symbol in symbols:
        row = {'symbol': symbol, 'status': 'ERROR', 'errors': []}
        report['pairs'].append(row)
        try:
            if client is None or client.mt5 is None:
                raise RuntimeError('MT5 unavailable; no fallback for live FX feed')
            terminal = client.mt5.terminal_info()
            if not terminal or not terminal.connected:
                raise RuntimeError('Terminal disconnected from broker')
            broker = cfd_map.get(symbol) or client.mt5_symbol(symbol)
            frame = client.rates(broker, tf, int(options['history_bars']) + 1)
            now = pd.Timestamp.now(tz='UTC')
            closes = frame.index + pd.Timedelta(minutes=MINUTES[tf])
            frame = frame.loc[closes <= now].tail(int(options['history_bars']))
            errors = check_bars(frame, int(options['min_completed_bars']))
            if errors:
                raise ValueError('; '.join(errors))
            tick = client.mt5.symbol_info_tick(broker)
            if tick is None or tick.bid <= 0 or tick.ask < tick.bid:
                raise ValueError('Missing or invalid current bid/ask')
            tick_time = client.ts(tick.time) + pd.Timedelta(milliseconds=tick.time_msc % 1000)
            age = (now - tick_time).total_seconds()
            last_close = frame.index[-1] + pd.Timedelta(minutes=MINUTES[tf])
            stale = (age > float(options['max_quote_age_seconds']) or age < -5 or
                     (now-last_close).total_seconds() > MINUTES[tf]*60 + float(options['refresh_seconds']))
            target = output / f'{symbol}_{tf}.csv'
            saved = frame.copy()
            saved.index.name = 'time'
            saved['available_at'] = saved.index + pd.Timedelta(minutes=MINUTES[tf])
            atomic_write(target, saved.to_csv())
            row.update(status='STALE' if stale else 'READY', broker_symbol=broker,
                       bars=len(frame), first_open_utc=frame.index[0].isoformat(),
                       last_close_utc=last_close.isoformat(), bid=tick.bid, ask=tick.ask,
                       quote_time_utc=tick_time.isoformat(), quote_age_seconds=round(age, 3), file=target.name)
            if stale:
                row['errors'].append('Quote or last closed bar is stale; market may be closed')
        except Exception as exc:
            row['errors'].append(str(exc))
    report['ready'] = sum(row['status'] == 'READY' for row in report['pairs'])
    atomic_write(output / 'status.json', json.dumps(report, indent=2))
    return report


def main():
    from scanner import Mt5Client
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('scanner_config.yaml'))
    parser.add_argument('--loop', action='store_true')
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text(encoding='utf-8-sig'))
    interval = float(cfg['fx_live']['refresh_seconds'])
    if interval <= 0:
        parser.error('refresh_seconds must be positive')
    try:
        while True:
            client = Mt5Client(cfg)
            try:
                client.connect()
                result = capture(client, cfg, args.config.resolve().parent)
                print(f"{result['checked_at_utc']} {result['timeframe']}: {result['ready']}/{len(result['pairs'])} READY", flush=True)
            finally:
                client.shutdown()
            if not args.loop:
                return 0 if result['ready'] == len(result['pairs']) else 1
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    raise SystemExit(main())

# Live currency data

CFDs are included when `fx_live.include_cfds` is true. Gold, S&P 500 and WTI
use known broker aliases or explicit `mt5.symbol_map` entries. Custom imported
symbols are excluded. Unmatched CFDs appear as UNAVAILABLE in `status.json`.
Available broker CFDs also use MT5 in the higher-timeframe scanner, with its
existing TradingView fallback when broker history is insufficient. Futures stay
on TradingView. Set `mt5.symbol_map` for names with broker suffixes.

`python fx_live_data.py --loop` refreshes all configured FX pairs every 60 seconds
while MT5 is open and logged in. Run without `--loop` for one refresh.
Live scanner runs also refresh this feed when `fx_live.enabled` is true.

Settings live in `scanner_config.yaml` under `fx_live`. The default is M15,
1,500 completed bars per pair, with a minimum of 250. M5 and M1 are supported
when needed by changing `timeframe`. These are candle intervals, not individual ticks.
The unfinished candle is excluded; refreshing every minute discovers newly closed candles.

Files: `data/fx_live/<PAIR>_M15.csv`, with UTC open timestamps and `available_at`
close timestamps. `data/fx_live/status.json` records every pair's readiness,
bar count, last close, quote time, bid/ask and any errors. Check this status before
using cached CSVs: failed requests leave the previous file on disk. Closed markets
are marked STALE. No TradingView fallback is used for this feed.

The files are a rolling input for future entry checks. Existing Daily/4H/2H scoring
is unchanged; no M15 entry strategy or orders are added. This is not a historical
tick archive. The loop stops on logout/restart and can be restarted with the command
above. It reconnects on each refresh after broker connection failures.

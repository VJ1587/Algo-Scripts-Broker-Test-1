# Broker and context inputs

Capture uses the existing logged-in MT5 terminal, without account queries or orders. All configured scanner FX majors and crosses are selected for history access. No credential files are created. MetaTrader5 is an existing Windows dependency; Linux CI uses fake-terminal tests.

```powershell
python -m sim.mt5_inputs --output output/sim/mt5_fx --start 2026-07-14T00:00:00Z --end 2026-10-12T00:00:00Z --clock ny_close
python -m sim.mt5_inputs --output output/sim/mt5_daily --start 2020-01-01T00:00:00Z --end 2026-10-12T00:00:00Z --clock ny_close --timeframes D1 W1
```

Default clock is official API UTC. Our live terminal audit on October 12 found its tick epoch approximately 10,797 seconds ahead of system UTC, consistent with scanner configuration New York plus seven hours. These captures explicitly use `ny_close`; preserve raw epochs and review this choice when changing brokers. The conversion follows New York DST. Ambiguous times fail rather than guessing. Closed bar availability assumes native timeframe duration; session gaps and broker delivery latency are not certified. The manifest records actual bounds, errors, zero/unknown spreads and hashes. A requested start is not proof of complete history; MT5's Max bars and loaded history can truncate results.

The spread is the native bar spread in **points**, multiplied by symbol point size. No pip assumptions. OHLC is not historical bid/ask tick data. Current point/digits metadata is not a point-in-time contract-spec archive. Commission, swap and slippage are explicitly unknown. Files are market captures, not validated `sim.store` inputs; that loader requires complete costs.

## COT

`cot_inputs.native_context` returns native S5 leveraged-fund TFF context for seven USD majors. USDJPY/USDCHF/USDCAD reverse long/short exposure. Crosses require a separately specified normalized two-currency model; raw counts from different contracts cannot be subtracted. Other strategy report families must receive their own compatible adapters.

The release ledger corrects the 2025 shutdown using the latest December 9 CFTC announcement, and the January 2025 mourning delay. Report dates remain position dates. Documented release dates use scheduled 15:30 Eastern, retain publication-assumed flags, and cite their evidence. Other source assumptions remain unchanged, including possible holiday delays. Strict mode rejects assumed publications. Exploratory replay must explicitly opt in:

```powershell
# Use institutional_trading_system's Python environment for its native strategy dependencies.
python -m sim.cot_replay --matrix output/sim/all_strategies_20261012_frozen/matrix.json --output output/sim/cot_dated --allow-assumed-cot
```

Actual publication receipts, historical holiday dates and revision vintages are still needed for strict qualification. Seven existing frozen USD-major histories were replayed with dated context and produced no closed trades; this is not evidence of profitability.

## Individual futures and rolls

Sources: [CME DataMine](https://www.cmegroup.com/datamine.html) supplies historical exchange data; its [API](https://www.cmegroup.com/datamine/datamine-api.html) requires purchased entitlements. [Databento futures contract retrieval](https://www.databento.tech/docs/examples/futures/futures-introduction) provides individual expirations. Select exchange coverage for each product; CME coverage alone does not cover ICE Brent, coffee or cocoa. No data subscription has been purchased or fetched here.

Request M1/M5 OHLCV and preferably bid/ask for **each expiration**, with UTC open/close/availability times, exchange session/trade date, volume, contract ID, tick size/value, multiplier, currency, expiration, first notice/last trade dates, and their effective dates. Preserve source and receipt timestamps. Daily-only data cannot validate minute scalping.

Roll implementation requirements (pending data): choose next contract using prior session's observable volume or a predeclared contract-specific deadline before first notice/last trade. Store decision time, effective execution time, old/new contract, both contemporaneous execution prices and costs. Mark position P&L on actual held contracts; never treat the old/new price gap as trading profit. Roll closes one contract and opens the next, charging both legs. An adjusted indicator series must use only adjustments known at that time and remain separate from raw contract execution/P&L. Future-dependent full-history back adjustment is unsuitable for causal replay. Validate overlap and fail when either contract quote is missing.

Roll handling remains blocked until these data exist and the execution adapter is implemented and tested. [Databento continuous mapping](https://www.databento.tech/docs/examples/symbology/continuous) does not automatically back-adjust rollover gaps; a continuous ticker alone does not resolve P&L.

Equity fundamental vintages and historical option chains remain deferred until supplied.

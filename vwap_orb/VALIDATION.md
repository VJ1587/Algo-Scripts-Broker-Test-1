# Validation, 2026-10-19

## Executed

- 36 Python unit tests: passed. Opening range, wick break/extension, first
  subsequent touch, causal/frozen ATR and target, mirrored shorts, full exits,
  gaps, ambiguous bars, no stacking, fresh-break requirement, regime retest,
  Eastern DST, invalid/incomplete data, stale/future signals and atomic output.
- 3 integration tests: passed. Versioned monitor config registration, existing
  personality scanner adapter ingestion/filtering, and command-line backtest
  plus scan of a synthetic full 78-bar NY session.
- Combined result: **39 passed in 2.16 seconds**.
- MetaEditor compilation: **0 errors, 0 warnings**. Delivered `VWAP_ORB.ex5`.
  Compiler output retained in `compile.log` (UTF-16).

Command from scanner repository root:

```powershell
& '..\..\.venv\Scripts\python.exe' -m pytest tests/test_vwap_orb_integration.py vwap_orb/test_strategy.py -q -p no:cacheprovider --basetemp=vwap_orb/.test-tmp-validation
```

The first pytest integration attempt could not access the default Windows
pytest temporary directory. Retried successfully using a dedicated project
temporary folder; no trading logic change was required.

## Pending

- TradingView Pine compilation and chart Strategy Tester execution.
- MT5 real-tick Strategy Tester run, broker clock/volume validation and fills.
- Cross-platform signal and execution comparison with matched market data.
- Historical market-data returns, transaction-cost sensitivity and out-of-sample
  performance. Synthetic checks do not establish profitability.
- Automated provider export/feed scheduling. The monitor feed is registered,
  but the scan command must receive completed five-minute candles.

The code uses configurable assumptions (ATR 14, stop 1 ATR, target buffer 0.1 ATR)
and normal-session 16:00 Eastern close. Python's conservative OHLC execution is
documented in README. Existing unrelated local changes were retained. No commit,
push, terminal install, broker trading or daemon restart was performed.

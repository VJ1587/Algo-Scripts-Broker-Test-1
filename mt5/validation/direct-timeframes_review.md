# Direct intraday candles — 2026-11-06

User requested simpler timeframe loading in Daily_Combined. The combined generator now replaces hourly aggregation with direct CopyRates loading through LoadFrame: 400 completed broker H4 candles and 400 completed broker H2 candles, oldest first. Daily loading and qualification formulas remain unchanged. The seven legacy scripts and shared templates remain unchanged.

Broker candle boundaries are accepted as the intended input. Compared with UTC aggregation, this changes candle boundaries and reduces intraday history, so indicator seeds, pivots, and signals can change. 400 bars exceed the longest EMA period of 200. LoadFrame retains its missing-history failure and shift 1 exclusion of forming candles. Direct loading was chosen over retaining hourly reconstruction to meet the user's simplification request.

Validation: generator checks passed, including preserved qualification formulas and absence of H1 aggregation. MetaEditor compilation passed with 0 errors and 0 warnings; see Daily_Combined.direct-timeframes.compile.log. Runtime chart validation and strategy backtesting were not run. Compilation does not establish trading performance. Revisit if the broker cannot supply completed H2/H4 history or chart comparisons reveal mismatches. Rollback is to restore the previous generator's aggregation path and regenerate.

# Daily Combined scanner EA

Copy Daily_Combined.ex5 into the terminal data folder's MQL5/Experts directory. Refresh Navigator, select Daily_Combined in Strategy Tester, select the intended symbol, and leave InpSymbol empty. Every tick or every tick based on real ticks is recommended. Provide enough history for 1,300 D1 bars and 400 H2/H4 bars. The chart period does not change those scan timeframes.

The EA scans on the first available tick and then once per completed broker H2 candle. It uses only completed bars and retries when history is not ready. Report rows accumulate for the run in Daily_Combined_SYMBOL.csv in the tester agent's MQL5/Files folder. Each run overwrites that agent's previous report for the symbol. It never submits orders, so no trade performance statistics are expected.

Default InpNYCloseServer assumes the source New York-close server clock for daily cutoff calculations. For another broker, set InpNYCloseServer=false and provide the applicable historical InpServerUTCOffsetMinutes explicitly; automatic current offsets do not establish historical DST offsets. H2/H4 candles themselves come directly from the broker.

2026-11-06 decision: Strategy Tester rejected the former script program type. Replaced OnStart with OnInit/OnTick/OnDeinit, retained scoring formulas, and moved report lifetime to the EA run. This is a signal replay EA, not an execution strategy. Generated from build_combined_daily.py; the old Scripts source path is also updated for existing users, but install this version under Experts.

Validation: generator checks passed; MetaEditor produced 0 errors and 0 warnings (../validation/Daily_Combined.tester-ea.compile.log). Runtime Strategy Tester execution and historical signal validation were not run. Review actual tester logs and CSV before relying on results. Revert the generator change to restore one-shot script behavior if needed.

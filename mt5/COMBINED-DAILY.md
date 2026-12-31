# Combined daily MT5 prototype

`Scripts/Daily_Combined.mq5` combines the seven legacy daily methods into one
self-contained, one-shot script. `build_combined_daily.py` builds it from the
unchanged common/daily templates. Python market scanners and the seven original
MQL scripts are unchanged.

## Scope and decision

Goal: determine whether one MT5 entry point can select the existing market rules
and grade both directions. This is a packaging/dispatch experiment, not a new
strategy or a profitability claim. The simplest alternative is running the seven
scripts separately; selected approach shares their common engine and removes the
individual expected-grade filter. The original A-before-B priority and cross/A-only
rules remain. Developing observations are emitted once per side, rather than
duplicated across separate A/B reports. The CSV note includes family and grade.

Rules are legacy cfg-0.13.0 technical rules, not current Python cfg-0.16.0 parity.
News, COT, DXY and personality overlays are unavailable in this native engine.
No orders are sent. No live terminal, Python scanners or scheduled tasks are changed.

## Install and chart test

1. MT5: File > Open Data Folder. Copy `Daily_Combined.mq5` and/or its compiled
   `Daily_Combined.ex5` into `MQL5/Scripts/`.
2. If using source, open it in MetaEditor and press F7. Refresh Navigator > Scripts.
3. Drag Daily_Combined onto a chart. Leave InpSymbol empty for that chart.
4. InpFamily=AUTO recognizes common FX, gold, US500/SP500, and WTI symbols.
   Contract codes and unusual aliases require an explicit family selection.
   Unknown symbols stop instead of assuming a market. InpFXPair supports broker FX aliases.
5. Check the inherited server-time setting: default assumes Forex.com New York +7h.
   For another broker, disable InpNYCloseServer and set the actual server UTC offset.
6. Read Toolbox > Experts and `MQL5/Files/Daily_Combined_<symbol>.csv`.
   It needs 1300 closed D1 and 5000 closed H1 bars. Load history and rerun if short.
   It runs once; attaching it does not create an ongoing monitor. Algo Trading is unnecessary.

For comparison use the same symbol, inputs, history and completed-bar boundary.
Run the matching original A/B methods and combined method consecutively during
a quiet period. Compare side, grade, C1-C6, entries, stops and targets. Test one
USD FX pair, one cross, gold, S&P and oil. Empty qualified output is a valid scan,
not proof the grade paths work. A mismatch on identical inputs falsifies dispatch
equivalence and must be investigated before replacing the originals.

## Evidence and limits

- Build checks pass: all seven existing files match the shared daily template;
  grade formulas preserved verbatim; one OnStart; no order submission calls.
- MetaEditor compile evidence: `validation/Daily_Combined.compile.log`.
- Broker chart runtime and seven-method signal equivalence: NOT RUN.
- Profitability, current Python parity and automated execution: NOT established.
- Rollback: remove the new script; originals remain available.

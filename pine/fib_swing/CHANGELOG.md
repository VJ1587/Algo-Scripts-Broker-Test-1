# Fibonacci Confluence Swing/Position Setup changes

## fcs-1.1.0 — 2026-12-10

`fib_confluence_swing_fcs_1_1_0.pine`, from `fib_swing/engine.py` fcs-1.1.0 (cfg-0.23.0).

- **Change:** a signal needs the 61.8 stop at least `Min stop distance` (default 0.5) × ATR(14) of the chart timeframe from the bar close. A closer stop is noise and inflates R (TradingView AUDNZD 2H on 2026-12-10 showed entry = stop, R 250).
- **Compile status:** **not yet validated** in TradingView. The change is one `ta.atr(14)` series and the signal condition. Run the validator before loading it on a chart.
- `fib_confluence_swing_fcs_1_0_0.pine` is kept for reference.

## fcs-1.0.0 — 2026-12-09

`fib_confluence_swing_fcs_1_0_0.pine` is the owner's playbook, ported from `../../fib_swing/engine.py` (decision `Work/dev/decisions/0010`). The msema-1 swing and candle functions are copied unchanged from `../kl_fib/kl_fib_confluence_setup_v2_1_0.pine`.

- **Compile status:** compiles in TradingView (validator, 2026-12-09) with 0 errors. The 2 warnings are about inline input alignment.
- **Not yet checked:** bar-by-bar parity against the Python engine.
- **Known differences from Python:**
  - The Pine holds one open trade at a time.
  - The Daily bias is read from the last closed Daily bar.

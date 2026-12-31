# Fibonacci Confluence Swing/Position Setup (fcs-1.0.0)

The owner's swing / intraday playbook (`Work/dev/decisions/0010`). Use it for setups that have no position-trading setup yet but suit shorter holds: swing trades run days to 2 weeks. The position track on 4H / Daily legs is `../kl_fib/position.py`.

| File | What it does |
|---|---|
| `engine.py` | The playbook on 1H / 2H / 4H completed bars. Returns signals, a trade ledger (partial at TP1) and the latest state |
| `cli.py` | `python -m fib_swing --h1 <SYMBOL>_1H.csv --symbol EURUSD --output r.json [--tf 2H 1H 4H] [--partial 0.5]` |
| `../pine/fib_swing/fib_confluence_swing_fcs_1_0_0.pine` | TradingView indicator: levels, signal labels, checklist table and alerts. Compiles in TradingView |
| `../scanner.py` (cfg-0.22.0) | The daily scanner's "Fibonacci Confluence Swing/Position setups" section (display only) |
| `../kl_fib/cli.py` | The KL-Fib report adds a `swing` block, so the daily KL-Fib scan covers it too |

## Rules

| Step | Rule |
|---|---|
| Daily bias | Daily main-swing structure. Ranging means no setup |
| Leg | Swing to swing on the chart timeframe's main swings: for a long, the swing low before the latest swing high. No minimum size |
| Zone | The bar reaches the 50% or deeper. No limit: 61.8, 78.6 and beyond still count |
| Invalidation | Structure only. A close beyond A kills the leg; a close beyond B means B broke before entry; a Daily bias change pauses the leg |
| Confluences (any 3 of 5) | Fib (the 50%+ touch), key level (psych box or old swing in the 50–61.8 band), reversal candle, EMA 20/50 bounce, structure break |
| Entry | The bar close: 2H by default, 1H for prop evaluations. The close must be inside the stop and at least 0.5 × ATR(14) from it (fcs-1.1.0, cfg-0.23.0) |
| Stop | Below the 61.8, plus the scanner stop buffer (FX 3 pips) |
| TP1 | The nearer of −27% and the next major level. Take the partial (50% default) and move the stop to breakeven |
| TP2 | −61.8% for the rest |
| Structure exit | A lower high after entry (a higher low for shorts) |
| Notes | News within 24h is a warning (the scanner uses its calendar). Sessions: JPY pairs Asia, others London/NY. Preferred pairs: EURUSD, GBPUSD, XAUUSD, GBPAUD, AUDUSD |

These are research signals. The smoke check on 28 pairs is negative after costs; see decision 0010.

## Tests

`fib_swing/tests` has 9 tests. Run them from the repo root:

```
..\..\.venv\Scripts\python.exe -m pytest fib_swing/tests -q
```

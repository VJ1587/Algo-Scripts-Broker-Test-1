# KL-Fib Setup (Key Level + Fib Confluence) changes

## 2.1.0 — 2026-11-16

`kl_fib_confluence_setup_v2_1_0.pine` ports the owner's rule alignment (Swaggy rules, the same as scanner cfg-0.19.0) from `../../kl_fib/engine.py` v2.1.0. v2.0.0 is kept unchanged next to it.

- **Invalidation is on the Daily close.** A setup becomes invalid (state -1) only when a Daily candle closes beyond its 78.6%. The Daily bar must have ended after B's bar opened. Before, a 2H close did it. The Daily stacking fib now dies on a Daily close beyond its 78.6 or back beyond its B. Both read the last closed Daily bar from the existing Daily `request.security` call (no lookahead).
- **No pullback time limit.** The 60-bar (5-day) expiry (state -3) and its input are gone.
- **Wider key level boxes.** FX boxes are now ±15 pips (was 10) and S&P boxes ±20 points (was 10), matching the scanner. Gold stays at $10.
- **Any 3 confluences.** The Daily bias agreeing counts as one confluence. The closed reversal candle is no longer required. It counts when it closes in the fib zone or when its 3-bar range contains a key level box. A signal needs the 38.2 zone touched, the bias agreeing, at least 3 confluences in total, no range and a close on the right side of the stop. Grades are unchanged: B = 3, A = 4, A+ = 5+.
- **R:R caution.** When R:R to TP1 is below 1:3, the label and alert show "CAUTION R:R x.xx below 1:3". This never blocks a signal.
- **Split entry.** The signal label and alert show the R:R of limit legs at 38.2 / 50 / 61.8 (shares 1:2:3) and the blended R:R.
- **In the trade:**
  - The first Daily lower high (higher low for a short) after entry raises a yellow flag. After that, the stop is at least breakeven while price is beyond entry.
  - When the entry confluences still standing fall below 3, the trade exits at the 2H close. This is the new state 7. A confluence is lost when the Weekly no longer agrees, or when a Daily close goes through the entry key level box. The Daily structure exit (state 6) comes first.
  - There are new alerts for the yellow flag and the confluence exit.

**Not compiled in TradingView.** There is no parity run against the Python engine.

## 2.0.0 — 2026-11-08

The swing structure is now msema-1 (`../../market_structure.py`; decision `Work/dev/decisions/0004`, KL-Fib addendum).

- **Main swings drive structure.** That means the Weekly, Daily (bias + POI), 4H health and trailing stop, and the chart labels. Main swings are 4 bars each side, confirmed by a move away of max(ATR14 × 1.5, 10 ticks) and cancelled by a new extreme. A higher high after a high replaces it. They replace 3 candles each side + a 1.5 × ATR reaction.
- **Internal swings drive the impulse.** That covers the 2H entry fib, the 4H fib and the Daily big-picture fib. Internal swings are 2 bars each side, ATR × 1.0, 5 ticks. They replace raw 3-bar pivots.
- **The owner trend rule is unchanged**, apart from a 5-tick equal tolerance: highs or lows that close are "equal" and step neither way.
- **Chart labels now show EH / EL**, and a replaced swing moves its label.
- **Unchanged:** the micro swings, fibs, confluences, grading, sizing, alerts and the table.
- **New inputs** live in the "Structure levels (msema-1)" group. The old "Swing: candles each side", "Swing: min reaction" and "Impulse swing: candles each side" inputs are gone.

Swing engine parity with `market_structure.py`: 0 mismatches over 30,000 bars, via a Python transcription of the Pine code. **Not compiled in TradingView yet.** There is no P&L test.

Python engine and MT5 bridge 2.0.0 are in `../../kl_fib/` (see its README). The Python is the v1.0.0 research translation with the same two swing changes. The MQL5 is a read-only bridge, like Gold / ES, and compiles with 0 errors and 0 warnings. There are 13 tests and all pass.

## 1.0.0 — owner original (October 2026)

`kl_fib_confluence_setup_v1_0_0.pine`, unchanged.

# Changelog: scalping_system

## 2026-11-08: double 1.1, swing structure msema-1

Decision: `Work/dev/decisions/0004_msema-structure-definition.md` (structure msema-1). Previous code:
`Algo-Scripts-Broker-Test-1-v1-pre-msema-structure/` (same relative paths: `scalping_system/`,
`pine/scalping_system/`, `mt5/native/`, `scalping_system_delivery.zip`).

### What changed
- `src/scalping/market_structure.py`: new, a byte-identical copy of `Algo-Scripts-Broker-Test-1/market_structure.py`
  (sha256 `2b9447b58ca656fce0681883b98c5a7d7b7d819af2293a4326d0ac0960958aca`). The package is delivered on its own
  (zip, `pythonpath = src`), so it cannot import the parent file. Change both together.
- `strategies/double` 1.0 -> 1.1:
  - The two tops / bottoms are msema-1 swings (`find_swings` + `alternating_upto`) instead of strict 3-bar pivots.
    Level = new config `swing_level` (default `internal`: 2/2 bars, max(ATR x 1.0, 5 ticks); `main`: 4/4 bars,
    max(ATR x 1.5, 10 ticks)); both levels are in the new `structure` config block (validated; `atr_length` must stay 14).
  - Swings are computed on the setup bars of the latest bar's session only (the engine restarts each session), with
    the setup frame's own ATR14 column (`indicators.atr`) and the instrument `tick_size`.
  - Trigger: the latest setup bar must commit (or replace) a swing low (high). The 1.0 trigger was "the bar before the
    latest is a pivot". First swing: scanning back over earlier same-side swings of the session sequence. Separation
    30-120 min, gap/missing checks, tolerance, excursion, neckline, arming, confirmation, stop and targets are unchanged.
  - Predicate `two_strict_pivots` renamed `two_msema_swings`; evidence gains `swing_level` and `structure_version`.
    Reason codes are unchanged (`NO_CONFIRMED_PIVOT_PAIR` etc.) so the three-language parity columns keep their names.
- Not changed (not swing detection): base (six-bar range), trend (EMA cross), regular_ma (EMA / VWAP levels),
  far_ma (EMA extension; the stop at the setup bar's low / high is an entry-candle level, not structure).
- Pine `pine/scalping_system/build_pine.py` -> regenerated `scalp_double.pine` v1.1 (msema-1 state machine from the
  gold_es_scaling v2.9 / kl_fib v2.0 f_swings block on the setup ring, restarted per session; ring CAP 320 for double
  so a whole session fits; "Structure levels (msema-1)" inputs). The other four .pine files regenerate byte-identical.
- MQL5 `mt5/native/build_scalp/build_scalp_native.py` + `scalp_template.mq5.txt` (per-method config version token) ->
  regenerated `Scalp_double_Native.mq5` (port of `mt5/templates/daily.mql` Swings / CommitSwing / ConfDist on the
  session's setup bars, `InpSwingLevel` + level inputs). The other four .mq5 files regenerate byte-identical.
- `mt5/native/parity/cases/scalp_double.yaml`: config_version 1.1.
- Tests: `tests/strategies/test_double.py` rewritten; `tests/test_strategy_isolation.py` double fixture.

### Mapping per script
| Script | Old swing rule | New |
|---|---|---|
| double (Python, Pine, MQL5) | strict 3-bar pivot (1 bar each side, no confirmation distance) | internal msema-1 swings (config/input choice main) |
| base, trend, regular_ma, far_ma | no swing detection | no change |

### Evidence
- Tests (venv `Development/.venv`, Python 3.14, run with `PYTHONPATH=src` because the package is not installed in
  that venv): before 107 passed; after 129 passed. Without `PYTHONPATH` the 6 subprocess tests
  (`test_cli`, `test_import_one_strategy_requires_no_other_strategy`) fail before and after with
  `No module named scalping` (environment, unrelated). Legacy tests: 4 passed before and after.
- New tests: session swings equal `find_swings` + `alternating_upto` on the session slice for every prefix
  (6 seeds x 2 levels, two sessions); `pivot_pair` equals an independent restatement on every bar (8 seeds, with a
  missing bar); main level needs four right bars; config validation.
- Fixture changes: the double fixtures (test_double, test_strategy_isolation) gained one bar. With internal swings the
  second low (bar 10) needs two right bars, so it commits on bar 12 instead of being known on bar 11; the breakout
  bar moved from 11 to 12. Expected stop (98.5 / 101.5) and side are unchanged.
- Transcription check (scratch, not in the suite): literal Python transcriptions of the MQL5 `SessionSwings` /
  `PivotPair` and the Pine `f_swStep` / `f_pivotPair` (ring CAP 320) matched `pivot_pair` on 43,200 checks
  (12 random multi-session series of 900 setup bars with skipped buckets, missing bars and ties; both levels, both
  sides; 707 pairs found): 0 mismatches.
- MetaEditor (installed, `C:\Program Files\MetaTrader 5\metaeditor64.exe`) on a temp copy of
  `Scalp_double_Native.mq5`: 0 errors, 0 warnings; the .ex5 was copied next to the source.
- CLI smoke on the synthetic example data (adaptive mode): trades v1.0 -> v1.1: FX 3 -> 4, STOCK 2 -> 1, FUTURE 0 -> 0.
  Synthetic data; says nothing about performance.

### Judgement calls
- Internal level for double tops / bottoms (pattern pivots, per the mapping in decision 0004).
- Session-scoped swings: the method is intraday (one session, 30-120 min), and the cli loop passes the whole history,
  so a continuous engine would cost O(history) per bar in Python. Restarting per session keeps all three languages
  identical and cheap. A double whose first swing would need the previous session was already excluded in 1.0.
- ATR = the setup frame's ATR14 (`indicators.atr`, seeded from the first true range), not
  `market_structure.wilder_atr`, so Pine and MQL5 reuse their existing ATR (as gold_es_scaling feeds its own ATR).
- Tick = the instrument `tick_size` (Pine: `tick_size` input or chart min tick; MQL5: `InpTickSize` / symbol tick).
- Config version bumped to 1.1 so saved state and config ids from 1.0 do not mix.

### Not verified
- Pine not compiled or run in TradingView.
- MQL5 compiled only; not run in the Strategy Tester or on a chart (parity case still blocked: no real 1m bars).
- No P&L re-test; no real-data comparison of 1.0 vs 1.1 signals.
- `docs/VALIDATION_REPORT.md` and `docs/smoke_results.json` describe 1.0 and were not regenerated.

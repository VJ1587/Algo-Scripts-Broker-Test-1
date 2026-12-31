# Changelog

Built from `git log --oneline Scanner` (all 28 commits as of 2026-10-12) and the `changelog:` list in
`scanner_config.yaml`. Commit subjects are quoted as written.

The detailed, authoritative config history (every threshold, weight, spacing or cap change, with its
reason) is the `changelog:` list at the top of `scanner_config.yaml`. The personality engine logs its
own parameter changes in `data/personality/params_changelog.csv` (git-ignored, local only). The Gold /
ES scaling strategy has its own `gold_es_scaling/CHANGELOG.md`.

Current versions: scanner code 0.17.0 (`SCANNER_CODE_VERSION` in `scanner.py`), config `cfg-0.21.0`, trade gate 0.3.0,
structure read sread-2 (`structure_read.py`), scan confidence model scf-1.0.0 (`Work/dev/shared/trade_filter`).

## 2026-12-06: cfg-0.21.0, scan confidence column (scanner code 0.17.0, KL-Fib report)

Owner request, 2026-12-06: a trade-quality filter (meta-labeling) shown next to each scan result; Vince owns the
decision. Decision: `Work/dev/decisions/0008_scan-confidence-filter.md`. Report:
`Work/research/reports/2026-12-06_scan-confidence-filter_report-provisional.md`.
- `scanner.trade_filter_display`: for qualified and developing rows with an impulse, calibrated P(TP1 / TP2 / TP3
  before the stop) from `Work/dev/shared/trade_filter` (TP1 = Fib -27%, TP2 = -61.8%, TP3 = 3R; stop = 78.6% minus
  the scanner stop buffer), next to the training base rate. New "Scan confidence (display only)" column in the trade
  plan table and `Row.trade_filter` in the JSON. The H1 bars already loaded are reused (`_H1_FOR_TRADE_FILTER`).
- **Display only:** C1-C6, grades, sections, ranking, trade plans, the CSV columns and the board are unchanged. Any
  failure shows "conf n/a" and cannot stop a scan. Config block `trade_filter` (enabled, model, path).
- **Result of the out-of-sample check (SCF-1): failed for TP1, TP2 and TP3**, so every value carries "model not
  validated". The probabilities are calibrated, but their spread comes from payoff geometry (target distance in R),
  not from market context; no confidence bucket had positive expectancy after costs.
- KL-Fib CLI: the JSON report gains `scan_confidence` for the latest signal (UTC session only) and the CLI prints it.
  Signals, states and the MT5 feed are unchanged.
- Tests: `tests/test_trade_filter_display.py` (4: display only, failures never raise, disabled = untouched, column
  rendered). Full suite: 445 passed (`tests`, `kl_fib/tests`, `mt5/tests`). Pine and MT5 are not ported.

## 2026-11-17: structure read sread-1 (scanner code 0.15.0, KL-Fib report)

Owner request, 2026-11-17: read current price against recent action and overall structure on every instrument, using
BOS, reject / respect of levels and overall structure, so the strategy can be aligned with what the market is doing.
Frame: `Work/frameworks/price-structure-read_framework.md`. Decision: `Work/dev/decisions/0006_structure-read.md`.
- New `structure_read.py`: per timeframe (W, D, 4H), on msema-1 swings (main = overall, internal = recent): the
  latest BOS (a close through the last confirmed swing, as known at the previous close), with continuation / against
  structure / out of a range and whether it still holds; how the last 5 bars treated the last swing high, last swing
  low and BOS level (rejected / respected / broke then closed back / not tested; broken swings flagged as role
  flipped); the last candle; what price needs to do to go higher / lower; what a bullish / bearish market would do
  here; an evidence score and "looks bullish / bearish / mixed"; the verdict (long, short, watch = BOS against
  structure in the last 10 bars, or none). The instrument verdict comes from the Daily, the 4H says whether the lower
  timeframe is with it, the Weekly is context.
- Scanner: `Row.structure_read` on every row (JSON), and a "Structure read: what each market is doing" section on the
  dashboard. **Display only:** C1-C6, grades, ranking, trade plans, the CSV columns and the board are unchanged. A
  failure in the read is caught and shown; it cannot stop a scan.
- KL-Fib: the JSON report gains `structure_read` (completed W / D / 4H bars from the H1 input) and the CLI prints it.
  Signals, states and the MT5 feed are unchanged. Pine and MT5 are not ported yet.
- Tests: `tests/test_structure_read.py` (10). Full suite: 432 passed (`tests`, `kl_fib/tests`, `mt5/tests`).

## 2026-11-16: cfg-0.20.0 (C3 = Fib zone) and trade gate 0.3.0

Owner decision, 2026-11-16 (made in a separate session, recorded here when the two were reconciled):
- **C3 is the Fib zone.** A latest 2H close anywhere in the 38.2-61.8% retracement of the 4H impulse, plus or minus the
  ATR width, passes (`features.c3_zone`), not only a close at a level line. `c3_golden`, `stacked` and the A label stay
  level-based. Python `scanner.py`, the Pine template and the 7 Pine scripts, and the MT5 `daily.mql` template
  (`InpC3Zone`, default on) with the 10 regenerated daily `.mq5`/`.ex5`. MetaEditor: 0 errors, 0 warnings on all 10.
- **Trade gate 0.3.0** (`trade_gate.py`): owner sizing and algo ceiling 0.5% per idea and 1.5% total open risk
  (`OWNER_RISK`); research keeps `StrategyConfig` 2% / 5%. After "Take this trade?" the owner names 3+ of C1-C6 and a
  one-line reason with the invalidation; fewer than 3 named = skipped. Notes log "counted", "why" and any "owner read"
  (a check counted that the scanner shows unmet) in `logs/trade_decisions.csv`.
- Review after 30 logged trades against the scanner's any-3 signals over the same weeks; stop and review below -0.2R
  per trade or more than 10% of trades breaking the risk rules.
- Full suite after reconciling both sessions: 422 passed (`tests`, `kl_fib/tests`, `mt5/tests`).

## 2026-11-14: cfg-0.19.0 and KL-Fib v2.1.0, Swaggy rule alignment

Owner request, 2026-11-14. The alignment review compared both tools with Swaggy's static and fluid rules; the owner
answered the open decisions. Decision record: `Work/dev/decisions/0005_swaggy-rule-alignment.md`. Pre-change copies of
every touched file were kept for the session only.

Shared by the scanner and KL-Fib:
- A Daily candle CLOSING beyond the impulse's 78.6% invalidates the setup; a wick does not.
- No pullback time limit. The FX key level zone is ±15 pips.
- Any 3 confluences in any combination; the tools screen and the owner decides.
- A candle counts at the key level zone or at the Fib retracement.
- R:R below 1:3 is a caution flag, never a block. Split entry at 38.2 / 50 / 61.8 (1:2:3), every leg under the same rules.
- In the trade (long; shorts mirror): first Daily lower high = tighten; Daily lower low = exit; entry confluences
  standing below 3 = exit.

Scanner (`scanner.py`, `trade_plan.py`, `scanner_config.yaml`): `daily_close_beyond_fib`, `select_impulse(..., dfd)`,
`candle_signal(..., fib_band)`, `grade_setup` (any 3, older asset rules as cautions), `tplan.rr_caution`, `tplan.ladder`,
`counter_swing`, `confluences_standing`, `entry_scan_row`, `exit_check(..., counter_swing, kept)` and
`annotate_structure` for all instruments. Tests added in `tests/test_scanner.py` and `tests/test_trade_plan.py`.

KL-Fib (`kl_fib/engine.py`, `kl_fib/cli.py`): v2.1.0. Daily-close 78.6 invalidation (also for the Daily stacking fib),
no 60-bar expiry, FX box ±15 pips, the Daily bias counts as a confluence and the candle is no longer required
(the fib-zone touch stays the trigger because it sets entry and stop), new state 7 (entry confluences below 3).
Signal rows add `bias`, `candle_req`, `rr_caution`, `rr_382`, `rr_500`, `rr_618` and `rr_split`.

Smoke check, not a backtest (EURUSD, XAUUSD, USDCAD H1 CSVs assumed UTC, 2019-2026, in sample, crude costs): v2.0.0 had
180 signals at about +0.13R; v2.1.0 as shipped has 353 at about -0.03R; with the candle still required it would have 240
at about +0.14R. About 85% of v2.1.0 signals have no candle. The owner chose any 3 with his own judgement on top, so
`candle_req` is shown on every signal.

## 2026-11-09: broker_v11_algo.py and empire/levels.py on structure msema-1

Owner request, 2026-11-09. These were the last two swing detectors not migrated. Decision:
`Work/dev/decisions/0004_msema-structure-definition.md` (2026-11-09 addendum). Pre-change copies are in the
`*-v1-pre-msema-structure` backup folder.

**`broker_v11_algo.py` (BROKER-v1.1, not live):**
- `PivotTracker` was a strict 2-bar pivot. It is now msema-1, stepped one bar at a time: the state machine of
  `market_structure.find_swings`, with its own Wilder ATR14 and the instrument's `tick_size`.
- Each timeframe (D, 4H, 2H) keeps two levels.
  - **Main** (4/4, ATR × 1.5, 10 ticks) drives `structure()`, the Daily bias and its invalidation level, the
    4H structural exit, the gold/SPX structural stop anchor and the 2H trail.
  - **Internal** (2/2, ATR × 1.0, 5 ticks) drives the 4H impulse A/B (`find_impulse`) and the trend line
    anchors.
- `structure()` is `market_structure.direction()`, with a 5-tick equal tolerance.
- `StrategyConfig.pivot_width` is replaced by `structure_version`, `swing_main`, `swing_internal` and
  `equal_tolerance_ticks`, so the config fingerprint changes.
- A symbol with no `tick_size` now raises a `MetadataError`.
- **Unchanged:** the EMAs, the C4 candle trigger, the ladder, stop and target geometry, sizing and margin.
  `trade_gate.py` uses only `StrategyConfig` geometry, so it is unaffected.

**`empire/levels.py` + `personality_config.yaml`:**
- The market-made swing points were symmetric 20-bar Daily extremes, known 20 bars later. They are now every
  committed msema-1 swing at `levels.swing_level` (default `main`), known at the close of its confirming bar.
- Swings that were later replaced are kept, because keeping only the survivors would look ahead.
- Every grid now has a `tick`. `pivot_width: 20` is gone, and `config_version` has a minor bump.
- **Judgement call:** the scale goes from 20 bars to main. Main is the closest of the two levels to the old
  "major swing" intent. Set `swing_level: internal` to get more, smaller swings.
- **Unchanged:** the yearly and quarterly extremes, round levels, the random baseline, scoring, merging and
  strength.

**Evidence (2026-11-09):**
- `broker_v11_algo.py --selftest`: all pass, including a new check that the tracker equals `find_swings` on
  1,500 bars, for both levels.
- New `tests/test_broker_structure.py` (6 tests). The per-bar alternating sequence, `structure()` and the
  emitted swings equal `market_structure` on every bar, over 4 seeds. ATR equals `wilder_atr`. Impulse
  endpoints are internal swings.
- New `tests/test_empire_structure.py` (4 tests). The swing levels equal `find_swings`, with known dates at
  confirmation. A prefix run gives the same earlier levels (no look-ahead). The config has `swing_level` and
  ticks.
- `--demo` (synthetic data) runs end to end with the new config hash. Its trade counts are not evidence.

**Not verified:**
- No real-data backtest of BROKER-v1.1 on msema-1. Every earlier broker result measured 2-bar pivots.
- No re-run of the personality level study. The respect rates and edge z-scores of market-made levels are from
  the 20-bar rule until the next personality run.
- The daily scanner does not import either file, so scans are unaffected.

## 2026-11-08: structure definition msema-1 (scanner 0.14.0, cfg-0.17.0)

Main and internal swing structure extracted from the MSEMA Recoil v1 Pine script into `market_structure.py`
and applied to the scanner, the dynamics layer, the Pine template (7 `Daily_*.pine` files regenerated) and the
MT5 template (7 `Daily_*.mq5` scripts, `Daily_Combined` and `Daily_Combined_Trader` regenerated and compiled).
`features.pivot_width` is gone. Previous code: `../Algo-Scripts-Broker-Test-1-v1-pre-msema-structure/`.
Decision record: `Work/dev/decisions/0004_msema-structure-definition.md`.

## 2026-11-08: futures scalp on structure msema-1 (scalp code 0.2.0, scalp-cfg-0.4.0)

Only the Double Bottom / Double Top setup detects swings. Its first bottom / top is now the latest **internal**
msema-1 swing (`market_structure.find_swings` + `alternating_upto` as of the scanned bar; 2/2 bars, confirmed by
max(ATR14 x 1.0, 5 ticks), cancelled by a new extreme, same-side swing replaced only when more extreme), instead
of a `pivot_width: 2` pivot. Tick = the instrument's rule tick in `scalp_config.yaml` (ES/NQ 0.25, CL 0.01,
GC/XAUUSD 0.10, HG/XCUUSD 0.0005). Prior-move, bounce, break, tolerance, stop and target rules are unchanged.

- `scalp_config.yaml` scalp-cfg-0.4.0: new `structure` block (msema-1 defaults); `setups.dbdt.pivot_width`
  replaced by `structure_level: internal`. `mt5/futures_profiles.json` snapshot updated to match.
- `futures_scalp_scanner.py` 0.2.0: imports `market_structure`; `find_pivots` replaced by `find_swings`;
  `load_config` rejects a bad structure block or level.
- `pine/futures_scalp/Futures_Scalp_Double_Bottom_Top.pine` v2.0.0: f_confDist / f_swings copied from KL-Fib v2.0.0
  (swing ATR = the file's Python-matching `pyAtr`), "Structure levels (msema-1)" inputs, `pivot_width` input gone.
- `mt5/templates/scalp/Double_Bottom_Top.mql`: swing functions copied from `templates/daily.mql` (tick =
  `rule_tick`), `InpStructureLevel` + level inputs replace `InpPivotWidth`. All 8 `Futures_Scalp_*.mq5`
  regenerated (the other 7 change only in the scalp-cfg header line) and compiled 0 errors / 0 warnings.

Mapping: DB/DT = internal (a double bottom / top is a pattern pivot). No change, no swing logic: MOMO/Base (rolling
N-bar base box), Trend (9/15 EMA), RMA (EMAs, prior-session floor pivot, VWAP, rolling extension), FFMA (RSI + EMA
distance, 1m turn candle), ORB MOMO / ORB Trend (opening range), 1-Min Range Break (rolling flat top / bottom).

Evidence: `tests/test_scalp.py` + `mt5/tests/test_futures_profiles.py` 31 passed before, 36 passed after (new:
structure block = msema-1 defaults; `find_swings` = `market_structure.find_swings` on 20 random series x 2 levels;
DB/DT first test = latest `alternating_upto` swing on 120 random runs with real signals; MQL5/Pine input defaults
= DEFAULTS; bad level rejected). Pine f_swings transcription vs Python: first-test bar index identical on 32,000
bars (40 series x 2 levels). On the scanner's demo bars (8 symbols, every bar) old vs new DB/DT: 5,065 vs 5,637
signal rows, 4,466 with the same side and entry.

Not verified: Pine not compiled in TradingView; MQL5 not run in the Strategy Tester or on a chart; no P&L re-test.
Previous code: `../Algo-Scripts-Broker-Test-1-v1-pre-msema-structure/`.

## Commits on `Scanner`

### 2026-10-12

- `06458da` Add trade plans, MT5 script sources, gold/ES scaling and Crown macro ledger; update scanner and empire

### 2026-10-11

- `dd64e94` empire: FredDaily reads the shared FRED cache before downloading

### 2026-10-08

- `ad5db24` Add instrument-adaptive scalping research system
- `a73d74a` Merge branch 'claude/pensive-hamilton-jicnv6' into Scanner
- `35aa106` Merge branch 'claude/laughing-lovelace-6ghrqm' into Scanner
- `2b252a4` Merge remote-tracking branch 'origin/Scanner' into Scanner
- `f66a1ca` Scanner 0.13.0: Dynamic Structure and Personality Layer (logged only) on top of cfg-0.10.0 to 0.12.0
- `3001815` Executive summary and factor-by-factor personality profiles with a human layer
- `8e019fc` Evolution page, political timeline, personality phases and cycle scorecard file
- `cd59e15` Add annual review and personality measured quarter by quarter and year by year
- `2cd2eed` Log one personality change per instrument, with the trait mix
- `ed7616a` Add AUDCAD and CADJPY to the personality universe (pcfg-1.1.0)
- `b1850bc` Fix first live run: keep prices numeric when the bar cache is empty
- `07d121f` Merge remote-tracking branch 'origin/claude/laughing-lovelace-6ghrqm' into Scanner
- `17165ff` Add futures scalp scanner for the WSGTA Futures Rule Book setups

### 2026-10-07

- `c404e21` Hide the PowerShell window when a notification is sent from pythonw
- `618ac0f` Run the scanner every 2 hours and alert on new A/B setups
- `302f585` Grade setups with the Position Trading Confluence System
- `128571d` Add Empire Game Market Personality engine (daily, monthly, quarterly)
- `cd7f843` Show all developing setups and spell out C1-C6 in the journal

### 2026-10-06

- `3c95b9c` Add Forex Factory red-folder news to scanner, gate and backtest
- `ddb5d86` Add trade gate: owner approval hold before any order
- `4f49f78` README: restore broker backtest script docs, state each script's job
- `1b947ae` Scanner 0.5.0: MT5 currency data, broker panel, trading journal

### 2026-10-02

- `040eaf3` Complete scanner.py (second half)
- `0e0104d` Add Daily Instrument Scanner v0.1.0 (partial)
- `ba41dbe` Release v1.0.0: broker trading algorithm
- `1176668` Initial commit

## Scanner config versions (`scanner_config.yaml`)

Short form. See the config file for the full text and reasons.

| Version | Date | Change |
| --- | --- | --- |
| cfg-0.14.1 | 2026-10-11 | TP1 follows the trade type (trend pullback vs key level reversal); trade type on dashboard and CSV |
| cfg-0.14.0 | 2026-10-11 | Trade plan (entry range, stop, TP1) and R:R grade on every A, B and developing setup; does not change grade or rank |
| cfg-0.13.0 | 2026-10-08 | Dynamic Structure and Personality Layer v0.1 (`dynamics.py`), logged only; Daily pull 1,300 bars, v1.0 scoring keeps 400 |
| cfg-0.12.0 | 2026-10-08 | Gold major zones narrowed from +/-$20 to +/-$10; new `grids.gold.pattern_half_width` |
| cfg-0.11.0 | 2026-10-08 | Gold mid levels get a +/-$8 zone |
| cfg-0.10.0 | 2026-10-08 | Gold, S&P and oil: C1 = Weekly bias + Daily confirmation; C6 = Daily structure; open positions checked every run |
| cfg-0.9.0 | 2026-10-07 | Daemon every 2 hours at :05 UTC; Windows notification for new or upgraded A/B setups; calendar snapshot reuse; intraday file pruning |
| cfg-0.8.0 | 2026-10-07 | Position Trading Confluence System grades (A, B); C4 no longer required |
| cfg-0.7.0 | 2026-10-07 | Developing = any 2+ of C1-C6; C1-C6 defined in one place; journal results by section, setup and confluence |
| cfg-0.6.0 | 2026-10-06 | Forex Factory red-folder news: dashboard, reaction tracker, trade gate check, backtest export |
| cfg-0.5.0 | 2026-10-06 | Currency pair bars from MT5 (Forex.com); broker prices, open positions and journal page |
| cfg-0.4.1 | 2026-10-06 | Engulfing counts only if the engulfing candle wicks into the zone |
| cfg-0.4.0 | 2026-10-06 | C4 checks 4H and Daily plus chart patterns; qualified requires C4 |
| cfg-0.3.0 | 2026-10-06 | C4 uses the candlestick guide patterns, zone only |
| cfg-0.2.2 | 2026-10-06 | S&P zone 20 points; oil 1.00 |
| cfg-0.2.1 | 2026-10-06 | Gold zone half-width $20 |
| cfg-0.2.0 | 2026-10-06 | Key levels become fixed-width zones (FX +/-15 pips) |
| cfg-0.1.1 | 2026-10-05 | Qualified requires C1 and 3+ technical checks |
| cfg-0.1.0 | 2026-10-02 | Initial config from Scanner Addendum v0.1 |

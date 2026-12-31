# Simulator validation — 2026-10-12

Executed with the existing Development virtual environment (Python 3.14.7,
NumPy 2.5.2, pandas 3.0.6). CI is configured for Python 3.12; remote CI has
not run because these changes have not been pushed.

- 38 numerical, causality, journal and CLI tests passed.
- A full trade-list run completed 10,000 block resamples using the supplied
  example, produced HTML/JSON and correctly returned WATCH for missing evidence.
- The complete quick rule demo exercised random twins, joint price
  bootstrap, jitter, four forward worlds, and stop-sweep injection; it returned
  FAIL on the example momentum rule's cost-stressed expectancy.
- Equity fan and drawdown histogram SVGs, nine gates and reverse-stress record
  were checked in the generated trade-list HTML.
- `compileall` and `git diff --check` passed.

Tests protect daily volatility units (reject the approximately 250x shrink
error), 63 actual forward steps, seeded reproducibility, currency triangles and
USD signs, simultaneous stop/target ambiguity, adverse open gap fills, signed
and triple-day swap, missing cost columns, explicit UTC offsets and data
availability, corrupt/missing sessions, conditional thin/no-precedent states,
clustered bets, ruin absorption, purged chronological variant selection,
multiple-testing helpers and missing-evidence grades.

A Windows temp-directory permission error on the first pytest invocation was
resolved by rerunning with test artifacts in `output/sim/`. The final suite
completed without warnings. Generated test data, journals and reports remain
local under existing ignored `data/` and `output/` directories.

These are engineering checks on synthetic/example data, not evidence of real
strategy performance. The remaining adapters and calibration requirements are
listed in the package README; no live baseline was changed.

Final quick demo completed with 50 synthetic trades and all four starting worlds.
Its manifest source hash matches the delivered code. The default 5,000-path,
63-step generator was also exercised separately and produced finite paths with
zero clipped factor-days on the synthetic input. Final suite: 38 passed.


## All-strategy matrix validation

The final frozen-input October 12 matrix accounts for 88 subjects across 56
instrument identities (4,928 unique subject/instrument pairs), using 35 genuine
price histories. There are 6,713 exit/coverage rows: 1,836 exploratory trade
results, 497 feature-only results, 108 no-trade results, 3,236 blocked inputs,
460 unsupported contracts/timeframes, and 576 raw continuous-futures diagnostics
excluded from P&L rankings. Every pair is represented.

Four institutional daily decision streams (S1/S2/S4/S6) ran over the price
histories; S3/S5/S7 required missing fundamental/COT/options context. S1's missing
optional COT/macro gates are disclosed. Existing weekly COT files use assumed
release stamps and require a verified publication/category adapter for a fully
point-in-time strategy test. Intraday and multi-timeframe methods remain blocked.

The preliminary mutable-cache run was superseded because background data refresh
changed its source files. Final workers use frozen snapshots and fingerprint
checks. Genuine USD/JPY OHLC was available after an explicit 305-row reconstructed
FRED prefix; the invalid shared USD/JPY print and artificial prefix were not used.
No market prices were patched. Eight unadjusted continuous commodity series were
excluded from return rankings after checking tv_cache/series.yaml provenance.

Final input fingerprints and all 4,928 coverage pairs were checked. The 2,520
attempted price/exit variants were recorded in the separate research trial
registry. Cached outputs, price snapshots and journals are ignored by Git;
source, tests, guide and CI workflow are pending local changes.

The broad matrix uses 300 seeded four-week resamples per cell, explicit assumed
0.02/0.05/0.10R round-trip costs, and owner risk thresholds. It is not a full
five-lens qualification or verified live-cost backtest. The full simulator and
matrix unit suite passed 44 tests; no live baseline or broker orders changed.


Executive summary update: 50 simulator/matrix/ranking tests passed. The report
contains seven asset-family leaders, 56 instrument coverage entries and four
five-instrument lists. Ranking tests exclude indicators and blocked roll
series, prefer conservative expectancy over the largest mean, use DD as a tie
breaker, flag negative/thin results and preserve original simulation JSON on
idempotent HTML updates. Summary and simulation manifests remain separate.
HTML structure was parsed and the original 1,836 exploratory result count was
verified. No browser rendering test was performed in this session.

Market input update: 56 tests passed, including point-size spread conversion,
closed-bar exclusion, explicit UTC dates, broker-clock correction with retained
raw epochs, terminal failure manifests, COT shutdown release correction and
currency exposure inversion/cross rejection. Read-only live MT5 capture returned
196/196 90-day timeframe files (763,951 bars) and 56/56 long daily/weekly files
(59,181 bars), for all 28 configured pairs. The live tick clock audit found
approximately +3h versus UTC; capture explicitly used configured ny_close.
Native dated S5 context replay on seven frozen USD-major histories produced no
closed trades; eight available cross histories remain context-blocked. Source
publication assumptions and replay costs remain unverified. No orders executed.

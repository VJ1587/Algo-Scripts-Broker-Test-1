# Algo and Quant Stress Simulator

## Blaze Instant $100K account screen

Run the frozen trade lists against the restricted closed-ledger account model:

```powershell
& '../../.venv/Scripts/python.exe' -m sim.blaze_instant --matrix output/sim/all_strategies_20261012_frozen --output output/sim/blaze_instant_100k_20261014
& '../../.venv/Scripts/python.exe' -m sim.blaze_recent --matrix output/sim/all_strategies_20261012_frozen --output output/sim/blaze_instant_100k_20261014
& '../../.venv/Scripts/python.exe' -m sim.blaze_findings output/sim/blaze_instant_100k_20261014
& '../../.venv/Scripts/python.exe' -m pytest tests/test_blaze_instant.py -q -p no:cacheprovider
```

Open the separate `report.html`. The original matrix is preserved. Risk is fixed
at $100/$250/$500/$1,000/$2,000 per initial R; each cell is an independent account.
The model includes the $4K closed-balance trailing allowance, a 2% daily floor,
20% payout consistency and an explicit hypothetical withdrawal policy. Friday
and inactivity concerns are flagged separately. Intraday equity, historical
news, venue costs/margin and forced-Friday exit prices remain missing, so
surviving the ledger is not a compliance pass. See the output manifest and
`FINDINGS.md` for assumptions and evidence limits. The recent-window sensitivity
is exploratory and not a sealed holdout.

Offline Python implementation of the first usable build stages in Vince
Jackson's [v0.3 design](docs/design-v0.3.md). This is a research harness. It does
not connect to a terminal, place orders, change scanner rules, or promote a
baseline. Real strategy adapters and calibrated evidence remain necessary
before capital decisions.

## Run from this repository

Use the existing Development virtual environment on Windows:

```powershell
cd C:\Users\Vimj1\Downloads\my-first-workspace\Development\src\Algo-Scripts-Broker-Test-1
$simPython = '..\..\.venv\Scripts\python.exe'
& $simPython -m sim demo --quick --output output/sim/demo --journal data/sim/demo.sqlite
& $simPython -m sim trades --trades sim/examples/trades.csv --quick --output output/sim/trades
& $simPython -m sim demo --config sim/config.example.json --output output/sim/full-demo
```

Open `output/sim/demo/report.html`. `report.json` carries every numerical result
and manifest. Both paths are local and ignored by Git. `--quick` lowers counts
for engineering checks. The synthetic momentum example is not BROKER v1.0 or
v1.1 and its performance is not evidence for either.

For another Python environment: `python -m pip install -r sim/requirements.txt`.
NumPy supplies array arithmetic and random draws; pandas supplies time-aware
CSV handling. These dependencies already exist in the scanner project. SQLite,
HTML generation and the CLI use Python's standard library; no MT5 dependency
is required by this package.

Approved risk configuration: **20% maximum drawdown, ruin at 50% of starting
equity**, risk levels **0.5%, 1%, 2%**. Verdict uses the selected 1% level by
default. Override in a JSON configuration; unknown risk limits can be `null`,
which leaves the risk gate unassessed. Equity starts at 1, includes its initial
peak, and stays at zero once a loss wipes it out.

## Trade journal CSV

Required columns:

| Column | Meaning |
| --- | --- |
| instrument | Canonical instrument name, e.g. EURUSD |
| entry_time, exit_time | Explicit zoned timestamps; actual entry and conservative exit time |
| direction | 1 long, -1 short |
| gross_r | Result before all costs, in initial stop-risk units |
| spread_r, commission_r | Recorded round-trip expenses in R, nonnegative |
| swap_r | Recorded total overnight expense in R; negative means income |
| regime | Optional entry-time regime, defaults to unknown |
| order_type | Optional market or limit; defaults to market |

**Do not supply net R as gross R**; that double-charges costs. An export that
only records net results needs a cost reconciliation first. State variables,
if provided, must have been available at entry, not derived from later prices.

```powershell
& $simPython -m sim trades --trades path/to/journal.csv --config sim/config.example.json --state-columns volatility,pressure --current-state '[0.7,-0.1]'
```

Trade-list mode runs the payoff-formula diagnostic and week-block bootstrap.
It does not pretend to replay entries or certify random Baseline A. Currency
positions that overlap and share a currency form connected independent-bet
clusters. This conservative count is reported alongside the raw count.

User-supplied scenario regime mixes can be added to the config:

```json
{"regime_worlds":{"dollar squeeze":{"tight_risk_off":0.8,"loose_risk_on":0.2}}}
```

Unknown regimes with positive weights are rejected. Reweighting draws recorded
trades; it creates no synthetic prices. Numeric state variables use regularized
Mahalanobis matching, ESS, THIN below 30, and NO PRECEDENT when the nearest match
is too distant. Conditional reads are appended to the research journal.

## Daily bars CSV and rules

Required: `instrument,time,open_time,available_at,open,high,low,close,spread,commission,swap_long,swap_short,swap_days`.

`time` is bar close; `open_time` is its actual session open. `available_at` is
when the completed bar was knowable. All times must include UTC offsets; broker
and exchange time conversion is your feed exporter's job. Costs are in price
units per unit of position: spread and commission are round-trip amounts,
swap rates are signed nightly expenses, and `swap_days` supplies the recorded
triple-charge multiplier. Explicit zero costs are accepted where truly zero.
No missing cost column silently becomes zero.

Bad OHLC geometry, missing weekdays, duplicate closes, weekend bars,
nonpositive spreads/prices, overlapping sessions and >10 prior-ATR spikes
exclude the named instrument. The report retains exclusions and history-depth
warnings. If legitimate exchange holidays occur, provide a verified session CSV
with `instrument,time` and `--session-calendar path/to/sessions.csv`. Missing
expected sessions still fail; no missing bar is interpolated. Varying UTC close
times produce a DST review warning, not a fabricated time correction.

Futures store validation requires both unadjusted OHLC and `pnl_close` (roll
adjusted), plus `asset_class=future`. Rule/scenario replay of futures is rejected
until a contract-aware adapter is supplied. Futures trade lists work today.

A rule factory returns a function receiving only already available history:

```python
from sim.plugs import Order, atr

def my_rule(lookback=20):
    def decide(history):
        if len(history) < lookback:
            return None
        if history.close.iloc[-1] > history.close.iloc[-lookback]:
            return Order(1, atr(history)*1.5, target_multiple=2, holding_bars=10)
        return None
    return decide
```

Save as `my_strategy.py` beside `sim`, then:

```powershell
& $simPython -m sim rule --bars path/to/bars.csv --strategy my_strategy:my_rule --parameters '{"lookback":20}' --config sim/config.example.json
```

Rules are called at close and filled at the next open. Only one position per
instrument is open. Stops win ambiguous daily bars; gap-through stops fill at
the worse open. Limit entries require the limit inside the following bar and
can be missed under execution stress. An optional `halted` bar prevents new
entries. Source hashes capture the factory file and every sim module; factory
helper dependencies must be versioned with your strategy. Callback purity is a
contract: a custom callback must not read global future data or live feeds.

## Dated indicator CSV

Required: `instrument,time,available_at,direction`. Direction is -1, 0 or 1;
rows are unique by instrument/time. A reading is used only at its matching
close when it was already available. Scores require an explicit score-to-signal
wrapper; there is no invented threshold.

```powershell
& $simPython -m sim indicator --bars path/to/bars.csv --signals path/to/readings.csv --quick
```

Reports compare fixed 5/10/20-bar exits and ATR stops/targets, flag exit sign
fragility, and test missing/late/noisy/sign-flipped readings. Historical path
replay keeps dated signal alignment; future replay is unassessed because a dated
series cannot generate new signals. Supply an indicator-as-rule factory to
recompute signals on future prices.

## What is implemented and what its evidence means

| Lens / module | Available now | Remaining evidence |
| --- | --- | --- |
| Store/costs | Zoned availability, validation/exclusion, costs, gap and missed-limit fills | Official feed export adapters and futures roll replay |
| Coin flip | A/B/C random price twins; circular shifted entry templates D; trade payoff formula | Full signal-series D, arbitrary-zone E, portfolio-constrained twins |
| Past | Consecutive-week stationary trade blocks, shared-date price blocks, parameter jitter, execution stress | Fitted walk-forward and a truly sealed final two-year strategy holdout |
| Present | Numeric state matching, ESS, conditional resampling, read logging | Causal scanner state export and automatic 20-day resolution |
| Future | 63 steps / 5,000 paths; daily variance-targeted Student-t GARCH grid fit per path; currency-factor consistency; borrowed full-bar shapes; four starter worlds at 1/1.5/2 strengths | Fitted regime transitions, calibrated crisis matrices/dials, CNH transmission, margin changes |
| Deception | Swing false-break/sweep counts; targeted stop wicks at 1/2/3 rates; direction-series corruption | Event/intraday trap catalog, all feed corruptions, adversary optimizer |
| Math | BH discovery control, shrinkage, sequential edge test, Brier/reliability, surprise, empirical ES, correlation eigenvalue bets, cost-aware quarter Kelly, ablation attribution, purged chronological selection helper | CSCV PBO, fitted extreme tails, real variant/ablation evidence |
| Ledger/loop | Trial registry, immutable forecast resolutions, 1-in-5 locks, assumption kill checks, mistake causes, scenario states, robust score, owner promotion review | End-to-end scanner replay, automatic review cadence and focus-board export |
| Stress search | Scenario stacking/random-world generation; bounded reverse-search helper; CLI spread-ray break diagnostic | Global smallest-dial adversarial search and random-world batch CLI |

The equity engine compounds ordered trades. It does **not** yet model concurrent
portfolio cash, currency exposure caps or broker margin. The null twins preserve
frozen exits/cost templates but may overlap and do not rerun exposure constraints.
These are research diagnostics, not broker-grade execution replay.

Forward fitting uses a coarse variance-targeted likelihood grid. A common
Student-t degree of freedom is chosen from the marginal fits for elliptical
joint draws. The model uses zero baseline **log** drift; rates are expenses/income,
not spot drift. Currency returns are differences of factor log returns, so pair
triangles remain consistent. USD is the numeraire. CNH is not calibrated from
these feeds and its transmission into other factors is still pending.
The illustrative stress covariance has off-diagonal 0.8. Rare factor log moves
beyond +/-1 are clipped and the count is disclosed. Range shapes and observed
opening gaps are borrowed from real days; volatility-conditioned bar selection
and scenario-specific gap schedules remain pending.

Default forward generation uses 5,000 paths; rule replay uses a separate explicit
20-path budget per world to bound runtime. The report says which sample supplied
each statistic. Increase `replay_paths` for a more precise scenario breach rate.
No scenario probability is inferred. Equal weight and worst outcome are reported;
user-weighted geopolitical probabilities are not implemented. Random-world and
stacking helpers accept only declared judgments.

Reports apply all nine evidence gates. Missing mandatory evidence yields WATCH;
a failed chance/cost/luck/overfitting gate yields FAIL. Advanced missing tests
cannot be replaced by easy proxies. A PASS is currently unreachable through the
CLI until stability, calibrated stress, overfitting and full deception adapters
are supplied. Exploratory runs use the supplied history, including any final
two-year period; they **do not claim that history was a sealed holdout**.

## GitHub and reproducibility protocol

`.github/workflows/simulator.yml` runs the offline tests and quick demo on pushes,
pull requests touching the package/tests, and manual dispatch. It uploads the
HTML/JSON demo reports. It lives in the scanner repository, not the parent
SignalScanner repository. This local change does not push or publish a branch.

Before submitting a strategy change:

1. Keep the current champion and record the challenger as a separate factory/config.
2. Register every lookback, exit, threshold and component variant in one family.
3. Run identical cost settings/seeds, then compare out-of-sample cases.
4. Keep 1-in-5 logged forecasts locked; require at least 30 cases and one change.
5. Have the owner review a concrete report before a baseline change.

The SQLite journal lives under `data/sim/`; it is **not backed up by Git**.
Back it up separately. Deleting it resets trial counts and invalidates the
multiple-testing record. Reports contain seed, input fingerprints, config,
parameters, Git HEAD, actual source hashes and library versions. Git HEAD alone
is not sufficient for an uncommitted build. Same inputs/config/code/seed produce
the same numerical paths; trial counts intentionally reflect earlier research.
Forecasts and resolutions are append-only records; the engine never retunes
live scanner rules.

Validate locally:

```powershell
New-Item -ItemType Directory -Force output/sim | Out-Null
& $simPython -m pytest tests/test_sim.py -q -p no:cacheprovider --basetemp output/sim/pytest-check
```

Method implementation references: [NumPy Student-t draws](https://numpy.org/doc/stable/reference/random/generated/numpy.random.standard_t.html),
[GARCH recursion](https://arch.readthedocs.io/en/stable/univariate/generated/arch.univariate.GARCH.html),
[simulation forecasting](https://arch.readthedocs.io/en/latest/univariate/forecasting.html).
The `arch` package is a reference, not an installed dependency.

## All-strategy / all-instrument comparison

`sim.matrix` inventories the active institutional registry (45 indicators and
seven strategies), daily confluence, BROKER, futures scalp, adaptive scalp and
Gold/ES scaling methods, then crosses their coverage with configured instruments
and available daily caches. `sim.matrix_supplement` adds the Empire traits and
native displacement component. Archived copies and synthetic demo instruments
are not counted as additional real strategies.

```powershell
& '../institutional_trading_system/.venv/Scripts/python.exe' -m sim.matrix --bootstrap 300 --workers 3 --output output/sim/all_strategies_20261012_frozen
& $simPython -m sim.matrix_finalize output/sim/all_strategies_20261012_frozen
```

`--cutoff YYYY-MM-DD` is the first excluded UTC date (default: today, so the forming bar is never used); it is
recorded in the manifest and the finalizer reuses it. Finalizing also writes the tester explanation
(`sim/tester_guide.py`): a section at the top of `matrix.html` plus `tester_guide.md` that states, from the run's
own manifest, which scenarios every result went through, what the run does not test and what each status means.

The institutional repository and its existing environment must be present beside
this repository. Read-only registry APIs run in isolated ordinary subprocesses;
no terminal connection, live order, scanner journal update or baseline promotion
occurs. NumPy/pandas/PyYAML are already used by the projects. The institutional
environment additionally provides its native Pydantic contracts.

Outputs: searchable `matrix.html`, complete `matrix.csv`/`matrix.json`,
`method_summary.csv`, per-cell trades, worker logs, input snapshots and hashes.
The matrix records missing data and incompatible timeframes rather than
inventing intraday candles or indicator directions. Indicator exits are fixed
5/10/20 bars and 1.5 ATR stop / 3 ATR target with a 20-bar horizon. Native strategy
stops, targets, discretionary exits and trailing stops are replayed, but native
quantity limits, scaling, margin and portfolio governance are excluded. The
seven registered strategies are evaluated with their own configs; instruments
outside their declared design universe are explicitly tagged exploratory.

Every headline net result assumes a 0.05R round-trip expense, with 0.02R and
0.10R sensitivities. Spread/slippage/commission/swap history is not available,
so this is **not verified executable net performance**. The week-block bootstrap
uses four consecutive weeks, the same number of trades per draw, and risks of
0.5%/1%/2%, with 20% drawdown and 50% equity-floor limits. Its path count is in the
manifest (the broad October 12 comparison uses 300 paths per cell). This is an
exploratory screen, not a full 10,000-path, five-lens qualification run.

The chance diagnostic randomizes gross payoff signs; it is not Baseline A price
replay. Every indicator exit is a selection attempt. Bonferroni and BH diagnostic
fields do not turn this broad search into a sealed holdout. Non-directional
methods receive feature-only results; expensive context models report their
recent evaluated history separately from the available full history.

Source calendars/timezones remain assumptions on these date-only caches.
Current-date bars are omitted. Unadjusted continuous futures require roll-aware
P&L and must be excluded from strategy-return rankings. Context-free outputs of
S3/S5/S7 are classified as missing fundamental/COT/options evidence, not bad
strategies. S1's optional missing COT/macro gates are disclosed as skipped.

`--resume` retains completed cells; use it only with unchanged calculation code,
settings and frozen data, and review the recorded prior manifest. Raw cache
refreshes must never change inputs under an active worker. Frozen input hashes
are checked before evaluation. A partially reconstructed instrument may only
use an explicitly documented continuous genuine-OHLC history, never fabricated
range bars or silent removal of interior gaps.

## Executive report summary

Every newly generated matrix includes observed full-strategy leaders by asset
family and instrument, and each tested strategy's five strongest distinct
instruments. Indicators and raw unadjusted-futures returns cannot win a full
strategy ranking. Rankings first compare the 5th-percentile bootstrap expectancy,
then lower DD breach, higher mean expectancy and sample size. Asset-family
leaders use equal-weight medians across instrument identities. Negative leaders,
small samples and instruments outside original strategy designs stay visible.

Refresh an existing report without rerunning simulations:

```powershell
& $simPython -m sim.executive_summary output/sim/all_strategies_20261012_frozen
```

This writes `executive_summary.json`, an independent summary source/input
manifest and `missing_inputs_plan.json`. It inserts a single summary block at the
start of `matrix.html` and preserves financial cells and the simulation manifest.
The DD explanation and seven-step input remediation plan are included in that
block. Exact source/data hashes in the existing simulation record remain the
record of that earlier computation; summary presentation changes have their own
source hash.

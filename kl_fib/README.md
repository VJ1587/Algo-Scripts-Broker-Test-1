# KL-Fib Setup v2.1.0: Python engine and MT5 bridge

KL-Fib (Key Level + Fib Confluence) has three versions, all using structure msema-1 (`../market_structure.py`):

| Version | File | What it does |
|---|---|---|
| Pine | `../pine/kl_fib/kl_fib_confluence_setup_v2_1_0.pine` | The indicator. Paste it into TradingView and run it on a 2H chart. v2.0.0 is kept beside it. |
| Python | `engine.py`, `cli.py` | Computes signals, states and the hypothetical TP1 ledger from H1 bars, and writes the MT5 feed. |
| MQL5 | `KL_Fib_Setup.mq5` / `.ex5` | Read-only bridge. It reads the Python feed on a 2H chart, prints and alerts the decision, and saves the full JSON. No calculations, no orders. |

This is the same pattern as `../gold_es_scaling`: one engine in Python, with MT5 reading its output.

## Rules

The rules are the owner's KL-Fib v1.0.0 with msema-1 swings.
- **Main swings** (4/4 bars, ATR × 1.5, 10 ticks) drive the Weekly context, Daily bias and POI, the 4H health check and trailing stop.
- **Internal swings** (2/2 bars, ATR × 1.0, 5 ticks) drive the 2H, 4H and Daily impulse fibs.
- **The trend rule is unchanged**, apart from a 5-tick equal tolerance.

See `../pine/kl_fib/CHANGELOG.md` and `Work/dev/decisions/0004` (KL-Fib addendum).

**v2.1.0 (2026-11-14, `Work/dev/decisions/0005`)**, the same rules as scanner cfg-0.19.0:
- A Daily close beyond the 78.6 invalidates the setup (was a 2H close). No time limit (the 5-day expiry is gone).
- FX key box ±15 pips.
- Any 3 confluences: the Daily bias counts as one, and the reversal candle is optional. A candle counts in the fib
  zone or at a key box. The fib-zone touch stays the trigger.
- R:R below 1:3 is flagged (`rr_caution`). The split entry R:R (`rr_382`, `rr_500`, `rr_618`, `rr_split`) is on
  every signal.
- In the trade: the first Daily lower high moves the stop to breakeven if in profit. Entry confluences below 3 exit
  (state 7).

`engine.py` is the frozen v1.0.0 research translation (`Work/research/backtests/kl-fib-tp1-baseline_bt-v1/engine.py`, left untouched) with only `structure()` and `impulses()` replaced.

## Position track: 4H and Daily legs (pos-1.1.0, 2026-12-09, `Work/dev/decisions/0009` and `0010`)

The 2H engine is for intraday and swing positions. `position.py` adds the position-trading track: the same Fib
pullback drawn on a 4H or Daily leg.

- **Leg:** swing to swing on main swings. A long's B is the latest swing high and its A is the swing low before it.
  There is no impulse filter.
- **Trigger:** a bar on that timeframe touches the 38.2 or deeper, with any 3 confluences (Daily bias, zone, Weekly,
  key box, reversal candle). Entry is at that bar's close.
- **Exits:** stop beyond the leg's 78.6, TP1 at −27, TP2 at −61.8.
- **Invalidation (pos-1.1.0):** structure only. A close beyond A, the leg's origin, kills the setup. There is no
  limit on the fib levels. pos-1.0.0 invalidated on a Daily close beyond the 78.6.
- **Swing / intraday:** see `../fib_swing` (fcs-1.0.0). The report also carries its `swing` block.

The CLI writes both tracks into the report under `position` and prints one line per timeframe. The MT5 feed and the
Pine script are still 2H only. These are research signals and have not been backtested.

## Run

From `Development/src/Algo-Scripts-Broker-Test-1`:

```powershell
$py = "..\..\.venv\Scripts\python.exe"
& $py -m kl_fib --h1 XAUUSD_1H.csv --symbol XAUUSD --broker-symbol XAUUSD `
    --output kl_fib_xauusd.json `
    --mt5-feed "$env:APPDATA\MetaQuotes\Terminal\<id>\MQL5\Files\kl_fib_setup.tsv"
```

- **Input:** completed H1 bars with columns `time` (bar open, UTC or with `--timezone`), `open`, `high`, `low`, `close`, and an optional `spread_mean`.
- **Bar grid:** `--session ny17` builds the 2H/4H/D/W bars on the 17:00 New York grid; the default is UTC.
- **Replay:** `--asof <time with offset>` replays a past decision.
- **Stale data:** a live run refuses data more than two 2H bars old, and writes an ERROR row to the feed.

In MT5, put the feed in `MQL5\Files`, then attach `KL_Fib_Setup.ex5` (a Script) to the same symbol's **2H** chart. Re-run Python after each 2H close, then run the script.

## Verification (2026-11-08)

- **Tests:** `kl_fib/tests` has 13 tests and all pass. They show:
  - swing history matches `market_structure.alternating_upto` on every bar (main and internal, 4 seeds);
  - the trend respects the equal tolerance;
  - impulse A/B points are internal swings;
  - stopping the run early gives the same earlier signals (no look-ahead);
  - the feed follows the bridge contract and stale live data is refused.
- **Bridge:** `KL_Fib_Setup.mq5` compiles in MetaEditor with 0 errors and 0 warnings.
- **Real data:** `validation/` holds replay runs on XAUUSD and USDJPY H1 (2003-2026).
- **v1 vs v2 signals, 2019-2026:** XAUUSD 49 → 44, EURUSD 65 → 67, USDJPY 60 → 74.
- **Not verified:**
  - Python and Pine have not been compared on the same chart; the Pine has not been compiled in TradingView.
  - The bridge has not been run in a live terminal.
  - There is no P&L test of v2. The 2026-11-02 KL-Fib TP1 study measured v1.

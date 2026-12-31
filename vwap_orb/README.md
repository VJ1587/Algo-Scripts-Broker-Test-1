# NY VWAP opening-range retest

Independent strategy, Python historical backtest and scanner, TradingView Pine
indicator, and native MT5 Expert Advisor. No performance claim. Market-maker
motivation is the owner's trading thesis, not a measured signal in this code.

## Rules implemented

Use standard five-minute candles. Session VWAP resets at **09:30 America/New_York**,
including Eastern daylight saving time. VWAP uses HLC3 weighted by volume.
The opening range comprises the six candles opening 09:30 through 09:55.
All instruments use this NY equity-session anchor, including FX/futures/crypto.

1. Starting at 10:00, a wick breaks the opening high or low. Previous candle
   close must be inside that boundary. Ignore a bar that breaks both boundaries,
   because OHLC does not establish which happened first.
2. The move extends one entire opening-range width beyond that boundary.
   For range 100–102: long qualification at 104; short at 98. Wicks count.
   Break and extension may happen on the same bar.
3. From breakout through qualification, no completed candle closes on the wrong
   side of that candle's session VWAP. A wick through VWAP is allowed; equality
   is not an adverse close. A failed qualification requires a return close inside
   the opening range before a fresh breakout.

Only after the qualifying bar closes, arm a limit for the first subsequent
VWAP touch. Update the pending limit to each completed candle's VWAP. The order
working during a candle uses the **previous completed candle's VWAP**, not that
candle's final value. This deliberately avoids retrospective fills at a line
whose final value was unknowable at the touch.

One position at a time. No stacking, scaling, or automatic reversals. After an
exit, require a return close inside the opening range and a fresh breakout and
extension. This explicitly defines "fresh breakout" rather than repeatedly
buying/selling the original move's VWAP touches.

### Exits and ATR defaults

Defaults are configurable research assumptions, not optimized values:

| Setting | Default |
|---|---|
| ATR | Wilder ATR, 14 completed five-minute candles |
| Stop | 1.0 × entry ATR |
| Target buffer | 0.10 × entry ATR |
| Python position | 1 unit |
| MT5 position | 0.01 lots; must match the broker's symbol volume rules |

At entry, use the last **completed** candle's ATR available at the fill. Using
the entry candle's eventual high/low would introduce lookahead in historical
tests. ATR includes supplied bars outside the NY session and does not reset
daily. Supply consistent extended-session coverage and warmup across platforms.

- Long stop = actual fill − stop multiplier × entry ATR.
- Short stop = actual fill + stop multiplier × entry ATR.
- Long target = pre-entry move high − buffer multiplier × entry ATR.
- Short target = pre-entry move low + buffer multiplier × entry ATR.

The pre-entry extreme is the highest/lowest completed bar since breakout,
including extension and waiting bars, excluding the entry candle. Both ATR and
extreme freeze at fill. Close **100%** at target. Reject a target on the wrong
side of entry. Stops stay fixed. No trailing. Cancel pending orders and close
positions at the 15:55 candle's close, **16:00 Eastern**.

Regime monitoring: three consecutive opposite-side closes plus, on a later
candle, a touch of VWAP and close on that new side. One or two opposite closes
do not establish a change. A close back across the line before retest cancels
that retest candidate. The regime is informational; it does not replace the
ATR stop or trigger an automatic reversal.

## Python

Use the existing Development virtual environment. No new trading dependency.
Python needs IANA timezone data; on Windows the existing environment provides
`tzdata`. If using another environment, install that package first.

From the scanner repository root:

```powershell
$py = '..\..\.venv\Scripts\python.exe'
& $py vwap_orb/strategy.py backtest --data 'ES=path/to/es_m5.csv' --point-value 50 --quantity 1 --fee-per-unit-side 2.5 --output output/vwap_orb_backtest.json
& $py vwap_orb/strategy.py scan --data 'ES=path/to/es_m5.csv' --data 'EURUSD=path/to/eurusd_m5.csv' --output output/vwap_orb_scan.json
& $py -m unittest discover -s vwap_orb -p test_strategy.py -v
```

CSV header: `time,open,high,low,close,volume`. `time` is **bar opening time**
in ISO 8601 with explicit offset, for example `2026-10-19T13:30:00+00:00`.
Use only completed bars. Actual traded volume is preferred; FX tick volume
is accepted. No synthetic volume fallback. All in-session bars must be present
and positive-volume. Session must start at 09:30. Backtests must include the
15:55 bar for every included session; scans may end mid-session.

Additional flags: `--atr-length`, `--stop-atr`, `--buffer-atr`, `--quantity`,
`--point-value`, `--fee-per-unit-side`. For multi-instrument backtests, run
instruments separately if contract values, quantities, or costs differ.
Output lists trades, net/gross P&L, event timeline, parameters, and basic totals.
Costs are per unit per side, deducted on every closed trade. Python point value
must use your reporting currency; dynamic FX conversion is not implemented.

The scan CLI replays completed input history to reconstruct current strategy
state. `open` is a **simulated strategy position**, not a broker-account position.
No Python broker orders are sent. Monitor snapshots include VWAP, opening
levels, ATR, pending limit, position levels, direction, and confirmed regime.
Snapshots older than 15 minutes, future bars, and snapshots outside the NY
session are marked `stale`. JSON replacement is atomic.

`personality_config.yaml` registers `ny-vwap-orb-qualified` and
`ny-vwap-orb-open` through the existing generic JSON adapter. Both the story
and instrument monitor consume these feeds. Missing output yields no signals;
files older than 15 minutes are ignored. Run the scan command after each new
five-minute candle using your data export/provider. This change does not install
a data-export job or restart the running daemon. Symbol names must match the
monitor universe; add `symbol_map` in its config when provider names differ.

### Historical execution assumptions

Orders become eligible on the next candle after qualification. Limit gaps may
fill at a better opening price. Stops gapping adversely fill at the opening
price. Favorable target gaps receive the target price. If stop and target both
occur on one OHLC bar, Python assumes stop first. On the entry bar, stop is
eligible immediately, but target is deferred to the next bar because the high
or low may precede the fill. This conservative convention can differ from tick
results. Python has fees but no bid/ask spread, slippage model or liquidity
model. Do not treat its results as interchangeable with real-tick MT5 results.

## TradingView

Missing/nonpositive volume no longer crashes the Pine indicator. It disables
the affected session and displays a warning. **Inputs > Volume data > Alternate
volume symbol** optionally supplies explicitly selected proxy volume weights;
blank uses chart volume. Chart prices still define VWAP/range/ATR, and proxy use
is labeled. Requested candles must match chart timestamps and are not
forward-filled. No unit-volume/TWAP substitution is made. Python/MT5 volume
policies are unchanged. See TradingView's [volume availability notes](https://www.tradingview.com/support/solutions/43000481397-the-volume-indicator-on-my-chart-looks-odd-or-displays-zero-or-n-a-values/).

Paste `VWAP_ORB.pine` into Pine Editor as a new **indicator**, save, and add it
to a standard five-minute chart. It plots session VWAP, opening range, pending
touch level, qualification markers (Q), first-touch markers (LONG/SHORT), fixed
ATR entry/stop/target reference levels, exits, and optional regime shading.
Create alerts using the named qualification, first-touch, stop, target,
end-of-day, or regime conditions. Select Once Per Bar Close. Signals are
confirmed at candle close; these are chart references, not broker fills.
The reference lifecycle uses the same conservative OHLC convention as Python.

This script is an indicator and does not submit Strategy Tester orders or
produce Strategy Tester performance. Python and MT5 retain backtesting support.
It operates on the chart symbol; use Python for a multi-symbol scanner.
The institutional project also holds the matching indicator at
`pine/indicators/vwap_orb.pine`; its previous `pine/strategies` path is synchronized
for the owner's existing editor tab.

Pine compilation and chart appearance still require TradingView validation;
there is no connected TradingView runtime in this workspace.

## MetaTrader 5

Compile `VWAP_ORB.mq5` in MetaEditor and place the EA under MQL5/Experts.
Use Strategy Tester with your symbol, M5, and **Every tick based on real ticks**
when available. Start the test before 09:30 Eastern on the first included day.
ATR seeds from up to 2,000 available completed bars. If attached mid-session,
the EA waits until the next complete session. Actual volume is used when
available, otherwise tick volume. Native broker limit orders, stops and targets
drive fills. Position sizing is fixed configurable lots, not a fixed dollar
risk percentage. Broker tick size rounds protective levels.

Set `BrokerWinterUTCOffsetHours` to the broker's winter server offset and
`BrokerDST` to its actual historical clock convention: None, European or US.
Defaults assume UTC+2 winter with European DST; **verify against your broker**.
The EA then converts server time to UTC and Eastern independently. Broker clock
settings are not a request to use Central time. Exotic broker historical clock
changes require splitting tests and correcting these inputs.

Trading outside Strategy Tester is disabled unless `AllowLiveTrading=true`.
No terminal/account settings or broker orders are changed by delivering this
source. The EA starts flat, blocks another symbol position and manages only its
own magic number. Use a unique Magic and one EA instance per symbol. Broker
rejections are logged; a rejected limit consumes that setup rather than chasing
it. Stops/targets are attached at order creation and corrected for actual fill
on the next transaction/tick processing. End-of-day close is attempted on ticks
and a one-second timer. Closed markets, disconnections and broker rejection can
prevent any platform from guaranteeing an exact 16:00 liquidation. For exchange
half-days, use session data/calendar adjustments before running this strategy;
the current owner-defined session is a normal 16:00 close.

## Validation scope and references

Unit tests use synthetic OHLCV to verify mechanics, not investment returns.
No real market-data performance run has been made. Cross-platform signal/fill
parity requires matching source bars, volume, warmup, broker timezone and tick
execution assumptions. Read `VALIDATION.md` for executed checks.

Execution references: [TradingView strategy documentation](https://www.tradingview.com/pine-script-docs/concepts/strategies/)
and [MQL5 trade request documentation](https://www.mql5.com/en/docs/trading/ordersend).

# Pine v6 ports (TradingView)

Spec: `Development/planning/specs/three-language-parity_spec.md`. Every file here mirrors its Python source
line by line and says `UNVERIFIED IN TRADINGVIEW` in its header: none has been compiled or run in
TradingView yet. Indicators only; no broker connection. Python is the source of truth where Python and the
older MQL5 scripts differ.

| Folder | Files | Python source | Chart |
|---|---|---|---|
| `daily_scanner/` | 7 `Daily_*.pine`, one per `mt5/Scripts/Daily_*.mq5` | `scanner.py` 0.13.1, cfg-0.14.1 (C1-C6 technical points, trade plan) | 1H; Daily bars built at the NY 17:00 close by default |
| `futures_scalp/` | 8 `Futures_Scalp_*.pine`, one per setup | `futures_scalp_scanner.py`, scalp-cfg-0.3.0 product profiles (HG, micros, OANDA CFDs); Double_Bottom_Top is v2.0.0 (scalp-cfg-0.4.0, msema-1 internal swings) | 5m; FFMA and One Minute Range Break use 1m |
| `scalping_system/` | 5 `scalp_<method>.pine` | `scalping_system` strategies, all three modes | 1m (5m setup bars built inside the script) |
| `fib_swing/` | `fib_confluence_swing_fcs_1_1_0.pine` | `fib_swing/engine.py` fcs-1.1.0 (owner playbook, decision 0010; stop ≥ 0.5 ATR, cfg-0.23.0) | 1H / 2H / 4H; **not yet validated** (fcs-1.0.0 compiled 2026-12-09) |

`daily_scanner/` and `scalping_system/` are generated: edit `daily_template.pine.txt` / `build_pine.py`, then
run `python build_pine.py` in that folder (`scalping_system/build_pine.py` takes the output folder as its argument).

To verify one: paste it into the TradingView Pine editor, fix any compile error in the generator rather than
the generated file, compare the plotted values on a few bars against the Python output, then remove the
`UNVERIFIED` line. Each header lists what is not reproduced and the constructs least certain to compile.

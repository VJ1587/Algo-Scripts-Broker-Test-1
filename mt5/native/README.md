# Native MQL5 ports (third language)

Spec: `Development/planning/specs/three-language-parity_spec.md`. Signal-only MQL5 Scripts that recompute
the Python logic from price bars: no orders, no includes. The existing scripts in `../Scripts/` are unchanged.

Status 2026-10-23: all files compile with 0 errors and 0 warnings, and a plain-Python transliteration of each
matched its Python reference. None has run in MT5 yet (`PARITY: pending`).

| Script | Python source | Parity data |
|---|---|---|
| `Scripts/Gold_ES_Scaling_Native.mq5` | `gold_es_scaling/strategy.py` 2.8.0 (one symbol, 15m chart plus 2H, 4H, D, W) | Real FX bars (GBPJPY, USDJPY, EURUSD) with an FX-scaled profile. No real 15m gold or ES history is cached, so this proves code parity, not gold or ES behaviour |
| `Scripts/Scalp_<method>_Native.mq5` for trend, regular_ma, far_ma, base, double | `scalping_system` strategies, modes legacy_static, fixed_atr, adaptive | None yet. No real 1m bars exist in the workspace; each case has `fixtures: []` and ready `pending_fixtures` for an `eurusd_1m.csv` of 25+ weekdays |

- `fixtures/`, `parity/ref/`, `parity/cases/` as in the ITS repo; exporters `parity/gold_es_reference.py`
  and `parity/scalping_reference.py`.
- The five scalping scripts are generated: edit `build_scalp/scalp_template.mq5.txt` or
  `build_scalp/build_scalp_native.py`, then `python build_scalp/build_scalp_native.py Scripts` and recompile
  with `-Group algo_scalping`.
- Compile and check with `Development\ops\scripts\mt5-compile.ps1` and `Development\ops\scripts\mt5_parity.py`
  (test terminal only; see the ITS `mt5/native/README.md`).

Scalping defaults follow DEMO_FX (tick and spread 0.00001, tick volume, so VWAP is empty) and one session per
UTC date (00:00 to 24:00). On real FX data, set a liquid-hours session window or the adaptive profile may never
become ready, and set the broker's real spread.

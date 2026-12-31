# Original-risk snapshots and path collection

2026-10-20 | Gate snapshot integration 0.2.0.

`risk_journal.py` is a standard-library SQLite store. The gate captures a prospective original-stop/contract-value intent after existing CONFIRM and before approval/submission. Missing contract values or a persistence failure block the ticket. Broker confirmation, permissions and the Blaze manual-only path remain unchanged.

The existing journal CSV writer stays the only writer of `logs/trade_journal.csv`. `scanner.py` can enrich that export from immutable fill bindings and append sampled open-P&L observations. Set `journal.risk_account_id` only after verifying the identity mapping. No configuration value or scheduled process was changed by this task.

Full setup, JSON fields and commands are in [the controls guide](../institutional_trading_system/docs/TRADING_CONTROLS_IMPLEMENTATION.md). Module CLI:

```powershell
..\..\.venv\Scripts\python.exe risk_journal.py --database logs/original_risk.sqlite --record-intent path/to/prospective-intent.json
..\..\.venv\Scripts\python.exe risk_journal.py --database logs/original_risk.sqlite --bind-fill path/to/verified-initial-fill.json
```

Fill binding requires original intent, account/position IDs, complete initial entry/quantity, original fill time, evidence reference and verified account-currency value per point at fill with its own evidence reference. It never uses the current trailing stop. Exact bindings are idempotent; conflicts are blocked. Netting, scale-ins, partial initial fill sets and truncated/mismatching broker records need explicit reconciliation. They do not silently receive R values.

Unknown legacy risk stays blank. Partial exits keep the original denominator; realized trade R is output only when closed. Sampled open P&L lacks exact intrabar order and estimated future exit costs, so it is labeled accordingly and cannot alone validate a time stop.

Account-aware sizing/reservations live in the canonical institutional risk module. They are offline research requests with executable=false and are not plugged into this gate as a new broker authorization. The existing Blaze-specific preflight remains separate; do not copy synthetic examples or legacy 2%/5% tickets into a tighter account policy.

Validation: 159 scanner/gate/Blaze/VWAP integration checks passed on the compatibility run; 129 scanner/gate/snapshot checks passed after the final fill-contract refinement. Python compilation passed. One existing manual test fixture now supplies contract value because unknown-value tickets intentionally fail closed. Existing unrelated scanner/gate/user changes were preserved.

```powershell
..\..\.venv\Scripts\python.exe -m pytest tests/test_trade_gate.py tests/test_risk_journal.py tests/test_scanner.py tests/test_blaze_manual.py tests/test_vwap_orb_integration.py --basetemp output/trading-controls-compatibility -q -p no:cacheprovider
..\..\.venv\Scripts\python.exe -m pytest tests/test_risk_journal.py tests/test_trade_gate.py --basetemp output/controls-final-fill-checks -q -p no:cacheprovider
```

Final regression: `..\..\.venv\Scripts\python.exe -m pytest tests/test_risk_journal.py tests/test_trade_gate.py tests/test_scanner.py --basetemp output/controls-final-evidence -q -p no:cacheprovider` -> 129 passed in 63.61s.

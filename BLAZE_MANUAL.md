# $100K Blaze DXtrade: manual trading profile v1

This is the operating profile for the user's first prop account. It creates local manual-review reports; it never connects to DXtrade/MT5 or sends orders. Snapshot/quote inputs must be supplied from the actual account. No valid live account snapshot has been supplied or validated yet.

The screenshot shows $100K, DXtrade, $575.85 and 90% split, Weekend Hold, Payout Protector and balance-based daily drawdown. Daily access is separately user-reported, not visible in that screenshot. Profile rules are for Blaze Instant, requiring dashboard verification; the payment screenshot alone does not establish the contract's drawdown model.

## Operating rules

| Control | Setting |
|---|---|
| Execution | Manual only; single entry; no automatic order/copy/token trade |
| Initial allocation | $100,000 |
| Overall rule | Fixed $4,000 allowance trailing highest closed balance, capped at $100K; first payout locks floor at $100K |
| Firm daily reference | 2% of session starting balance, assuming purchased balance-based add-on is active |
| Internal daily outer ceiling | 1% of session starting balance |
| Routine daily equity-loss stop | $300 |
| Weekly equity-loss stop | $600 from recorded weekly starting equity |
| Initial risk per idea | At most $100, further reduced by supported risk and available headroom |
| Combined initial stop risk | At most $250 including pending orders |
| Execution reserve | $200 kept above the strictest current floor |
| Additional risk cap | At most 5% of remaining overall headroom |
| Payout concentration | Best day <=20% of net payout-period profit; plan toward <=15% |
| Split | 90/10; gross withdrawal includes both shares |
| Retained profit reserve | Proposed $4,000 after withdrawal; a planning minimum, not proven sufficient |
| News | Existing strategy's +/-30-minute entry buffer, verified immediately before entry |

These are conservative house ceilings, not validated optimal parameters. With a $300 routine stop and $200 reserve, a fresh account has $100 for a new idea. After a $100 equity loss there may be no remaining entry budget that day. That is intentional: the 1% outer ceiling is not a daily spending target. Additional existing loss exposure can reduce the budget further. Stops and reserves do not guarantee fills during gaps.

The user must update highest closed balance after every realized gain/partial close, including any earlier higher peak, even if current balance has since fallen. Confirm the firm's exact 17:00 New York/DST convention. Fresh snapshots are accepted for 60 seconds and quotes for 30 seconds. The news verification is accepted for five minutes, still requiring explicit affected-symbol clearance and distance from restricted events. Calendar absence is not interpreted as clear news.

## Strategy approach

- Keep original scanner confluence and indicator parameters. A setup grade is separate from account eligibility. Use existing qualified setups only; an R:R grade is not a positive-edge certificate.
- Preserve structural invalidation and target prices; reduce lots to fit dollar risk. Do not move a stop farther away after entry. Cost-adjusted TP1 R:R must be at least 1:1 to pass the minimum house gate; meeting it does not establish profitability.
- Use one entry. The old retracement ladder is not enabled for this profile because adding as a trade loses needs reconciliation with the averaging-down prohibition. No martingale, stop-risk override or recovery sizing.
- Treat simultaneous gold/FX/index positions sharing the same USD or risk thesis as one combined risk decision. Existing symbol volume, margin and all pending orders count. The calculator additionally limits a new order to half current free margin.
- S1/S4 gold remain research candidates with small samples. Do not execute duplicate gold signals as independent risk allowances. S2's native intraday variant needs its own evidence; S6 is outside this first pilot pending stronger evidence. Missing required macro/COT context blocks that thesis.
- Weekend Hold preserves the planned swing holding period if confirmed for the instrument; gaps/swaps/news and other rules still apply. Balance-based daily drawdown changes the daily reference, not the overall trail or daily percentage.
- Daily payout access is optional; do not flatten sound runners merely to request a payout. Payout Protector preserves only eligible profits under its terms and does not raise allowable risk or keep an account alive after breach.
- Do not automatically open and immediately close 0.01 lots on quiet days. The documented inactivity interval is 30 days, and permission/qualification of that pattern remains unverified. Genuine qualified trades take precedence; avoid buying a second account just to park it.

## Pre-entry checklist

1. Confirm signal thesis and current bar availability, entry/stop/target and holding period; ensure this is a documented qualified setup.
2. Capture fresh account balance, equity, high-water mark, exact current reset reference and dashboard loss floors. Account for current open/pending initial stop risk AND additional possible loss from current equity. A missing stop blocks new risk.
3. Capture actual DXtrade executable bid/ask, USD value per full price unit per lot, minimum/step/max lots, free margin, margin per lot and full round-turn execution/financing allowances. For crosses, convert into USD. Research futures contract values do not substitute for CFD specifications.
4. Check current news and upcoming rollover/Friday plans. The scanner's two-hour cycle is not an execution-time check. Do not remove protective stops to avoid a restricted fill. Resolve exit/SL/TP news rules with the firm.
5. Run the calculator. Any block means no entry through this profile. No override is offered. A passing report is manual review of supplied inputs, not permission from the firm or proof that market fills will match.
6. Place the approved-size trade manually only after reviewing the report. Log actual fill, cost, stop, target, thesis, adverse excursion, intraday lows and decisions. The tool cannot enforce what is entered directly on DXtrade.

## Run the calculator

From this repository, copy the example JSONs into an ignored local folder such as `data/blaze_manual/` and replace every null/false verification with actual measured/verified values. Do not add passwords, account numbers or keys. Templates intentionally block; they are not live examples or values to paste into a trading terminal.

```powershell
& '../../.venv/Scripts/python.exe' blaze_manual.py --state data/blaze_manual/state.json --proposal data/blaze_manual/proposal.json --output output/blaze_manual/entry
```

Open `output/blaze_manual/entry/preflight.html`. The JSON contains the same checks and suggested maximum lots. Entry is the executable ask for a long or bid for a short, with exit-side structural stop/target levels. This distance already includes spread: do not add spread again. Commission, slippage and financing are explicit separate USD allowances per lot. The supported risk ceiling is a house/edge ceiling, never an invented probability or permission to exceed $100.

The tool does not persist or update the real account state. Refresh manually from the platform after fills, realized gains, losses, reset or payout. An account's currently active dashboard floor prevails; a mismatch blocks the calculator until the rules/reference are reconciled.

## Partial-profit review

Use the existing structural TP1 as a review level, not a new automatic fixed-R target. Fill `blaze_manual_partial.example.json` with current position data, executable exit quote, mark P&L and verified closing costs:

```powershell
& '../../.venv/Scripts/python.exe' blaze_manual.py --state data/blaze_manual/state.json --partial-position data/blaze_manual/position.json --output output/blaze_manual/partial
```

At a reached TP1, the tool flags PARTIAL_REVIEW and projects 25%/50% alternatives rounded down to venue steps; it omits splits that violate minimum remaining size. It shows the resulting balance, equity, overall floor/headroom and potential next daily reference. It does not select a winner, move a stop or close any position.

Realizing profit moves floating profit into balance; only fees change equity at the same mark. This can lift the trailing floor while reducing remaining market exposure. Compare the unchanged exit with each partial variant on actual paths and costs. A higher win rate alone is not a sufficient reason to adopt partials. Journal the selected plan before the trade so execution does not become ad hoc profit cutting.

## Payout review

Supply verified payout-period NET profit/best day, a verified gross-equivalent minimum (the public $100 versus 1% and gross/net wording conflicts), flat/no-pending confirmation and the firm's payout-day daily-reference handling:

```powershell
& '../../.venv/Scripts/python.exe' blaze_manual.py --state data/blaze_manual/state.json --gross-payout 1000 --output output/blaze_manual/payout
```

This is a hypothetical gross deduction, not a withdrawal submission. $1,000 gross pays $900 and removes $1,000 from the account. First payout locks the overall floor at $100K. The calculator conservatively retains current daily/weekly floors; it may block a payout even when the firm adjusts reference levels. Reconcile the actual adjustment before using updated post-payout state. Never reset high-water history or daily/weekly loss budgets by hand to fabricate new room. Record actual deposits/withdrawals separately from trading P&L; any flow-adjusted session/weekly references must be verified and documented.

The routine policy favors building retained profit and qualifying net consistency before taking cash. Daily access does not improve eligibility. No first-payout deadline or profitability target is promised by this profile.

## Legacy gate protection

`accounts.blaze.example.yaml` identifies this account as `risk_profile: blaze_100k_manual`, manual, with algo disabled. When explicitly tagged or identified as `blaze_100k_manual`, `trade_gate.py` refuses its legacy 2%/5% sizing, ladder and order path and directs the user here. Other existing accounts/research settings are unchanged. Your actual accounts.yaml has not been read or edited; use this dedicated example with `--accounts accounts.blaze.example.yaml` if invoking the old gate, or tag the real local account before ever using it there. The standalone calculator requires no accounts.yaml.

## Verification and remaining evidence

Tests cover rounding, total risk, margin, stale quotes/sessions, dashboard mismatches, news, activity-only orders, no overrides, partial-profit floors and 90/10 payouts. Input templates block until real values are provided. No rule profile can create a trading edge or prevent gap losses. The remaining evidence is a realistic intraday portfolio replay plus a forward manual journal including all costs and payout cycles. Existing frozen daily strategy rankings remain research only.

Sources reviewed in the prior audit are linked in `Trading/investing/2026-10-blaze-one-percent-manual-evaluation.md` and the archived help-center review. Confirm the purchased account's actual contract/dashboard if anything differs.

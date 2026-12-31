"""Closed-ledger Blaze Instant screen. Never an intraday compliance certificate."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape
import json
from pathlib import Path

import pandas as pd

START = 100_000.0
RISKS = (.001, .0025, .005, .01, .02)
COSTS = (.02, .05, .10)


def trading_day(timestamp):
    local = pd.Timestamp(timestamp).tz_convert('America/New_York')
    # Subtract wall-clock hours, rather than elapsed hours across a DST boundary.
    return (local.tz_localize(None) - pd.Timedelta(hours=17)).date()


def events_from_trades(trades):
    required = {'entry_time', 'exit_time', 'gross_r'}
    if not required.issubset(trades):
        raise ValueError(f'Missing columns: {required - set(trades)}')
    t = trades.copy()
    for name in ('entry_time', 'exit_time'):
        if any(pd.Timestamp(x).tzinfo is None for x in t[name]):
            raise ValueError('Explicit timestamp timezones required')
        t[name] = pd.to_datetime(t[name], utc=True)
    if (t.exit_time < t.entry_time).any() or not t.gross_r.map(lambda x: pd.notna(x) and abs(x) < float('inf')).all():
        raise ValueError('Invalid trade times or payoff')
    return [(stamp.isoformat(), trading_day(stamp), float(g.gross_r.sum()), len(g))
            for stamp, g in t.groupby('exit_time', sort=True)]


def screen(events, risk, cost=.05, payouts=False, reserve=4000., minimum=1000.,
           starting=START, daily_fraction=.02):
    """Fixed original-capital dollars per R; flat-mark assumption between exits.

    Equal timestamps are atomic; internal execution order cannot be recovered.
    Payouts are instantaneous hypothetical approvals after eligible exit events.
    """
    import math
    if not all(math.isfinite(x) for x in (starting, risk, cost, reserve, minimum, daily_fraction)):
        raise ValueError('Nonfinite configuration')
    if starting <= 0 or risk <= 0 or not 0 < daily_fraction < 1 or min(cost,reserve,minimum)<0:
        raise ValueError('Invalid account/risk configuration')
    balance = high = starting
    overall = starting * .96
    daily_floor = starting * (1-daily_fraction)
    day = None
    period = defaultdict(float)
    previous_payout = None
    gross_paid = 0.
    payout_count = processed = 0
    first_eligible = None
    minimum_headroom = min(starting*.04,starting*daily_fraction)
    period_net = period_best = 0.
    breach = None
    last_time = None
    for stamp, event_day, gross_r, count in events:
        if event_day != day:
            daily_floor = balance * (1-daily_fraction)
            day = event_day
        pnl = (gross_r - count * cost) * starting * risk
        balance += pnl
        processed += count
        last_time = stamp
        previous_day_profit = period[day]
        period[day] += pnl
        period_net += pnl
        if previous_day_profit > 0 and previous_day_profit == period_best and pnl < 0:
            period_best = max(0.,max(period.values()))
        else:
            period_best = max(period_best,period[day])
        high = max(high, balance)
        overall = max(overall, min(starting, high - starting*.04))
        headroom = balance - max(overall, daily_floor)
        minimum_headroom = min(minimum_headroom, headroom)
        violations = []
        if balance <= overall + 1e-8:
            violations.append('overall')
        if balance <= daily_floor + 1e-8:
            violations.append('daily')
        if violations:
            breach = '+'.join(violations)
            break
        net = period_net
        best = period_best
        consistent = net > 0 and best <= .2 * net + 1e-8
        # This measures consistency only, not all payout conditions.
        if consistent and first_eligible is None:
            first_eligible = stamp
        if payouts and consistent and (previous_payout is None or
                (pd.Timestamp(stamp) - previous_payout).total_seconds() >= 30 * 86400):
            withdraw = balance - starting - reserve
            if withdraw >= minimum - 1e-8:
                balance -= withdraw
                gross_paid += withdraw
                payout_count += 1
                previous_payout = pd.Timestamp(stamp)
                overall = starting
                # No assumption that a payout lowers the established daily floor.
                period.clear()
                period_net = period_best = 0.
                minimum_headroom = min(minimum_headroom, balance - max(overall, daily_floor))
                if balance <= max(overall, daily_floor) + 1e-8:
                    breach = 'payout_floor'
                    break
    net = sum(period.values())
    best = max([0.] + list(period.values()))
    return {'ledger_result': 'MODELED_BREACH' if breach else 'NO_CLOSED_LEDGER_BREACH',
            'breach_rule': breach, 'first_breach_time': last_time if breach else None,
            'processed_trades': processed, 'ending_balance': balance,
            'total_loss_floor': overall, 'minimum_observed_headroom': minimum_headroom,
            'retained_profit': balance - starting, 'gross_paid': gross_paid,
            'trader_cash_80pct': gross_paid * .8, 'payout_count': payout_count,
            'period_net_profit': net, 'best_day_profit': best,
            'consistency_ratio': best / net if net > 0 else None,
            'first_consistency_met_time': first_eligible}


def exposure_flags(trades):
    entries = pd.to_datetime(trades.entry_time, utc=True).sort_values()
    exits = pd.to_datetime(trades.exit_time, utc=True)
    spans = 0
    for entry, exit_ in zip(pd.to_datetime(trades.entry_time, utc=True), exits):
        # Assumed session timestamps only: indicate need for Friday repricing.
        local = entry.tz_convert('America/New_York')
        friday = local.normalize() + pd.DateOffset(days=(4-local.weekday()) % 7)
        cutoff = friday + pd.Timedelta(hours=15, minutes=45)
        if cutoff < local:
            cutoff += pd.DateOffset(days=7)
        spans += int(entry <= cutoff < exit_)
    return {'friday_cutoff_spanning_trades': spans,
            'entry_gaps_ge_30_days': int((entries.diff() >= pd.Timedelta(days=30)).sum()),
            'max_entry_gap_days': float(entries.diff().dt.total_seconds().max()/86400) if len(entries)>1 else None,
            'simultaneous_exit_groups': int(exits.duplicated().sum())}


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    matrix = args.matrix.resolve()
    frame = pd.read_csv(matrix/'matrix.csv').fillna('')
    tested = frame[(frame.status == 'TESTED_EXPLORATORY') & (frame.trade_file != '')]
    results, fingerprints = [], {}
    for _, cell in tested.iterrows():
        trade_path = Path(cell.trade_file)
        if not trade_path.exists():
            raise FileNotFoundError(trade_path)
        fingerprints[str(trade_path)] = digest(trade_path)
        trades = pd.read_csv(trade_path)
        events = events_from_trades(trades)
        flags = exposure_flags(trades)
        meta = {k: cell.get(k, '') for k in ('subject', 'kind', 'instrument', 'asset', 'exit', 'outside_original_instruments')}
        meta.update(flags, recorded_trades=len(trades),
                    venue_mapping='FX_CATEGORY_ONLY_SYMBOL_UNVERIFIED' if cell.asset == 'FX' else 'BLAZE_SYMBOL_MAPPING_UNVERIFIED',
                    certification='UNASSESSED_INTRADAY_NEWS_COSTS_MARGIN_WEEKEND_INACTIVITY')
        for risk in RISKS:
            for cost in COSTS:
                for payouts in (False, True):
                    results.append({**meta, 'risk_fraction': risk, 'dollars_per_r': START*risk,
                        'modeled_cost_r': cost, 'payout_policy': 'retain_4000_30days' if payouts else 'none',
                        **screen(events, risk, cost, payouts)})
    result = pd.DataFrame(results)
    result.to_csv(output/'results.csv', index=False)
    coverage = frame.groupby(['kind', 'subject', 'status']).size().rename('cells').reset_index()
    coverage.to_csv(output/'coverage.csv', index=False)
    manifest = {'starting_balance': START, 'overall_allowance': 4000, 'daily_fraction': .02,
        'consistency_fraction': .2, 'risks': RISKS, 'costs_r': COSTS,
        'payout_assumptions': {'profit_reserve':4000, 'gross_minimum':1000, 'days':30, 'trader_split':.8},
        'source_matrix':str(matrix), 'matrix_sha256':digest(matrix/'matrix.csv'),
        'source_sha256':digest(__file__), 'trade_sha256':fingerprints,
        'limitations':['Daily-cache timestamps are assumed, not broker event times.',
            'Zero floating P&L between exit events is a restricted ledger assumption, not observed equity.',
            'No news calendar, Friday forced-close prices, executable costs, margin or symbol mapping.',
            'No portfolio combination or intraday breach certification; cells are independent accounts.',
            'Inactivity and Friday flags are separate; no invented forced exits or activity.',
            'Fixed original-capital risk; no compounding. Both payout policies use unchanged historical trades.',
            'Payout schedule is evaluated after exits only, hypothetical instant approval; fees excluded.',
            'Same-time exits are atomic, within-group ordering unknown.',
            'No bootstrap probabilities: historical outcomes across unequal horizons are not future probabilities.'],
        'rules_sources':[
            'https://help.blazefunded.com/en/articles/17604683-how-do-you-calculate-the-maximum-trailing-drawdown-for-blaze-instant',
            'https://help.blazefunded.com/en/articles/17604885-how-do-you-calculate-the-daily-loss-limit-for-blaze-instant',
            'https://help.blazefunded.com/en/articles/17604915-how-does-the-20-consistency-requirement-work',
            'https://help.blazefunded.com/en/articles/17603773-how-does-a-payout-affect-maximum-drawdown-on-blaze-and-blaze-pro-accounts']}
    (output/'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    selected = result[(result.kind=='strategy') & (result.modeled_cost_r==.05) & (result.payout_policy=='none')]
    summary = selected.groupby(['subject', 'risk_fraction']).agg(cells=('ledger_result','size'),
        modeled_breaches=('breach_rule',lambda x:x.notna().sum()),
        median_ending_balance=('ending_balance','median')).reset_index()
    summary.to_csv(output/'strategy_summary.csv',index=False)
    lines = ['# $100K Blaze Instant: historical closed-ledger screen', '',
        f'{len(tested)} recorded strategy/indicator cells; {len(results)} sizing/cost/payout scenarios.', '',
        '**No strategy is certified compliant.** Intraday equity and calendar inputs are missing. A modeled breach is a failure of the assumed ledger; a surviving ledger is only a candidate for further testing.', '',
        'Each cell is a separate account. Risk is fixed dollars per R on original $100K. Default modeled expense is 0.05R, with 0.02/0.10R sensitivities. No add-ons assumed.', '',
        '## Full-strategy results at 0.05R cost, no payouts', '',
        '| Strategy | Risk per trade | Cells | Modeled breaches | Median terminal balance at breach or end |',
        '|---|---:|---:|---:|---:|']
    for _, row in summary.iterrows():
        lines.append(f"| {row.subject} | {row.risk_fraction:.2%} | {row.cells} | {row.modeled_breaches} | ${row.median_ending_balance:,.0f} |")
    lines += ['', '## Limitations', ''] + ['- '+x for x in manifest['limitations']]
    lines += ['', '## Rules', ''] + ['- '+x for x in manifest['rules_sources']]
    report = '\n'.join(lines)
    (output/'REPORT.md').write_text(report, encoding='utf-8')
    display = result[(result.kind=='strategy') & (result.modeled_cost_r==.05)]
    columns=['subject','instrument','risk_fraction','payout_policy','ledger_result','breach_rule',
        'first_breach_time','ending_balance','trader_cash_80pct','payout_count','friday_cutoff_spanning_trades',
        'entry_gaps_ge_30_days','consistency_ratio','venue_mapping']
    page = '<!doctype html><meta charset="utf-8"><title>Blaze Instant $100K screen</title><style>body{font:15px system-ui;margin:28px;color:#152330}table{border-collapse:collapse;font-size:12px}td,th{padding:7px;border:1px solid #ccc}th{position:sticky;top:0;background:#e8eef5}pre{white-space:pre-wrap}input{padding:10px;width:450px}</style>'
    page += '<pre>'+escape(report)+'</pre><h2>Full-strategy scenarios at 0.05R cost</h2><p>Search strategy, symbol, sizing or payout policy. Complete indicator and cost results are in results.csv.</p><input id="q" placeholder="Filter rows" oninput="document.querySelectorAll(\'tbody tr\').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(this.value.toLowerCase()))">'
    page += display[columns].to_html(index=False, escape=True, float_format=lambda x:f'{x:,.4f}')
    (output/'report.html').write_text(page, encoding='utf-8')
    print(report)


if __name__ == '__main__':
    main()

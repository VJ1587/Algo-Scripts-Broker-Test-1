"""Manual risk-policy sensitivity; activity expenses are assumptions, not fills."""
import argparse
from bisect import bisect_right
from collections import defaultdict
from html import escape
import json
from pathlib import Path

import pandas as pd

from .blaze_instant import digest, events_from_trades, screen, trading_day


def activity_stamps(trades, end):
    """Weekday execution-free dates; no claim of exchange sessions or permission."""
    times=pd.concat([pd.to_datetime(trades.entry_time,utc=True),pd.to_datetime(trades.exit_time,utc=True)])
    execution_days={x.tz_convert('America/New_York').date() for x in times}
    start=min(execution_days)
    candidates=pd.date_range(start,pd.Timestamp(end).date(),freq='B')
    return [(day+pd.Timedelta(hours=12)).tz_localize('America/New_York').tz_convert('UTC')
        for day in candidates if day.date() not in execution_days]


def augmented_events(events, stamps, dollars_per_r, cost_r, activity_cost):
    rows=[(stamp,day,gross-count*cost_r,count) for stamp,day,gross,count in events]
    if activity_cost:
        stamp_days=[s if isinstance(s,tuple) else (s.isoformat(),trading_day(s)) for s in stamps]
        rows.extend((stamp,day,-activity_cost/dollars_per_r,0) for stamp,day in stamp_days)
    # All timestamps here are normalized UTC ISO strings with explicit +00:00.
    rows.sort(key=lambda e:e[0])
    return rows


def fx_lots(risk_dollars, stop_pips, pip_value_per_lot, spread_pips,
            commission_rt_per_lot, slippage_pips=0, step=.01):
    """Round down; pip value must already be converted to account currency."""
    from decimal import Decimal, ROUND_FLOOR
    from math import isfinite
    vals=(risk_dollars,stop_pips,pip_value_per_lot,spread_pips,commission_rt_per_lot,slippage_pips,step)
    if not all(isfinite(v) for v in vals) or min(risk_dollars,stop_pips,pip_value_per_lot,step)<=0 or min(spread_pips,commission_rt_per_lot,slippage_pips)<0:
        raise ValueError('Invalid sizing inputs')
    r,s,p,spread,commission,slip,q=[Decimal(str(x)) for x in vals]
    return float(((r/((s+spread+slip)*p+commission))/q).to_integral_value(rounding=ROUND_FLOOR)*q)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); args.output.mkdir(parents=True,exist_ok=True)
    frame=pd.read_csv(args.matrix/'matrix.csv')
    cells=frame[(frame.kind=='strategy') & (frame.status=='TESTED_EXPLORATORY') &
        (frame.outside_original_instruments.astype(str).str.lower()=='false')]
    rows=[]; hashes={}
    for _,cell in cells.iterrows():
        path=Path(cell.trade_file); hashes[str(path)]=digest(path)
        full=pd.read_csv(path)
        for window in ('full_history','recent_2024_10_12'):
            trades=full if window=='full_history' else full[pd.to_datetime(full.entry_time,utc=True)>=pd.Timestamp('2024-10-12',tz='UTC')]
            if trades.empty: continue
            events=events_from_trades(trades)
            stamps=activity_stamps(trades,'2026-10-09')
            stamp_days=[(s.isoformat(),trading_day(s)) for s in stamps]
            for dollars in (100,250,500):
                for cost in (.02,.05,.10):
                    for activity_cost in (0,.17,.50,1.):
                        e=augmented_events(events,stamp_days,dollars,cost,activity_cost)
                        for starting in (100000,250000):
                            for daily in (.01,.02):
                                outcome=screen(e,dollars/starting,cost=0,starting=starting,daily_fraction=daily)
                                processed_stamps=bisect_right(stamps,pd.Timestamp(outcome['first_breach_time'])) if outcome['first_breach_time'] else len(stamps)
                                rows.append({'subject':cell.subject,'instrument':cell.instrument,'window':window,
                                    'starting_balance':starting,'dollars_per_r':dollars,'strategy_cost_r':cost,
                                    'daily_fraction':daily,'activity_round_trip_cost':activity_cost,
                                    'strategy_trades_available':len(trades),
                                    'activity_trades_through_stop':processed_stamps if activity_cost else 0,
                                    'activity_expense_through_stop':processed_stamps*activity_cost,
                                    **outcome})
    r=pd.DataFrame(rows); r.to_csv(args.output/'results.csv',index=False)
    manifest={'matrix_sha256':digest(args.matrix/'matrix.csv'),'engine_sha256':digest(Path(__file__).with_name('blaze_instant.py')),
        'source_sha256':digest(__file__),'trade_sha256':hashes,
        'assumptions':['Independent accounts, same dollar risk; no switching/copying/execution simulation.',
            'Original-design native daily cells only; no retuning signals or combined portfolio.',
            'Zero floating P&L at reset and between exits; daily floor is a ledger threshold, not an enforced stop-loss replay.',
            '4% trailing based on closed balance, capped at original balance; balance-only daily reference.',
            '1% internal policy compared with 2% control; daily flags at 1% indicate internal-policy failure, not a claim of a firm 2% breach. Consistency is 20%; no payout withdrawals.',
            'Activity cost scenarios are illustrative. Positive cost means one assumed 0.01-lot round trip each New York calendar weekday with no recorded entries/exits, through October 9, 2026; holidays/news/permission unverified.',
            'Synthetic noon New York timestamps locate expenses only; no market prices/profits are fabricated.',
            'No intraday compliance certificate, loss probability or manual performance forecast.',
            'Fresh spread-page fetch returned HTTP403; cached page only states as-low-as 0.1 pips, not verified average spreads.']}
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    selected=r[(r.strategy_cost_r==.05)&(r.daily_fraction==.01)&(r.dollars_per_r==100)&(r.activity_round_trip_cost.isin([0,.17]))]
    fields=['window','subject','instrument','starting_balance','activity_round_trip_cost','ledger_result','breach_rule','retained_profit','consistency_ratio','activity_expense_through_stop']
    selected[fields].to_csv(args.output/'selected_100_dollar_risk.csv',index=False)
    text='# 1% daily / 4% trailing / 20% consistency sensitivity\n\nNo full compliance or profitability pass is established. Costs and equity paths remain incomplete.\n\n'+'\n'.join('- '+a for a in manifest['assumptions'])
    (args.output/'REPORT.md').write_text(text,encoding='utf-8')
    page='<!doctype html><meta charset="utf-8"><title>Blaze 1% policy sensitivity</title><style>body{font:14px system-ui;margin:24px}pre{white-space:pre-wrap}table{border-collapse:collapse;font-size:12px}td,th{padding:6px;border:1px solid #ccc}</style><pre>'+escape(text)+'</pre><p>Selected scenarios: $100 fixed risk, 0.05R modeled strategy costs. Every result is a separate ledger. Complete sensitivities: results.csv.</p>'+selected[fields].to_html(index=False,float_format=lambda x:f'{x:,.3f}')
    (args.output/'report.html').write_text(page,encoding='utf-8')
    print('Scenarios:',len(r)); print(selected[fields].to_string(index=False))


if __name__=='__main__': main()

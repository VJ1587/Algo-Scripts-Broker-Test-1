"""Recent-window sensitivity for the native strategy cells, same restricted ledger."""
import argparse
import json
from pathlib import Path

import pandas as pd

from .blaze_instant import RISKS, digest, events_from_trades, screen


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--since',default='2024-10-12')
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    frame=pd.read_csv(args.matrix/'matrix.csv')
    cells=frame[(frame.kind=='strategy') & (frame.status=='TESTED_EXPLORATORY')]
    rows=[]
    hashes={}
    since=pd.Timestamp(args.since,tz='UTC')
    for _,cell in cells.iterrows():
        path=Path(cell.trade_file)
        hashes[str(path)]=digest(path)
        trades=pd.read_csv(path)
        trades=trades[pd.to_datetime(trades.entry_time,utc=True)>=since]
        if trades.empty:
            continue
        events=events_from_trades(trades)
        for risk in RISKS:
            for payout in (False,True):
                rows.append({'subject':cell.subject,'instrument':cell.instrument,'asset':cell.asset,
                    'outside_original_instruments':cell.outside_original_instruments,
                    'risk_fraction':risk,'dollars_per_r':100000*risk,'trades':len(trades),
                    'payout_policy':'retain_4000_30days' if payout else 'none',
                    **screen(events,risk,.05,payout)})
    result=pd.DataFrame(rows)
    result.to_csv(args.output/'recent_native.csv',index=False)
    (args.output/'recent_manifest.json').write_text(json.dumps({'since':args.since,
        'cutoff':'2026-10-12','cost_r':.05,'matrix_sha256':digest(args.matrix/'matrix.csv'),
        'source_sha256':digest(__file__),'engine_sha256':digest(Path(__file__).with_name('blaze_instant.py')),
        'trade_sha256':hashes,'scope':'Fresh $100K per cell on first entry on/after since; no carry-in. Same missing intraday/calendar/cost evidence. No sample selected for returns; recent window is not a sealed holdout.'},indent=2),encoding='utf-8')
    selected=result[(result.payout_policy=='none') & (result.outside_original_instruments==False)]
    print(selected[['subject','instrument','risk_fraction','trades','ledger_result','ending_balance']].to_string(index=False))


if __name__=='__main__':
    main()

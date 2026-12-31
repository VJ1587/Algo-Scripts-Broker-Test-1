"""Add a readable interpretation of the completed Blaze screen."""
from html import escape
import json
from hashlib import sha256
from pathlib import Path
import re
import sys

import pandas as pd


def main():
    out = Path(sys.argv[1])
    r = pd.read_csv(out/'results.csv')
    base = r[(r.kind=='strategy') & (r.modeled_cost_r==.05) & (r.payout_policy=='none')]
    lines = ['# Findings: $100K Blaze Instant', '',
        'This screen uses the frozen October 12 daily trade lists. It is not an intraday replay, and no full compliance pass is available.', '',
        '## FX only: closed-ledger results', '',
        'Fifteen FX instruments per native strategy, including instruments outside original design. Each instrument is a separate account; these are counts of historical cells, not breach probabilities.', '',
        '| Strategy | $100 risk: breaches / 15 | $250 risk | $500 risk | $1,000 risk | $2,000 risk |',
        '|---|---:|---:|---:|---:|---:|']
    for subject, group in base[base.asset=='FX'].groupby('subject'):
        counts = [int(group[(group.risk_fraction==risk) & (group.ledger_result=='MODELED_BREACH')].shape[0])
                  for risk in (.001,.0025,.005,.01,.02)]
        lines.append('| '+subject+' | '+' | '.join(f'{n}/15' for n in counts)+' |')
    designed = base[(base.outside_original_instruments.astype(str).str.lower()=='false') & (base.risk_fraction==.0025)]
    lines += ['', '## Original-design instruments at $250 risk per trade', '',
        '| Strategy | Instrument | Ledger result | First modeled breach | Terminal balance | Friday-spanning trades | Entry gaps >=30d |',
        '|---|---|---|---|---:|---:|---:|']
    for _, row in designed.iterrows():
        rule=row.breach_rule if pd.notna(row.breach_rule) else 'none recorded'
        breach_time=row.first_breach_time if pd.notna(row.first_breach_time) else '-'
        lines.append(f'| {row.subject} | {row.instrument} | {row.ledger_result} ({rule}) | {breach_time} | ${row.ending_balance:,.0f} | {row.friday_cutoff_spanning_trades} | {row.entry_gaps_ge_30_days} |')
    recent_path=out/'recent_native.csv'
    if recent_path.exists():
        recent=pd.read_csv(recent_path)
        recent=recent[(recent.payout_policy=='none') & (recent.risk_fraction==.005) &
            (recent.outside_original_instruments.astype(str).str.lower()=='false')]
        lines += ['', '## Recent-window sensitivity: fresh start October 12, 2024', '',
            'Only trades entered on/after that date; no carry-in positions. Ends at the frozen October 12, 2026 cutoff. Original-design instruments, $500 fixed risk, 0.05R modeled cost, no payouts. Small samples; not a sealed holdout.', '',
            '| Strategy | Instrument | Trades | Ledger result | Terminal balance at breach or end |',
            '|---|---|---:|---|---:|']
        for _,row in recent.iterrows():
            lines.append(f'| {row.subject} | {row.instrument} | {row.trades} | {row.ledger_result} | ${row.ending_balance:,.0f} |')
    native = base[base.risk_fraction==.0025]
    activity=[]
    manifest=json.loads((out/'manifest.json').read_text())
    matrix=pd.read_csv(Path(manifest['source_matrix'])/'matrix.csv')
    cells=matrix[(matrix.kind=='strategy') & (matrix.status=='TESTED_EXPLORATORY')]
    for _, cell in cells.iterrows():
        t=pd.read_csv(cell.trade_file)
        times=pd.concat([pd.to_datetime(t.entry_time,utc=True),pd.to_datetime(t.exit_time,utc=True)]).sort_values().drop_duplicates()
        gaps=times.diff().dt.total_seconds()/86400
        activity.append({'subject':cell.subject,'instrument':cell.instrument,
            'max_recorded_execution_gap_days':float(gaps.max()) if len(times)>1 else None,
            'execution_gaps_ge_30_days':int((gaps>=30).sum())})
    a=pd.DataFrame(activity)
    a.to_csv(out/'activity_gaps.csv',index=False)
    lines += ['', '## Operational constraints', '',
        f'- {int((native.friday_cutoff_spanning_trades>0).sum())}/{len(native)} native strategy/instrument cells contain trades spanning the assumed Friday cutoff. These would need different exits without Weekend Hold; their recorded profits cannot be retained unchanged.',
        f'- {int((a.execution_gaps_ge_30_days>0).sum())}/{len(a)} native cells contain gaps of at least 30 days between recorded entry/exit executions. These raise inactivity concerns even after counting exits as activity. No extra maintenance trades were invented. The firm must confirm its activity definition.',
        '- Historical horizons and sample sizes differ. Some cover roughly 20 years. Results stop at the first modeled risk breach; subsequent hypothetical profits are excluded.',
        '- The daily-floor screen assumes floating P&L is zero at reset. Multi-day mark-to-market could change its results in either direction. Overall threshold tests at exits are also incomplete between exits.',
        '- Calendar restrictions, actual DXtrade symbol availability, contract units, leverage, spread/commission/swaps and simultaneous portfolio exposure remain unassessed.',
        '- BROKER, adaptive scalp, futures scalp, daily confluence, Gold/ES scaling and S3/S5/S7 lack the required replay inputs in this frozen run. See coverage.csv.',
        '- Do not promote these strategies from this screen. A full replay needs timestamped intraday bid/ask bars, stop/target/order history, historical news, venue specifications and an explicit combined portfolio sizing policy.',
        '', '## Payout scenario', '',
        'results.csv and report.html include a separate hypothetical policy: eligible exits at least 30 days apart, 20% consistency, at least $1K gross payout, and $4K retained profit. Trader receives 80%; the entire gross amount leaves the account. First approval locks the floor at $100K. This is a disclosed policy assumption, not an optimized reserve or a verified payout quote.', '',
        'The $100K label is nominal allocation. With $4K overall and initially $2K daily loss allowance, $1K risk is 25% of the original overall allowance and 50% of the initial daily allowance per 1R stop. $2K is 50% and 100% respectively, before costs or gaps.']
    notes='\n'.join(lines)
    (out/'FINDINGS.md').write_text(notes,encoding='utf-8')
    report=out/'report.html'
    s=report.read_text(encoding='utf-8')
    marker='<!-- BLAZE_FINDINGS_START --><pre>'+escape(notes)+'</pre><hr><!-- BLAZE_FINDINGS_END -->'
    s=re.sub(r'<!-- BLAZE_FINDINGS_START -->.*?<!-- BLAZE_FINDINGS_END -->','',s,flags=re.S)
    # Remove the unmarked first-version interpretation if present.
    s=re.sub(r'<pre># Findings: \$100K Blaze Instant.*?</pre><hr>','',s,flags=re.S)
    # Prepend after the stylesheet, preserving the full machine-generated table.
    offset=s.index('</style>')+len('</style>')
    s=s[:offset]+marker+s[offset:]
    report.write_text(s,encoding='utf-8')
    (out/'findings_manifest.json').write_text(json.dumps({'source_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
        'results_sha256':sha256((out/'results.csv').read_bytes()).hexdigest(),
        'recent_results_sha256':sha256(recent_path.read_bytes()).hexdigest() if recent_path.exists() else None},indent=2),encoding='utf-8')
    print(notes)


if __name__=='__main__':
    main()

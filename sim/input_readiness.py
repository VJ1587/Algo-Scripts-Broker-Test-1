"""Attach captured input evidence to an existing report without changing rankings."""
import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path
import re

def write(report, mt5, cot, daily=None):
    report=Path(report)
    market=json.loads(Path(mt5).read_text())
    contexts=json.loads(Path(cot).read_text())
    count=Counter(r['status'] for r in market['requests'])
    total=sum(r.get('bars',0) for r in market['requests'])
    lines=[f"MT5: {len(market['symbols'])} configured FX pairs; {count.get('CAPTURED',0)}/{len(market['requests'])} timeframe captures; {total:,} closed bars.",
           f"Window: {market['start']} to {market['end']}. Timestamp convention: {market['timestamp_convention']}; raw epochs retained.",
           "Bar spreads are broker points converted to price units. They do not reconstruct historical bid/ask ticks. Historical commission, swaps and slippage remain unresolved."]
    if daily:
        history=json.loads(Path(daily).read_text())
        lines.append(f"Long daily/weekly capture: {sum(r.get('bars',0) for r in history['requests']):,} bars, {sum(r['status']=='CAPTURED' for r in history['requests'])}/{len(history['requests'])} captures. Requested start {history['start']}; inspect manifest for actual per-pair bounds.")
    cot_counts=Counter(r['status'] for r in contexts['cells'])
    lines += [f"Native S5 COT supplement: {dict(cot_counts)}. Seven USD majors evaluated with dated context; no closed trades. Cross-pair normalized COT construction remains blocked.",
              "COT shutdown release-day corrections preserve assumed intraday publication flags. This supplement explicitly allows assumed timestamps and is exploratory.",
              "Futures need individual-contract prices, expiry/first-notice calendars, execution costs and a roll ledger. Equities and option chains remain deferred.",
              "Existing rankings use the original frozen daily inputs and assumed costs. Capturing these new inputs does not award PASS or requalify those rankings."]
    evidence={'mt5_manifest':str(Path(mt5).resolve()),'cot_results':str(Path(cot).resolve()),'notes':lines}
    if daily: evidence['daily_manifest']=str(Path(daily).resolve())
    (report.parent/'input_readiness.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    panel='<section id="captured-input-readiness"><h2>New input capture and remaining gaps</h2>'+''.join('<p>'+escape(line)+'</p>' for line in lines)+'</section>'
    html=report.read_text(encoding='utf-8')
    html=re.sub(r'<section id="captured-input-readiness">.*?</section>','',html,flags=re.S)
    marker=re.search(r'<!-- SIM EXECUTIVE SUMMARY END -->',html) or re.search(r'<body[^>]*>',html)
    if not marker: raise ValueError('Report has no supported insertion marker')
    html=html[:marker.end()]+panel+html[marker.end():]
    report.write_text(html,encoding='utf-8')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',required=True)
    parser.add_argument('--mt5',required=True)
    parser.add_argument('--cot',required=True)
    parser.add_argument('--daily')
    args=parser.parse_args()
    write(args.report,args.mt5,args.cot,args.daily)

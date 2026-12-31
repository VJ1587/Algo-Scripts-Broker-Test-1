"""Nine evidence gates and self-contained HTML report."""
from html import escape
from pathlib import Path
import json
import numpy as np

GATE_NAMES = ['Sample','Chance','Cost','Luck','Stability','Season','Stress','Overfitting','Deception']


def grade(gates):
    if len(gates)!=9 or any(g['status'] not in {'PASS','FAIL','PROVISIONAL','SKIPPED','UNASSESSED'} for g in gates):
        raise ValueError('Expected nine valid gate statuses')
    if any(gates[i]['status']=='FAIL' for i in (1,2,3,7)):
        return 'FAIL'
    if gates[0]['status']!='PASS' or gates[4]['status']!='PASS':
        return 'WATCH'
    if any(gates[i]['status']!='PASS' for i in (1,2,3,7)):
        return 'WATCH'
    if all(g['status']=='PASS' for g in gates):
        return 'PASS'
    return 'HALF RISK'


def gates_from_results(report,config):
    gates = [{'number':i+1,'name':name,'status':'UNASSESSED','reason':'Required evidence not available'} for i,name in enumerate(GATE_NAMES)]
    def set_gate(i,status,reason):
        gates[i-1].update(status=status,reason=reason)
    bets = report['independent_bets']
    set_gate(1,'PASS' if bets>=100 else ('PROVISIONAL' if bets>=30 else 'FAIL'),f'{bets} independent overlapping-currency clusters')
    null = report['coin_flip']
    if 'A' in null:
        corrected = min(1,null['A']['p']*report['trial_count'])
        set_gate(2,'PASS' if corrected<=.05 else 'FAIL',f'Baseline A adjusted p={corrected:.6g}; frozen exits and overlap limitations apply')
    else:
        set_gate(2,'UNASSESSED','Trade-only payoff formula cannot certify price-replay Baseline A')
    twice = report['execution_stress']['spread_2x']['expectancy_r']
    set_gate(3,'PASS' if twice is not None and twice>0 else 'FAIL',f'2x spread net expectancy={twice}')
    risk = report['past']['risk'][f"{config['selected_risk']:g}"]
    if risk['drawdown_breach_rate'] is not None and risk['ruin_rate'] is not None:
        passed = risk['drawdown_breach_rate']<=.05 and risk['ruin_rate']<=.01
        set_gate(4,'PASS' if passed else 'FAIL',f"Drawdown breach={risk['drawdown_breach_rate']:.3%}; ruin={risk['ruin_rate']:.3%}")
    set_gate(5,'UNASSESSED','Jitter diagnostic alone cannot replace fitted walk-forward and sealed final two-year holdout')
    present = report.get('present',{})
    if present.get('status') in ('THIN','NO PRECEDENT'):
        set_gate(6,'SKIPPED',present['status'])
    elif present.get('status')=='MATCHED':
        expectation = present['weighted_expectancy_r']
        set_gate(6,'PASS' if expectation>=0 else 'FAIL',f'Conditional net expectancy={expectation:.6g}')
    set_gate(7,'UNASSESSED','Scenario dials and crisis covariance are judgments; no measured-strength calibration evidence')
    set_gate(8,'UNASSESSED','Requires aligned variant family and purged in/out-of-sample selection test')
    set_gate(9,'UNASSESSED','Stop-sweep proxy and direction corruption do not cover the full trap and feed catalog')
    return gates


def _line(values,color,width=760,height=180):
    x = np.asarray(values,float)
    if len(x)<2:
        return ''
    lo,hi = float(x.min()),float(x.max())
    points = ' '.join(f'{i*width/(len(x)-1):.2f},{height-(v-lo)/(hi-lo or 1)*height:.2f}' for i,v in enumerate(x))
    return f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Median resampled equity"><polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"/></svg>'


def _fan(fan,width=760,height=180):
    x = np.asarray(fan,float)
    if x.shape[1]<2:
        return ''
    lo,hi = x.min(),x.max()
    def points(v):
        return [(i*width/(len(v)-1),height-(n-lo)/(hi-lo or 1)*height) for i,n in enumerate(v)]
    lower,median,upper = map(points,x)
    polygon = ' '.join(f'{a:.2f},{b:.2f}' for a,b in upper+lower[::-1])
    line = ' '.join(f'{a:.2f},{b:.2f}' for a,b in median)
    return f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="5th to 95th percentile equity fan"><polygon points="{polygon}" fill="#234761"/><polyline points="{line}" stroke="#70dfb2" fill="none" stroke-width="2"/></svg>'


def _histogram(histogram, label, observed=None, width=760, height=160):
    counts,edges = map(lambda x:np.asarray(x,float),histogram)
    maximum = max(float(counts.max()),1.)
    pieces = []
    for i,count in enumerate(counts):
        barheight = count/maximum*(height-10)
        pieces.append(f'<rect x="{i*width/len(counts):.2f}" y="{height-barheight:.2f}" width="{width/len(counts)-1:.2f}" height="{barheight:.2f}" fill="#659eca"/>')
    if observed is not None:
        position = float(np.clip((observed-edges[0])/(edges[-1]-edges[0] or 1),0,1)*width)
        pieces.append(f'<line x1="{position:.2f}" x2="{position:.2f}" y1="0" y2="{height}" stroke="#f7ad66" stroke-width="3"/>')
    return f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">'+''.join(pieces)+'</svg>'


def write_report(report,directory):
    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    text = json.dumps(report,indent=2,sort_keys=True,allow_nan=False,default=str)
    (directory/'report.json').write_text(text,encoding='utf-8')
    gates = ''.join(f"<tr><td>{g['number']}. {escape(g['name'])}</td><td>{g['status']}</td><td>{escape(g['reason'])}</td></tr>" for g in report['gates'])
    scenarios = ''.join(f"<tr><td>{escape(row['name'])}</td><td>{escape(str(row.get('expectancy_r')))}</td><td>{escape(str(row.get('drawdown_breach_rate')))}</td><td>{escape(row.get('evidence',''))}</td></tr>" for row in report.get('future',{}).get('scenarios',[]))
    figures = ''.join(f'<h3>Risk {float(risk):.1%}</h3>'+_fan(data['equity_fan'])+'<p>Maximum drawdown distribution</p>'+_histogram(data['drawdown_histogram'],'Maximum drawdown') for risk,data in report['past']['risk'].items())
    null_figures = ''.join(f'<h3>Baseline {escape(key)}</h3><p>p={value["p"]:.6g}; orange line = real expectancy.</p>'+_histogram(value['histogram'],'Random twin expectancy',report['metrics']['expectancy_r']) for key,value in report['coin_flip'].items() if isinstance(value,dict) and 'histogram' in value)
    reverse = escape(str(report['reverse_stress']))
    limitations = ''.join('<li>'+escape(item)+'</li>' for item in report['limitations'])
    html = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Algo stress report</title><style>body{{font:16px system-ui;background:#101b25;color:#edf3f7;margin:auto;padding:28px;max-width:1080px}}table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{padding:10px;border-bottom:1px solid #425567;text-align:left}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}svg{{width:100%;max-height:220px}}small{{color:#bacbd6}}</style>
<h1>Algo stress test: {report['grade']}</h1><p>{escape(report['subject'])} · net expectancy {report['metrics']['expectancy_r']:.5f}R · {report['metrics']['trades']} trades · {report['independent_bets']} independent bets</p>
<p>Drawdown rule {report['config']['drawdown']}; ruin equity floor {report['config']['ruin']}. Selected risk {report['config']['selected_risk']:.1%}. Offline robustness research.</p>
<h2>Evidence gates</h2><table><tr><th>Gate</th><th>Status</th><th>Evidence</th></tr>{gates}</table>
<h2>Coin-flip twins</h2>{null_figures}<h2>Resampled equity</h2><small>Starting equity = 1; band = 5th–95th percentiles, line = median. Overlapping trades are ordered sequentially; portfolio replay is pending.</small>{figures}
<h2>Scenario grid</h2><table><tr><th>World</th><th>Net R / trade</th><th>Drawdown breach</th><th>Evidence</th></tr>{scenarios}</table>
<h2>Reverse stress</h2><p>{reverse}</p><h2>Limits on this result</h2><ul>{limitations}</ul><h2>All numerical results and run manifest</h2><details><summary>Open full record</summary><pre>{escape(text)}</pre></details></html>'''
    (directory/'report.html').write_text(html,encoding='utf-8')
    return directory/'report.html'

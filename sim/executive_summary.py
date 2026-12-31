"""Evidence-aware executive rankings and the missing-input remediation plan."""
from collections import defaultdict
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import re

NAMES={
    's1_macro_trend_continuation':'S1 · Macro trend continuation (price-only replay)',
    's2_liquidity_sweep_reversal':'S2 · Liquidity sweep reversal',
    's4_volatility_compression_breakout':'S4 · Volatility compression breakout',
    's6_statistical_mean_reversion':'S6 · Statistical mean reversion',
}
BEGIN='<!-- SIM EXECUTIVE SUMMARY START -->'
END='<!-- SIM EXECUTIVE SUMMARY END -->'
GAPS=[
    {'priority':1,'area':'Execution costs and timestamps','unlocks':'Trustworthy net performance for every strategy',
     'available':'Daily OHLC caches, scanner feed code and the approved risk thresholds',
     'work':'Capture historical bid/ask spreads or ticks, commissions, signed swap rates/triple-charge days, exact session open/close and availability timestamps; export immutable instrument-specific inputs and validate them.',
     'depends':'Existing broker/data access; a current cost schedule alone cannot reconstruct historical costs.',
     'source':'https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py'},
    {'priority':2,'area':'COT context and macro/rates','unlocks':'S5, COT indicators and the omitted S1 context gates',
     'available':'Official CFTC-format market history under institutional_trading_system/data/raw/cot/markets plus existing loaders',
     'work':'Verify report family and trader category, use actual release timestamps including holiday/delayed releases, attach COT context causally at each price close, invert USD-base readings correctly, and add dated macro inputs with matched rate tenors. Crosses need a separately documented construction.',
     'depends':'Historical release/provenance verification and native context adapters; existing files have publication_assumed flags.',
     'source':'https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm'},
    {'priority':3,'area':'Intraday and multi-timeframe prices','unlocks':'BROKER, daily confluence, five adaptive methods, futures scalp and Gold/ES scaling',
     'available':'Strategy implementations and an existing MT5/TradingView scanner integration',
     'work':'Export genuine 1m/5m/15m/1H bars as required; build 2H/4H/D/W only from complete lower-timeframe sessions. Add quote/contract/session metadata, synchronise the five scaling timeframes and preserve the shared S/A/B book. Never expand daily bars into invented intraday candles.',
     'depends':'Sufficient accessible history for each exact instrument and venue; if existing access is too shallow, a historical data source must be selected.',
     'source':'https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py'},
    {'priority':4,'area':'Futures contracts and rolls','unlocks':'Eight excluded continuous commodity histories plus ES/NQ/GC/CL research',
     'available':'Continuous front-month caches and source mappings; these retain raw-price diagnostics only',
     'work':'Acquire individual-contract bars, contract identifiers, expiries, multipliers, ticks and a documented roll calendar. Keep raw contract/level prices and a separate roll-aware P&L series; charge roll and execution costs. Re-run futures with correct asset types.',
     'depends':'Contract-history access/entitlements and an owner-agreed roll rule. No spot, CFD or cash-index substitution for a futures contract.',
     'source':'https://www.cmegroup.com/market-data/real-time-and-historical-data.html'},
    {'priority':5,'area':'Equity fundamentals and approvals','unlocks':'S3 and fundamental valuation/revision indicators',
     'available':'SEC-data-compatible models; the approved-equity universe currently has no approved companies',
     'work':'Owner approves the equity universe; ingest filings with filing/acceptance availability, corporate actions and historical prices. Add point-in-time earnings/revision estimates required by the strategy, then attach fundamentals context.',
     'depends':'Owner universe approval. SEC filings alone do not supply the complete analyst-revision history.',
     'source':'https://www.sec.gov/search-filings/edgar-application-programming-interfaces'},
    {'priority':6,'area':'Options chains','unlocks':'S7 and options gamma/strike/surface methodologies',
     'available':'Native options methodology and strategy code',
     'work':'Obtain dated chains with underlying price, expiry, strike, bid/ask, volume, open interest and IV/Greeks or enough inputs to derive them. Preserve snapshot availability and model conventions.',
     'depends':'Historical chain access and instrument coverage; a present-day chain cannot test historical decisions.',
     'source':'https://www.cmegroup.com/market-data/browse-data.html'},
    {'priority':7,'area':'Remaining adapters and qualification','unlocks':'Panel methods, causal level respect and full five-lens verdicts',
     'available':'Frozen price histories, native feature engines and the simulator modules',
     'work':'Build aligned multi-instrument panels; persist dated zone histories; add first-release event calendars and a causal scanner-state export. Reserve a fresh untouched evaluation period after this exploratory scan, run walk-forward/overfitting tests, and calibrate scenario and deception inputs.',
     'depends':'Adapter work and sufficient point-in-time evidence. Some methods are deliberately non-directional or incompatible with an asset/timeframe; those are not broken feeds.',
     'source':None},
]


def finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)


def risk_metrics(row,selected_risk):
    return row.get('risk',{}).get(f'{selected_risk:g}',{})


def sort_key(row,selected_risk):
    band=row.get('expectancy_p05_p50_p95',[])
    lower=band[0] if band and finite(band[0]) else float('-inf')
    breach=risk_metrics(row,selected_risk).get('drawdown_breach_rate')
    dd=breach if finite(breach) else float('inf')
    return (-lower,dd,-row['expectancy_r'],-row.get('trades',0),row['subject'],row['instrument'])


def evidence(row,selected_risk):
    flags=[]
    n=row.get('trades',0)
    if n<30:
        flags.append('Very thin sample (<30 trades)')
    elif n<100:
        flags.append('Provisional sample (30–99 trades)')
    else:
        flags.append('100+ trades; qualification incomplete')
    band=row.get('expectancy_p05_p50_p95',[])
    if row['expectancy_r']<=0:
        flags.append('Losing observed result')
    elif not band or not finite(band[0]) or band[0]<=0:
        flags.append('Positive mean; lower bootstrap bound is not positive')
    else:
        flags.append('Positive mean and lower bootstrap bound')
    risk=risk_metrics(row,selected_risk)
    breach,ruin=risk.get('drawdown_breach_rate'),risk.get('ruin_rate')
    if not finite(breach):
        flags.append('DD risk unavailable')
    if finite(breach) and breach>.05:
        flags.append('DD breach exceeds 5% target')
    if finite(ruin) and ruin>.01:
        flags.append('Ruin exceeds 1% target')
    if row.get('outside_original_instruments'):
        flags.append('Outside original strategy instrument list')
    if row.get('omitted_optional_context_gates'):
        flags.append('Optional COT/macro gates omitted')
    return flags


def family(instrument):
    if instrument=='BTCUSD':return 'Crypto'
    if instrument in {'XAUUSD','COPPER','SILVER','PLATINUM','GC','MGC'}:return 'Metals'
    if instrument in {'WTI','BRENT','NATGAS','CL','MCL'}:return 'Energy'
    if instrument in {'SPX','NDX','RUT','ES','NQ','SPX500','SPX500_CFD'}:return 'Equity indices / related contracts'
    if instrument in {'DXY','USD_BROAD'}:return 'Dollar index proxies'
    if instrument in {'ITA','RSP','SMH'}:return 'Equity ETFs'
    currencies={'USD','EUR','GBP','JPY','CHF','AUD','NZD','CAD','CNH'}
    if len(instrument)==6 and instrument[:3] in currencies and instrument[3:] in currencies:return 'FX'
    return 'Other commodities / instruments'


def build_summary(report):
    selected=report.get('manifest',{}).get('selected_risk',.01)
    rows=[r for r in report['cells'] if r.get('kind')=='strategy' and r.get('status')=='TESTED_EXPLORATORY'
          and r.get('exit')=='native' and r.get('trades',0)>=2 and finite(r.get('expectancy_r'))]
    byinstrument=defaultdict(list);bysubject=defaultdict(list)
    for row in rows:
        byinstrument[row['instrument']].append(row)
        bysubject[row['subject']].append(row)
    def view(row):
        band=row.get('expectancy_p05_p50_p95',[])
        risk=risk_metrics(row,selected)
        return {'subject':row['subject'],'strategy':NAMES.get(row['subject'],row['subject']),
                'instrument':row['instrument'],'asset_family':family(row['instrument']),
                'trades':row['trades'],'expectancy_r':row['expectancy_r'],
                'lower_expectancy_r':band[0] if band and finite(band[0]) else None,
                'dd_breach':risk.get('drawdown_breach_rate'),'ruin':risk.get('ruin_rate'),
                'evidence':evidence(row,selected)}
    leaders=[]
    for instrument in report['instruments']:
        candidates=byinstrument[instrument]
        if candidates:
            leaders.append(view(sorted(candidates,key=lambda r:sort_key(r,selected))[0]))
        else:
            causes=sorted({r.get('reason','') for r in report['cells'] if r['instrument']==instrument and r.get('kind')=='strategy' and r.get('reason')})
            leaders.append({'instrument':instrument,'asset_family':family(instrument),'subject':None,
                            'reason':'No comparable full-strategy result. '+('; '.join(causes[:2]) or 'Inputs/contract coverage incomplete')})
    top_five={}
    for subject,variants in sorted(bysubject.items()):
        distinct={}
        for row in sorted(variants,key=lambda r:sort_key(r,selected)):
            distinct.setdefault(row['instrument'],row)
        top_five[subject]=[view(row) for row in list(distinct.values())[:5]]
    grouped=defaultdict(lambda:defaultdict(dict))
    for row in rows:
        grouped[family(row['instrument'])][row['subject']][row['instrument']]=row
    asset_leaders=[]
    for asset,strategies in sorted(grouped.items()):
        candidates=[]
        for subject,instruments in strategies.items():
            eligible=[r for r in instruments.values() if r.get('expectancy_p05_p50_p95') and finite(r['expectancy_p05_p50_p95'][0])]
            if not eligible:continue
            lowers=sorted(r['expectancy_p05_p50_p95'][0] for r in eligible)
            means=sorted(r['expectancy_r'] for r in eligible)
            def median(x):
                n=len(x);return (x[(n-1)//2]+x[n//2])/2
            candidates.append({'asset_family':asset,'subject':subject,'strategy':NAMES.get(subject,subject),
                               'instruments':len(eligible),'median_lower_expectancy_r':median(lowers),
                               'median_expectancy_r':median(means),
                               'minimum_trades':min(r['trades'] for r in eligible),
                               'maximum_trades':max(r['trades'] for r in eligible),
                               'median_dd_breach':median([risk_metrics(r,selected)['drawdown_breach_rate'] for r in eligible if finite(risk_metrics(r,selected).get('drawdown_breach_rate'))]) if any(finite(risk_metrics(r,selected).get('drawdown_breach_rate')) for r in eligible) else None,
                               'note':'Equal weight across distinct instrument identities; samples and original design limits vary'})
        if candidates:
            asset_leaders.append(sorted(candidates,key=lambda r:(-r['median_lower_expectancy_r'],-r['median_expectancy_r'],r['subject']))[0])
    return {'selected_risk':selected,'minimum_ranking_trades':2,
            'ranking':'Higher 5th-percentile bootstrap expectancy, then lower DD breach, higher mean expectancy and more trades. Asset-family ranking uses equal-weight medians across instruments.',
            'scope':'Observed native full-strategy decision/exit replays only; indicators and unadjusted-futures diagnostics excluded. Leaders can be losing or thinly sampled; all remain exploratory.',
            'asset_leaders':asset_leaders,'instrument_leaders':leaders,'top_five':top_five,
            'missing_inputs_plan':GAPS}


def fmt(value,percentage=False):
    return ('—' if not finite(value) else (f'{value:.1%}' if percentage else f'{value:.3f}'))


def render_summary(summary,report):
    selected=summary['selected_risk'];manifest=report.get('manifest',{})
    drawdown=manifest.get('drawdown',.2);paths=manifest.get('bootstrap_paths',300)
    example_breaches=max(1,round(paths*.1))
    asset_rows=''.join(f"<tr><td>{escape(r['asset_family'])}</td><td>{escape(r['strategy'])}</td><td>{r['instruments']}</td><td>{fmt(r['median_expectancy_r'])}</td><td>{fmt(r['median_lower_expectancy_r'])}</td><td>{r['minimum_trades']}?{r['maximum_trades']}</td><td>{fmt(r['median_dd_breach'],True)}</td></tr>" for r in summary['asset_leaders'])
    winners=[]
    for row in summary['instrument_leaders']:
        if row['subject'] is None:
            winners.append(f"<tr><td>{escape(row['instrument'])}</td><td colspan='7'>{escape(row['reason'])}</td></tr>")
        else:
            winners.append(f"<tr><td>{escape(row['instrument'])}</td><td>{escape(row['strategy'])}</td><td>{row['trades']}</td><td>{fmt(row['expectancy_r'])}</td><td>{fmt(row['lower_expectancy_r'])}</td><td>{fmt(row['dd_breach'],True)}</td><td>{fmt(row['ruin'],True)}</td><td>{escape('; '.join(row['evidence']))}</td></tr>")
    five=[]
    for subject,rows in summary['top_five'].items():
        body=''.join(f"<tr><td>{rank}</td><td>{escape(r['instrument'])}</td><td>{r['trades']}</td><td>{fmt(r['expectancy_r'])}</td><td>{fmt(r['lower_expectancy_r'])}</td><td>{fmt(r['dd_breach'],True)}</td><td>{escape('; '.join(r['evidence']))}</td></tr>" for rank,r in enumerate(rows,1))
        five.append(f"<h3>{escape(NAMES.get(subject,subject))}</h3><table><tr><th>Rank</th><th>Instrument</th><th>Trades</th><th>Mean R/trade</th><th>Lower bootstrap R</th><th>DD breach</th><th>Evidence limits</th></tr>{body}</table>")
    gaps=''.join(f"<tr><td>{g['priority']}</td><td><strong>{escape(g['area'])}</strong><br>{escape(g['unlocks'])}</td><td>{escape(g['available'])}</td><td>{escape(g['work'])}</td><td>{escape(g['depends'])}"+(f"<br><a href='{escape(g['source'])}'>Official reference</a>" if g['source'] else '')+'</td></tr>' for g in GAPS)
    return f'''{BEGIN}<style>#executive-summary td{{overflow-wrap:anywhere}}#executive-summary table{{font-size:14px}}#executive-summary a{{color:#8bd6ff}}#executive-summary summary{{cursor:pointer;padding:12px;background:#183246}}#executive-summary .summary-scroll{{overflow-x:auto}}#executive-summary h2{{color:#8bd6ff}}</style><section id="executive-summary"><h2>Executive summary</h2>
<p><strong>Best observed full strategies from the completed tests.</strong> Rankings use the lower bootstrap expectancy first, with drawdown risk as a tie-breaker. All results remain exploratory and assume 0.05R round-trip costs. A leader can be the least-bad losing strategy. Small samples and results outside a strategy's original instrument list are flagged.</p>
<p>No live qualification is awarded. Indicators use common wrapper exits and remain in the detailed results below; they are not relabeled as complete trading strategies. S1 is a price-only replay with optional COT/macro context omitted.</p>
<h3>Best overall strategy by asset family</h3><p>Each strategy receives equal weight per tested instrument; the leader has the strongest median lower bootstrap expectancy. A negative lower value gives no positive conservative edge claim. All samples under 100 trades are provisional or very thin. This is an observed comparison, not a portfolio allocation model. Dollar-index cache names can represent the same underlying.</p>
<table><tr><th>Asset family</th><th>Observed leader</th><th>Instruments compared</th><th>Median mean R/trade</th><th>Median lower bootstrap R</th><th>Trades per instrument</th><th>Median DD breach</th></tr>{asset_rows}</table>
<details><summary><strong>Best observed full strategy for each instrument</strong></summary><table id="strategy-leaders"><tr><th>Instrument</th><th>Observed leader</th><th>Trades</th><th>Mean R/trade</th><th>Lower bootstrap R</th><th>DD breach</th><th>Ruin</th><th>Evidence limits</th></tr>{''.join(winners)}</table></details>
<h3>Top five instruments for each tested full strategy</h3><p>Each instrument appears once per strategy. The same conservative ranking is used throughout; very thin samples remain visible with explicit warnings. Blocked strategies have no performance ranking.</p>{''.join(five)}
<h3>What DD breach means</h3><p><strong>Smaller is better.</strong> DD breach is the fraction of resampled equity curves that reach a {drawdown:.0%} peak-to-trough drawdown while risking {selected:.1%} of current equity per trade. The design's luck-gate target is <strong>5% or less</strong>; the ruin target is 1% or less at the 50% starting-equity floor.</p>
<p>For example, {example_breaches} breaches among {paths} resamples means {example_breaches/paths:.1%} breached the drawdown rule. A 100% DD breach figure means every simulated curve breached the rule; it does not mean every curve lost 100% of its money. Drawdown depth and breach probability are separate measures. At {paths} paths, one breach is about {100/paths:.2f} percentage points; zero observed breaches is not proof of zero risk.</p>
<p>These paths contain the instrument/strategy's observed trade count, so horizons and trade frequencies differ. The estimate uses assumed costs and sequential compounding; it is not a concurrent portfolio/margin simulation. Other risk levels (0.5% and 2%) are recorded in matrix.json. The lower bootstrap R is an exploratory percentile, not a selection-adjusted guarantee.</p>
<details><summary><strong>How to fix missing inputs and blocked tests — ordered work plan</strong></summary><p>First improve costs/time provenance and connect existing context data, then add genuine intraday and contract histories. Some gaps need code, some need owner decisions, and some need historical data access.</p><table><tr><th>Priority</th><th>Gap / tests unlocked</th><th>Already available</th><th>Implementation work</th><th>Dependencies</th></tr>{gaps}</table></details>
</section>{END}'''


def write_executive_summary(output):
    output=Path(output);report=json.loads((output/'matrix.json').read_text(encoding='utf-8'))
    summary=build_summary(report);html=(output/'matrix.html').read_text(encoding='utf-8')
    html=re.sub(re.escape(BEGIN)+r'.*?'+re.escape(END),'',html,flags=re.S)
    block=render_summary(summary,report)
    heading_end=html.find('</h1>')
    if heading_end<0:raise ValueError('Report has no title heading')
    html=html[:heading_end+5]+block+html[heading_end+5:]
    (output/'matrix.html').write_text(html,encoding='utf-8')
    (output/'executive_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False),encoding='utf-8')
    (output/'missing_inputs_plan.json').write_text(json.dumps(GAPS,indent=2),encoding='utf-8')
    # Presentation changes do not rewrite the simulation manifest or financial cells.
    (output/'executive_summary_manifest.json').write_text(json.dumps({'source_hash':sha256(Path(__file__).read_bytes()).hexdigest(),
        'matrix_hash':sha256((output/'matrix.json').read_bytes()).hexdigest(),'ranking':summary['ranking']},indent=2),encoding='utf-8')
    return summary


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    result=write_executive_summary(parser.parse_args().output)
    print(f"Executive summary added: {len(result['instrument_leaders'])} instruments, {len(result['top_five'])} tested full strategies")

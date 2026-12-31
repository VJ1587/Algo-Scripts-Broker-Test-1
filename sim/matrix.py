"""Exhaustive offline inventory and exploratory daily comparison, no broker calls."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import asdict,replace
from hashlib import sha256
from html import escape
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import numpy as np
import pandas as pd
import yaml
from .math import metrics,false_discoveries
from .resample import summarize_equity

REPO=Path(__file__).resolve().parents[1]
DEVELOPMENT=REPO.parents[1]
INSTITUTIONAL=REPO.parent/'institutional_trading_system'
CCY={'USD','EUR','GBP','JPY','CHF','CAD','AUD','NZD','CNH'}
COSTS=(.02,.05,.10)


def hash_file(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def read_yaml(path):
    return yaml.safe_load(Path(path).read_text(encoding='utf-8-sig'))


def asset_class(symbol):
    if len(symbol)==6 and symbol[:3] in CCY and symbol[3:] in CCY:
        return 'FX'
    if symbol in {'ES','MES','NQ','MNQ','GC','MGC','CL','MCL'}:
        return 'FUTURES'
    if symbol in {'SPX','NDX','RUT','DXY','USD_BROAD'}:
        return 'INDEX'
    if symbol in {'ITA','RSP','SMH'}:
        return 'EQUITY'
    return 'CFD'


def inventory():
    subjects=[]
    sr=read_yaml(INSTITUTIONAL/'config/scanner_registry.yaml')['scanners']
    st=read_yaml(INSTITUTIONAL/'config/strategy_registry.yaml')['strategies']
    for name,entry in sr.items():
        subjects.append({'id':name,'kind':'indicator','adapter':'institutional','entry':entry})
    for name,entry in st.items():
        subjects.append({'id':name,'kind':'strategy','adapter':'institutional','entry':entry})
    blocked=[('broker_v11','strategy','Needs historical bid/ask intraday quotes, venue specs and dated calendar'),
             ('daily_position_confluence','strategy','Needs native 2H/4H history and point-in-time COT/calendar inputs')]
    blocked += [('daily_'+s,'indicator','Needs native intraday history and dated confluence inputs') for s in ('C1','C2','C3','C4','C5','C6')]
    blocked += [('futures_'+s,'strategy','Needs real 1m/5m bars and contract/session metadata') for s in ('momo_base','trend_trade','rma_trade','ffma_trade','dbdt_trade','orb_momo','orb_trend','range_break')]
    blocked += [('adaptive_'+s,'strategy','Needs real minute execution bars, instrument metadata and session calendar') for s in ('trend','regular_ma','far_ma','base','double')]
    for sid,kind,reason in blocked:
        subjects.append({'id':sid,'kind':kind,'adapter':'blocked','reason':reason})
    cfg=read_yaml(REPO/'scanner_config.yaml')
    symbols=set(cfg['fx']['majors']+cfg['fx']['crosses'])
    symbols.update(i['symbol'] for i in cfg.get('other_instruments',[]))
    symbols.update(read_yaml(REPO/'personality_config.yaml').get('instruments',{}))
    symbols.update(read_yaml(REPO/'scalp_config.yaml')['instruments'])
    for entry in st.values():
        symbols.update(s for s in entry.get('instruments',[]) if not s.startswith('SYN-'))
    data={}
    rejected={}
    for folder in (DEVELOPMENT/'data/tradingview',REPO/'data/personality/bars'):
        for path in sorted(folder.glob('*.csv')):
            symbol=path.stem.upper()
            if symbol.startswith('R_') or symbol in {'VIX','HYOAS','US02Y','US10Y'}:
                continue  # Context measures, not traded assets.
            raw=pd.read_csv(path)
            if 'close_only' in raw and raw.close_only.fillna(True).astype(bool).any():
                continue
            try:
                load_history(path)
            except ValueError as exc:
                rejected.setdefault(symbol,[]).append({'path':str(path.resolve()),'reason':str(exc),'hash':hash_file(path)})
                symbols.add(symbol)
                continue
            candidate={'path':str(path.resolve()),'rows':len(raw),'hash':hash_file(path),'asset':asset_class(symbol)}
            if symbol not in data or len(raw)>data[symbol]['rows']:
                data[symbol]=candidate
            symbols.add(symbol)
    for symbol,dataset in data.items():
        dataset["excluded_alternative_feeds"]=rejected.get(symbol,[])
    return subjects,sorted(symbols),data


def load_history(path,cutoff=None):
    # First excluded UTC date. main() sets SIM_CUTOFF for itself and its workers; finalize reads it back from the
    # report manifest. 2026-10-12 is the original frozen run's cutoff.
    cutoff=cutoff or os.environ.get('SIM_CUTOFF','2026-10-12')
    frame=pd.read_csv(path)
    frame.index=pd.to_datetime(frame['date'],utc=True,errors='raise')
    frame=frame.loc[frame.index<pd.Timestamp(cutoff,tz='UTC')].copy()
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError('Unsorted or duplicate daily dates')
    prices=frame[['open','high','low','close']].to_numpy(float)
    if not np.isfinite(prices).all() or (prices<=0).any():
        raise ValueError('Nonfinite/nonpositive OHLC')
    if ((frame.high<frame[['open','close']].max(axis=1))|(frame.low>frame[['open','close']].min(axis=1))).any():
        raise ValueError('Invalid OHLC geometry')
    # Date-only source is treated as session start at UTC midnight. Explicit assumption.
    frame['available_at']=frame.index+pd.Timedelta(days=1)
    return frame


def atr_array(frame,n=14):
    prior=frame.close.shift()
    tr=pd.concat([frame.high-frame.low,(frame.high-prior).abs(),(frame.low-prior).abs()],axis=1).max(axis=1)
    return tr.rolling(n,min_periods=n).mean().to_numpy()


def replay_decisions(frame,decisions,symbol,exit_style='native',holding=10):
    """Standardized one-position R replay of native causal decisions.

    Excludes sizing/account governance; absolute strategy stops/targets remain
    absolute rather than recentered at the next open.
    """
    if not decisions.index.equals(frame.index):
        raise ValueError('Decisions do not align with prices')
    sig=decisions.signal.to_numpy()
    if not np.isin(sig,[-1,0,1]).all():
        raise ValueError('Invalid signal directions')
    a=atr_array(frame)
    op,hi,lo,cl=[frame[c].to_numpy(float) for c in ('open','high','low','close')]
    rows=[]
    n=len(frame)
    i=0
    while i<n-1:
        if not sig[i] or not np.isfinite(a[i]) or a[i]<=0:
            i+=1
            continue
        side=int(sig[i]); entry_i=i+1; entry=op[entry_i]
        fixed=exit_style=='fixed'
        if exit_style=='native':
            stop=float(decisions.iloc[i]['stop'])
            target=float(decisions.iloc[i].get('target',np.nan))
            configured=float(decisions.iloc[i].get('time_stop_bars',np.nan))
            duration=int(configured) if np.isfinite(configured) and configured>0 else n
            if not np.isfinite(stop) or side*(entry-stop)<=0:
                i+=1
                continue
            if np.isfinite(target) and side*(target-entry)<=0:
                i+=1
                continue
        else:
            stop=entry-side*1.5*a[i]; target=entry+side*3*a[i]; duration=holding
        risk=abs(entry-stop)
        last=min(entry_i+duration if exit_style=='native' else entry_i+duration-1,n-1)
        exit_price=cl[last];reason='end_of_history' if last==n-1 else 'time_stop'
        for j in range(entry_i,last+1):
            if exit_style=='native' and j>entry_i:
                prev=decisions.iloc[j-1]
                if bool(prev.get('exit_long' if side==1 else 'exit_short',False)) or j-entry_i>=duration:
                    exit_price=op[j];last=j;reason='native_exit';break
                trail=float(prev.get('trail_stop',np.nan))
                if np.isfinite(trail):
                    stop=max(stop,trail) if side==1 else min(stop,trail)
            if fixed:
                continue
            stop_hit=lo[j]<=stop if side==1 else hi[j]>=stop
            target_hit=(hi[j]>=target if side==1 else lo[j]<=target) if np.isfinite(target) else False
            if stop_hit:
                exit_price=min(stop,op[j]) if side==1 else max(stop,op[j]);last=j;reason='stop';break
            if target_hit:
                exit_price=target;last=j;reason='target';break
        rows.append({'instrument':symbol,'entry_time':frame.index[entry_i],'exit_time':frame.available_at.iloc[last],
                     'direction':side,'gross_r':float(side*(exit_price-entry)/risk),'spread_r':.05,
                     'commission_r':0.,'swap_r':0.,'net_r':float(side*(exit_price-entry)/risk-.05),
                     'exit_reason':reason,'regime':'unknown','order_type':'market'})
        i=last
    return pd.DataFrame(rows)


def week_draws(trades,paths=1000,seed=42,block_weeks=4):
    """Fixed consecutive-week circular blocks, same trade count in every draw."""
    dates=pd.to_datetime(trades.entry_time,utc=True).dt.tz_localize(None).dt.to_period('W')
    groups=[trades.net_r.to_numpy()[dates.eq(w)] for w in sorted(dates.unique())]
    maximum=max(map(len,groups));n=len(trades)
    padded=np.full((len(groups),maximum),np.nan)
    for i,g in enumerate(groups):
        padded[i,:len(g)]=g
    rng=np.random.default_rng(seed)
    starts=rng.integers(0,len(groups),(paths,int(np.ceil(n/block_weeks))))
    picks=(starts[:,:,None]+np.arange(block_weeks))%len(groups)
    raw=padded[picks.reshape(paths,-1)].reshape(paths,-1)
    valid=np.isfinite(raw)
    chosen=valid&(np.cumsum(valid,axis=1)<=n)
    return raw[chosen].reshape(paths,n)


def statistics(trades,bootstrap=1000,seed=42):
    if trades.empty:
        return {'trades':0,'status':'NO_TRADES','reason':'No closed trades under the recorded rules'}
    result={'status':'TESTED_EXPLORATORY',**metrics(trades.net_r.to_numpy()),
            'gross_expectancy_r':float(trades.gross_r.mean()),
            'cost_sensitivity':{f'{c:g}R':metrics(trades.gross_r.to_numpy()-c) for c in COSTS}}
    if len(trades)>=2:
        draws=week_draws(trades,bootstrap,seed)
        result['expectancy_p05_p50_p95']=np.quantile(draws.mean(axis=1),[.05,.5,.95]).tolist()
        risks=summarize_equity(draws,drawdown=.2,ruin=.5)
        result['risk']={k:{field:value for field,value in row.items() if field not in ('equity_fan','drawdown_histogram')} for k,row in risks.items()}
        # Payoff sign-randomization diagnostic, not price-replayed Baseline A.
        rng=np.random.default_rng(seed)
        twins=(rng.choice([-1,1],(bootstrap,len(trades)))*np.abs(trades.gross_r.to_numpy())-.05).mean(axis=1)
        result['formula_p']=float((1+(twins>=trades.net_r.mean()).sum())/(bootstrap+1))
    result['grade']='WATCH: modeled costs and incomplete robustness evidence'
    return result


def worker(request_path):
    from core.scanner_registry import ScannerRegistry
    from core.strategy_registry import StrategyRegistry
    from core.run_context import RunContext
    from data.price_loader import frame_from_ohlc
    from data.bar_series import BarSeries
    from core.schemas import AssetClass
    request=json.loads(Path(request_path).read_text())
    symbol=request['symbol'];out=Path(request['output']);out.mkdir(parents=True,exist_ok=True)
    if hash_file(request['data']['path'])!=request['data']['hash']:
        raise ValueError('Frozen data fingerprint changed; refusing to run')
    frame=load_history(request['data']['path'])
    barframe=frame_from_ohlc(frame.index,*[frame[c].to_numpy() for c in ('open','high','low','close','volume')],'D')
    bars=BarSeries(frame=barframe,instrument_id=symbol,asset_class=AssetClass(request['data']['asset']),timeframe='D',source=str(request['data']['path']),synthetic=False)
    scanners=ScannerRegistry.from_yaml(INSTITUTIONAL/'config/scanner_registry.yaml')
    strategies=StrategyRegistry.from_yaml(INSTITUTIONAL/'config/strategy_registry.yaml',scanner_registry=scanners)
    rows=json.loads((out/'cells.json').read_text()) if request.get('resume') and (out/'cells.json').exists() else []
    completed={r['subject'] for r in rows}
    for subject in request['subjects']:
        if subject['id'] in completed:
            continue
        row={'subject':subject['id'],'kind':subject['kind'],'instrument':symbol,'asset':request['data']['asset'],
             'timeframe':'D','history_bars':len(frame),'start':str(frame.index.min().date()),'end':str(frame.index.max().date()),
             'source_hash':request['data']['hash'],'cost_evidence':'assumed round-trip 0.05R; 0.02/0.10R sensitivities; swap unverified'}
        try:
            entry=subject['entry']
            if 'D' not in entry.get('supported_timeframes',entry.get('timeframes',[])):
                raise ValueError('UNSUPPORTED: cached timeframe D is outside native timeframes '+str(entry.get('supported_timeframes',entry.get('timeframes',[]))))
            if subject['kind']=='indicator':
                scanner,cfg=scanners.load(subject['id'])
                if request['data']['asset'] not in entry.get('supported_assets',[]):
                    raise ValueError('UNSUPPORTED: asset outside method contract')
                if scanner.input_kind!='bars':
                    raise ValueError(f'MISSING_INPUT: native {scanner.input_kind} table required, OHLC cannot substitute')
                scanner.validate_inputs(bars,cfg)
                context_bars=bars
                if not entry.get('directional',True) or getattr(cfg,'mode',None)=='context':
                    context_length=max(602,scanner.min_bars(cfg)+100)
                    context_bars=replace(bars,frame=bars.frame.tail(context_length).copy(),dataset_hash='')
                    row['evaluated_bars']=len(context_bars)
                    row['evaluation_scope']='recent state characterization, not a full-history directional backtest'
                features=scanner.calculate_features(context_bars,cfg)
                row['feature_rows']=int(features.notna().any(axis=1).sum())
                row['feature_columns']=list(features.columns)
                if not entry.get('directional',True) or getattr(cfg,'mode',None)=='context':
                    row.update(status='FEATURE_ONLY',reason='Non-directional methodology; no invented long/short rule')
                    rows.append(row)
                    (out/'cells.json').write_text(json.dumps(rows,indent=2,default=str,allow_nan=False))
                    continue
                direction=features.direction.astype(str).map({'LONG':1,'SHORT':-1,'NEUTRAL':0,'NO_SIGNAL':0})
                if direction.isna().any():
                    raise ValueError('Unexpected direction values; cannot invent signal mapping')
                # Prefix check at a point that could reveal retrospective signal changes.
                checkpoint=max(scanner.min_bars(cfg)+5,len(bars)//2)
                if checkpoint<len(bars):
                    prefix=scanner.calculate_features(bars.prefix(checkpoint),cfg)
                    if not np.array_equal(features.direction.iloc[:checkpoint].astype(str).to_numpy(),prefix.direction.astype(str).to_numpy()):
                        raise ValueError('CAUSALITY_FAILED: full history alters prior signal directions')
                decisions=pd.DataFrame({'signal':direction.to_numpy()},index=frame.index)
                for style,holding in [('fixed',5),('fixed',10),('fixed',20),('atr',20)]:
                    trades=replay_decisions(frame,decisions,symbol,style,holding)
                    variant={**row,'exit':f'{style}_{holding}',**statistics(trades,request['bootstrap'],request['seed'])}
                    if not trades.empty:
                        filename=f"{subject['id']}__{style}_{holding}.csv"
                        trades.to_csv(out/filename,index=False);variant['trade_file']=str((out/filename).resolve())
                    rows.append(variant)
            else:
                strategy,cfg=strategies.load(subject['id'],overrides={'instrument_id':symbol,'asset_class':request['data']['asset'],'timeframe':'D'})
                if subject['id']=='s5_positioning_exhaustion' and request.get('cot_source_dir'):
                    from .cot_inputs import native_context
                    context, provenance = native_context(symbol, request['cot_source_dir'], out/'cot',
                        allow_assumed=request.get('allow_assumed_cot',False))
                    strategy.context.update(context)
                    row['cot_provenance']=provenance
                decisions=strategy.evaluate(bars,cfg,RunContext())
                trades=replay_decisions(frame,decisions,symbol)
                row.update(exit='native',design_instruments=entry.get('instruments',[]),
                           outside_original_instruments=symbol not in entry.get('instruments',[]),
                           replay_scope='native decision/stop/target/trail replay; position sizing and portfolio governance excluded',
                           native_gate_parameters=cfg.model_dump(mode='json'),**statistics(trades,request['bootstrap'],request['seed']))
                if not trades.empty:
                    trades.to_csv(out/f"{subject['id']}__native.csv",index=False)
                    row['trade_file']=str((out/f"{subject['id']}__native.csv").resolve())
                rows.append(row)
        except Exception as exc:
            message=str(exc)
            row.update(status='UNSUPPORTED' if message.startswith('UNSUPPORTED') else 'BLOCKED',reason=f'{type(exc).__name__}: {message}')
            rows.append(row)
        # Persist progress after each method; a later failure cannot erase previous results.
        (out/'cells.json').write_text(json.dumps(rows,indent=2,default=str,allow_nan=False))
    print(f'{symbol}: {len(rows)} result rows',flush=True)
    return rows


def summarize(rows,subjects,symbols,datasets,out,manifest):
    tested=[r for r in rows if r['status']=='TESTED_EXPLORATORY']
    # All exits count in the family; failures/unavailable cells never earn significance.
    family_trials=len(subjects)*len(symbols)*4
    for row in tested:
        if 'formula_p' in row:
            row['family_adjusted_p']=min(1,row['formula_p']*family_trials)
    if tested:
        valid=[r for r in tested if 'formula_p' in r]
        accepted=false_discoveries([r['formula_p'] for r in valid],.1)
        for row,flag in zip(valid,accepted):
            row['formula_bh_discovery']=bool(flag)
    data={'manifest':manifest,'subjects':subjects,'instruments':symbols,'datasets':datasets,
          'counts':pd.Series([r['status'] for r in rows]).value_counts().to_dict(),'cells':rows,
          'limitations':['Frozen daily cached prices, source date/time availability assumed; current-date bars excluded.',
                         'All net figures assume a round-trip cost, not recorded spread/slippage/swap.',
                         'Native rule decisions/exits tested; sizing, margin, portfolio and live execution excluded.',
                         'Formula chance checks are not Baseline A; no full five-lens PASS is awarded.',
                         'Broad scan is exploratory, not a sealed holdout or calibrated future-scenario test.',
                         'Continuous/unverified futures and instrument substitutions are not used.',
                         'Non-directional models characterize recent states; their evaluated_bars are recorded separately.',
                         'Missing input and intraday methods stay blocked; cash indices and ETFs may be outside original designs.']}
    (out/'matrix.json').write_text(json.dumps(data,indent=2,default=str,allow_nan=False),encoding='utf-8')
    flattened=[{k:v for k,v in r.items() if not isinstance(v,(dict,list))} for r in rows]
    pd.DataFrame(flattened).to_csv(out/'matrix.csv',index=False)
    best=sorted(tested,key=lambda r:r.get('expectancy_p05_p50_p95',[float('-inf')])[0],reverse=True)
    tables=[]
    for r in best:
        band=r.get('expectancy_p05_p50_p95',[None]*3)
        lower='' if band[0] is None else f'{band[0]:.3f}'
        dd=r.get('risk',{}).get('0.01',{}).get('drawdown_breach_rate')
        tables.append(f"<tr><td>{escape(r['subject'])}</td><td>{escape(r['instrument'])}</td><td>{escape(r.get('exit',''))}</td><td>{r['trades']}</td><td>{r['expectancy_r']:.3f}</td><td>{lower}</td><td>{'' if dd is None else f'{dd:.1%}'}</td></tr>")
    coverage=[]
    for s in subjects:
        cells=[r for r in rows if r['subject']==s['id']]
        counts=pd.Series([r['status'] for r in cells]).value_counts().to_dict()
        reasons=sorted({r.get('reason','') for r in cells if r.get('reason')})
        coverage.append(f"<tr><td>{escape(s['id'])}</td><td>{escape(str(counts))}</td><td>{escape('; '.join(reasons)[:900])}</td></tr>")
    html=f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>All strategy / instrument tests</title><style>body{{font:15px system-ui;background:#101c27;color:#edf4f8;margin:24px}}table{{border-collapse:collapse;width:100%;margin:20px 0}}th,td{{padding:9px;border-bottom:1px solid #41566a;text-align:left}}th{{position:sticky;top:0;background:#1a3043}}input{{padding:10px;width:70%;font:inherit}}small{{color:#b5c8d8}}</style>
<h1>All strategy / instrument exploratory tests</h1><p>{len(subjects)} subjects × {len(symbols)} instruments; {len(datasets)} cached price histories. {len(tested)} tested exit combinations.</p><p><strong>Assumed costs: 0.05R per round trip. Historical swap and execution costs are unavailable. Results are exploratory; no strategy is approved for live trading.</strong></p><p>{escape(str(data['counts']))}</p><input id="filter" placeholder="Filter by strategy or instrument" aria-label="Filter results"><h2>Results sorted by bootstrap lower expectancy</h2><small>Overlapping history and multiple exits are selection attempts. Gross and 0.02/0.10R sensitivity results are in matrix.json. Drawdown column uses 1% risk, 20% breach line.</small><table id="results"><thead><tr><th>Subject</th><th>Instrument</th><th>Exit</th><th>Trades</th><th>Net R/trade</th><th>5th percentile</th><th>DD breach</th></tr></thead><tbody>{''.join(tables)}</tbody></table><h2>Method coverage and missing inputs</h2><table><tr><th>Subject</th><th>Counts</th><th>Reasons</th></tr>{''.join(coverage)}</table><h2>Limitations</h2><ul>{''.join('<li>'+escape(x)+'</li>' for x in data['limitations'])}</ul><p>Full records: matrix.csv and matrix.json beside this report.</p><script>document.querySelector('#filter').addEventListener('input',function(){{const q=this.value.toLowerCase();document.querySelectorAll('#results tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q));}});</script></html>'''
    (out/'matrix.html').write_text(html,encoding='utf-8')
    from .executive_summary import write_executive_summary
    write_executive_summary(out)
    return data


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker',type=Path)
    p.add_argument('--output',type=Path,default=REPO/'output/sim/all_strategies_20261012')
    p.add_argument('--workers',type=int,default=3)
    p.add_argument('--bootstrap',type=int,default=1000)
    p.add_argument('--seed',type=int,default=42)
    p.add_argument('--institutional-python',type=Path,default=INSTITUTIONAL/'.venv/Scripts/python.exe')
    p.add_argument('--timeout',type=int,default=1200)
    p.add_argument('--resume',action='store_true')
    p.add_argument('--cutoff',help='First excluded UTC date, YYYY-MM-DD; default today (UTC), so the forming bar is omitted')
    args=p.parse_args(argv)
    if args.worker:
        worker(args.worker);return 0
    cutoff=args.cutoff or pd.Timestamp.now(tz='UTC').strftime('%Y-%m-%d')
    os.environ['SIM_CUTOFF']=cutoff  # inherited by the worker processes through env=os.environ.copy()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    subjects,symbols,datasets=inventory()
    prior_manifest=json.loads((out/'inventory.json').read_text()).get('manifest') if args.resume and (out/'inventory.json').exists() else None
    snapshot_dir=out/'inputs';snapshot_dir.mkdir(parents=True,exist_ok=True)
    for symbol,dataset in datasets.items():
        source=Path(dataset['path']);snapshot=snapshot_dir/f'{symbol}.csv'
        # One byte buffer supplies both the frozen file and its hash.
        if not (args.resume and snapshot.exists() and hash_file(snapshot)==dataset['hash']):
            content=source.read_bytes();snapshot.write_bytes(content)
        dataset['original_path']=str(source)
        dataset['path']=str(snapshot.resolve());dataset['hash']=hash_file(snapshot)
        load_history(snapshot)  # A partially refreshed or malformed source is never silently repaired.
    source_files=list((REPO/'sim').glob('*.py'))+list((INSTITUTIONAL/'scanners').rglob('*.py'))+list((INSTITUTIONAL/'strategies').rglob('*.py'))+list((INSTITUTIONAL/'core').glob('*.py'))+list((INSTITUTIONAL/'config').rglob('*.yaml'))
    manifest={'seed':args.seed,'bootstrap_paths':args.bootstrap,'cutoff':f'{cutoff}T00:00:00Z',
              'cost_r':.05,'cost_sensitivities_r':COSTS,'source_hashes':{str(f):hash_file(f) for f in source_files},
              'python':sys.version,'risk_levels':[.005,.01,.02],'drawdown':.2,'ruin':.5,
              'resumed_from_manifest':prior_manifest,
              'time_assumption':'Daily dates treated as UTC session-open stamps, availability next UTC day; not verified exchange timestamps'}
    active=[s for s in subjects if s['adapter']=='institutional']
    rows=[]
    for symbol in symbols:
        for s in subjects:
            if symbol not in datasets or s['adapter']=='blocked':
                rows.append({'subject':s['id'],'kind':s['kind'],'instrument':symbol,'timeframe':'D','status':'BLOCKED',
                             'reason':'No real cached price history for this exact instrument' if symbol not in datasets else s['reason']})
    (out/'inventory.json').write_text(json.dumps({'subjects':subjects,'instruments':symbols,'datasets':datasets,'manifest':manifest},indent=2,default=str))
    def launch(symbol):
        sub=out/'cells'/symbol;sub.mkdir(parents=True,exist_ok=True)
        req=sub/'request.json';req.write_text(json.dumps({'symbol':symbol,'data':datasets[symbol],'subjects':active,'output':str(sub),'bootstrap':args.bootstrap,'seed':args.seed,'resume':args.resume}))
        env=os.environ.copy();env['PYTHONPATH']=str(REPO)+os.pathsep+env.get('PYTHONPATH','')
        env['OMP_NUM_THREADS']='1';env['OPENBLAS_NUM_THREADS']='1'
        try:
            result=subprocess.run([str(args.institutional_python),'-m','sim.matrix','--worker',str(req)],cwd=INSTITUTIONAL,env=env,capture_output=True,text=True,timeout=args.timeout)
            (sub/'worker.log').write_text(result.stdout+result.stderr,encoding='utf-8')
            completed=json.loads((sub/'cells.json').read_text()) if (sub/'cells.json').exists() else []
            seen={r['subject'] for r in completed}
            for s in active:
                if s['id'] not in seen:
                    completed.append({'subject':s['id'],'kind':s['kind'],'instrument':symbol,'status':'BLOCKED','reason':'Worker failed: '+result.stderr[-900:]})
            return completed
        except subprocess.TimeoutExpired:
            completed=json.loads((sub/'cells.json').read_text()) if (sub/'cells.json').exists() else []
            seen={r['subject'] for r in completed}
            completed += [{'subject':s['id'],'kind':s['kind'],'instrument':symbol,'status':'BLOCKED','reason':'Worker runtime budget exceeded; previously completed cells retained'} for s in active if s['id'] not in seen]
            return completed
    started=time.monotonic()
    print(f'{len(subjects)} subjects × {len(symbols)} instruments; {len(datasets)} real histories',flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures={pool.submit(launch,s):s for s in sorted(datasets)}
        for future in as_completed(futures):
            symbol=futures[future];cells=future.result();rows.extend(cells)
            print(f'{symbol}: {len(cells)} cells; {len(rows)} rows total; elapsed {time.monotonic()-started:.0f}s',flush=True)
            summarize(rows,subjects,symbols,datasets,out,manifest)
    manifest['elapsed_seconds']=time.monotonic()-started
    summarize(rows,subjects,symbols,datasets,out,manifest)
    print(f'Report: {out / "matrix.html"}',flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

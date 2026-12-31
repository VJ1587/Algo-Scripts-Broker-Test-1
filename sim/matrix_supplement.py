"""Complete Empire feature inventory and explain context-blocked matrix cells."""
from pathlib import Path
from hashlib import sha256
from io import BytesIO
import json
import numpy as np
import pandas as pd
from .matrix import REPO,load_history,read_yaml,statistics,replay_decisions,summarize,hash_file
from empire.traits import compute_traits,TRAIT_NAMES,atr_series
from empire.push import push_signals


def finish(output):
    output=Path(output)
    data=json.loads((output/'matrix.json').read_text())
    rows=data['cells'];subjects=data['subjects'];symbols=data['instruments'];datasets=data['datasets']
    if any(subject.get('adapter')=='empire' for subject in subjects):
        print('Empire supplement already applied; preserving the completed report')
        return data
    cfg=read_yaml(REPO/'personality_config.yaml')
    names=[('empire_'+name,'feature',name) for name in TRAIT_NAMES]
    names += [('empire_push_displacement','indicator','push'),('empire_level_respect','feature','level')]
    subjects += [{'id':sid,'kind':kind,'adapter':'empire','component':component} for sid,kind,component in names]
    known=REPO/'data/personality/bars'
    driver_hashes={}
    fear=pd.Series(dtype=float)
    p=known/'VIX.csv'
    if p.exists():
        content=p.read_bytes()
        snapshot=output/'inputs/VIX_context.csv';snapshot.write_bytes(content)
        raw=pd.read_csv(BytesIO(content));idx=pd.to_datetime(raw.date,utc=True)
        fear=pd.Series(np.log(raw.close.to_numpy(float)),index=idx).diff()
        driver_hashes[str(snapshot.resolve())]=sha256(content).hexdigest()
    prices={s:load_history(d['path']) for s,d in datasets.items()}
    missing={'s3_equity_value_repricing':'Fundamentals/revisions context and approved-equity evidence absent; no-trade output is not a failed strategy',
             's5_positioning_exhaustion':'Required native COT context was not supplied. Existing cache has assumed publication stamps; provenance/category adapter is unverified',
             's7_options_volatility':'Options-chain/context absent; no-trade output is not a failed strategy'}
    for row in rows:
        if row['subject'] in missing and row['status']=='NO_TRADES':
            row.update(status='BLOCKED',reason=missing[row['subject']])
        if row['subject']=='s1_macro_trend_continuation' and 'native_gate_parameters' in row:
            row['omitted_optional_context_gates']=['COT','gold macro valuation']
            row['replay_scope']='Native price decisions/exits with optional unavailable COT/macro gates skipped; sizing and portfolio governance excluded'
        if row['subject'].startswith('cot_') and row['status']=='UNSUPPORTED':
            row.update(status='BLOCKED',reason='Weekly COT methodology needs a verified report/category/publication adapter. Existing summary cache uses assumed publication timestamps; not intraday OHLC')
    for symbol in symbols:
        if symbol not in prices:
            rows += [{'subject':sid,'kind':kind,'instrument':symbol,'status':'BLOCKED','reason':'No real cached price history for this exact instrument'} for sid,kind,_ in names]
            continue
        frame=prices[symbol]
        drivers=pd.DataFrame(index=frame.index)
        drivers['fear']=fear.reindex(frame.index)
        drivers['rate']=np.nan
        resource='WTI' if symbol.startswith('CAD') or symbol.endswith('CAD') else 'COPPER' if symbol.startswith(('AUD','NZD')) or symbol.endswith(('AUD','NZD')) else None
        drivers['resource']=np.log(prices[resource].close).diff().reindex(frame.index) if resource in prices else np.nan
        returns=np.log(frame.close).diff()
        traits=compute_traits(returns,frame,frame.close,False,drivers,None,cfg['traits'])
        for sid,kind,component in names:
            row={'subject':sid,'kind':kind,'instrument':symbol,'timeframe':'D','history_bars':len(frame),
                 'start':str(frame.index.min().date()),'end':str(frame.index.max().date()),'source_hash':datasets[symbol]['hash']}
            if component in TRAIT_NAMES:
                valid=traits[component].replace([np.inf,-np.inf],np.nan).dropna()
                if len(valid):
                    row.update(status='FEATURE_ONLY',feature_rows=len(valid),latest_value=float(valid.iloc[-1]),
                               historical_p05_p50_p95=np.quantile(valid,[.05,.5,.95]).tolist(),
                               reason='Native non-directional trait; no invented trade rule; driver date availability assumed')
                else:
                    row.update(status='BLOCKED',reason='Dated event history required' if component=='event_reactivity' else 'Matched-tenor point-in-time rate/driver inputs unavailable')
                rows.append(row)
            elif component=='level':
                row.update(status='BLOCKED',reason='Full-history level map cannot stand in for causal dated zone-history replay; zone adapter pending')
                rows.append(row)
            else:
                # Only the native displacement component is tested. Absorption and
                # sweep signals need dated zones/volume provenance, never backfilled.
                config={**cfg['push'],'lookback_bars':len(frame)}
                signals=push_signals(frame,atr_series(frame,14),[],config)
                direction=pd.Series(0,index=frame.index,dtype=int)
                bydate={str(t.date()):t for t in frame.index}
                for signal in signals:
                    if signal['type']=='displacement' and signal['date'] in bydate:
                        direction.loc[bydate[signal['date']]]=signal['dir']
                decisions=pd.DataFrame({'signal':direction},index=frame.index)
                sub=output/'cells'/symbol
                sub.mkdir(parents=True,exist_ok=True)
                for style,holding in [('fixed',5),('fixed',10),('fixed',20),('atr',20)]:
                    trades=replay_decisions(frame,decisions,symbol,style,holding)
                    cell={**row,'exit':f'{style}_{holding}','component_scope':'Native displacement only; zone sweep and absorption not claimed',
                          **statistics(trades,data['manifest']['bootstrap_paths'],data['manifest']['seed'])}
                    if not trades.empty:
                        path=sub/f'{sid}__{style}_{holding}.csv';trades.to_csv(path,index=False);cell['trade_file']=str(path.resolve())
                    rows.append(cell)
    # Shared cache metadata declares these sources as unadjusted front-month
    # futures. Their computed raw-price returns are not valid strategy P&L.
    series_config=REPO.parents[1]/'src/services/tv_cache/series.yaml'
    series={item['id'].upper():item for item in read_yaml(series_config)['series']}
    roll_unverified=[]
    for symbol,dataset in datasets.items():
        original=Path(dataset.get('original_path',dataset['path']))
        sources=series.get(symbol,{}).get('sources',[])
        if original.parent.name=='tradingview' and any('1!' in source for source in sources):
            dataset['asset']='FUTURES'
            dataset['contract_evidence']='Unadjusted front-month continuous series; no roll-aware P&L series'
            roll_unverified.append(symbol)
    for row in rows:
        if row['instrument'] in roll_unverified:
            row['asset']='FUTURES'
            if row['status'] in ('TESTED_EXPLORATORY','NO_TRADES'):
                row['unverified_raw_series_diagnostic']={key:row.pop(key) for key in list(row) if key in ('trades','expectancy_r','gross_expectancy_r','profit_factor','trade_sharpe','win_rate','risk','cost_sensitivity','expectancy_p05_p50_p95','formula_p','family_adjusted_p','formula_bh_discovery')}
                row.update(status='BLOCKED_ROLL',reason='Unadjusted continuous-futures series: roll-aware P&L is unavailable; raw diagnostics are excluded from rankings')
    manifest=data['manifest']
    manifest['unverified_roll_series']=roll_unverified
    manifest['cache_series_metadata_hash']=hash_file(series_config)
    manifest['supplement_source_hashes']={str(p.resolve()):hash_file(p) for p in [Path(__file__),REPO/'empire/traits.py',REPO/'empire/push.py',REPO/'personality_config.yaml']}
    manifest['source_hashes'].update(manifest['supplement_source_hashes'])
    manifest['driver_hashes']=driver_hashes
    manifest['supplement_scope']='12 native Empire traits plus displacement component; causal level-history adapter pending'
    result=summarize(rows,subjects,symbols,datasets,output,manifest)
    groups=[]
    for subject in subjects:
        tested=[r for r in rows if r['subject']==subject['id'] and r['status']=='TESTED_EXPLORATORY']
        groups.append({'subject':subject['id'],'kind':subject['kind'],'tested_exit_cells':len(tested),
                       'tested_instruments':len({r['instrument'] for r in tested}),
                       'positive_cells':sum(r['expectancy_r']>0 for r in tested),
                       'cells_with_100_trades':sum(r['trades']>=100 for r in tested),
                       'positive_lower_band_and_100_trades':sum(r['trades']>=100 and r.get('expectancy_p05_p50_p95',[-1])[0]>0 for r in tested),
                       'median_expectancy_r':float(np.median([r['expectancy_r'] for r in tested])) if tested else None})
    pd.DataFrame(groups).to_csv(output/'method_summary.csv',index=False)
    html=(output/'matrix.html').read_text()
    html=html.replace('Continuous/unverified futures and instrument substitutions are not used.',
                       'Unadjusted continuous-futures returns are excluded from rankings; their raw diagnostic files remain explicitly unverified.')
    html=html.replace('<h2>Results sorted by bootstrap lower expectancy</h2>',
                     '<p>Futures roll exclusions: '+', '.join(roll_unverified)+'. Method-level counts are in method_summary.csv.</p><h2>Results sorted by bootstrap lower expectancy</h2>')
    (output/'matrix.html').write_text(html,encoding='utf-8')
    result['limitations']=[text.replace('Continuous/unverified futures and instrument substitutions are not used.',
                             'Unadjusted continuous-futures returns are excluded from rankings; raw diagnostics remain explicitly unverified.') for text in result['limitations']]
    (output/'matrix.json').write_text(json.dumps(result,indent=2,default=str,allow_nan=False),encoding='utf-8')
    (output/'supplemented.flag').write_text('Complete')
    from .executive_summary import write_executive_summary
    write_executive_summary(output)
    from .tester_guide import write_tester_guide
    write_tester_guide(output)
    print(json.dumps(result['counts'],sort_keys=True))
    return result


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    finish(parser.parse_args().output)

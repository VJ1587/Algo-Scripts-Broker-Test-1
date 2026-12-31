"""Finish the matrix using documented genuine-OHLC suffixes and Empire coverage."""
from pathlib import Path
from io import BytesIO
from hashlib import sha256
import argparse
import json
import os
import subprocess
import pandas as pd
from .matrix import REPO,INSTITUTIONAL,load_history,hash_file,summarize,asset_class
from .matrix_supplement import finish


def genuine_suffix(raw):
    """Keep only the continuous genuine-OHLC history after the last reconstructed (close-only) row. Nothing is
    patched and no interior gap is removed: every row up to that point is cut, including genuine rows mixed in
    among reconstructed ones (2026-10-13: a refreshed USDJPY feed placed one FRED row inside MT5 bars)."""
    if 'close_only' not in raw or not raw.close_only.fillna(True).astype(bool).any():
        return raw,[]
    mask=raw.close_only.fillna(True).astype(bool)
    last=int(mask.to_numpy().nonzero()[0][-1])
    mixed=int((~mask.iloc[:last+1]).sum())
    if len(raw)-last-1<30:
        raise ValueError('Cannot use a continuous genuine-OHLC suffix: insufficient history after the last '
                         + ('interior ' if mixed else '') + 'reconstruction')
    return raw.iloc[last+1:].copy(),[{'source':'close-only reconstructed prefix'+(' with mixed genuine rows' if mixed else ''),
                                      'rows':last+1,'genuine_rows_dropped':mixed,'through':str(raw.date.iloc[last]),
                                      'reason':'Artificial ranges cannot support stop replay'}]


def finalize(output):
    output=Path(output).resolve()
    report=json.loads((output/'matrix.json').read_text())
    os.environ['SIM_CUTOFF']=report['manifest'].get('cutoff','2026-10-12')[:10]  # same bars as the matrix run
    if any(s.get('adapter')=='empire' for s in report['subjects']):
        from .executive_summary import write_executive_summary
        write_executive_summary(output)
        from .tester_guide import write_tester_guide
        write_tester_guide(output)
        print('Final matrix already contains the Empire supplement; refreshed its executive summary and tester guide')
        return report
    for source in sorted((REPO/'data/personality/bars').glob('*.csv')):
        symbol=source.stem
        if symbol not in report['instruments'] or symbol in report['datasets']:
            continue
        content=source.read_bytes();raw=pd.read_csv(BytesIO(content))
        try:
            valid,excluded=genuine_suffix(raw)
        except ValueError as exc:
            report['manifest'].setdefault('history_rejections',{})[symbol]=str(exc)  # recorded, never silent
            continue
        if not excluded:
            continue
        sub=output/'cells'/symbol;sub.mkdir(parents=True,exist_ok=True)
        snapshot=output/'inputs'/f'{symbol}.csv';valid.to_csv(snapshot,index=False)
        load_history(snapshot)
        dataset={'path':str(snapshot),'original_path':str(source),'rows':len(valid),'asset':asset_class(symbol),
                 'hash':hash_file(snapshot),'original_source_hash':sha256(content).hexdigest(),
                 'excluded_feed_parts':excluded}
        request=sub/'request.json'
        request.write_text(json.dumps({'symbol':symbol,'data':dataset,
            'subjects':[s for s in report['subjects'] if s['adapter']=='institutional'],
            'output':str(sub),'bootstrap':report['manifest']['bootstrap_paths'],'seed':report['manifest']['seed']}))
        env=os.environ.copy();env['PYTHONPATH']=str(REPO)+os.pathsep+env.get('PYTHONPATH','')
        env['OMP_NUM_THREADS']='1';env['OPENBLAS_NUM_THREADS']='1'
        result=subprocess.run([str(INSTITUTIONAL/'.venv/Scripts/python.exe'),'-m','sim.matrix','--worker',str(request)],
                              cwd=INSTITUTIONAL,env=env,capture_output=True,text=True,timeout=1200)
        (sub/'worker.log').write_text(result.stdout+result.stderr,encoding='utf-8')
        if result.returncode:
            raise RuntimeError(f'{symbol} worker failed: {result.stderr[-500:]}')
        report['datasets'][symbol]=dataset
        report['cells']=[row for row in report['cells'] if row['instrument']!=symbol]
        report['cells']+=json.loads((sub/'cells.json').read_text())
        report['cells']+=[{'subject':s['id'],'kind':s['kind'],'instrument':symbol,'timeframe':'D','status':'BLOCKED','reason':s['reason']}
                           for s in report['subjects'] if s['adapter']=='blocked']
        report['manifest'].setdefault('history_selections',{})[symbol]=excluded
    report['manifest']['finalizer_source_hash']=hash_file(__file__)
    summarize(report['cells'],report['subjects'],report['instruments'],report['datasets'],output,report['manifest'])
    return finish(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    finalize(parser.parse_args().output)

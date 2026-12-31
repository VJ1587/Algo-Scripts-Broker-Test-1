"""Explicit exploratory COT replay against the frozen daily matrix, all FX pairs."""
import argparse
import json
from pathlib import Path
from .matrix import worker, INSTITUTIONAL, read_yaml

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--matrix',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--allow-assumed-cot',action='store_true')
    args = p.parse_args()
    data=json.loads(args.matrix.read_text())
    subject=next(s for s in data['subjects'] if s['id']=='s5_positioning_exhaustion')
    args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    for symbol, dataset in data['datasets'].items():
        if dataset['asset']!='FX': continue
        out=(args.output/symbol).resolve()
        out.mkdir(parents=True,exist_ok=True)
        request={'symbol':symbol,'output':str(out),'data':dataset,'subjects':[subject],
                 'bootstrap':300,'seed':42,'cot_source_dir':str(INSTITUTIONAL/'data/raw/cot/markets'),
                 'allow_assumed_cot':args.allow_assumed_cot}
        target=out/'request.json'
        target.write_text(json.dumps(request,indent=2))
        rows.extend(worker(target))
        (args.output/'results.json').write_text(json.dumps({'scope':'COT dated exploratory supplement; frozen prices and assumed costs',
              'allow_assumed_cot':args.allow_assumed_cot,'cells':rows},indent=2,default=str,allow_nan=False))
    return 0

if __name__=='__main__':
    raise SystemExit(main())

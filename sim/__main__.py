"""Run with python -m sim. All commands are offline and read local files."""
import argparse
import importlib
import inspect
from hashlib import sha256
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from .engine import run,DEFAULTS
from .ledger import Ledger
from .plugs import replay,momentum_rule,indicator_rule
from .store import read_bars,read_trades,validate_bars,utc
from .deception import corrupt_signals
from .math import metrics
from .verdict import write_report


def demo_bars(seed=42,length=800):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range('2022-01-03',periods=length,tz='UTC')+pd.Timedelta(hours=22)
    rows = []
    common = rng.normal(0,.003,length)
    for symbol,start in [('EURUSD',1.1),('GBPUSD',1.3),('USDJPY',140.)]:
        returns = (common if symbol!='USDJPY' else -common)+rng.normal(0,.004,length)
        close = start*np.exp(np.cumsum(returns))
        op = np.r_[start,close[:-1]]
        width = rng.uniform(.001,.006,length)
        rows.append(pd.DataFrame({'instrument':symbol,'time':dates,'open_time':dates-pd.offsets.BDay(),'available_at':dates,
            'open':op,'close':close,'high':np.maximum(op,close)*(1+width),
            'low':np.minimum(op,close)*(1-width),'spread':start*.0001,'commission':start*.00002,
            'swap_long':start*.00001,'swap_short':-start*.000005,
            'swap_days':np.where(dates.dayofweek==2,3,1)}))
    return pd.concat(rows,ignore_index=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Offline five-lens strategy robustness tester')
    parser.add_argument('mode',choices=['demo','trades','rule','indicator'])
    parser.add_argument('--trades',type=Path)
    parser.add_argument('--bars',type=Path)
    parser.add_argument('--signals',type=Path)
    parser.add_argument('--session-calendar',type=Path,help='CSV instrument,time with expected daily close sessions')
    parser.add_argument('--strategy',default='sim.plugs:momentum_rule',help='module:factory returning a causal history -> Order callback')
    parser.add_argument('--parameters',default='{}',help='JSON factory parameters')
    parser.add_argument('--config',type=Path,help='JSON simulation configuration overrides')
    parser.add_argument('--output',type=Path,default=Path('output/sim/latest'))
    parser.add_argument('--journal',type=Path,default=Path('data/sim/research.sqlite'))
    parser.add_argument('--asof',help='Explicit zoned cutoff, e.g. 2026-10-12T12:00:00Z')
    parser.add_argument('--seed',type=int)
    parser.add_argument('--quick',action='store_true',help='Small engineering run; never evidence for deploying capital')
    parser.add_argument('--state-columns',help='Comma-separated numeric entry-state columns in trade CSV')
    parser.add_argument('--current-state',help='JSON numeric array in state-column order')
    args = parser.parse_args(argv)
    ledger = None
    try:
        config = json.loads(args.config.read_text(encoding='utf-8-sig')) if args.config else {}
        if args.seed is not None:
            config['seed'] = args.seed
        if args.quick:
            config.update(twins=99,resamples=200,forward_paths=64,replay_paths=3,path_resamples=3,scenario_strengths=[1.])
        seed = config.get('seed',DEFAULTS['seed'])
        parameters = json.loads(args.parameters)
        if not isinstance(parameters,dict) or not isinstance(config,dict):
            raise ValueError('Config and parameters must be JSON objects')
        bars,rule,factory,quality,extra_code = None,None,None,{},[]
        fixed_exit = False
        if args.mode=='trades':
            if not args.trades:
                raise ValueError('trades mode requires --trades')
            trades = read_trades(args.trades)
            if args.asof:
                cutoff = pd.Timestamp(args.asof)
                if cutoff.tzinfo is None:
                    raise ValueError('asof requires a UTC offset')
                trades = trades[trades.exit_time<=cutoff].copy()
            subject = 'trade list'
        else:
            if args.mode=='demo':
                bars,quality = validate_bars(demo_bars(seed,160 if args.quick else 800),args.asof)
                factory = momentum_rule
                parameters = {'lookback':20,'stop_atr':1.5,'target':2.,'holding':10,**parameters}
                subject = 'synthetic momentum demo'
            else:
                if not args.bars:
                    raise ValueError('rule/indicator mode requires --bars')
                bars,quality = read_bars(args.bars,args.asof,args.session_calendar)
                subject = args.strategy
                if args.mode=='rule':
                    module,sep,name = args.strategy.partition(':')
                    if not sep:
                        raise ValueError('strategy requires module:factory')
                    factory = getattr(importlib.import_module(module),name)
                    source = inspect.getsourcefile(factory)
                    if source:
                        extra_code.append(source)
            if args.mode=='indicator':
                if not args.signals:
                    raise ValueError('indicator mode requires --signals')
                signals = pd.read_csv(args.signals)
                rule = indicator_rule(signals,**parameters)
                subject = 'dated indicator'
            else:
                rule = factory(**parameters)
            trades = replay(bars,rule,seed=seed)
        ledger = Ledger(args.journal)
        report,path = run(trades,args.output,ledger,subject,config,bars,rule,factory,parameters,quality,
                        args.state_columns.split(',') if args.state_columns else None,
                        json.loads(args.current_state) if args.current_state else None,
                        fixed_exit,extra_code,future_replay=args.mode!='indicator',
                        input_metadata={key:sha256(path.read_bytes()).hexdigest() for key,path in
                            [('raw_signals',args.signals),('raw_bars',args.bars),('raw_trades',args.trades),('session_calendar',args.session_calendar)] if path is not None})
        if args.mode=='indicator':
            exits = []
            for holding in (5,10,20):
                ledger.register(subject,{'signals':args.signals.read_text(encoding='utf-8-sig'),'holding':holding,'exit':'fixed'})
                sample = replay(bars,indicator_rule(signals,**{**parameters,'holding':holding}),seed=seed,fixed_exit=True)
                exits.append({'holding_bars':holding,'exit':'fixed',**metrics(sample.net_r)})
            exits.append({'exit':'ATR stop/target',**metrics(trades.net_r)})
            report['indicator_exits'] = exits
            report['indicator_fragile'] = len({r['expectancy_r']>0 for r in exits if r['expectancy_r'] is not None})>1
            corruption = []
            for kind in ('missing','late','noise','sign'):
                sample = replay(bars,indicator_rule(corrupt_signals(signals,kind,seed),**parameters),seed=seed)
                corruption.append({'kind':kind,**metrics(sample.net_r)})
            report['deception']['direction_series_corruption'] = corruption
            # Count exit and corruption variants before correcting significance.
            for kind in ('missing','late','noise','sign'):
                ledger.register(subject,{'parameters':parameters,'input_corruption':kind,'signals':args.signals.read_text(encoding='utf-8-sig')})
            report['trial_count'] = ledger.register(subject,{'parameters':parameters,'signals':args.signals.read_text(encoding='utf-8-sig'),'exit':'ATR'})
            from .verdict import gates_from_results,grade
            report['gates'] = gates_from_results(report,report['config'])
            report['grade'] = grade(report['gates'])
            path = write_report(report,args.output)
            ledger.append('indicator_final',report['manifest']['run_id'],{'grade':report['grade'],'trial_count':report['trial_count']})
        print(f"{report['grade']}: {len(trades)} trades; report {path.resolve()}")
        return 0
    except (ValueError,KeyError,OSError,ImportError,AttributeError) as error:
        print(f'Simulation rejected: {error}',file=sys.stderr)
        return 2
    finally:
        if ledger is not None:
            ledger.close()


if __name__=='__main__':
    raise SystemExit(main())

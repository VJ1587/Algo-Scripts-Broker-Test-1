"""Orchestration shared by CLI and Python callers."""
from hashlib import sha256
from pathlib import Path
import importlib
import platform
import subprocess
import numpy as np
import pandas as pd
from . import __version__
from .costs import Costs
from .math import metrics,quarter_kelly
from .resample import trade_bootstrap,independent_bets,path_bootstrap,jitter_parameters,summarize_equity
from .scenarios import simulate,bars_from_returns,library,reverse_stress
from .deception import count_traps,inject_at_stops
from .plugs import replay
from .store import fingerprint
from .verdict import gates_from_results,grade,write_report
from .ledger import stable_hash

DEFAULTS = {'seed':42,'twins':5000,'resamples':10000,'forward_paths':5000,'horizon':63,
            'replay_paths':20,'path_resamples':20,'risks':[.005,.01,.02],'selected_risk':.01,
            'drawdown':.20,'ruin':.50,'week_block':4,'scenario_strengths':[1.,1.5,2.]}


def validate_config(config):
    for k in ('twins','resamples','forward_paths','horizon','replay_paths','path_resamples','week_block'):
        if not isinstance(config[k],int) or config[k]<1:
            raise ValueError(f'{k} must be a positive integer')
    if config['selected_risk'] not in config['risks'] or any(not 0<x<1 for x in config['risks']):
        raise ValueError('Selected risk must be one of the risk levels in (0,1)')
    if any(config[k] is not None and not 0<config[k]<1 for k in ('drawdown','ruin')):
        raise ValueError('Drawdown and ruin equity floor must be in (0,1)')
    if config['horizon']>252:
        raise ValueError('Horizons over 252 days need the regime model, not this GARCH-only baseline')
    if any(x<1 or not np.isfinite(x) for x in config['scenario_strengths']):
        raise ValueError('Scenario strengths must be finite and at least 1')


def code_manifest(extra_files=()):
    root = Path(__file__).parent
    hashes = {p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(root.glob('*.py'))}
    for path in extra_files:
        p = Path(path)
        hashes[str(p)] = sha256(p.read_bytes()).hexdigest()
    result = subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True,check=False)
    return {'package_version':__version__,'git_head':result.stdout.strip() if result.returncode==0 else 'unavailable',
            'code_hash':stable_hash(hashes),'source_hashes':hashes,'python':platform.python_version(),
            'numpy':np.__version__,'pandas':pd.__version__}


def run(trades,output,ledger,subject='trade list',config=None,bars=None,rule=None,
        rule_factory=None,parameters=None,quality=None,state_columns=None,current_state=None,
        fixed_exit=False,extra_code=(),future_replay=True,input_metadata=None):
    config = {**DEFAULTS,**(config or {})}
    validate_config(config)
    if len(trades)<2:
        raise ValueError('Strategy generated fewer than two trades; cannot grade')
    parameters = parameters or {}
    inputs = {'trades':fingerprint(trades),'bars':fingerprint(bars) if bars is not None else None,**(input_metadata or {})}
    source_manifest = code_manifest(extra_code)
    variant = {'subject':subject,'parameters':parameters,'inputs':inputs,'fixed_exit':fixed_exit,'code_hash':source_manifest['code_hash']}
    trial_count = ledger.register(subject,variant)
    risk_opts = {k:config[k] for k in ('risks','drawdown','ruin')}
    report = {'subject':subject,'config':config,'trial_count':trial_count,'metrics':metrics(trades.net_r),
        'independent_bets':independent_bets(trades),'data_quality':quality or {},
        'manifest':{'seed':config['seed'],'inputs':inputs,'parameters':parameters,**source_manifest},
        'limitations':['Research implementation; a synthetic demonstration establishes no trading edge.',
            'Sequential equity compounding does not model simultaneous portfolio margin/exposure.',
            'Walk-forward, sealed holdout, purged PBO, fitted extreme tails and automatic scanner replay remain unassessed.',
            'Scenario dials and crisis covariance require historical calibration before the stress gate can pass.']}
    report['past'] = trade_bootstrap(trades,paths=config['resamples'],seed=config['seed'],week_block=config['week_block'],**risk_opts)
    execution = {}
    for multiple in (1,2,5):
        x = trades.gross_r-Costs(multiple).charge(trades.spread_r,trades.commission_r,trades.swap_r)
        execution[f'spread_{multiple}x'] = metrics(x)
    for slip in (0,.5,1):
        x = trades.gross_r-Costs(1,slip).charge(trades.spread_r,trades.commission_r,trades.swap_r)
        execution[f'slippage_{slip:g}'] = metrics(x)
    rng = np.random.default_rng(config['seed'])
    kept = ~((trades.order_type=='limit')&(rng.random(len(trades))<.1))
    execution['missed_limits_10pct'] = metrics(trades.loc[kept,'net_r'])
    report['execution_stress'] = execution
    null = importlib.import_module('.null',__package__)
    if bars is not None and rule is not None:
        report['coin_flip'] = null.random_twins(trades,bars,config['twins'],config['seed'],fixed_exit)
        path_expectancies = []
        for p in range(config['path_resamples']):
            synthetic = path_bootstrap(bars,config['seed']+p)
            result = replay(synthetic,rule,seed=config['seed']+p,fixed_exit=fixed_exit)
            if len(result):
                path_expectancies.append(float(result.net_r.mean()))
        report['past']['path_resampling'] = {'completed':len(path_expectancies),
            'expectancy_p05_p50_p95':np.quantile(path_expectancies,[.05,.5,.95]).tolist() if path_expectancies else None,
            'real_minus_synthetic_mean_r':float(trades.net_r.mean()-np.mean(path_expectancies)) if path_expectancies else None,
            'interpretation':'Real-minus-synthetic is a level-value diagnostic only if the rule actually uses levels'}
        if rule_factory:
            jitter = []
            for name,params in jitter_parameters(parameters):
                ledger.register(subject,{**variant,'parameters':params})
                sample = replay(bars,rule_factory(**params),seed=config['seed'],fixed_exit=fixed_exit)
                jitter.append({'variant':name,'parameters':params,**metrics(sample.net_r)})
            report['past']['parameter_jitter'] = jitter
        report['trial_count'] = ledger.register(subject,variant)
        traps = count_traps(bars)
        sweeps = sum(v['sweep_count'] for v in traps.values())
        opportunities = sum(v['sweep_opportunities'] for v in traps.values())
        rate = (sweeps+1)/(opportunities+2)
        stressed = []
        for multiple in (1,2,3):
            perturbed,meta = inject_at_stops(bars,trades,rate,multiple,config['seed'])
            sample = replay(perturbed,rule,seed=config['seed'],fixed_exit=fixed_exit)
            stressed.append({**meta,**metrics(sample.net_r)})
        report['deception'] = {'trap_catalog':traps,'injection':stressed,'status':'PARTIAL',
                               'corrupted_feeds':'Requires feed-aware rule adapters; direction-series tests run in indicator mode'}
        if future_replay:
            rows,baselines = [],{}
            for scenario in library():
                strengths = [1.] if scenario.name=='calm continuation' else config['scenario_strengths']
                for strength in strengths:
                    s = scenario.strength(strength)
                    returns,symbols,meta = simulate(bars,s,config['forward_paths'],config['horizon'],config['seed'])
                    replay_count = min(config['replay_paths'],len(returns))
                    worlds = bars_from_returns(bars,returns[:replay_count],symbols,config['seed'],True,s)
                    expectations,drawdowns,breaches,ruins = [],[],[],[]
                    no_trades = 0
                    for world in worlds:
                        sample = replay(world,rule,Costs(1,s.slippage),config['seed'],fixed_exit)
                        if not len(sample):
                            no_trades += 1
                            drawdowns.append(0.)
                            if config["drawdown"] is not None:
                                breaches.append(0.)
                            if config["ruin"] is not None:
                                ruins.append(0.)
                            continue
                        expectations.append(float(sample.net_r.mean()))
                        equity = summarize_equity(sample.net_r.to_numpy()[None,:],**risk_opts)[f"{config['selected_risk']:g}"]
                        drawdowns.append(equity['max_drawdown_p05_p50_p95'][1])
                        if equity['drawdown_breach_rate'] is not None:
                            breaches.append(equity['drawdown_breach_rate'])
                        if equity['ruin_rate'] is not None:
                            ruins.append(equity['ruin_rate'])
                    rows.append({'name':s.name,'strength':strength,'evidence':s.evidence,
                        'expectancy_r':float(np.mean(expectations)) if expectations else None,
                        'drawdown_breach_rate':float(np.mean(breaches)) if breaches else None,
                        'ruin_rate':float(np.mean(ruins)) if ruins else None,
                        'drawdown_p95':float(np.quantile(drawdowns,.95)) if drawdowns else None,
                        'replayed_paths':replay_count,'no_trade_paths':no_trades,'model':meta})
                    if scenario.name=='calm continuation':
                        for h in sorted({min(21,config['horizon']),config['horizon']}):
                            baselines[str(h)] = {symbol:np.quantile(np.exp(returns[:,:h,i].sum(axis=1))-1,[.05,.5,.95]).tolist()
                                                 for i,symbol in enumerate(symbols)}
            report['future'] = {'scenarios':rows,'baseline_return_p05_p50_p95':baselines,
                'equal_weight_expectancy_r':float(np.mean([r['expectancy_r'] for r in rows if r['expectancy_r'] is not None])) if any(r['expectancy_r'] is not None for r in rows) else None,
                'user_weighted_expectancy_r':None,'worst_expectancy_r':min((r['expectancy_r'] for r in rows if r['expectancy_r'] is not None),default=None),
                'limitation':'Forward closes use all requested paths; rule replay uses the explicit replay_paths budget. Costs/access are tested, regime paths and margin hikes pending.'}
        else:
            report['future'] = {'status':'UNASSESSED','reason':'Dated indicator readings cannot generate signals on unseen future prices; provide a causal rule factory'}
    else:
        report['coin_flip'] = null.formula_test(trades,config['twins'],config['seed'])
        report['deception'] = {'status':'UNASSESSED','reason':'Trade list has no rule or stop placements to replay'}
        report['future'] = {'status':'UNASSESSED','reason':'Supply recorded scenario regime weights or a replayable rule; no future returns invented for trades'}
        if config.get('regime_worlds'):
            from .scenarios import regime_weights
            rows = []
            for name,probabilities in config['regime_worlds'].items():
                weights = regime_weights(trades,probabilities)
                conditional = trade_bootstrap(trades,config['resamples'],config['seed'],config['week_block'],weights,**risk_opts)
                risk = conditional['risk'][f"{config['selected_risk']:g}"]
                rows.append({'name':name,'expectancy_r':float(np.average(trades.net_r,weights=weights)),
                             'drawdown_breach_rate':risk['drawdown_breach_rate'],'regime_weights':probabilities,
                             'evidence':'user-supplied regime mix, not price-path replay','resampling':conditional})
            report['future'] = {'status':'REGIME REWEIGHTING ONLY','scenarios':rows,
                                'equal_weight_expectancy_r':float(np.mean([r['expectancy_r'] for r in rows])),
                                'worst_expectancy_r':min(r['expectancy_r'] for r in rows)}
        report['limitations'].append('Trade-list mode supports formula and trade resampling; price replay, deception and future paths are unavailable.')
    if state_columns and current_state is not None:
        from .now import match
        weights,metadata = match(trades[state_columns].to_numpy(float),current_state)
        report['present'] = {**metadata,'weighted_expectancy_r':float(np.average(trades.net_r,weights=weights)),
            'conditional_resampling':trade_bootstrap(trades,config['resamples'],config['seed'],config['week_block'],weights,**risk_opts),
            'limitation':'Week weights approximate trade-state matches; dated feed-to-state adapter remains the caller responsibility'}
        made = trades.exit_time.max()
        ledger.append('present_read',stable_hash({'inputs':inputs,'config':config}),
            {'made_at':made.isoformat(),'expires_at':(made+pd.offsets.BDay(20)).isoformat(),
             'expected_r':report['present']['weighted_expectancy_r'],'state':current_state,
             'status':report['present']['status'],'scoring':'Compare next 20 trading days net R per trade; outcome adapter pending'})
    else:
        report['present'] = {'status':'UNASSESSED','reason':'No logged entry-state columns and current state supplied'}
    wins = trades.gross_r[trades.gross_r>0]
    losses = -trades.gross_r[trades.gross_r<0]
    if len(wins) and len(losses):
        report['sizing'] = {'quarter_kelly_ceiling':quarter_kelly(report['past']['win_rate_p05'],float(wins.mean()/losses.mean()),
                                   max(0,float((trades.gross_r-trades.net_r).mean()/losses.mean()))),
                           'limitation':'Sizing diagnostic; variable payoffs and portfolio limits require separate checks'}
    def spread_drawdown(mult):
        values = trades.net_r.to_numpy()-(mult-1)*trades.spread_r.to_numpy()
        return summarize_equity(values[None,:],**risk_opts)[f"{config['selected_risk']:g}"]['max_drawdown_p05_p50_p95'][1]
    report['reverse_stress'] = reverse_stress(spread_drawdown,config['drawdown']) if config['drawdown'] is not None else {'status':'UNASSESSED'}
    report['reverse_stress']['search'] = 'Recorded trade sequence, spread multiplier 1x to 4x only; not global reverse stress'
    report['gates'] = gates_from_results(report,config)
    report['grade'] = grade(report['gates'])
    report['manifest']['run_id'] = stable_hash({'inputs':inputs,'config':config,'code':report['manifest']['code_hash'],'variant':variant})
    ledger.append('run',report['manifest']['run_id'],{'subject':subject,'grade':report['grade'],'manifest':report['manifest']})
    return report,write_report(report,output)

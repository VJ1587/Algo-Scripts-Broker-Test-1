from pathlib import Path
import json
import numpy as np
import pandas as pd
import pytest

from sim.__main__ import demo_bars,main
from sim.costs import Costs
from sim.store import validate_bars,validate_trades,known_at,utc
from sim.plugs import replay,Order,momentum_rule,indicator_rule
from sim.resample import summarize_equity,trade_bootstrap,independent_bets,path_bootstrap
from sim.scenarios import simulate,factor_map,stack,Scenario,fit_garch,bars_from_returns,reverse_stress
from sim.now import match
from sim.math import false_discoveries,effective_bets,calibration,quarter_kelly,edge_decay
from sim.verdict import grade
from sim.ledger import Ledger,mistake_cause
from sim.loop import correlation_dial,scenario_state,promotion_review
import importlib
null = importlib.import_module('sim.null')


def trade_frame():
    rows = []
    for i,r in enumerate([2.,-1.,1.,-1.,2.,-1.]):
        t = pd.Timestamp('2026-01-05T08:00:00Z')+pd.Timedelta(days=7*i)
        rows.append({'instrument':'EURUSD','entry_time':t,'exit_time':t+pd.Timedelta(days=1),
                     'direction':1,'gross_r':r,'spread_r':.04,'commission_r':.01,'swap_r':.01})
    return validate_trades(pd.DataFrame(rows))


def tiny_bars():
    dates = pd.bdate_range('2026-01-05',periods=4,tz='UTC')
    return pd.DataFrame({'instrument':'EURUSD','time':dates,'open_time':dates-pd.offsets.BDay(),'available_at':dates,
                         'open':[100.,100.,97.,100.],'high':[101.,103.,99.,101.],
                         'low':[99.,99.,96.,99.],'close':[100.,101.,98.,100.],
                         'spread':.1,'commission':.02,'swap_long':.03,'swap_short':-.01,'swap_days':1})


def first_order(history):
    return Order(1,1.,2.,3) if len(history)==1 else None


def test_stop_first_and_costs():
    result = replay(tiny_bars(),first_order)
    assert result.gross_r.iloc[0] == -1
    assert result.net_r.iloc[0] == pytest.approx(-1.12)


def test_gap_stop_fills_at_next_open():
    bars = tiny_bars()
    bars.loc[1,['low','high']] = [99.5,101.5]
    result = replay(bars,first_order)
    assert result.gross_r.iloc[0] == -3
    assert result.swap_r.iloc[0] == pytest.approx(.03)


def test_short_gap_stop():
    bars = tiny_bars()
    bars.loc[1,['high','low']] = [100.5,99.5]
    bars.loc[2,['open','high','low','close']] = [104,105,103,104]
    result = replay(bars,lambda h:Order(-1,1,2,3) if len(h)==1 else None)
    assert result.gross_r.iloc[0] == -4


def test_swap_triple_day_and_signed_income():
    bars = tiny_bars()
    bars.loc[1,'swap_days'] = 3
    result = replay(bars,first_order,fixed_exit=True)
    assert result.swap_r.iloc[0] == pytest.approx(.12)
    assert Costs(2,.5).charge(.1,.02,-.03) == pytest.approx(.29)


def test_availability_filter_prevents_future_input():
    bars = tiny_bars()
    bars.loc[1,'available_at'] = bars.loc[3,'time']
    seen = []
    replay(bars,lambda h:seen.append(list(h.time)) or None)
    assert bars.loc[1,'time'] not in seen[1]
    with pytest.raises(ValueError,match='explicit'):
        utc(pd.Series(['2026-01-01']))
    cot = pd.DataFrame({'available_at':['2026-01-09T20:30:00Z'],'position':[10]})
    assert known_at(cot,'2026-01-09T20:29:00Z').empty
    assert len(known_at(cot,'2026-01-09T20:30:00Z'))==1


def test_asof_and_bad_feed_exclusion():
    bars = demo_bars(length=40)
    broken = bars[bars.instrument=='EURUSD'].copy()
    broken.instrument = 'BAD'
    broken.loc[broken.index[0],'spread'] = 0
    clean,quality = validate_bars(pd.concat([bars,broken]))
    assert 'BAD' in quality['excluded']
    assert 'BAD' not in clean.instrument.unique()
    cutoff = bars.time.sort_values().iloc[20]
    filtered,_ = validate_bars(bars,cutoff)
    assert filtered.time.max()<=cutoff
    with pytest.raises(ValueError,match='No valid'):
        validate_bars(broken)


def test_missing_weekdays_and_duplicate_rejected():
    bars = tiny_bars()
    with pytest.raises(ValueError,match='missing weekdays'):
        validate_bars(bars.drop(index=1))
    with pytest.raises(ValueError,match='duplicate'):
        validate_bars(pd.concat([bars,bars.iloc[:1]]))


def test_independent_currency_overlap_clusters():
    frame = trade_frame()
    copy = frame.iloc[[0]].copy()
    copy.instrument = 'GBPUSD'
    assert independent_bets(pd.concat([frame,copy]))==len(frame)
    copy.instrument = 'AUDNZD'
    assert independent_bets(pd.concat([frame,copy]))==len(frame)+1


def test_equity_includes_initial_peak_and_absorbing_ruin():
    result = summarize_equity(np.array([[-1.,1.],[-300.,100.]]),risks=[.01],drawdown=.005,ruin=.5)['0.01']
    assert result['drawdown_breach_rate']==1
    assert result['ruin_rate']==.5
    assert result['equity_fan'][0][0]==1
    assert result['terminal_equity_p05_p50_p95'][0]>=0


def test_bootstrap_seed_matches_exactly():
    a = trade_bootstrap(trade_frame(),paths=50,seed=3)
    b = trade_bootstrap(trade_frame(),paths=50,seed=3)
    assert a==b
    assert a!=trade_bootstrap(trade_frame(),paths=50,seed=4)


def test_null_p_never_zero_and_trade_formula_labeled():
    assert null.permutation_p(2,[0,1]) == pytest.approx(1/3)
    result = null.formula_test(trade_frame(),paths=100)
    assert result['status']=='FORMULA ONLY'
    assert 0<result['p']<=1


def test_random_twins_repeat():
    bars = demo_bars(length=70)
    trades = replay(bars,momentum_rule())
    a = null.random_twins(trades,bars,paths=20,seed=11)
    b = null.random_twins(trades,bars,paths=20,seed=11)
    assert a==b
    assert all(0<a[k]['p']<=1 for k in ['A','B','C','D'])


def test_currency_factor_triangle_and_usd_signs():
    factors,matrix = factor_map(['EURUSD','USDJPY','EURJPY'])
    values = np.arange(len(factors))*.001
    pair = matrix@values
    assert pair[0]+pair[1]==pytest.approx(pair[2])
    factors,matrix = factor_map(['EURUSD','USDJPY'])
    eurusd,usdjpy = matrix@np.array([-.01 if f in ('EUR','JPY') else 0 for f in factors])
    assert eurusd<0 and usdjpy>0


def test_forward_63_steps_reproducible_and_daily_scale():
    bars = demo_bars(length=120)
    a,symbols,meta = simulate(bars,paths=1500,horizon=63,seed=8)
    b,_,_ = simulate(bars,paths=1500,horizon=63,seed=8)
    assert a.shape==(1500,63,3)
    np.testing.assert_array_equal(a,b)
    terminal_std = a[:,:,symbols.index('EURUSD')].sum(axis=1).std()
    assert .01<terminal_std<.25  # Reject the ~250x shrink bug.
    assert all(0<f['alpha']+f['beta']<1 for f in meta['fits'].values())
    assert meta['clipped_factor_days']==0


def test_synthetic_full_bar_geometry_and_joint_bootstrap():
    bars = demo_bars(length=70)
    returns,symbols,_ = simulate(bars,paths=2,horizon=21)
    worlds = bars_from_returns(bars,returns,symbols,future=True)
    for world in worlds:
        assert (world.high>=world[['open','close']].max(axis=1)).all()
        assert (world.low<=world[['open','close']].min(axis=1)).all()
        assert world.time.min()>bars.time.max()
    path = path_bootstrap(bars,seed=8)
    assert len(path)==len(bars)-3
    assert path.equals(path_bootstrap(bars,seed=8))


def test_present_thin_and_no_precedent():
    weights,meta = match(np.arange(10.)[:,None],[5.])
    assert np.isfinite(weights).all() and meta['status']=='THIN'
    _,meta = match(np.arange(10.)[:,None],[100.])
    assert meta['status']=='NO PRECEDENT'


def test_math_layers_base_rate_and_concentration():
    assert false_discoveries([.001,.02,.5]).tolist()==[True,True,False]
    assert effective_bets(np.ones((6,6)))==pytest.approx(1.)
    assert effective_bets(np.eye(6))==pytest.approx(6.)
    score = calibration([.1,.9],[0,1])
    assert score['beats_base_rate'] and score['brier']==pytest.approx(.01)
    assert quarter_kelly(.5,2,.1)<quarter_kelly(.5,2)
    assert edge_decay(np.zeros(50,bool),.45,.35)['status']=='DEAD'


@pytest.mark.parametrize('missing',range(9))
def test_missing_gate_never_full_pass(missing):
    gates = [{'status':'PASS'} for _ in range(9)]
    gates[missing]['status']='UNASSESSED'
    assert grade(gates)!='PASS'


def test_fail_gates_and_half_risk():
    gates = [{'status':'PASS'} for _ in range(9)]
    assert grade(gates)=='PASS'
    gates[6]['status']='FAIL'
    assert grade(gates)=='HALF RISK'
    gates[1]['status']='FAIL'
    assert grade(gates)=='FAIL'


def test_trials_deduplicated_and_forecasts_append_only(tmp_path):
    ledger = Ledger(tmp_path/'records.sqlite')
    assert ledger.register('family',{'lookback':20})==1
    assert ledger.register('family',{'lookback':20})==1
    assert ledger.register('family',{'lookback':22})==2
    for i in range(5):
        ledger.forecast(str(i),{'probability':.6,'expires_at':'2026-02-01T00:00:00Z'})
    assert ledger.entries('forecast')[-1]['locked']
    with pytest.raises(ValueError,match='before'):
        ledger.resolve('0',1,'2026-01-01T00:00:00Z')
    ledger.resolve('0',1,'2026-02-01T00:00:00Z')
    with pytest.raises(ValueError,match='already'):
        ledger.resolve('0',1,'2026-02-02T00:00:00Z')
    ledger.close()


def test_scenario_stack_and_review_no_automatic_promotion():
    a = Scenario('war',2,.1,.01,.7,2,.5,.1,{'EUR':.001})
    b = Scenario('squeeze',1.5,.2,.02,.5,2,.2,.2,{'EUR':-.002})
    combo = stack(a,b)
    assert combo.volatility==3 and combo.jump_rate==pytest.approx(.3)
    assert combo.correlation==.7 and combo.halt_rate==pytest.approx(.28)
    assert correlation_dial(np.eye(2),np.eye(2),np.ones((2,2)))==0
    assert scenario_state(.6)=='rising'
    assert scenario_state(.2,10)=='rising'
    assert not promotion_review([0]*30,[1]*30,[0]*6,[1]*6,1)['eligible']
    assert reverse_stress(lambda x:x/10,limit=.2)['strength']==pytest.approx(2,abs=.001)
    assert mistake_cause(data_bad=True,trap=True)=='data'


def test_indicator_no_future_signal_and_corruption():
    bars = demo_bars(length=30)
    signals = bars[['instrument','time','available_at']].copy()
    signals['direction'] = 1
    signals['available_at'] += pd.Timedelta(days=1)
    assert replay(bars,indicator_rule(signals)).empty


def test_trade_cli_and_empty_inputs_fail(tmp_path):
    source = tmp_path/'trades.csv'
    trade_frame().to_csv(source,index=False)
    output,journal = tmp_path/'output',tmp_path/'research.sqlite'
    assert main(['trades','--trades',str(source),'--quick','--output',str(output),'--journal',str(journal)])==0
    report = json.loads((output/'report.json').read_text())
    assert report['grade']!='PASS'
    assert report['gates'][1]['status']=='UNASSESSED'
    assert report['config']['drawdown']==.2 and report['config']['ruin']==.5
    assert (output/'report.html').exists()
    assert main(['trades'])==2


def test_regime_reweighting_rejects_unseen_regime():
    from sim.scenarios import regime_weights
    frame = trade_frame()
    frame['regime'] = ['calm']*3+['stress']*3
    weights = regime_weights(frame,{'calm':.2,'stress':.8})
    assert weights[:3].sum()/weights.sum()==pytest.approx(.2)
    with pytest.raises(ValueError,match='No recorded'):
        regime_weights(frame,{'unknown':1})


def test_purged_variant_selection_and_attribution():
    from sim.math import purged_overfitting,attribution,surprise
    first = trade_frame()
    second = first.copy()
    first['net_r'] = [2,2,2,-1,-1,-1]
    second['net_r'] = [1,1,1,2,2,2]
    result = purged_overfitting({'first':first,'second':second},[
        ('2026-01-01T00:00:00Z','2026-01-25T00:00:00Z','2026-01-25T00:00:00Z','2026-03-01T00:00:00Z')])
    assert result['selection_failure_rate']==1 and result['valid_splits']==1
    assert attribution(1.,{'useless':1.1})['useless']['flag_remove']
    assert surprise(100.,np.arange(100.))['outside_5_95']


def test_assumption_kill_condition_requires_consecutive_days():
    from sim.ledger import check_claim
    assert check_claim([-.4]*20+ [.1]*19,-1,-.2,kill_high=0)['status']=='weakening'
    assert check_claim([-.4]*20+ [.1]*20,-1,-.2,kill_high=0)['status']=='broken'


def test_session_calendar_accepts_real_holiday_without_patching():
    bars = tiny_bars().drop(index=1)
    calendar = bars[['instrument','time']].copy()
    good,quality = validate_bars(bars,session_calendar=calendar)
    assert len(good)==3 and not quality['excluded']


def test_missing_cost_columns_rejected():
    with pytest.raises(ValueError,match='Missing bar columns'):
        validate_bars(tiny_bars().drop(columns=['swap_days']))


def test_forecast_lock_cannot_be_overridden_by_payload(tmp_path):
    ledger = Ledger(tmp_path/'locks.sqlite')
    for i in range(5):
        ledger.forecast(str(i),{'id':'overwrite','locked':False,'probability':.6,'expires_at':'2026-02-01T00:00:00Z'})
    assert ledger.entries('forecast')[-1]['id']=='4'
    assert ledger.entries('forecast')[-1]['locked'] is True
    ledger.close()


def test_all_lens_rule_run_end_to_end(tmp_path):
    from sim.engine import run
    bars,quality = validate_bars(demo_bars(length=70))
    rule = momentum_rule()
    trades = replay(bars,rule)
    ledger = Ledger(tmp_path/'complete.sqlite')
    report,path = run(trades,tmp_path/'output',ledger,'small engineering demo',
                      {'twins':19,'resamples':20,'forward_paths':16,'replay_paths':1,
                       'path_resamples':1,'scenario_strengths':[1.]},bars,rule,quality=quality)
    assert len(report['future']['scenarios'])==4
    assert report['manifest']['pandas']==pd.__version__
    assert report['deception']['status']=='PARTIAL'
    assert len(report['coin_flip']['A']['histogram'][0])==30
    assert report['grade']!='PASS' and path.exists()
    ledger.close()

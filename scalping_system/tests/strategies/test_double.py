import numpy as np
import pandas as pd
import pytest
from conftest import setup_bars, mirror, later
from scalping import market_structure as ms
from scalping.strategies.double.strategy import Strategy, Config, pivot_pair, session_swings

INTERNAL = ms.SwingLevel.of(ms.DEFAULTS['internal'])
MAIN = ms.SwingLevel.of(ms.DEFAULTS['main'])
TICK = .01   # DEMO_STOCK tick_size

def fixture():
    # 1.1 (msema-1 internal swings, 2/2 bars, distance max(ATR 1.0 x 1.0, 5 ticks) = 1.0): low 99.0 at bar 2
    # commits on bar 4, high 101 at bar 5 on bar 7, low 99.1 at bar 10 on bar 12 (its second right bar), which
    # also closes beyond the 101 neckline. The 1.0 fixture (3-bar pivots) needed one bar less.
    b=setup_bars(13); b['low']=99.5; b['high']=100.5
    b.loc[b.index[2],'low']=99.
    b.loc[b.index[5],'high']=101.
    b.loc[b.index[10],'low']=99.1
    b.loc[b.index[12],['open','high','close']]=[100.,101.5,101.3]
    return b

def pair(bars, side=1, **kw):
    return pivot_pair(bars,side,.5,1.,tick=TICK,level=INTERNAL,**kw)

@pytest.mark.parametrize('side',[1,-1])
def test_confirmed_swings_neckline_and_dedup(make_context,side):
    b=fixture(); b=b if side==1 else mirror(b)
    ctx=make_context('double',bars=b,regime='range'); strategy=Strategy(); d,s=strategy.evaluate(ctx)
    assert d.proposal and d.proposal.side==side
    assert d.proposal.evidence['swing_level']=='internal' and d.proposal.evidence['structure_version']=='msema-1'
    duplicate,_=strategy.evaluate(later(ctx),s)
    assert not duplicate.proposal
    assert float(d.proposal.stop)==pytest.approx(98.5 if side==1 else 101.5)

def test_swing_unknown_until_committed():
    b=fixture()
    assert not pair(b.iloc[:-1])
    found=pair(b)
    assert found and found['first']==str(b.index[2]) and found['second']==str(b.index[10]) and found['neckline']==101.
    assert not pair(b,minimum=45)
    assert not pair(b,maximum=35)

@pytest.mark.parametrize('failure',['tolerance','excursion','neckline'])
def test_near_miss(make_context,failure):
    b=fixture()
    if failure=='tolerance': b.loc[b.index[10],'low']=98.4
    if failure=='excursion': b['high']=99.8; b['open']=99.7; b['close']=99.7
    if failure=='neckline': b.loc[b.index[-1],['high','close']]=[100.5,100.2]
    d,_=Strategy().evaluate(make_context('double',bars=b,regime='range'))
    assert not d.proposal

def test_main_level_needs_four_right_bars(make_context):
    # Same pattern on the main level (4/4 bars): the 99.1 low is not yet a swing on the last bar.
    b=fixture()
    assert not pivot_pair(b,1,.5,1.,tick=TICK,level=MAIN)
    d,_=Strategy().evaluate(make_context('double',bars=b,regime='range',config=Config(mode='fixed_atr',swing_level='main')))
    assert not d.proposal and d.reasons==('NO_CONFIRMED_PIVOT_PAIR',)

def test_config_structure_validation():
    assert Config().level()==INTERNAL and Config(swing_level='main').level()==MAIN
    assert Config(structure={'internal':{'fixed_ticks':7}}).structure['internal']['fixed_ticks']==7
    for bad in (dict(swing_level='pivot'),dict(structure={'micro':{}}),dict(structure={'main':{'width':3}}),
                dict(structure={'main':{'atr_length':20}}),dict(structure={'internal':{'mode':'ATR'}})):
        with pytest.raises(ValueError): Config(**bad)

def random_bars(seed, n=160, sessions=1):
    rng=np.random.default_rng(seed)
    b=setup_bars(n)
    close=100+np.cumsum(rng.normal(0,.3,n)); opening=np.r_[100,close[:-1]]
    b['open']=opening; b['close']=close
    b['high']=np.maximum(opening,close)+rng.exponential(.15,n)
    b['low']=np.minimum(opening,close)-rng.exponential(.15,n)
    b['atr']=np.where(np.arange(n)<14,np.nan,rng.uniform(.2,.6,n))
    if sessions>1:
        b['session_id']=[f'S{i*sessions//n}' for i in range(n)]
    return b

@pytest.mark.parametrize('seed',range(6))
@pytest.mark.parametrize('lv',[INTERNAL,MAIN])
def test_session_swings_equal_engine_on_every_prefix(seed,lv):
    b=random_bars(seed,sessions=2)
    sid=b.session_id.to_numpy()
    for t in range(1,len(b)):
        start,seq=session_swings(b.iloc[:t+1],TICK,lv)
        s0=int(np.flatnonzero(sid==sid[t])[0])
        assert start==s0
        s=b.iloc[s0:]   # the whole session: swings committed by bar t must not depend on later bars
        ref=ms.alternating_upto(ms.find_swings(s.high,s.low,s.close,TICK,lv,s.atr.to_numpy()),t-s0)
        assert [(p.k,p.kind,p.price,p.confirm) for p in seq]==[(p.k,p.kind,p.price,p.confirm) for p in ref]

def reference_pair(b, t, side, tol, exc, lo, hi, lv):
    """Independent restatement of the 1.1 rule from the full-session engine output."""
    sid=b.session_id.to_numpy(); s0=int(np.flatnonzero(sid==sid[t])[0])
    s=b.iloc[s0:]
    seq=ms.alternating_upto(ms.find_swings(s.high,s.low,s.close,TICK,lv,s.atr.to_numpy()),t-s0)
    kind='L' if side==1 else 'H'
    same=[p for p in seq if p.kind==kind]
    if not same or same[-1].confirm!=t-s0: return None
    sec=same[-1]
    for p in reversed(same[:-1]):
        el=(b.index[s0+sec.k]-b.index[s0+p.k]).total_seconds()/60
        if el<lo: continue
        if el>hi: break
        w=b.iloc[s0+p.k:t+1]
        if w.missing_before.any() or (w.index.to_series().diff().dropna().dt.total_seconds()!=300).any(): continue
        mid=b.iloc[s0+p.k+1:s0+sec.k]
        neck=mid.high.max() if side==1 else mid.low.min()
        if abs(p.price-sec.price)<=tol and side*(neck-p.price)>=exc:
            return str(b.index[s0+p.k]),str(b.index[s0+sec.k]),float(neck)
    return None

@pytest.mark.parametrize('seed',range(8))
def test_pivot_pair_matches_reference(seed):
    b=random_bars(100+seed,n=200,sessions=2)
    if seed%2: b.loc[b.index[60],'missing_before']=True
    hits=0
    for t in range(5,len(b)):
        for side in (1,-1):
            got=pivot_pair(b.iloc[:t+1],side,.6,.5,tick=TICK,level=INTERNAL)
            ref=reference_pair(b,t,side,.6,.5,30,120,INTERNAL)
            assert ((got['first'],got['second'],got['neckline']) if got else None)==ref
            hits+=bool(got)
    assert hits>0

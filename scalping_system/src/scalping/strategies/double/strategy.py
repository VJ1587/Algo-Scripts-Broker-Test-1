"""Double top / bottom on msema-1 swings (internal level by default), timed excursion and neckline confirmation.

Version 1.1 (structure msema-1, Work/dev/decisions/0004): the two tops / bottoms are swings from
scalping.market_structure (a byte-identical copy of Algo-Scripts-Broker-Test-1/market_structure.py) instead of
strict 3-bar pivots. Swings are computed on the setup bars of the latest bar's session only (the engine starts
fresh each session) and fed the setup frame's own ATR14 column. The second swing must be committed (new or
replacing) on the latest setup bar; everything after that (separation, gap checks, tolerance, excursion,
neckline, arming, confirmation) is the 1.0 rule unchanged.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
import numpy as np
from ...contracts import freeze, OrderType
from ...strategy_support import CommonConfig, preflight, rejected, arm, emit, directional_confirmation, distance
from ... import market_structure as ms

LEVELS = ('internal', 'main')


def default_structure():
    return freeze({name: dict(ms.DEFAULTS[name]) for name in LEVELS})


@dataclass(frozen=True)
class Config(CommonConfig):
    strategy_id: str = 'double'
    version: str = '1.1'
    coefficients: object = field(default_factory=lambda: freeze(dict(tolerance=.5,excursion=1.,stop=.5,target1=.5,target2=1.5)))
    required_predicates: tuple = ('two_msema_swings','timed_separation','excursion','neckline')
    separation_min: int = 30
    separation_max: int = 120
    swing_level: str = 'internal'
    structure: Mapping = field(default_factory=default_structure)

    def __post_init__(self):
        super().__post_init__()
        if self.separation_min<30 or self.separation_max>120 or self.separation_min>self.separation_max:
            raise ValueError('Pivot timing bounds')
        if self.swing_level not in LEVELS: raise ValueError('swing_level must be internal or main')
        raw=dict(self.structure or {})
        if set(raw)-set(LEVELS): raise ValueError('Unknown structure level')
        merged={}
        for name in LEVELS:
            given=dict(raw.get(name) or {})
            if set(given)-set(ms.DEFAULTS[name]): raise ValueError(f'Unknown structure.{name} key')
            merged[name]={**ms.DEFAULTS[name],**given}
            if ms.SwingLevel.of(merged[name]).atr_length!=14:
                raise ValueError('structure atr_length must be 14: swings use the setup ATR14 column')
        object.__setattr__(self,'structure',freeze(merged))

    def level(self):
        return ms.SwingLevel.of(dict(self.structure[self.swing_level]))


def session_swings(bars, tick, level):
    """msema-1 swings of the latest bar's session as they stand at its close.

    Returns (start, seq): `start` is the position of the session's first setup bar in `bars`, `seq` is
    market_structure.alternating_upto(find_swings(session bars), last) with Pivot.k / Pivot.confirm local
    to the session slice. ATR at the swing comes from the frame's `atr` column when present."""
    if not len(bars): return 0, []
    sid=bars.session_id.to_numpy()
    other=np.flatnonzero(sid!=sid[-1])
    start=int(other[-1])+1 if len(other) else 0
    s=bars.iloc[start:]
    atr=s['atr'].to_numpy(float) if 'atr' in s else None
    pivots=ms.find_swings(s.high.to_numpy(float),s.low.to_numpy(float),s.close.to_numpy(float),float(tick),level,atr)
    return start, ms.alternating_upto(pivots,len(s)-1)


def pivot_pair(bars,side,tolerance,excursion,minimum=30,maximum=120,*,tick,level,level_name='internal'):
    """Second swing low (high) committed on the latest bar; scanning back over earlier swings of that side in the
    session's alternating sequence, the first one minimum..maximum minutes before it with a gap-free window
    through the latest bar, within `tolerance`, and a neckline at least `excursion` away."""
    start,seq=session_swings(bars,tick,level)
    kind='L' if side==1 else 'H'
    same=[p for p in seq if p.kind==kind]
    last=len(bars)-1-start
    if not same or same[-1].confirm!=last: return None
    second=same[-1]; j=start+second.k
    for p in reversed(same[:-1]):
        k=start+p.k
        elapsed=(bars.index[j]-bars.index[k]).total_seconds()/60
        if elapsed<minimum: continue
        if elapsed>maximum: break
        window=bars.iloc[k:]
        if window.missing_before.any() or (window.index.to_series().diff().dropna().dt.total_seconds()!=300).any(): continue
        first=p.price; middle=bars.iloc[k+1:j]
        neckline=middle.high.max() if side==1 else middle.low.min()
        if abs(first-second.price)<=tolerance and side*(neckline-first)>=excursion:
            return dict(first=str(bars.index[k]),second=str(bars.index[j]),neckline=float(neckline),
                structure=float(min(first,second.price) if side==1 else max(first,second.price)),
                swing_level=level_name,structure_version=ms.STRUCTURE_VERSION)
    return None

class Strategy:
    Config=Config
    def evaluate(self,ctx,state=None):
        state,error=preflight(ctx,state)
        if error: return rejected(ctx,state,error,'not_ready' if not ctx.policy.ready else 'rejected')
        if state.candidate:
            state,confirmed=directional_confirmation(ctx,state,execution=False,boundary=state.candidate['neckline'])
            return emit(ctx,state,ctx.setup.close.iloc[-1]) if confirmed else rejected(ctx,state,'AWAIT_NECKLINE')
        level=ctx.config.level(); tick=float(ctx.instrument.tick_size)
        for side in (1,-1):
            pair=pivot_pair(ctx.setup,side,float(distance(ctx.policy,ctx.instrument,'tolerance')),float(distance(ctx.policy,ctx.instrument,'excursion')),
                ctx.config.separation_min,ctx.config.separation_max,tick=tick,level=level,level_name=ctx.config.swing_level)
            if not pair: continue
            state,error=arm(ctx,state,side,ctx.setup.close.iloc[-1],pair['structure'],OrderType.MARKET,pair,extra={'neckline':pair['neckline']})
            if error: return rejected(ctx,state,error)
            r=ctx.setup.iloc[-1]
            if side*(r.close-pair['neckline'])>0 and side*(r.close-r.open)>0:
                state=replace(state,confirmation_count=1)
                if ctx.policy.confirmation_bars==1: return emit(ctx,state)
            return rejected(ctx,state,'ARMED_AWAIT_NECKLINE')
        return rejected(ctx,state,'NO_CONFIRMED_PIVOT_PAIR')

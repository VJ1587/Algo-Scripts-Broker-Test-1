"""Correlated currency-factor, daily Student-t GARCH paths and scenario dials."""
from dataclasses import dataclass,field,asdict
from math import lgamma
import numpy as np
import pandas as pd

CURRENCIES = {'USD','EUR','GBP','JPY','CHF','CAD','AUD','NZD','CNH'}


@dataclass(frozen=True)
class Scenario:
    name: str
    volatility: float = 1.0
    jump_rate: float = 0.0
    jump_size: float = 0.0
    correlation: float = 0.0
    spread: float = 1.0
    slippage: float = 0.0
    halt_rate: float = 0.0
    drift: dict = field(default_factory=dict)
    rate_cost: dict = field(default_factory=dict)
    evidence: str = 'judgment, uncalibrated'

    def __post_init__(self):
        if self.volatility<=0 or self.spread<1 or self.slippage<0 or self.jump_size<0:
            raise ValueError('Invalid scenario scale')
        if any(not 0<=x<=1 for x in (self.jump_rate,self.correlation,self.halt_rate)):
            raise ValueError('Invalid scenario probabilities/correlation')
        values = [self.volatility,self.jump_rate,self.jump_size,self.correlation,self.spread,self.slippage,self.halt_rate]
        if not np.isfinite(values+list(self.drift.values())+list(self.rate_cost.values())).all():
            raise ValueError('Scenario values must be finite')

    def strength(self,multiple):
        return Scenario(name=f'{self.name} x{multiple:g}',
            volatility=1+(self.volatility-1)*multiple,jump_rate=min(1,self.jump_rate*multiple),
            jump_size=self.jump_size*multiple,correlation=min(1,self.correlation*multiple),
            spread=1+(self.spread-1)*multiple,slippage=self.slippage*multiple,
            halt_rate=min(1,self.halt_rate*multiple),drift={k:v*multiple for k,v in self.drift.items()},
            rate_cost={k:v*multiple for k,v in self.rate_cost.items()},evidence=self.evidence)


def library():
    # Illustrations only; no geopolitical probabilities or historical calibration claimed.
    return [Scenario('calm continuation',evidence='historical grid-fit baseline'),
            Scenario('dollar squeeze',1.5,.04,.015,.7,2.,.5,drift={'USD':.001}),
            Scenario('regional war',1.7,.06,.025,.6,2.,.5,drift={'CL':.001,'GC':.0005}),
            Scenario('tariff escalation',1.4,.03,.015,.5,1.5,.25,drift={'CNH':-.001,'AUD':-.0005})]


def stack(*scenarios):
    if not scenarios:
        raise ValueError('Need scenarios to stack')
    drift,rates = {},{}
    for s in scenarios:
        for key,value in s.drift.items():
            drift[key] = drift.get(key,0)+value
        for key,value in s.rate_cost.items():
            rates[key] = rates.get(key,0)+value
    return Scenario(' + '.join(s.name for s in scenarios),float(np.prod([s.volatility for s in scenarios])),
        min(1,sum(s.jump_rate for s in scenarios)),max(s.jump_size for s in scenarios),
        max(s.correlation for s in scenarios),float(np.prod([s.spread for s in scenarios])),
        sum(s.slippage for s in scenarios),1-float(np.prod([1-s.halt_rate for s in scenarios])),
        drift,rates,'composite judgments; rankings only')


def random_worlds(count,seed=42):
    rng = np.random.default_rng(seed)
    return [Scenario(f'random world {i}',rng.uniform(1,3),rng.uniform(0,.15),rng.uniform(0,.04),
                     rng.uniform(),rng.uniform(1,5),rng.uniform(0,1),rng.uniform(0,.05)) for i in range(count)]


def factor_map(symbols):
    pairs = {}
    for s in symbols:
        compact = s.replace('/','').replace('_','')
        pairs[s] = (compact[:3],compact[3:]) if len(compact)==6 and compact[:3] in CURRENCIES and compact[3:] in CURRENCIES else None
    factors = sorted(({c for p in pairs.values() if p for c in p} | {'CNH'})-{'USD'})
    factors += [s for s in symbols if pairs[s] is None]
    matrix = np.zeros((len(symbols),len(factors)))
    for i,s in enumerate(symbols):
        if pairs[s]:
            for c,sign in zip(pairs[s],(1,-1)):
                if c!='USD':
                    matrix[i,factors.index(c)] += sign
        else:
            matrix[i,factors.index(s)] = 1
    return factors,matrix


def fit_garch(series):
    """Variance-targeted Student-t grid MLE; daily log returns, never annualized.

    Coarse grid, not a replacement for full optimizer diagnostics. Parameters
    and fit method are included in every forward manifest.
    """
    x = np.asarray(series,float)
    variance = max(float(np.var(x)),1e-10)
    best = None
    for alpha in (.03,.07,.12,.18):
        for beta in (.7,.8,.9,.95):
            if alpha+beta>=.995:
                continue
            omega = variance*(1-alpha-beta)
            h = np.empty(len(x)+1)
            h[0] = variance
            for t in range(len(x)):
                h[t+1] = omega+alpha*x[t]**2+beta*h[t]
            for df in (4.,6.,10.,20.):
                constant = lgamma((df+1)/2)-lgamma(df/2)-.5*np.log(np.pi*(df-2))
                nll = float((.5*np.log(h[:-1])-constant+(df+1)/2*np.log1p(x*x/(h[:-1]*(df-2)))).sum())
                if best is None or nll<best[0]:
                    best = nll,{'omega':omega,'alpha':alpha,'beta':beta,'df':df,
                                'initial_variance':float(h[-1]),'long_run_variance':variance,
                                'method':'variance-targeted Student-t grid MLE'}
    return best[1]


def correlation_root(matrix):
    c = np.asarray(matrix,float)
    values,vectors = np.linalg.eigh((c+c.T)/2)
    c = (vectors*np.maximum(values,1e-8))@vectors.T
    scale = np.sqrt(np.diag(c))
    c = c/scale[:,None]/scale[None,:]
    return np.linalg.cholesky(c+np.eye(len(c))*1e-10)


def simulate(bars,scenario=Scenario('calm'),paths=5000,horizon=63,seed=42,stress_correlation=None):
    closes = bars.pivot(index='time',columns='instrument',values='close').sort_index()
    if len(closes)<30 or closes.isna().any().any():
        raise ValueError('Forward model requires >=30 aligned complete bars')
    if paths<1 or horizon<1:
        raise ValueError('Paths and horizon must be positive')
    if 'asset_class' in bars and (bars.asset_class=='future').any():
        raise ValueError('Futures scenarios require a contract-aware adapter')
    symbols = closes.columns.tolist()
    factors,matrix = factor_map(symbols)
    daily = np.log(closes/closes.shift()).dropna().to_numpy()
    latent = daily@np.linalg.pinv(matrix).T
    fits = [fit_garch(latent[:,i]) for i in range(len(factors))]
    covariance = np.atleast_2d(np.cov(latent,rowvar=False))
    scale = np.sqrt(np.maximum(np.diag(covariance),1e-12))
    calm = covariance/scale[:,None]/scale[None,:]
    np.fill_diagonal(calm,1.)
    stress = np.full_like(calm,.8) if stress_correlation is None else np.asarray(stress_correlation,float)
    np.fill_diagonal(stress,1.)
    if stress.shape != calm.shape:
        raise ValueError('Stress matrix must use the factor dimension')
    root = correlation_root((1-scenario.correlation)*calm+scenario.correlation*stress)
    rng = np.random.default_rng(seed)
    alpha,beta,omega,var = [np.array([f[key] for f in fits]) for key in ('alpha','beta','omega','initial_variance')]
    h = np.broadcast_to(var,(paths,len(factors))).copy()
    df = min(f['df'] for f in fits)
    # Elliptical multivariate t: shared chi-square preserves requested covariance.
    # Common df is selected conservatively from the fitted marginal models.
    currency_drift = np.array([scenario.drift.get(f,0)-scenario.drift.get('USD',0) if f in CURRENCIES
                               else scenario.drift.get(f,0) for f in factors])
    returns = np.empty((paths,horizon,len(symbols)))
    clipped = 0
    for day in range(horizon):
        z = (rng.standard_normal((paths,len(factors)))@root.T)/np.sqrt(rng.chisquare(df,(paths,1))/(df-2))
        shock = np.sqrt(h)*z*scenario.volatility
        jumps = (rng.random((paths,1))<scenario.jump_rate)*rng.normal(0,scenario.jump_size,(paths,len(factors)))
        raw = shock+jumps+currency_drift
        clipped += int((np.abs(raw)>1).sum())
        # Bound numerical disasters, disclose clipping; never silently bless those runs.
        raw = np.clip(raw,-1,1)
        returns[:,day,:] = raw@matrix.T
        # Every path updates from its own realized innovation, in daily units.
        h = omega+alpha*(shock+jumps)**2+beta*h
    meta = {'scenario':asdict(scenario),'fits':dict(zip(factors,fits)),'factors':factors,
            'common_t_df':df,'horizon':horizon,'paths':paths,'seed':seed,'clipped_factor_days':clipped,
            'correlation_evidence':'supplied stress matrix' if stress_correlation is not None else 'illustrative 0.8 crisis matrix',
            'unsupported_dials':[k for k in scenario.drift if k not in factors and k!='USD'],
            'limitation':'No fitted regime transition model; currency USD numeraire, zero baseline log drift; CNH is an uncalibrated latent source'}
    return returns,symbols,meta


def bars_from_returns(history,returns,symbols,seed=42,future=False,scenario=None):
    """Range geometry borrowed jointly from real days; closes alone cannot test stops."""
    rng = np.random.default_rng(seed)
    length = returns.shape[1]
    groups = {s:g.sort_values('time').reset_index(drop=True) for s,g in history.groupby('instrument')}
    if future:
        last_time = max(history.time)
        dates = pd.bdate_range(last_time.normalize()+pd.offsets.BDay(),periods=length,tz='UTC')+pd.Timedelta(hours=last_time.hour,minutes=last_time.minute)
    else:
        dates = sorted(history.time.unique())[1:length+1]
    output = []
    for p in range(len(returns)):
        pieces = []
        # One historical range-shape day for all instruments.
        sampled = rng.integers(0,min(len(g) for g in groups.values()),length)
        for i,s in enumerate(symbols):
            g = groups[s]
            start = float(g.close.iloc[-1] if future else g.close.iloc[0])
            close = start*np.exp(np.cumsum(returns[p,:,i]))
            real = g.iloc[sampled]
            prior_real = g.close.shift().fillna(g.open).to_numpy()[sampled]
            gap = np.log(real.open.to_numpy()/prior_real)
            op = np.r_[start,close[:-1]]*np.exp(gap)
            top = np.log(real.high.to_numpy()/real[['open','close']].max(axis=1).to_numpy())
            bottom = np.log(real[['open','close']].min(axis=1).to_numpy()/real.low.to_numpy())
            multiplier = scenario.volatility if scenario else 1.
            frame = pd.DataFrame({'instrument':s,'time':dates,'open_time':pd.DatetimeIndex(dates)-pd.offsets.BDay(),'available_at':dates,'open':op,'close':close,
                'high':np.maximum(op,close)*np.exp(top*multiplier),'low':np.minimum(op,close)*np.exp(-bottom*multiplier),
                'spread':real.spread.to_numpy()*(scenario.spread if scenario else 1.)})
            for col in ('commission','swap_long','swap_short','swap_days'):
                if col in real:
                    frame[col] = real[col].to_numpy()
            if scenario:
                for col in ('swap_long','swap_short'):
                    frame[col] = frame.get(col,0.)+scenario.rate_cost.get(s,0.)
                frame['halted'] = rng.random(length)<scenario.halt_rate
            pieces.append(frame)
        output.append(pd.concat(pieces,ignore_index=True))
    return output


def reverse_stress(evaluate,limit=.20,max_strength=4,steps=12):
    """Bounded search along a declared dial ray; not a global minimum proof."""
    low,high = 1.,max_strength
    if evaluate(high)<limit:
        return {'status':'NO BREAK ON SEARCH RAY','max_strength':high}
    if evaluate(low)>=limit:
        return {'status':'BASELINE ALREADY BREAKS','strength':low}
    for _ in range(steps):
        middle = (low+high)/2
        if evaluate(middle)>=limit:
            high = middle
        else:
            low = middle
    return {'status':'BREAK ON SEARCH RAY','strength':high,'limitation':'Assumes monotonicity on this one dial ray'}


def regime_weights(trades,probabilities):
    """Reweight recorded trades; never fabricate returns for an unseen regime."""
    p = dict(probabilities)
    if not p or any(not np.isfinite(v) or v<0 for v in p.values()) or sum(p.values())<=0:
        raise ValueError('Need finite nonnegative regime weights')
    frequencies = trades.regime.value_counts(normalize=True)
    absent = [k for k,v in p.items() if v>0 and k not in frequencies]
    if absent:
        raise ValueError(f'No recorded trades in required regimes: {absent}')
    return np.array([p.get(r,0)/frequencies[r] for r in trades.regime],float)

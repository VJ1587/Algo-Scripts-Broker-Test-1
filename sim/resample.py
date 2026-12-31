"""Week-block trade and joint stationary price bootstraps."""
import numpy as np
import pandas as pd


def independent_bets(trades):
    """Connected overlapping positions sharing a currency are one bet."""
    rows = list(trades.itertuples())
    parent = list(range(len(rows)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def currencies(s):
        s = s.replace('/', '').replace('_', '')
        known = {'USD','EUR','GBP','JPY','CHF','CAD','AUD','NZD','CNH'}
        return {s[:3], s[3:]} if len(s) == 6 and s[:3] in known and s[3:] in known else {s}
    for i, a in enumerate(rows):
        for j in range(i):
            b = rows[j]
            if a.entry_time <= b.exit_time and b.entry_time <= a.exit_time and currencies(a.instrument) & currencies(b.instrument):
                parent[root(i)] = root(j)
    return len({root(i) for i in range(len(rows))})


def stationary_indices(length, size, mean_block, rng, weights=None):
    if length < 1 or size < 1 or mean_block < 1:
        raise ValueError('Invalid bootstrap sizes')
    probabilities = None
    if weights is not None:
        weights = np.asarray(weights, float)
        if len(weights) != length or not np.isfinite(weights).all() or (weights < 0).any() or weights.sum() <= 0:
            raise ValueError('Invalid bootstrap weights')
        probabilities = weights / weights.sum()
    idx = np.empty(size, dtype=int)
    idx[0] = rng.choice(length, p=probabilities)
    for t in range(1, size):
        idx[t] = rng.choice(length, p=probabilities) if rng.random() < 1/mean_block else (idx[t-1]+1) % length
    return idx


def summarize_equity(results, risks=(.005,.01,.02), drawdown=.20, ruin=.50):
    results = np.asarray(results, float)
    if results.ndim != 2 or results.shape[1] == 0 or not np.isfinite(results).all():
        raise ValueError('Equity input must be finite paths by trades')
    output = {}
    for risk in risks:
        if not 0 < risk < 1:
            raise ValueError('risk must lie in (0,1)')
        factors = np.maximum(0, 1+risk*results)
        equity = np.concatenate([np.ones((len(results),1)), np.cumprod(factors,axis=1)],axis=1)
        peaks = np.maximum.accumulate(equity,axis=1)
        dd = (1-equity/peaks).max(axis=1)
        streak = np.zeros(len(results),int)
        longest = streak.copy()
        for column in results.T:
            streak = np.where(column < 0,streak+1,0)
            longest = np.maximum(longest,streak)
        tail = dd[dd >= np.quantile(dd,.975)]
        key = f'{risk:g}'
        output[key] = {
            'terminal_equity_p05_p50_p95': np.quantile(equity[:,-1],[.05,.5,.95]).tolist(),
            'max_drawdown_p05_p50_p95': np.quantile(dd,[.05,.5,.95]).tolist(),
            'drawdown_breach_rate': float((dd >= drawdown).mean()) if drawdown is not None else None,
            'ruin_rate': float((equity.min(axis=1) <= ruin).mean()) if ruin is not None else None,
            'longest_loss_streak_p95': float(np.quantile(longest,.95)),
            'empirical_drawdown_es975': float(tail.mean()),
            'equity_fan': np.quantile(equity,[.05,.5,.95],axis=0).tolist(),
            'drawdown_histogram': [x.tolist() for x in np.histogram(dd,bins=20,range=(0,1))],
        }
    return output


def trade_bootstrap(trades, paths=10000, seed=42, week_block=4, weights=None, **risk_options):
    if len(trades) < 2:
        raise ValueError('At least two trades needed for bootstrap')
    rng = np.random.default_rng(seed)
    dates = trades.entry_time.dt.tz_convert('UTC').dt.tz_localize(None)
    week = dates.dt.to_period('W').astype(str)
    groups = [np.flatnonzero(week.to_numpy() == value) for value in sorted(week.unique())]
    # No zero-trade weeks are invented: this measures trade-order risk, not calendar returns.
    group_weights = None if weights is None else np.array([np.asarray(weights)[g].sum() for g in groups])
    draws = np.empty((paths,len(trades)))
    win_rates = np.empty(paths)
    for p in range(paths):
        picks = stationary_indices(len(groups),len(groups)*2+len(trades),week_block,rng,group_weights)
        order = np.concatenate([groups[i] for i in picks])[:len(trades)]
        draws[p] = trades.net_r.to_numpy()[order]
        win_rates[p] = (draws[p] > 0).mean()
    return {
        'expectancy_p05_p50_p95': np.quantile(draws.mean(axis=1),[.05,.5,.95]).tolist(),
        'win_rate_p05': float(np.quantile(win_rates,.05)),
        'paths': paths, 'week_block': week_block,
        'risk': summarize_equity(draws, **risk_options),
    }


def path_bootstrap(bars, seed=42, mean_block=20):
    """Same sampled dates for all symbols, preserving cross-market returns."""
    from .scenarios import bars_from_returns
    closes = bars.pivot(index='time',columns='instrument',values='close').sort_index()
    if closes.isna().any().any():
        raise ValueError('Joint path bootstrap needs aligned, complete dates')
    returns = np.log(closes/closes.shift()).dropna().to_numpy()
    idx = stationary_indices(len(returns),len(returns),mean_block,np.random.default_rng(seed))
    # Rebuild valid bars from sampled range shapes, with no inherited absolute zones.
    return bars_from_returns(bars,returns[idx][None,:,:],closes.columns.tolist(),seed)[0]


def jitter_parameters(parameters):
    for key,value in parameters.items():
        if isinstance(value,(int,float)) and not isinstance(value,bool) and value > 0:
            for multiple in (.8,.9,1.1,1.2):
                variant = dict(parameters)
                variant[key] = max(1,round(value*multiple)) if isinstance(value,int) else value*multiple
                yield f'{key}_{multiple:g}',variant


def walk_forward_splits(times, train=756, test=126, holdout=504):
    """Index splits; caller fits only on train and purges overlapping trades."""
    length = len(times)
    for end in range(train,length-holdout-test+1,test):
        yield np.arange(end-train,end),np.arange(end,end+test)

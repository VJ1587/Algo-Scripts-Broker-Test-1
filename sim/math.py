"""Numerical diagnostics. No proxy is described as a fitted tail or purged PBO."""
import numpy as np


def metrics(values):
    x = np.asarray(values,float)
    if not len(x):
        return {'trades':0,'expectancy_r':None,'profit_factor':None,'trade_sharpe':None}
    positive,negative = x[x>0].sum(),-x[x<0].sum()
    return {'trades':len(x),'expectancy_r':float(x.mean()),
            'profit_factor':float(positive/negative) if negative else None,
            'trade_sharpe':float(x.mean()/x.std(ddof=1)) if len(x)>1 and x.std(ddof=1)>0 else None,
            'win_rate':float((x>0).mean())}


def breakeven_win_rate(payoff,cost):
    if payoff <= 0 or cost < 0:
        raise ValueError('Invalid payoff/cost')
    return (1+cost)/(1+payoff)


def required_trades(p,margin,z=2):
    if not 0<p<1 or margin<=0:
        raise ValueError('Invalid win rate/margin')
    return int(np.ceil(z*z*p*(1-p)/(margin*margin)))


def false_discoveries(pvalues,alpha=.1):
    p = np.asarray(pvalues,float)
    if not np.isfinite(p).all() or ((p<0)|(p>1)).any() or not 0<alpha<1:
        raise ValueError('Invalid p values/alpha')
    order = np.argsort(p)
    eligible = np.flatnonzero(p[order] <= alpha*np.arange(1,len(p)+1)/max(len(p),1))
    accepted = np.zeros(len(p),bool)
    if len(eligible):
        accepted[order[:eligible[-1]+1]] = True
    return accepted


def shrink(mean,n,family_mean,k=30):
    if n<0 or k<=0:
        raise ValueError('Invalid shrinkage sample size')
    return (n*mean+k*family_mean)/(n+k)


def edge_decay(wins,claimed,breakeven):
    if not 0<breakeven<claimed<1:
        raise ValueError('Need 0 < breakeven < claimed < 1')
    totals = np.cumsum(np.where(wins,np.log(claimed/breakeven),np.log((1-claimed)/(1-breakeven))))
    # SPRT stops at first boundary; later recovery cannot erase a dead call.
    hits = np.flatnonzero(np.abs(totals) >= np.log(19))
    status = 'UNRESOLVED' if not len(hits) else ('CONFIRMED' if totals[hits[0]]>0 else 'DEAD')
    return {'total':float(totals[-1]) if len(totals) else 0.,'status':status,
            'stopped_at':int(hits[0])+1 if len(hits) else None}


def calibration(probabilities,outcomes):
    p,o = np.asarray(probabilities,float),np.asarray(outcomes,float)
    if p.shape != o.shape or not len(p) or not np.isfinite(p).all() or ((p<0)|(p>1)).any() or not np.isin(o,[0,1]).all():
        raise ValueError('Invalid forecasts/outcomes')
    score = float(((p-o)**2).mean())
    base = float(((o.mean()-o)**2).mean())
    buckets = []
    for low in np.arange(0,1,.1):
        mask = (p>=low)&(p<low+.1 if low<.9 else p<=1)
        if mask.any():
            buckets.append({'count':int(mask.sum()),'forecast':float(p[mask].mean()),'observed':float(o[mask].mean())})
    return {'brier':score,'base_rate_brier':base,'beats_base_rate':score<base,'reliability':buckets}


def effective_bets(correlation):
    c = np.asarray(correlation,float)
    if c.ndim!=2 or c.shape[0]!=c.shape[1] or not np.allclose(c,c.T) or not np.allclose(np.diag(c),1):
        raise ValueError('Expected symmetric correlation matrix with unit diagonal')
    eigenvalues = np.linalg.eigvalsh(c)
    if eigenvalues.min() < -1e-8:
        raise ValueError('Correlation matrix must be positive semidefinite')
    return float(eigenvalues.sum()**2/(eigenvalues@eigenvalues))


def quarter_kelly(p,payoff,cost=0):
    # Gross +b/-1 payoffs become +(b-c)/-(1+c) after costs.
    if not 0<=p<=1 or payoff<=0 or cost<0:
        raise ValueError('Invalid sizing inputs')
    adjusted = (payoff-cost)/(1+cost)
    return max(0.,p-(1-p)/adjusted)/4 if adjusted>0 else 0.


def empirical_shortfall(losses,level=.975):
    x = np.asarray(losses,float)
    if not len(x) or not np.isfinite(x).all() or not 0<level<1:
        raise ValueError('Invalid losses/level')
    threshold = np.quantile(x,level)
    return float(x[x>=threshold].mean())


def surprise(realized,simulated):
    x = np.asarray(simulated,float)
    if x.ndim!=1 or not len(x) or not np.isfinite(x).all() or not np.isfinite(realized):
        raise ValueError('Need finite realized and simulated outcomes')
    rank = float((x<=realized).mean())
    return {'percentile':rank,'outside_5_95':rank<.05 or rank>.95}


def attribution(baseline,ablated):
    """Each ablated value comes from a separately replayed rule without that gate."""
    if not np.isfinite(baseline) or not all(np.isfinite(v) for v in ablated.values()):
        raise ValueError('Attribution needs finite replay expectancies')
    return {name:{'contribution_r':baseline-value,'flag_remove':baseline<=value} for name,value in ablated.items()}


def purged_overfitting(variants,splits,embargo_days=1):
    """Selection failure rate over predeclared chronological date splits.

    Each variant is a trade DataFrame with entry_time, exit_time and net_r.
    Splits contain (train_start, train_end, test_start, test_end). Trades crossing
    a boundary are removed. This is purged chronological selection, not CSCV PBO.
    """
    import pandas as pd
    if len(variants)<2 or embargo_days<0:
        raise ValueError('Need >=2 variants and nonnegative embargo')
    failures,total = 0,0
    details = []
    for a,b,c,d in splits:
        a,b,c,d = map(pd.Timestamp,(a,b,c,d))
        if not a<b<=c<d or any(t.tzinfo is None for t in (a,b,c,d)):
            raise ValueError('Chronological zoned split required')
        c = c+pd.Timedelta(days=embargo_days)
        train,test = [],[]
        for frame in variants.values():
            insample = frame[(frame.entry_time>=a)&(frame.exit_time<b)]
            outsample = frame[(frame.entry_time>=c)&(frame.exit_time<d)]
            train.append(float(insample.net_r.mean()) if len(insample) else np.nan)
            test.append(float(outsample.net_r.mean()) if len(outsample) else np.nan)
        if not np.isfinite(train).all() or not np.isfinite(test).all():
            continue
        selected = int(np.argmax(train))
        below = bool(test[selected] <= np.median(test))
        failures += int(below)
        total += 1
        details.append({'selected':list(variants)[selected],'test_expectancy_r':test[selected],'bottom_half':below})
    return {'selection_failure_rate':failures/total if total else None,'valid_splits':total,'splits':details,
            'method':'purged chronological selection, not combinatorial symmetric cross-validation'}

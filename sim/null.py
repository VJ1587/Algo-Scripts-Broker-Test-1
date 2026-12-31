"""Seeded random twins using frozen exit templates and recorded costs."""
import numpy as np
from .math import breakeven_win_rate


def permutation_p(real,twins):
    twins = np.asarray(twins,float)
    if not len(twins) or not np.isfinite(twins).all() or not np.isfinite(real):
        raise ValueError('Need finite real statistic and twins')
    return float((1+(twins>=real).sum())/(len(twins)+1))


def formula_test(trades,paths=5000,seed=42):
    """Trade-only payoff coin model, NOT Baseline A price replay."""
    gross = trades.gross_r.to_numpy()
    wins,losses = gross[gross>0],-gross[gross<0]
    if not len(wins) or not len(losses):
        return {'status':'UNASSESSED','reason':'Need gross winners and losers to estimate payoff'}
    loss = losses.mean()
    payoff = wins.mean()/loss
    cost = float((trades.gross_r-trades.net_r).mean()/loss)
    rng = np.random.default_rng(seed)
    count = rng.binomial(len(gross),.5,size=paths)
    twins = loss*(count*payoff-(len(gross)-count))/len(gross)-float((trades.gross_r-trades.net_r).mean())
    return {'status':'FORMULA ONLY','p':permutation_p(float(trades.net_r.mean()),twins),
            'breakeven_win_rate':breakeven_win_rate(payoff,max(cost,0)),
            'payoff':float(payoff),'twins_p05_p50_p95':np.quantile(twins,[.05,.5,.95]).tolist(),
            'reason':'Payoff inferred from realized trades; cannot certify Baseline A chance gate'}


def random_twins(trades,bars,paths=5000,seed=42,fixed_exit=False):
    if 'entry_index' not in trades or len(trades)==0:
        raise ValueError('Random price twins need replay trade templates')
    rng = np.random.default_rng(seed)
    instruments = {s:g.sort_values('time').reset_index(drop=True) for s,g in bars.groupby('instrument')}
    real = float(trades.net_r.mean())
    output = {}
    for baseline in ('A','B','C','D'):
        totals = np.zeros(paths)
        shifts = {s:rng.integers(1,len(g),size=paths) for s,g in instruments.items()}
        for trade in trades.itertuples():
            g = instruments[trade.instrument]
            duration = int(trade.holding_bars)
            max_start = len(g)-duration
            if max_start < 1:
                raise ValueError('Not enough bars for random exit template')
            if baseline == 'B':
                starts = np.full(paths,int(trade.entry_index))
            elif baseline == 'D':
                starts = 1+(int(trade.entry_index)-1+shifts[trade.instrument]) % max_start
            else:
                starts = rng.integers(1,max_start+1,size=paths)
            direction = rng.choice([-1,1],paths) if baseline in ('A','B') else np.full(paths,trade.direction)
            entry = g.open.to_numpy()[starts]
            distance = float(trade.stop_distance)
            stop,target = entry-direction*distance,entry+direction*distance*trade.target_multiple
            active = np.ones(paths,bool)
            exit_price = np.zeros(paths)
            swap = np.zeros(paths)
            op,hi,lo,cl = [g[c].to_numpy(float) for c in ('open','high','low','close')]
            for day in range(duration):
                idx = np.minimum(starts+day,len(g)-1)
                if day:
                    prev = idx-1
                    long = g.get('swap_long',np.zeros(len(g)))
                    short = g.get('swap_short',np.zeros(len(g)))
                    nights = np.asarray(g.get('swap_days',np.ones(len(g))))[prev]
                    swap += active*np.where(direction==1,np.asarray(long)[prev],np.asarray(short)[prev])*nights/distance
                sh = ((direction==1)&(lo[idx]<=stop))|((direction==-1)&(hi[idx]>=stop))
                th = ((direction==1)&(hi[idx]>=target))|((direction==-1)&(lo[idx]<=target))
                if fixed_exit:
                    sh[:],th[:] = False,False
                stopping = active&sh
                taking = active&~sh&th
                exit_price[stopping] = np.where(direction==1,np.minimum(stop,op[idx]),np.maximum(stop,op[idx]))[stopping]
                exit_price[taking] = target[taking]
                active &= ~(sh|th)
                if day==duration-1:
                    exit_price[active] = cl[idx][active]
            spread = g.spread.to_numpy()[starts]/distance
            commission = np.asarray(g.get('commission',np.zeros(len(g))))[starts]/distance
            totals += direction*(exit_price-entry)/distance-spread-commission-swap
        twins = totals/len(trades)
        output[baseline] = {'p':permutation_p(real,twins),
            'expectancy_p05_p50_p95':np.quantile(twins,[.05,.5,.95]).tolist(),
            'histogram':[x.tolist() for x in np.histogram(twins,bins=30)],'paths':paths}
    output['D']['limitation'] = 'Circular shift of realized entry templates, not the full indicator series'
    output['E'] = {'status':'UNASSESSED','reason':'Requires a level/zone adapter'}
    output['limitation'] = 'Frozen exits; random twins may overlap and ignore strategy exposure gates. Research diagnostic only.'
    return output

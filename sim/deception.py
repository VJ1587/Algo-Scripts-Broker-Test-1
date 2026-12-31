"""Price-pattern diagnostics, targeted trap injection and input corruption."""
import numpy as np
import pandas as pd


def trap_rate(count,opportunities):
    if count<0 or opportunities<count:
        raise ValueError('Invalid trap counts')
    return (count+1)/(opportunities+2)


def breakeven_trap_rate(real,trap):
    if real<=0 or trap>=0:
        raise ValueError('Need positive real and negative trap expectancy')
    return real/(real-trap)


def count_traps(bars,lookback=20):
    output = {}
    for symbol,g in bars.groupby('instrument'):
        g = g.sort_values('time').reset_index(drop=True)
        prior_high = g.high.rolling(lookback,min_periods=lookback).max().shift()
        prior_low = g.low.rolling(lookback,min_periods=lookback).min().shift()
        sweep = ((g.high>prior_high)&(g.close<prior_high))|((g.low<prior_low)&(g.close>prior_low))
        attempts,failed = 0,0
        for i in range(lookback,len(g)-3):
            up,down = g.close.iloc[i]>prior_high.iloc[i],g.close.iloc[i]<prior_low.iloc[i]
            if up or down:
                attempts += 1
                future = g.close.iloc[i+1:i+4]
                failed += int((future<prior_high.iloc[i]).any() if up else (future>prior_low.iloc[i]).any())
        opportunities = max(0,len(g)-lookback)
        output[str(symbol)] = {'sweep_count':int(sweep.sum()),'sweep_opportunities':opportunities,
            'sweep_rate':trap_rate(int(sweep.sum()),opportunities),
            'false_break_count':failed,'false_break_opportunities':attempts,
            'false_break_rate':trap_rate(failed,attempts),
            'evidence':'rolling swing proxy; zone, event and intraday trap adapters pending'}
    return output


def crowded_stop(stop,atr,round_step,swing_points=(),zone_edges=()):
    if atr<=0 or round_step<=0:
        raise ValueError('ATR and round spacing must be positive')
    nearest = round(stop/round_step)*round_step
    distances = [abs(stop-nearest)]+[abs(stop-x) for x in (*swing_points,*zone_edges)]
    return float(np.exp(-min(distances)/atr))


def inject_at_stops(bars,trades,rate,multiple=1,seed=42,budget_atr=1):
    """Adversarial wick placed at the strategy's recorded stop location.

    Targets are obtained from the original replay. This is a white-box stress,
    not a causal forecast or evidence of market manipulation.
    """
    if not 0<=rate<=1 or multiple<0 or budget_atr<0:
        raise ValueError('Invalid trap injection budget/rate')
    result = bars.copy()
    rng = np.random.default_rng(seed)
    eligible = []
    for trade in trades.itertuples():
        if rng.random()>min(1,rate*multiple):
            continue
        candidates = result.index[(result.instrument==trade.instrument)&(result.get("open_time",result.time)==trade.entry_time)]
        if not len(candidates):
            continue
        idx = candidates[0]
        stop = float(result.loc[idx,'open'])-trade.direction*trade.stop_distance
        reach = budget_atr*trade.stop_distance
        if trade.direction==1:
            result.loc[idx,'low'] = min(result.loc[idx,'low'],max(stop,float(result.loc[idx,'open'])-reach))
        else:
            result.loc[idx,'high'] = max(result.loc[idx,'high'],min(stop,float(result.loc[idx,'open'])+reach))
        eligible.append(int(idx))
    return result,{'injected':len(eligible),'rate':rate,'multiple':multiple,'budget_stop_units':budget_atr,
                   'limitation':'Stop-sweep wick proxy only; full trap catalog and budget-placement optimizer pending'}


def corrupt_signals(signals,kind,seed=42,period=1):
    result = signals.copy()
    rng = np.random.default_rng(seed)
    if kind=='missing':
        result = result.iloc[:0].copy()
    elif kind=='late':
        result['available_at'] = pd.to_datetime(result.available_at,utc=True)+pd.offsets.BDay(period)
    elif kind=='sign':
        mask = rng.random(len(result))<.1
        result.loc[mask,'direction'] *= -1
    elif kind=='noise':
        mask = rng.random(len(result))<.2
        result.loc[mask,'direction'] = rng.choice([-1,0,1],int(mask.sum()))
    else:
        raise ValueError('Unknown corruption')
    return result

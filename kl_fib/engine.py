"""KL-Fib Setup v2.1.0 Python engine (structure msema-1).

v2.1.0 (2026-11-14, owner, Swaggy rule alignment, same rules as scanner cfg-0.19.0):
  - a setup (and a Daily stacking fib) is invalid once a DAILY candle closes beyond its 78.6% (was a 2H close);
  - no pullback time limit (the 60-bar / 5-day expiry is gone);
  - FX key level box +/-15 pips (was 10);
  - any 3 confluences: the Daily bias counts as one, the closed reversal candle is no longer required, and a
    candle counts in the fib zone OR at a key level box; the fib-zone touch stays the trigger (it sets entry/stop);
  - R:R below 1:3 to TP1 is flagged (rr_caution), never blocked; the signal row carries the 38.2/50/61.8 split
    entry (1:2:3) with each leg's R:R;
  - in the trade: first Daily lower high (higher low for a short) after entry = yellow flag, stop to breakeven if
    in profit; entry confluences still standing below 3 = exit at the 2H close (state 7). Lost: Weekly no longer
    agreeing, a Daily close through the entry key level box. Bias loss is the existing Daily structure exit.

Built from the frozen v1.0.0 research translation (research/backtests/kl-fib-tp1-baseline_bt-v1/engine.py,
left unchanged). Only the swing functions differ: structure() uses main msema-1 swings and impulses() uses
internal ones, from ../market_structure.py, as the Pine port does. Every other rule (range, POI, fibs, confluences, states, the hypothetical TP1
ledger) is the v1.0.0 code, apart from the v2.1.0 changes listed above.

Arrays use source-bar OPEN timestamps. Security returns the prior complete source bar at chart open,
including the source's explicit [1] on same-TF requests. Native TradingView parity is not verified.
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import market_structure as ms  # noqa: E402

VERSION = "2.1.0"
STRUCTURE_VERSION = ms.STRUCTURE_VERSION

NAN=float('nan')
def valid(x): return np.isfinite(x)

def pivots(x,left,right,high=True,strict=False):
    y=np.full(len(x),NAN)
    for t in range(left+right,len(x)):
        p=t-right; v=x[p]; older=x[p-left:p]; newer=x[p+1:t+1]
        if high: ok=np.all(v>older) and np.all(v>newer) if strict else np.all(v>=older) and np.all(v>newer)
        else: ok=np.all(v<older) and np.all(v<newer) if strict else np.all(v<=older) and np.all(v<newer)
        if ok:y[t]=v
    return y

def ema(c,n):
    out=np.empty(len(c));out[0]=c[0];alpha=2/(n+1)
    for i in range(1,len(c)):out[i]=alpha*c[i]+(1-alpha)*out[i-1]
    return out

def reversals(o,h,l,c):
    b=abs(c-o); r=h-l;uw=h-np.maximum(o,c);lw=np.minimum(o,c)-l
    bn=np.full(len(c),'',dtype=object);sn=bn.copy()
    for t in range(len(c)):
        be=t>=1 and c[t]>o[t] and c[t-1]<o[t-1] and c[t]>=o[t-1] and o[t]<=c[t-1] and b[t]>b[t-1]
        se=t>=1 and c[t]<o[t] and c[t-1]>o[t-1] and c[t]<=o[t-1] and o[t]>=c[t-1] and b[t]>b[t-1]
        hm=r[t]>0 and lw[t]>=2*b[t] and lw[t]>=.6*r[t] and uw[t]<=.25*r[t]
        ss=r[t]>0 and uw[t]>=2*b[t] and uw[t]>=.6*r[t] and lw[t]<=.25*r[t]
        ms=t>=2 and c[t-2]<o[t-2] and b[t-2]>=.5*r[t-2] and b[t-1]<=.3*b[t-2] and c[t]>o[t] and c[t]>=(o[t-2]+c[t-2])/2
        es=t>=2 and c[t-2]>o[t-2] and b[t-2]>=.5*r[t-2] and b[t-1]<=.3*b[t-2] and c[t]<o[t] and c[t]<=(o[t-2]+c[t-2])/2
        bn[t]='Bullish engulfing' if be else 'Morning star' if ms else 'Hammer' if hm else ''
        sn[t]='Bearish engulfing' if se else 'Evening star' if es else 'Shooting star' if ss else ''
    return bn,sn

def atrn(h,l,c,n=14):
    """Pine ta.atr convention: TR[0] = high - low, RMA seeded with the mean of the first n TRs."""
    tr=np.maximum(h-l,np.maximum(abs(h-np.r_[NAN,c[:-1]]),abs(l-np.r_[NAN,c[:-1]])))
    tr[0]=h[0]-l[0]; a=np.full(len(c),NAN)
    if len(c)>=n:
        a[n-1]=np.mean(tr[:n])
        for i in range(n,len(c)): a[i]=(a[i-1]*(n-1)+tr[i])/n
    return a

def atr14(h,l,c): return atrn(h,l,c,14)

def tick_for(symbol):
    """Scanner config ticks (scanner_config.yaml): FX 0.00001, JPY 0.001, gold 0.01."""
    s=symbol.upper()
    return .01 if 'XAU' in s or 'GOLD' in s else .001 if 'JPY' in s else .00001

def swings(b,tick,lv):
    """Committed msema-1 swings of one level, confirmation ATR in the Pine convention (as the Pine port)."""
    h,l,c=b[['high','low','close']].to_numpy(float).T
    return ms.find_swings(h,l,c,tick,lv,atr_arr=atrn(h,l,c,lv.atr_length))

def structure(b,tick,lv=None,tol=None):
    """v2.0.0: f_swings on msema-1 swings (default main level). Per bar: the trend s, the last three highs /
    lows of the alternating sequence (a same-side replacement overwrites h1 / l1), the swing bar times
    ht / lt, ATR14 and the close; nh / nl when a high / low commits on this bar."""
    lv=lv or ms.SwingLevel.of(ms.DEFAULTS['main']);tol=ms.DEFAULTS['equal_tolerance_ticks']*tick if tol is None else tol
    o,h,l,c=b[['open','high','low','close']].to_numpy().T
    times=b.index.as_unit('ns').asi8//10**9;a=atr14(h,l,c)
    piv=swings(b,tick,lv);byconf={}
    for p in piv:byconf.setdefault(p.confirm,[]).append(p)
    hs=[NAN]*3;ls=[NAN]*3;ht=lt=NAN;side=None
    out=[]
    for i in range(len(c)):
        nh=nl=False
        for p in byconf.get(i,()):
            if p.kind=='H':
                hs=[p.price]+hs[:2] if side!='H' else [p.price]+hs[1:]
                ht=times[p.k];nh=True;side='H'
            else:
                ls=[p.price]+ls[:2] if side!='L' else [p.price]+ls[1:]
                lt=times[p.k];nl=True;side='L'
        s=1 if hs[0]-hs[1]>tol and ls[0]-ls[1]>tol and c[i]>=ls[0] else -1 if hs[1]-hs[0]>tol and ls[1]-ls[0]>tol and c[i]<=hs[0] else 0
        out.append([s,*hs,*ls,ht,lt,a[i],c[i],nh,nl])
    out=pd.DataFrame(out,index=b.index,columns=['s','h1','h2','h3','l1','l2','l3','ht','lt','atr','c','nh','nl'])
    bn,sn=reversals(o,h,l,c);out['bull']=bn;out['bear']=sn
    return out

def impulses(b,mj,half,pip,tick,lv=None):
    """v2.0.0: A and B are msema-1 swings (default internal level), taken when they commit, in commit order
    (highs before lows on one bar). Offsets use each swing's own bar pb, exactly as v1.0.0 did."""
    lv=lv or ms.SwingLevel.of(ms.DEFAULTS['internal'])
    o,h,l,c=b[['open','high','low','close']].to_numpy().T
    ts=b.index.as_unit('ns').asi8//10**9;a=atr14(h,l,c)
    piv=swings(b,tick,lv);byconf={}
    for p in piv:byconf.setdefault(p.confirm,[]).append(p)
    hp=lp=NAN;hi=li=-1;ht=lt=NAN
    ua=ub=uat=ubt=da=db=dat=dbt=NAN;uk=dk=0
    ubl=ubx=ubxt=dbl=dbx=dbxt=NAN;ubxi=dbxi=-1;out=[]
    for t in range(len(c)):
        if valid(ubl):
            if h[t]>ubx:ubx=h[t];ubxt=ts[t];ubxi=t
            if c[t]<ubl-half:ubl=NAN
        if valid(dbl):
            if l[t]<dbx:dbx=l[t];dbxt=ts[t];dbxi=t
            if c[t]>dbl+half:dbl=NAN
        for p in byconf.get(t,()):
            pb=p.k
            if p.kind=='H':
                ph=p.price
                if valid(dbl) and dbxi<pb and abs(ph-dbl)<=half+10*pip:
                    da=ph;dat=ts[pb];db=dbx;dbt=dbxt;dk=2;dbl=NAN
                if valid(lp) and li<pb and ph-lp>=2.5*a[pb] and 3<=pb-li<=40:
                    ix=slice(li+1,pb+1);deltas=c[li+1:pb+1]-c[li:pb];path=np.sum(abs(deltas));ranges=np.sum(h[ix]-l[ix]);n=pb-li
                    eff=(c[pb]-c[li])/path if path>0 else 0
                    if np.sum(deltas>0)>=.6*n and ranges>0 and np.sum(abs(c[ix]-o[ix]))/ranges>=.5 and eff>=.5 and li>=20:
                        prehi=np.max(h[li-20:li]);prelo=np.min(l[li-20:li]);consol=prehi-prelo<=4*a[li] and ph>prehi
                        major=np.ceil(lp/mj)*mj;through=major>lp+half and ph>major+half
                        if consol or through:ubl=prehi if consol else major;ubx=ph;ubxt=ts[pb];ubxi=pb
                        else:ua=lp;uat=lt;ub=ph;ubt=ts[pb];uk=1
                hp=ph;ht=ts[pb];hi=pb
            else:
                pl=p.price
                if valid(ubl) and ubxi<pb and abs(pl-ubl)<=half+10*pip:
                    ua=pl;uat=ts[pb];ub=ubx;ubt=ubxt;uk=2;ubl=NAN
                if valid(hp) and hi<pb and hp-pl>=2.5*a[pb] and 3<=pb-hi<=40:
                    ix=slice(hi+1,pb+1);deltas=c[hi+1:pb+1]-c[hi:pb];path=np.sum(abs(deltas));ranges=np.sum(h[ix]-l[ix]);n=pb-hi
                    eff=(c[hi]-c[pb])/path if path>0 else 0
                    if np.sum(deltas<0)>=.6*n and ranges>0 and np.sum(abs(c[ix]-o[ix]))/ranges>=.5 and eff>=.5 and hi>=20:
                        prehi=np.max(h[hi-20:hi]);prelo=np.min(l[hi-20:hi]);consol=prehi-prelo<=4*a[hi] and pl<prelo
                        major=np.floor(hp/mj)*mj;through=major<hp-half and pl<major-half
                        if consol or through:dbl=prelo if consol else major;dbx=pl;dbxt=ts[pb];dbxi=pb
                        else:da=hp;dat=ht;db=pl;dbt=ts[pb];dk=1
                lp=pl;lt=ts[pb];li=pb
        out.append([ua,ub,uat,ubt,uk,ubl,da,db,dat,dbt,dk,dbl])
    return pd.DataFrame(out,index=b.index,columns=['ua','ub','uat','ubt','uk','uw','da','db','dat','dbt','dk','dw'])

def aggregate(h1,freq,session='utc',include_partial=False):
    # Only elapsed full time intervals; keep real market gaps (no forward fill).
    end=h1.index[-1]+pd.Timedelta(hours=1)
    if session=='utc':
        b=h1.resample(freq,label='left',closed='left').agg({'open':'first','high':'max','low':'min','close':'last','spread_mean':'mean'})
        delta=pd.Timedelta(days=7) if freq=='W-MON' else pd.Timedelta(freq)
        if not include_partial:b=b.loc[b.index+delta<=end]
    else:
        local=h1.index.tz_convert('America/New_York').tz_localize(None)
        shifted=local-pd.Timedelta(hours=17)
        if freq=='W-MON':
            # Sunday 17:00 New York begins the trading week.
            dates=shifted.normalize()-pd.to_timedelta((shifted.dayofweek+1)%7,unit='D')
        else:dates=shifted.floor(freq)
        starts=(dates+pd.Timedelta(hours=17)).tz_localize('America/New_York',ambiguous=False,nonexistent='shift_forward').tz_convert('UTC')
        tmp=h1.copy();tmp['key']=starts
        b=tmp.groupby('key').agg({'open':'first','high':'max','low':'min','close':'last','spread_mean':'mean'})
        # Availability from next calendar bucket, not next observed bucket after weekends.
        naive=b.index.tz_convert('America/New_York').tz_localize(None)
        delta=pd.Timedelta(days=7) if freq=='W-MON' else pd.Timedelta(freq)
        ends=(naive+delta).tz_localize('America/New_York',ambiguous=False,nonexistent='shift_forward').tz_convert('UTC')
        if not include_partial:b=b.loc[ends<=end]
    return b.dropna(subset=['open','close'])

def security(source,chart,freq,session):
    # Select the last completed source bar. A source candle's data is never
    # usable before its end, even though a pivot label is drawn at its origin.
    delta=pd.Timedelta(days=7) if freq=='W-MON' else pd.Timedelta(freq)
    if session=='utc':ready=source.index+delta
    else:
        naive=source.index.tz_convert('America/New_York').tz_localize(None)
        ready=(naive+delta).tz_localize('America/New_York',ambiguous=False,nonexistent='shift_forward').tz_convert('UTC')
    j=ready.searchsorted(chart.index,side='right')-1
    out=source.iloc[np.maximum(j,0)].astype(object).copy();out.index=chart.index
    out.loc[j<0,:]=NAN
    return out

def in_band(p,a,b,tol):return valid(p) and valid(a) and min(b-.382*(b-a),b-.618*(b-a))-tol<=p<=max(b-.382*(b-a),b-.618*(b-a))+tol

def simulate(h1,symbol,session='utc',strict=False,stop_at=None,tick=None):
    # strict only changes the 2H micro pivots now; msema-1 fixes its own tie rule.
    if stop_at is not None:h1=h1.loc[h1.index<stop_at]
    if 'spread_mean' not in h1:h1=h1.assign(spread_mean=0.0)
    tick=tick_for(symbol) if tick is None else tick
    b=aggregate(h1,'2h',session);h4=aggregate(h1,'4h',session,True);daily=aggregate(h1,'1D',session,True);weekly=aggregate(h1,'W-MON',session,True)
    pip=.1 if symbol=='XAUUSD' else .01 if 'JPY' in symbol else .0001
    mj=100 if symbol=='XAUUSD' else 500*pip;mid=mj/2;half=10 if symbol=='XAUUSD' else 15*pip;tol=3*pip;buf=5*pip
    stol=ms.DEFAULTS['equal_tolerance_ticks']*tick
    ss={k:structure(v,tick) for k,v in [('d',daily),('h',h4),('w',weekly)]}
    dd=security(ss['d'],b,'1D',session);hh=security(ss['h'],b,'4h',session);ww=security(ss['w'],b,'W-MON',session)
    ii={k:security(impulses(v,mj,half,pip,tick),b,f,session) for k,v,f in [('i',b,'2h'),('g',daily,'1D'),('h',h4,'4h')]}
    o,h,l,c=b[['open','high','low','close']].to_numpy().T;ts=b.index.as_unit('ns').asi8//10**9;atr=atr14(h,l,c)
    bn,sn=reversals(o,h,l,c);sph=pivots(h,2,1,True,strict);spl=pivots(l,2,1,False,strict);ef=ema(c,8);es=ema(c,14)
    dv=dd[['s','h1','h2','h3','l1','l2','l3','atr','c','ht','lt']].to_numpy()
    # v2.1.0: open time of the Daily bar whose close is d[8] (a Daily close counts only once it ended after B)
    dbt=security(daily[['close']].assign(bt=(daily.index.as_unit('ns').asi8//10**9).astype(float)),b,'1D',session)['bt'].to_numpy(float);hv=hh[['s','h1','l1','ht','lt','c']].to_numpy();wv=ww.s.to_numpy()
    iv={k:v.to_numpy() for k,v in ii.items()}
    nearest=lambda p:np.floor(p/mid+.5)*mid
    inkey=lambda p:valid(p) and abs(p-nearest(p))<=half
    rs=0;rt=rb=NAN;rbreak=-100000
    fd=0;fa=fb=fat=fbt=NAN;fs=0;zone=False;deep=0;false=False;pbext=NAN;entry=entryt=trail=NAN;kind=0
    eflags={};kbox=(NAN,NAN);yellow=False
    gseen=NAN;gdead=False;last_ht=last_lt=NAN;ux=dx=-100000
    pos=None;trades=[];events=[];signals=[];states=[];setups=[]
    def finish(price,reason,t,ambiguous=False,alternative=NAN):
        nonlocal pos
        risk=pos['risk'];gross=pos['side']*(price-pos['entry'])/risk
        # Price-equivalent spread + commission/slippage proxy; not broker quotes.
        cost=(pos['spread']+pip)/risk
        trades.append(dict(pos,exit_at=t.isoformat(),exit_price=float(price),reason=reason,gross_r=float(gross),cost_r=float(cost),net_r=float(gross-cost),stress_r=float(gross-2*cost),ambiguous=bool(ambiguous),optimistic_r=float(pos['side']*(alternative-pos['entry'])/risk-cost) if valid(alternative) else float(gross-cost)))
        pos=None
    for t in range(len(b)):
        dt=b.index[t];now=ts[t];d=dv[t];he=hv[t];bias=int(d[0]) if valid(d[0]) else 0
        if t>0:
            if ef[t]>es[t] and ef[t-1]<=es[t-1]:ux=t
            if ef[t]<es[t] and ef[t-1]>=es[t-1]:dx=t
        live=fs in (2,3)
        use=iv['i'][t];g=iv['g'][t];hhimp=iv['h'][t]
        w=use[:6] if bias==1 else use[6:] if bias==-1 else np.full(6,NAN)
        gg=g[:6] if bias==1 else g[6:] if bias==-1 else np.full(6,NAN)
        hi=hhimp[:6] if bias==1 else hhimp[6:] if bias==-1 else np.full(6,NAN)
        # Pine comparisons against na are false. Do not revive a dead Daily fib
        # merely because Daily direction temporarily becomes neutral.
        if not valid(gseen) or valid(gg[3]) and gg[3]!=gseen:gseen=gg[3];gdead=False
        # v2.1.0: a Daily CLOSE beyond its 78.6 (or back beyond B) kills the Daily fib, not a 2H close
        if valid(gg[1]) and valid(d[8]) and (d[8]<gg[1]-.786*(gg[1]-gg[0]) or d[8]>gg[1] if bias==1 else d[8]>gg[1]-.786*(gg[1]-gg[0]) or d[8]<gg[1]):gdead=True
        glive=bias!=0 and valid(gg[1]) and not gdead
        h786=hi[1]-.786*(hi[1]-hi[0]);hlive=bias!=0 and valid(hi[1]) and (h786<=c[t]<=hi[1] if bias==1 else hi[1]<=c[t]<=h786)
        if not live and fs in (0,1) and fd!=0 and bias!=fd:fs=-5
        if not live and bias and valid(w[3]) and (not valid(fbt) or w[3]!=fbt or fd!=bias or fs==-5):
            fd=bias;fa,fb,fat,fbt=w[:4];kind=int(w[4]);fs=0;zone=False;deep=0;false=False;pbext=entry=entryt=trail=NAN
            if dt>=pd.Timestamp('2011-03-01',tz='UTC'):setups.append(dict(time=dt.isoformat(),side=fd,a=fa,b=fb,a_at=fat,b_at=fbt,kind=kind))
        # Range state evolves on this chart timeframe, including signal/management bars.
        if rs==1:
            if c[t]>rt+half:rs=2;rbreak=t
            elif c[t]<rb-half:rs=-2;rbreak=t
        elif (rs==0 or t-rbreak>=60) and t>=60:
            ct=max(h[t-60:t]);cb=min(l[t-60:t])
            if cb-half<=c[t]<=ct+half:
                htch=h[t-60:t]>=ct-10*pip;ltch=l[t-60:t]<=cb+10*pip
                nt=int(htch[0])+int(np.sum(htch[1:] & ~htch[:-1]));nb=int(ltch[0])+int(np.sum(ltch[1:] & ~ltch[:-1]))
                keyok=abs(ct-nearest(ct))<=half+10*pip and abs(cb-nearest(cb))<=half+10*pip and nearest(ct)>nearest(cb)
                if nt>=2 and nb>=2 and keyok and ct>cb:rs=1;rt=ct;rb=cb
        nh=valid(he[3]) and valid(last_ht) and he[3]!=last_ht;nl=valid(he[4]) and valid(last_lt) and he[4]!=last_lt
        last_ht=he[3];last_lt=he[4]
        if fd:
            lv=lambda r:fb-r*(fb-fa)
            l382,l50,l618,l786,tp1,tp2=map(lv,[.382,.5,.618,.786,-.27,-.618]);sl=l786-fd*buf
            if live:
                if fd==1 and nh and he[3]>entryt and valid(he[4]) and he[4]>entryt:
                    nt=he[2]-buf
                    if not valid(trail) or nt>trail:trail=nt
                if fd==-1 and nl and he[4]>entryt and valid(he[3]) and he[3]>entryt:
                    nt=he[1]+buf
                    if not valid(trail) or nt<trail:trail=nt
                base=entry if fs==3 else sl;stop=base if not valid(trail) else max(base,trail) if fd==1 else min(base,trail)
                # Broker ledger: hard levels first, chronological H1 bars after entry.
                if pos is not None:
                    pos['active_stop']=stop
                    hours=h1.loc[(h1.index>=dt)&(h1.index<dt+pd.Timedelta(hours=2))]
                    for tt,row in hours.iterrows():
                        hs=row.low<=stop if fd==1 else row.high>=stop;ht=row.high>=tp1 if fd==1 else row.low<=tp1
                        # At an opening gap the opening quote determines precedence.
                        gapstop=row.open<=stop if fd==1 else row.open>=stop
                        gaptarget=row.open>=tp1 if fd==1 else row.open<=tp1
                        if gapstop:finish(min(stop,row.open) if fd==1 else max(stop,row.open),'stop_gap',tt);break
                        if gaptarget:finish(tp1,'tp1',tt);break
                        if hs or ht:
                            price=stop if hs else tp1
                            finish(price,'trail' if hs and stop!=sl else 'stop' if hs else 'tp1',tt,hs and ht,tp1 if hs and ht else NAN);break
                stophit=l[t]<=stop if fd==1 else h[t]>=stop;tp1hit=h[t]>=tp1 if fd==1 else l[t]<=tp1;tp2hit=h[t]>=tp2 if fd==1 else l[t]<=tp2
                old=fs
                # v2.1.0 yellow flag: first Daily lower high (higher low for a short) committed after entry
                cs=(valid(d[9]) and d[9]>entryt and d[1]<d[2]-stol) if fd==1 else (valid(d[10]) and d[10]>entryt and d[4]>d[5]+stol)
                if cs and not yellow:
                    yellow=True;events.append(dict(time=(dt+pd.Timedelta(hours=2)).isoformat(),state_from=fs,state_to=fs,side=fd,stop=stop,tp1=tp1,note='Daily counter swing: tighten'))
                if yellow and (c[t]>entry if fd==1 else c[t]<entry):
                    trail=entry if not valid(trail) else max(trail,entry) if fd==1 else min(trail,entry)
                # v2.1.0 entry confluences still standing (Weekly agreeing; key level box not closed through on the Daily)
                lost=int(eflags.get('weekly',0) and wv[t]!=fd)+int(eflags.get('key',0) and valid(d[8]) and valid(dbt[t]) and dbt[t]+86400>entryt and valid(kbox[0]) and (d[8]<kbox[0] if fd==1 else d[8]>kbox[1]))
                standing=eflags.get('conf',0)-lost
                if d[8]<d[4] if fd==1 else d[8]>d[1]:
                    fs=6
                    if pos is not None:finish(c[t],'daily_structure',dt+pd.Timedelta(hours=2))
                elif eflags and standing<3:
                    fs=7
                    if pos is not None:finish(c[t],'confluence_lost',dt+pd.Timedelta(hours=2))
                elif fs==2:
                    if stophit:fs=-2 if stop==sl else 5
                    elif tp1hit:fs=4 if tp2hit else 3
                elif fs==3:
                    if tp2hit:fs=4
                    elif stophit:fs=5
                if fs!=old:events.append(dict(time=(dt+pd.Timedelta(hours=2)).isoformat(),state_from=old,state_to=fs,side=fd,stop=stop,tp1=tp1))
            elif fs in (0,1):
                # v2.1.0: only a DAILY close beyond the 78.6 (from a Daily bar that ended after B) invalidates; no time limit
                if valid(d[8]) and valid(dbt[t]) and dbt[t]+86400>fbt and (d[8]<l786 if fd==1 else d[8]>l786):fs=-1
                elif c[t]>fb if fd==1 else c[t]<fb:fs=-4
                else:
                    t382=l[t]<=l382+tol if fd==1 else h[t]>=l382-tol
                    t50=l[t]<=l50+tol if fd==1 else h[t]>=l50-tol
                    t618=l[t]<=l618+tol if fd==1 else h[t]>=l618-tol
                    if t382:zone=True;fs=1
                    deep=max(deep,.618 if t618 else .5 if t50 else .382 if t382 else deep)
                    if l[t]<l786<=c[t] if fd==1 else h[t]>l786>=c[t]:false=True
                    if now>fbt and fd==1 and valid(sph[t]):pbext=sph[t]
                    if now>fbt and fd==-1 and valid(spl[t]):pbext=spl[t]
                    lp=l618 if deep>=.618 else l50 if deep>=.5 else l382 if deep>=.382 else NAN
                    candle=bn[t] if fd==1 else sn[t]
                    lo3=min(l[max(0,t-2):t+1]);hi3=max(h[max(0,t-2):t+1])
                    patzone=lo3<=l382+tol and lo3>l786-buf if fd==1 else hi3>=l382-tol and hi3<l786+buf
                    patkey=np.floor((hi3+half)/mid)>=np.ceil((lo3-half)/mid)   # a key level box inside the candles' range
                    reqc=bool(candle) and (patzone or patkey)
                    anchor=d[4] if bias==1 else d[1] if bias==-1 else NAN
                    poilo=poihi=NAN
                    if valid(anchor):
                        poilo=anchor-half;poihi=anchor+half;radius=.5*d[7]
                        for z in d[1:7]:
                            if valid(z) and z!=anchor and abs(z-anchor)<=radius:poilo=min(poilo,z);poihi=max(poihi,z)
                        kb=nearest(anchor)
                        for k in (-1,0,1):
                            z=kb+k*mid
                            if abs(z-anchor)<=radius:poilo=min(poilo,z-half);poihi=max(poihi,z+half)
                    xkey=zone and (inkey(lp) or valid(lp) and valid(poilo) and poilo<=lp<=poihi)
                    xshift=zone and valid(pbext) and (c[t]>pbext if fd==1 else c[t]<pbext)
                    xema=(ef[t]>es[t] or t-ux<=5) if fd==1 else (ef[t]<es[t] or t-dx<=5)
                    xstack=zone and (glive and in_band(lp,gg[0],gg[1],tol) or hlive and in_band(lp,hi[0],hi[1],tol))
                    xweek=wv[t]==fd
                    xbias=bias==fd
                    flags=[xbias,zone,reqc,xkey,xshift,xema,xstack,false,xweek];cnt=sum(bool(x) for x in flags)
                    # v2.1.0 any 3 (bias counts); the fib-zone touch stays the trigger because it sets entry and stop
                    if zone and xbias and cnt>=3 and rs!=1 and (c[t]>sl if fd==1 else c[t]<sl):
                        fs=2;entry=c[t];entryt=now;risk=abs(entry-sl);yellow=False
                        eflags=dict(conf=cnt,weekly=int(xweek),key=int(xkey))
                        kb=nearest(lp) if valid(lp) else NAN
                        kbox=(min(kb-half,poilo) if valid(poilo) else kb-half,max(kb+half,poihi) if valid(poihi) else kb+half) if xkey else (NAN,NAN)
                        legs={f'rr_{int(r*1000)}':(fd*(tp1-lv(r))/(fd*(lv(r)-sl)) if fd*(lv(r)-sl)>0 else NAN) for r in (.382,.5,.618)}
                        wsum=sum(w*fd*(lv(r)-sl) for r,w in ((.382,1),(.5,2),(.618,3)));blend=sum(w*fd*(tp1-lv(r)) for r,w in ((.382,1),(.5,2),(.618,3)))/wsum if wsum>0 else NAN
                        row=dict(symbol=symbol,signal_at=(dt+pd.Timedelta(hours=2)).isoformat(),bar_at=dt.isoformat(),side=fd,entry=entry,stop=sl,tp1=tp1,risk=risk,planned_r=fd*(tp1-entry)/risk,conf=cnt,candle=candle,kind=kind,a=fa,b=fb,a_at=fat,b_at=fbt,weekly=int(xweek),key_poi=int(xkey),shift=int(xshift),ema=int(xema),stack=int(xstack),false786=int(false),bias=int(xbias),candle_req=int(reqc),
                                 rr_caution=int(fd*(tp1-entry)/risk<3),**legs,rr_split=blend,spread=float(b.spread_mean.iloc[t]))
                        signals.append(row)
                        assert pos is None,'Shadow and broker position diverged before new entry'
                        pos=dict(row,active_stop=sl)
        states.append((now,fd,fs,fa,fb,entry,trail,bias,rs))
    if pos is not None:trades.append(dict(pos,exit_at=None,reason='open_censored',gross_r=NAN,cost_r=NAN,net_r=NAN,stress_r=NAN,ambiguous=False,optimistic_r=NAN))
    return dict(signals=pd.DataFrame(signals),trades=pd.DataFrame(trades),events=pd.DataFrame(events),states=pd.DataFrame(states,columns=['time','dir','state','a','b','entry','trail','bias','range']),setups=pd.DataFrame(setups))

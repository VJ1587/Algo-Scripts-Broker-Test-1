import numpy as np
import pandas as pd
from sim.matrix import replay_decisions,week_draws,load_history


def frame():
    idx=pd.bdate_range('2026-01-01',periods=20,tz='UTC')
    return pd.DataFrame({'open':100.,'high':100.5,'low':99.5,'close':100.,'available_at':idx+pd.Timedelta(days=1)},index=idx)


def decisions(f):
    result=pd.DataFrame({'signal':0,'stop':99.,'target':102.,'exit_long':False,'exit_short':False,'trail_stop':np.nan,'time_stop_bars':5},index=f.index)
    result.iloc[14,result.columns.get_loc('signal')]=1
    return result


def test_matrix_stop_first_at_next_open():
    f=frame();d=decisions(f)
    f.iloc[15,f.columns.get_loc('high')]=103
    f.iloc[15,f.columns.get_loc('low')]=98
    t=replay_decisions(f,d,'TEST')
    assert t.gross_r.iloc[0]==-1 and t.net_r.iloc[0]==-1.05
    assert t.entry_time.iloc[0]==f.index[15]


def test_matrix_gap_uses_open_and_native_exit():
    f=frame();d=decisions(f)
    f.iloc[16,f.columns.get_loc('open')]=97
    f.iloc[16,f.columns.get_loc('low')]=96
    t=replay_decisions(f,d,'TEST')
    assert t.gross_r.iloc[0]==-3
    f=frame();d=decisions(f)
    d.iloc[15,d.columns.get_loc('exit_long')]=True
    f.iloc[16,f.columns.get_loc('open')]=101
    t=replay_decisions(f,d,'TEST')
    assert t.gross_r.iloc[0]==1 and t.exit_reason.iloc[0]=='native_exit'


def test_week_blocks_preserve_count_and_seed():
    dates=pd.date_range('2026-01-01',periods=27,freq='D',tz='UTC')
    t=pd.DataFrame({'entry_time':dates,'net_r':np.arange(27,dtype=float)})
    a=week_draws(t,100,42)
    b=week_draws(t,100,42)
    assert a.shape==(100,27)
    np.testing.assert_array_equal(a,b)
    assert np.isin(a,t.net_r).all()


def test_matrix_excludes_current_day_and_bad_geometry(tmp_path):
    p=tmp_path/'input.csv'
    pd.DataFrame({'date':['2026-10-09','2026-10-12'],'open':[100,100],'high':[101,101],'low':[99,99],'close':[100,100]}).to_csv(p,index=False)
    f=load_history(p)
    assert len(f)==1 and f.index[-1].day==9
    broken=pd.read_csv(p);broken.loc[0,'high']=98;broken.to_csv(p,index=False)
    import pytest
    with pytest.raises(ValueError,match='geometry'):
        load_history(p)


def test_native_time_stop_uses_following_open():
    f=frame();d=decisions(f)
    d.iloc[14,d.columns.get_loc('time_stop_bars')]=2
    f.iloc[17,f.columns.get_loc('open')]=101
    t=replay_decisions(f,d,'TEST')
    assert t.gross_r.iloc[0]==1
    assert t.exit_reason.iloc[0]=='native_exit'


def test_genuine_suffix_excludes_only_a_documented_prefix():
    from sim.matrix_finalize import genuine_suffix
    import pytest
    source=pd.DataFrame({'date':pd.date_range('2026-01-01',periods=40).astype(str),'close_only':[True]*5+[False]*35})
    valid,excluded=genuine_suffix(source)
    assert len(valid)==35 and excluded[0]['rows']==5
    source.loc[10,'close_only']=True               # interior row: everything through it is cut, nothing patched
    with pytest.raises(ValueError,match='insufficient history after the last interior'):
        genuine_suffix(source)                      # only 29 genuine rows remain
    long=pd.DataFrame({'date':pd.date_range('2026-01-01',periods=80).astype(str),'close_only':[True]*5+[False]*75})
    long.loc[10,'close_only']=True
    valid,excluded=genuine_suffix(long)
    assert len(valid)==69 and excluded[0]['rows']==11 and excluded[0]['genuine_rows_dropped']==5
    assert valid.close_only.eq(False).all()

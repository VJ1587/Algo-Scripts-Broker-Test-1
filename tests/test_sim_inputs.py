from datetime import datetime, timezone
from types import SimpleNamespace
import pandas as pd
import pytest
from sim.mt5_inputs import normalize, capture, utc
from sim.cot_inputs import dated_frame, currency_mapping

def test_point_conversion_and_closed_bar():
    bars = pd.DataFrame({'time':[0,300], 'open':[1.,1.], 'high':[2.,2.], 'low':[.5,.5], 'close':[1.,1.], 'spread':[12,0]})
    result = normalize(bars,'EURUSD','M5',.00001,datetime.fromtimestamp(450,timezone.utc))
    assert len(result)==1
    assert result.spread.iloc[0] == pytest.approx(.00012)
    assert result.raw_epoch.iloc[0]==0
    assert not result.commission_known.iloc[0]

def test_utc_required():
    with pytest.raises(ValueError):
        utc('2026-10-12')

def test_failure_manifest(tmp_path):
    class Terminal:
        def initialize(self): return False
        def last_error(self): return (-1,'offline')
    result = capture(Terminal(),{'fx':{'majors':['EURUSD'],'crosses':[]}},tmp_path,
                     utc('2026-01-01T00:00Z'),utc('2026-01-02T00:00Z'),['M5'])
    assert 'offline' in result['connection_error']
    assert (tmp_path/'manifest.json').exists()

def test_shutdown_latest_release_not_friday():
    raw = pd.DataFrame({'report_date':['2025-10-21'], 'publication_ts':['2025-10-24T19:30:00Z'], 'publication_assumed':[1]})
    result = dated_frame(raw)
    assert pd.Timestamp(result.publication_ts.iloc[0]) == pd.Timestamp('2025-12-02T20:30:00Z')
    assert result.publication_assumed.iloc[0]==1

def test_currency_orientation():
    assert currency_mapping('USDJPY')==('JPY',True)
    assert currency_mapping('EURUSD')==('EUR',False)
    with pytest.raises(ValueError): currency_mapping('EURGBP')

def test_broker_clock_preserves_raw_epoch():
    raw = pd.DataFrame({'time':[1784070000], 'open':[1.], 'high':[2.], 'low':[.5], 'close':[1.], 'spread':[5]})
    end = utc('2026-07-16T00:00Z')
    result = normalize(raw,'EURUSD','M5',.00001,end,'ny_close')
    assert result.raw_time_utc.iloc[0]-result.open_time.iloc[0] == pd.Timedelta(hours=3)
    assert result.raw_epoch.iloc[0] == 1784070000

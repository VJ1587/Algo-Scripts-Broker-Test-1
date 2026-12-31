"""VWAP command-line and existing personality/monitor feed integration."""
import csv
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import yaml

from empire.stories import load_scanner
from vwap_orb.strategy import NY, write_json

ROOT = Path(__file__).resolve().parents[1]


def test_registered_monitor_feeds():
    config = yaml.safe_load((ROOT/'personality_config.yaml').read_text(encoding='utf-8'))
    feeds = [x for x in config['scanners'] if x['name'].startswith('ny-vwap-orb-')]
    assert len(feeds) == 2
    assert {tuple(x['statuses']) for x in feeds} == {('qualified',), ('open',)}
    assert all(x['adapter'] == 'generic_json' and x['max_age_hours'] == 0.25 for x in feeds)


def test_existing_adapter_reads_vwap_snapshot(tmp_path):
    write_json(tmp_path/'scan.json', [dict(symbol='DEMO', direction='long', status='qualified',
                                          zone=101.5, detail='NY VWAP ORB'),
                                     dict(symbol='OLD', direction='short', status='stale')])
    result = load_scanner(dict(name='vwap', path='scan.json', adapter='generic_json',
                               statuses=['qualified'], max_age_hours=0.25),
                          tmp_path, pd.Timestamp.now(tz='UTC'))
    assert result['status'] == 'ok'
    assert len(result['rows']) == 1
    assert result['rows'][0]['dir'] == 1
    assert result['rows'][0]['zone'] == 101.5


def test_cli_full_session_backtest_and_scanner(tmp_path):
    data = tmp_path/'demo.csv'
    start = datetime(2026,10,19,9,30,tzinfo=NY)
    with data.open('w',newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['time','open','high','low','close','volume'])
        for i in range(78):
            prices = (101,102,100,101)
            if i == 6: prices = (101,103,101,102.5)
            elif i == 7: prices = (102.5,104.2,102,104)
            elif i == 8: prices = (103,103,101.4,102)
            elif i == 9: prices = (102,105,102,104)
            elif i >= 10: prices = (103,103.5,102.5,103)
            writer.writerow([(start+timedelta(minutes=5*i)).isoformat(),*prices,100])
    for mode in ['backtest','scan']:
        output = tmp_path/(mode+'.json')
        subprocess.run([sys.executable, str(ROOT/'vwap_orb/strategy.py'), mode,
                        '--data',f'DEMO={data}','--atr-length','2','--output',str(output)],
                       check=True,capture_output=True,text=True)
        result = json.loads(output.read_text())
        if mode == 'backtest':
            assert result['results'][0]['summary']['trades'] == 1
            assert result['results'][0]['trades'][0]['reason'] == 'target'
        else:
            assert result[0]['symbol'] == 'DEMO'
            assert result[0]['position'] is None

"""Append-only SQLite research records, separate from live scanner journals."""
from datetime import datetime,timezone
from hashlib import sha256
import json
import sqlite3
from pathlib import Path


def stable_hash(value):
    return sha256(json.dumps(value,sort_keys=True,default=str,allow_nan=False).encode()).hexdigest()


class Ledger:
    def __init__(self,path):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS entries (seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, stamp TEXT NOT NULL, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS trials (family TEXT NOT NULL, variant TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(family,variant))')
        self.db.commit()

    def close(self):
        self.db.close()

    def append(self,kind,key,payload):
        self.db.execute('INSERT INTO entries(kind,key,stamp,payload) VALUES (?,?,?,?)',
                        (kind,key,datetime.now(timezone.utc).isoformat(),json.dumps(payload,sort_keys=True,default=str,allow_nan=False)))
        self.db.commit()

    def entries(self,kind):
        return [json.loads(row[0]) for row in self.db.execute('SELECT payload FROM entries WHERE kind=? ORDER BY seq',(kind,))]

    def register(self,family,parameters):
        # Re-running exactly the same variant does not add a trial. New inputs,
        # exits and parameters must be represented in parameters by the caller.
        variant = stable_hash(parameters)
        self.db.execute('INSERT OR IGNORE INTO trials VALUES (?,?,?)',(family,variant,json.dumps(parameters,sort_keys=True,default=str)))
        self.db.commit()
        return int(self.db.execute('SELECT COUNT(*) FROM trials WHERE family=?',(family,)).fetchone()[0])

    def forecast(self,key,payload):
        if any(row.get('id')==key for row in self.entries('forecast')):
            raise ValueError('Forecast ID already recorded; revisions need a new ID')
        total = len(self.entries('forecast'))
        self.append('forecast',key,{**payload,'id':key,'locked':(total+1)%5==0})

    def resolve(self,key,outcome,resolved_at):
        from .math import calibration
        forecasts = [r for r in self.entries('forecast') if r['id']==key]
        if not forecasts:
            raise ValueError('Unknown forecast')
        if any(r['id']==key for r in self.entries('resolution')):
            raise ValueError('Forecast already resolved')
        record = forecasts[0]
        from pandas import Timestamp
        resolution = Timestamp(resolved_at)
        if resolution.tzinfo is None or resolution<Timestamp(record['expires_at']):
            raise ValueError('Cannot resolve before forecast expiry; timezone required')
        score = calibration([record['probability']],[outcome])['brier']
        self.append('resolution',key,{'id':key,'outcome':outcome,'brier':score,'resolved_at':resolved_at})


def mistake_cause(*,execution_broken=False,data_bad=False,trap=False,claim_broken=False,inside_range=True):
    if execution_broken:
        return 'execution'
    if data_bad:
        return 'data'
    if trap:
        return 'trap'
    if claim_broken or not inside_range:
        return 'model'
    return 'luck'


def check_claim(values,expected_low,expected_high,kill_low=None,kill_high=None,kill_days=20):
    """Rule-based assumption state, evaluated only from the supplied history."""
    import numpy as np
    x = np.asarray(values,float)
    if not len(x) or not np.isfinite(x).all() or expected_low>expected_high or kill_days<1:
        raise ValueError('Invalid assumption history/range')
    killed = np.zeros(len(x),bool)
    if kill_low is not None:
        killed |= x<kill_low
    if kill_high is not None:
        killed |= x>kill_high
    broken = len(x)>=kill_days and bool(killed[-kill_days:].all())
    inside = expected_low<=x[-1]<=expected_high
    return {'status':'broken' if broken else ('holding' if inside else 'weakening'),
            'last_value':float(x[-1]),'historical_inside_rate':float(((x>=expected_low)&(x<=expected_high)).mean()),
            'kill_days':kill_days}

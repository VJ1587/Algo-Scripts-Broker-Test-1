"""Ranking tests protect against misleading executive winners."""
import copy
import json
from hashlib import sha256
from sim.executive_summary import build_summary,write_executive_summary,BEGIN,GAPS


def cell(subject,instrument,mean,lower,dd=.02,kind='strategy',status='TESTED_EXPLORATORY',trades=80,exit='native'):
    return {'subject':subject,'instrument':instrument,'kind':kind,'status':status,'trades':trades,'exit':exit,
            'expectancy_r':mean,'expectancy_p05_p50_p95':[lower,mean,mean+.2],
            'risk':{'0.01':{'drawdown_breach_rate':dd,'ruin_rate':0}}}


def report(rows):
    return {'manifest':{'bootstrap_paths':300,'drawdown':.2,'selected_risk':.01},'cells':rows,
            'instruments':sorted({r['instrument'] for r in rows}),
            'subjects':[{'id':s} for s in sorted({r['subject'] for r in rows})]}


def test_rank_uses_lower_bootstrap_edge_instead_of_best_mean():
    rows=[cell('big_mean','EURUSD',2,-.2),cell('steadier','EURUSD',.6,.1),cell('indicator','EURUSD',5,4,kind='indicator')]
    s=build_summary(report(rows))
    assert s['instrument_leaders'][0]['subject']=='steadier'
    assert 'indicator' not in s['top_five']


def test_dd_breaks_equal_edge_tie_and_negative_leader_is_flagged():
    rows=[cell('riskier','EURUSD',-.1,-.5,dd=.8),cell('less_risky','EURUSD',-.1,-.5,dd=.2)]
    leader=build_summary(report(rows))['instrument_leaders'][0]
    assert leader['subject']=='less_risky'
    assert 'Losing observed result' in leader['evidence']
    assert 'DD breach exceeds 5% target' in leader['evidence']


def test_unadjusted_futures_and_blocked_rows_cannot_win():
    rows=[cell('raw','CL',10,9,status='BLOCKED_ROLL'),cell('missing','ES',2,1,status='BLOCKED')]
    s=build_summary(report(rows))
    assert not s['top_five']
    assert all(r['subject'] is None for r in s['instrument_leaders'])


def test_top_five_distinct_instruments_and_small_sample_flags():
    rows=[cell('a',f'PAIR{i}',i/10,i/20,trades=10) for i in range(7)]
    rows += [cell('a','PAIR6',1,.4)]
    s=build_summary(report(rows))
    top=s['top_five']['a']
    assert len(top)==5 and len({r['instrument'] for r in top})==5
    assert any('Very thin sample (<30 trades)' in r['evidence'] for r in top)


def test_asset_family_uses_equal_instrument_weights():
    rows=[cell('a','EURUSD',2,1,trades=500),cell('a','GBPUSD',-.5,-1),
          cell('b','EURUSD',.6,.2,trades=50),cell('b','GBPUSD',.6,.2,trades=50)]
    leader=build_summary(report(rows))['asset_leaders'][0]
    assert leader['subject']=='b' and leader['median_lower_expectancy_r']==.2


def test_summary_updates_idempotently_without_rewriting_results(tmp_path):
    x=report([cell('a','EURUSD',.5,.1)])
    path=tmp_path/'matrix.json';path.write_text(json.dumps(x))
    original=sha256(path.read_bytes()).hexdigest()
    (tmp_path/'matrix.html').write_text('<html><h1>Report</h1><p>Existing data</p></html>')
    write_executive_summary(tmp_path);write_executive_summary(tmp_path)
    html=(tmp_path/'matrix.html').read_text()
    assert html.count(BEGIN)==1
    assert html.index('Executive summary')<html.index('Existing data')
    assert 'Smaller is better' in html and '10.0%' in html
    assert sha256(path.read_bytes()).hexdigest()==original
    assert len(json.loads((tmp_path/'missing_inputs_plan.json').read_text()))==7

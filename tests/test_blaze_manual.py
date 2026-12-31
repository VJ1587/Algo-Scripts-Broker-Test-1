import json
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from blaze_manual import PROFILE,account_checks,partial_projection,partial_review,payout_projection,preflight,main

NOW=datetime(2026,10,14,16,tzinfo=timezone.utc)


@pytest.fixture
def profile(): return json.loads(PROFILE.read_text())


@pytest.fixture
def state():
    return dict(rules_verified=True,asof_utc=NOW.isoformat(),session_reset_utc='2026-10-13T21:00:00Z',
        balance=100000,equity=100000,highest_closed_balance=100000,first_payout_approved=False,
        session_start_balance=100000,dashboard_overall_floor=96000,dashboard_daily_floor=98000,
        week_start_equity=100000,all_positions_have_bounded_stops=True,
        open_pending_initial_stop_risk=0,open_pending_additional_loss_from_current_equity=0,
        existing_symbol_lots=0,free_margin=100000,flat_no_pending=True,
        payout_daily_handling_verified=True,minimum_gross_payout_verified=1000,
        payout_period_net_profit=0,payout_period_best_day_profit=0)


@pytest.fixture
def proposal():
    return dict(symbol='EURUSD',direction='long',purpose='qualified_strategy',qualified_setup=True,
        single_entry=True,contract_and_costs_verified=True,supported_risk_ceiling_usd=100,
        quote_utc=NOW.isoformat(),bid=1.1000,ask=1.1001,stop=1.0971,tp1=1.1061,
        usd_per_price_unit_per_lot=100000,commission_rt_usd_per_lot=7,
        slippage_usd_per_lot=10,financing_allowance_usd_per_lot=0,margin_usd_per_lot=5000,
        minimum_lot=.01,lot_step=.01,maximum_total_lots=100,requested_lots=None,
        news_clear=True,calendar_checked_utc=NOW.isoformat(),minutes_since_restricted_event=60,
        minutes_to_restricted_event=60)


def test_manual_size_uses_executable_entry_without_double_spread(profile,state,proposal):
    r=preflight(profile,state,proposal,NOW)
    assert r['status']=='CHECKS_PASSED_MANUAL_REVIEW'
    assert r['lots']==.31
    assert r['estimated_loss_usd']==pytest.approx(.31*317)
    assert r['account']['internal_daily_floor']==99000
    assert r['account']['routine_daily_floor']==99700


@pytest.mark.parametrize('change',[{'quote_utc':'2026-10-14T15:58:00Z'},
    {'calendar_checked_utc':'2026-10-14T15:00:00Z'},{'single_entry':False},
    {'news_clear':False},{'purpose':'activity_only'},{'minutes_to_restricted_event':30},
    {'requested_lots':2},{'contract_and_costs_verified':False},{'supported_risk_ceiling_usd':0}])
def test_entry_blocks_cannot_be_overridden(profile,state,proposal,change):
    proposal.update(change)
    r=preflight(profile,state,proposal,NOW)
    assert r['status']=='BLOCKED'
    assert r['lots']==0


@pytest.mark.parametrize('change',[{'rules_verified':False},{'highest_closed_balance':99999},
    {'asof_utc':'2026-10-14T15:58:00Z'},{'session_reset_utc':'2026-10-12T21:00:00Z'},
    {'dashboard_overall_floor':95000},{'dashboard_daily_floor':97000},
    {'all_positions_have_bounded_stops':False},{'balance':float('nan')}])
def test_invalid_account_snapshot_fails(profile,state,change):
    state.update(change)
    with pytest.raises(ValueError): account_checks(profile,state,NOW)


def test_reserve_blocks_new_risk_before_daily_ceiling(profile,state,proposal):
    state['equity']=99900
    assert preflight(profile,state,proposal,NOW)['status']=='BLOCKED'


def test_existing_risk_and_margin_cap_sizing(profile,state,proposal):
    state['open_pending_initial_stop_risk']=240
    r=preflight(profile,state,proposal,NOW)
    assert r['estimated_loss_usd']<=10
    state['free_margin']=1
    assert preflight(profile,state,proposal,NOW)['status']=='BLOCKED'


def test_partial_realization_raises_trail_without_gaining_equity(profile,state):
    state['equity']=102000
    r=partial_projection(profile,state,2000,.5,2)
    assert r['balance_after']==100998
    assert r['equity_after']==101998
    assert r['overall_floor_after']==96998
    assert r['overall_headroom_after']==5000


def test_partial_flag_and_minimum_lot(profile,state):
    p=dict(position_mark_and_costs_verified=True,quote_utc=NOW.isoformat(),volume=.1,lot_step=.01,
        minimum_lot=.01,position_unrealized_pnl=200,close_costs_usd_per_lot=3.5,
        direction='long',tp1=1.11,executable_close_price=1.111)
    r=partial_review(profile,state,p,NOW)
    assert r['status']=='PARTIAL_REVIEW'
    assert len(r['options'])==2
    p['volume']=.01
    assert partial_review(profile,state,p,NOW)['options']==[]


def profitable_state(state):
    state.update(balance=110000,equity=110000,highest_closed_balance=110000,
        session_start_balance=105000,dashboard_overall_floor=100000,dashboard_daily_floor=102900,
        payout_period_net_profit=10000,payout_period_best_day_profit=1500)
    return state


def test_payout_gross_debit_and_90_share(profile,state):
    r=payout_projection(profile,profitable_state(state),2000,NOW)
    assert r['status']=='CHECKS_PASSED_MANUAL_REVIEW'
    assert r['trader_cash']==1800
    assert r['firm_share']==pytest.approx(200)
    assert r['balance_after']==108000
    assert r['overall_floor_after']==100000


def test_payout_rejects_consistency_reserve_and_unverified_daily_handling(profile,state):
    profitable_state(state)
    state.update(payout_period_best_day_profit=3000,payout_daily_handling_verified=False)
    r=payout_projection(profile,state,7000,NOW)
    assert r['status']=='BLOCKED'
    assert len(r['blocks'])>=3


def test_payout_checks_current_daily_floor(profile,state):
    profitable_state(state)
    state.update(session_start_balance=110000,dashboard_daily_floor=107800)
    r=payout_projection(profile,state,2000,NOW)
    assert r['status']=='BLOCKED'


def test_flat_payout_claim_must_match_position_risk(profile,state):
    profitable_state(state)
    state['open_pending_initial_stop_risk']=100
    assert payout_projection(profile,state,1000,NOW)['status']=='BLOCKED'


def test_cli_template_fails_closed(tmp_path):
    root=PROFILE.parent
    assert main(['--state',str(root/'blaze_manual_state.example.json'),'--proposal',
        str(root/'blaze_manual_proposal.example.json'),'--output',str(tmp_path)])==2
    assert json.loads((tmp_path/'preflight.json').read_text())['status']=='BLOCKED_INVALID_INPUT'


def test_tagged_account_never_enters_legacy_sizing_or_session():
    from trade_gate import Account,Gate
    calls=[]
    gate=object.__new__(Gate)
    gate.p=SimpleNamespace(say=calls.append)
    assert gate.ticket_for({},'test',None,Account('blaze_100k_manual','Blaze','manual')) is None
    assert 'legacy' in calls[0]

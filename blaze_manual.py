"""Manual-only Blaze preflight. No broker imports, order submission or credentials."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR
from html import escape
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

PROFILE = Path(__file__).with_name('blaze_manual_profile.json')
NY = ZoneInfo('America/New_York')


def number(data, key, minimum=None):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{key}: a finite measured number is required')
    if minimum is not None and value < minimum:
        raise ValueError(f'{key}: must be at least {minimum}')
    return value


def instant(value):
    if not isinstance(value,str):
        raise ValueError('Explicit zoned timestamp required')
    result = datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None:
        raise ValueError('Explicit zoned timestamp required')
    return result.astimezone(timezone.utc)


def session(value):
    # Wall-clock 17:00 New York; confirm dashboard DST convention before use.
    local=value.astimezone(NY).replace(tzinfo=None)
    return (local-timedelta(hours=17)).date()


def floor(profile, highest, first_payout=False):
    start=profile['starting_balance']
    return start if first_payout else min(start,highest-profile['trailing_allowance'])


def account_checks(profile, state, now):
    if state.get('rules_verified') is not True:
        raise ValueError('Verify this exact plan, add-ons, reset convention and dashboard rules first')
    if type(state.get('first_payout_approved')) is not bool:
        raise ValueError('first_payout_approved must be explicitly true or false')
    if state.get('all_positions_have_bounded_stops') is not True:
        raise ValueError('Open/pending positions must have bounded, accounted-for stop risk')
    balance=number(state,'balance',0); equity=number(state,'equity',0)
    highest=number(state,'highest_closed_balance',profile['starting_balance'])
    if highest < balance:
        raise ValueError('highest_closed_balance cannot be below current balance')
    stamp=instant(state.get('asof_utc'))
    age=(now-stamp).total_seconds()
    if not 0 <= age <= profile['max_snapshot_age_seconds']:
        raise ValueError('Account snapshot is stale or future-dated')
    reset=instant(state.get('session_reset_utc'))
    local_reset=reset.astimezone(NY)
    if reset > now or (local_reset.hour,local_reset.minute,local_reset.second,local_reset.microsecond)!=(17,0,0,0) or session(reset)!=session(now):
        raise ValueError('Reset must be the current session 17:00 New York timestamp')
    reference=number(state,'session_start_balance',0)
    daily=reference*(1-profile['firm_daily_fraction'])
    overall=floor(profile,highest,state['first_payout_approved'])
    if abs(number(state,'dashboard_overall_floor',0)-overall)>.01 or abs(number(state,'dashboard_daily_floor',0)-daily)>.01:
        raise ValueError('Dashboard floors disagree with profile; reconcile before trading')
    internal=reference*(1-profile['internal_daily_fraction'])
    routine=reference-profile['routine_daily_loss']
    weekly=number(state,'week_start_equity',0)-profile['weekly_loss']
    active=max(overall,daily,internal,routine,weekly)
    return {'balance':balance,'equity':equity,'overall_floor':overall,'firm_daily_floor':daily,
            'internal_daily_floor':internal,'routine_daily_floor':routine,'weekly_floor':weekly,
            'active_house_floor':active,'overall_headroom':equity-overall,
            'house_headroom':equity-active}


def partial_projection(profile, state, position_unrealized_pnl, fraction, close_costs):
    if not all(math.isfinite(x) for x in (position_unrealized_pnl,fraction,close_costs)) or not 0<fraction<1 or close_costs<0:
        raise ValueError('Invalid partial projection inputs')
    balance=state['balance']+position_unrealized_pnl*fraction-close_costs
    equity=state['equity']-close_costs
    high=max(state['highest_closed_balance'],balance)
    overall=floor(profile,high,state['first_payout_approved'])
    return {'fraction_closed':fraction,'balance_after':balance,'equity_after':equity,
            'overall_floor_after':overall,'overall_headroom_after':equity-overall,
            'next_session_firm_daily_floor_if_balance_unchanged':balance*(1-profile['firm_daily_fraction']),
            'note':'Projection only. Remaining price exposure falls; overall headroom can also fall. Stop/margin/news and book-level risk require a fresh check.'}


def preflight(profile, state, proposal, now=None):
    now=now or datetime.now(timezone.utc)
    a=account_checks(profile,state,now)
    blocks=[]
    period_profit=number(state,'payout_period_net_profit')
    best_day=number(state,'payout_period_best_day_profit',0)
    if not isinstance(proposal.get('symbol'),str) or not proposal['symbol'].strip():
        raise ValueError('Verified DXtrade symbol required')
    if proposal.get('qualified_setup') is not True: blocks.append('Setup not qualified under the existing strategy')
    if proposal.get('single_entry') is not True: blocks.append('Only single-entry proposals; no retracement ladder or averaging down')
    if proposal.get('purpose')=='activity_only' and not profile['activity_only_allowed']:
        blocks.append('Activity-only immediate-close pattern requires written firm approval; not enabled')
    if proposal.get('contract_and_costs_verified') is not True: blocks.append('Verify DXtrade USD contract values and full cost allowances')
    if proposal.get('news_clear') is not True: blocks.append('Affected-symbol news handling has not been cleared')
    calendar_age=(now-instant(proposal.get('calendar_checked_utc'))).total_seconds()
    quote_age=(now-instant(proposal.get('quote_utc'))).total_seconds()
    if not 0<=calendar_age<=profile['max_calendar_age_seconds']: blocks.append('Calendar verification stale/future-dated')
    if not 0<=quote_age<=profile['max_quote_age_seconds']: blocks.append('Quote stale/future-dated')
    for key in ('minutes_since_restricted_event','minutes_to_restricted_event'):
        if number(proposal,key,0)<=profile['news_buffer_minutes']: blocks.append('Inside internal +/-30-minute news entry buffer')
    side=proposal.get('direction')
    if side not in ('long','short'): raise ValueError('direction must be long or short')
    bid=number(proposal,'bid',.00000001); ask=number(proposal,'ask',.00000001)
    if ask<bid: raise ValueError('ask must be at least bid')
    entry=ask if side=='long' else bid; sign=1 if side=='long' else -1
    stop=number(proposal,'stop',.00000001); target=number(proposal,'tp1',.00000001)
    if sign*(entry-stop)<=0 or sign*(target-entry)<=0:
        raise ValueError('Structural stop/TP1 must bracket executable entry')
    value=number(proposal,'usd_per_price_unit_per_lot',.00000001)
    cost=number(proposal,'commission_rt_usd_per_lot',0)+number(proposal,'slippage_usd_per_lot',0)+number(proposal,'financing_allowance_usd_per_lot',0)
    loss_per_lot=abs(entry-stop)*value+cost
    reward_per_lot=abs(target-entry)*value-cost
    net_rr=reward_per_lot/loss_per_lot
    if net_rr<profile['minimum_net_rr']: blocks.append('TP1 net reward/risk below house minimum')
    initial_used=number(state,'open_pending_initial_stop_risk',0)
    additional=number(state,'open_pending_additional_loss_from_current_equity',0)
    supported=number(proposal,'supported_risk_ceiling_usd',0)
    budget=max(0,min(profile['idea_risk'],supported,
        profile['headroom_risk_fraction']*max(0,a['overall_headroom']),
        profile['portfolio_initial_stop_risk']-initial_used,
        a['house_headroom']-additional-profile['execution_reserve']))
    step=number(proposal,'lot_step',.00000001); minimum=number(proposal,'minimum_lot',step)
    margin_per_lot=number(proposal,'margin_usd_per_lot',.00000001)
    free_margin=number(state,'free_margin',0)
    max_lots=number(proposal,'maximum_total_lots',minimum)-number(state,'existing_symbol_lots',0)
    raw_lots=max(0,min(budget/loss_per_lot,free_margin*profile['max_free_margin_use_fraction']/margin_per_lot,max_lots))
    lots=float((Decimal(str(raw_lots))/Decimal(str(step))).to_integral_value(rounding=ROUND_FLOOR)*Decimal(str(step)))
    if lots<minimum or budget<=0:
        blocks.append('No admissible lot size after daily/weekly/headroom/portfolio reserves'); lots=0.
    selected=proposal.get('requested_lots')
    if selected is not None:
        selected=number(proposal,'requested_lots',0)
        units=Decimal(str(selected))/Decimal(str(step))
        if selected<minimum or units!=units.to_integral_value() or selected>lots+1e-8:
            blocks.append('Requested lots exceed budget or violate venue minimum/step')
        lots=selected
    return {'status':'BLOCKED' if blocks else 'CHECKS_PASSED_MANUAL_REVIEW',
        'execution':'manual_only_no_order_sent','profile':profile['id'],'symbol':proposal.get('symbol'),
        'asof_utc':now.isoformat(),'blocks':blocks,'account':a,'entry':entry,'stop':stop,'tp1':target,
        'risk_budget_usd':budget,'lots':lots if not blocks else 0.,'estimated_loss_usd':lots*loss_per_lot if not blocks else 0.,
        'payout_consistency_ratio':best_day/period_profit if period_profit>0 else None,
        'minimum_period_profit_for_consistency':best_day/profile['consistency_limit'],
        'planning_period_profit_target':best_day/profile['consistency_planning_target'],
        'net_tp1_rr':net_rr,'notes':['Executable entry includes spread; it is not added twice.',
        'Stop fills/gaps can exceed estimates. This is an input-based preflight, not account monitoring or a compliance guarantee.',
        'TP1 is a partial-profit REVIEW flag; use unchanged structural targets and journal 25%/50% alternatives before adopting them.',
        'No routine stop, news or risk override; manual re-entry needs a fresh preflight.']}


def partial_review(profile,state,position,now=None):
    now=now or datetime.now(timezone.utc)
    account_checks(profile,state,now)
    if position.get('position_mark_and_costs_verified') is not True:
        raise ValueError('Verify position mark P&L and closing costs before partial projection')
    age=(now-instant(position.get('quote_utc'))).total_seconds()
    if not 0<=age<=profile['max_quote_age_seconds']: raise ValueError('Position quote stale/future-dated')
    volume=number(position,'volume',.00000001)
    step=number(position,'lot_step',.00000001); minimum=number(position,'minimum_lot',step)
    pnl=number(position,'position_unrealized_pnl')
    fee_per_lot=number(position,'close_costs_usd_per_lot',0)
    target=number(position,'tp1',.00000001); mark=number(position,'executable_close_price',.00000001)
    direction=position.get('direction')
    if direction not in ('long','short'): raise ValueError('direction must be long or short')
    reached=mark>=target if direction=='long' else mark<=target
    options=[]
    for fraction in (.25,.5):
        close_lots=float((Decimal(str(volume*fraction))/Decimal(str(step))).to_integral_value(rounding=ROUND_FLOOR)*Decimal(str(step)))
        if close_lots<minimum or volume-close_lots<minimum-1e-8: continue
        options.append({'close_lots':close_lots,**partial_projection(profile,state,pnl,close_lots/volume,close_lots*fee_per_lot)})
    return {'status':'PARTIAL_REVIEW' if reached and options and pnl>0 else 'HOLD_OR_REVIEW_MANUALLY',
        'execution':'manual_only_no_order_sent','tp1_reached':reached,'options':options,
        'note':'Review only; no partial exit authorized or sent. Compare changed trailing floor, costs, remaining structural stop and full account risk before acting.'}


def payout_projection(profile,state,gross,now=None):
    a=account_checks(profile,state,now or datetime.now(timezone.utc))
    if not math.isfinite(gross) or gross<=0: raise ValueError('Gross withdrawal must be positive')
    blocks=[]
    if state.get('flat_no_pending') is not True: blocks.append('Close all positions and cancel pending orders before payout review')
    if abs(a['equity']-a['balance'])>.01 or number(state,'open_pending_initial_stop_risk',0)>0 or number(state,'open_pending_additional_loss_from_current_equity',0)>0:
        blocks.append('Flat-state assertion disagrees with equity or recorded open/pending risk')
    if state.get('payout_daily_handling_verified') is not True: blocks.append('Confirm payout treatment of daily/internal reference with firm')
    minimum=number(state,'minimum_gross_payout_verified',.01)
    profit=number(state,'payout_period_net_profit')
    best=number(state,'payout_period_best_day_profit',0)
    if profit<=0 or best>profit*profile['consistency_limit']+1e-8: blocks.append('20% consistency not satisfied')
    if gross<minimum: blocks.append('Below verified gross-equivalent minimum')
    balance=a['balance']-gross
    equity=a['equity']-gross
    active=max(profile['starting_balance'],a['firm_daily_floor'],a['internal_daily_floor'],a['routine_daily_floor'],a['weekly_floor'])
    if balance<profile['starting_balance']+profile['retained_profit_reserve']: blocks.append('Below proposed retained-profit reserve')
    if equity-active<profile['execution_reserve']: blocks.append('Insufficient headroom under current daily/weekly floors after payout')
    return {'status':'BLOCKED' if blocks else 'CHECKS_PASSED_MANUAL_REVIEW','blocks':blocks,
        'gross_account_deduction':gross,'trader_cash':gross*profile['trader_share'],
        'firm_share':gross*(1-profile['trader_share']),'balance_after':balance,
        'overall_floor_after':profile['starting_balance'],'headroom_after_active_floors':equity-active,
        'note':'Daily access is optional. This conservative projection keeps current daily/weekly floors and locks overall floor at starting balance. No withdrawal submitted. Consistency resets only on actual payout.'}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',type=Path,default=PROFILE)
    p.add_argument('--state',type=Path,required=True)
    p.add_argument('--proposal',type=Path)
    p.add_argument('--partial-position',type=Path)
    p.add_argument('--gross-payout',type=float)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args(argv)
    try:
        if sum((bool(args.proposal),bool(args.partial_position),args.gross_payout is not None))!=1: raise ValueError('Select one proposal, partial-position or gross-payout projection')
        profile=json.loads(args.profile.read_text(encoding='utf-8'))
        if profile['execution']!='manual_only': raise ValueError('Only manual-only profiles supported')
        state=json.loads(args.state.read_text(encoding='utf-8'))
        if args.proposal: result=preflight(profile,state,json.loads(args.proposal.read_text(encoding='utf-8')))
        elif args.partial_position: result=partial_review(profile,state,json.loads(args.partial_position.read_text(encoding='utf-8')))
        else: result=payout_projection(profile,state,args.gross_payout)
    except (ValueError,KeyError,TypeError,OSError) as e:
        result={'status':'BLOCKED_INVALID_INPUT','execution':'manual_only_no_order_sent','blocks':[str(e)]}
    args.output.mkdir(parents=True,exist_ok=True)
    body=json.dumps(result,indent=2,allow_nan=False)
    (args.output/'preflight.json').write_text(body,encoding='utf-8')
    (args.output/'preflight.html').write_text('<!doctype html><meta charset="utf-8"><title>Blaze manual preflight</title><style>body{font:16px system-ui;margin:30px}pre{white-space:pre-wrap}</style><h1>Blaze manual review</h1><pre>'+escape(body)+'</pre>',encoding='utf-8')
    print(body)
    return 0 if result['status'] in ('CHECKS_PASSED_MANUAL_REVIEW','PARTIAL_REVIEW','HOLD_OR_REVIEW_MANUALLY') else 2


if __name__=='__main__': raise SystemExit(main())

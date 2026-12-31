import pandas as pd
import pytest

from sim.blaze_instant import events_from_trades, screen, trading_day


def event(stamp, payoff, count=1):
    return stamp, trading_day(stamp), payoff, count


def test_trailing_ratchet_and_touch_breach():
    events = [event('2026-01-01T12:00Z',2), event('2026-01-02T12:00Z',-1),
              event('2026-01-03T12:00Z',-3)]
    result = screen(events,.01,0)
    assert result['first_breach_time']=='2026-01-03T12:00Z'
    assert result['total_loss_floor']==98000
    assert result['ending_balance']==98000
    assert 'overall' in result['breach_rule']


def test_daily_floor_stays_fixed_inside_session():
    result = screen([event('2026-01-01T12:00Z',5),event('2026-01-01T13:00Z',-4)],.01,0)
    assert result['breach_rule'] is None
    assert result['ending_balance']==101000
    assert result['total_loss_floor']==100000


def test_daily_reset_and_touch():
    result = screen([event('2026-01-01T12:00Z',5),event('2026-01-02T12:00Z',-2.1)],.01,0)
    assert result['breach_rule']=='daily'
    assert result['ending_balance']==102900


def test_new_york_reset_dst():
    assert str(trading_day('2026-07-10T20:59Z'))=='2026-07-09'
    assert str(trading_day('2026-07-10T21:00Z'))=='2026-07-10'
    assert str(trading_day('2026-01-10T21:59Z'))=='2026-01-09'
    assert str(trading_day('2026-01-10T22:00Z'))=='2026-01-10'


def test_payout_gross_debit_consistency_and_reset():
    events=[event(f'2026-01-{i:02}T12:00Z',1) for i in range(1,7)]
    result=screen(events,.01,0,True)
    assert result['gross_paid']==1000
    assert result['trader_cash_80pct']==800
    assert result['payout_count']==1
    assert result['ending_balance']==105000
    assert result['period_net_profit']==1000
    assert result['consistency_ratio']==1
    assert result['total_loss_floor']==100000


def test_consistency_losses_and_same_day_aggregation():
    events=[event('2026-01-01T12:00Z',3),event('2026-01-01T13:00Z',2)]
    result=screen(events,.001,0)
    assert result['consistency_ratio']==1
    assert result['first_consistency_met_time'] is None


def test_payout_does_not_silently_lower_daily_floor():
    events=[event(f'2026-01-{i:02}T12:00Z',2) for i in range(1,6)]
    result=screen(events,.01,0,True)
    assert result['payout_count']==1
    assert result['ending_balance']==104000
    assert result['breach_rule']=='payout_floor'


def test_consistency_uses_net_profit_after_losses():
    events=[event(f'2026-01-{i:02}T12:00Z',1) for i in range(1,6)]
    events.append(event('2026-01-06T12:00Z',-1))
    result=screen(events,.001,0)
    assert result['consistency_ratio']==pytest.approx(.25)


def test_equal_time_costs_are_charged_per_trade():
    t=pd.DataFrame({'entry_time':['2026-01-01T00:00Z']*2,
        'exit_time':['2026-01-02T00:00Z']*2,'gross_r':[1.,-1.]})
    events=events_from_trades(t)
    assert len(events)==1
    assert screen(events,.01,.05)['ending_balance']==99900


def test_reject_naive_or_backward_times():
    with pytest.raises(ValueError):
        events_from_trades(pd.DataFrame({'entry_time':['2026-01-01'],
            'exit_time':['2026-01-02'],'gross_r':[1]}))
    with pytest.raises(ValueError):
        events_from_trades(pd.DataFrame({'entry_time':['2026-01-02T00:00Z'],
            'exit_time':['2026-01-01T00:00Z'],'gross_r':[1]}))


def test_one_percent_cap_and_account_size_at_same_dollar_risk():
    events=[event('2026-01-01T12:00Z',-10)]
    small=screen(events,.001,0,starting=100000,daily_fraction=.01)
    large=screen(events,.0004,0,starting=250000,daily_fraction=.01)
    assert small['breach_rule']=='daily'
    assert large['breach_rule'] is None
    assert small['retained_profit']==large['retained_profit']==-1000


def test_reducing_daily_profit_updates_best_day():
    events=[event('2026-01-01T12:00Z',2),event('2026-01-01T13:00Z',-1.5),event('2026-01-02T12:00Z',1)]
    result=screen(events,.001,0)
    assert result['best_day_profit']==100
    assert result['period_net_profit']==150


def test_lot_round_down_and_activity_cash_cost():
    from sim.blaze_one_percent import fx_lots, augmented_events
    assert fx_lots(100,30,10,1,7,1)==.30
    assert fx_lots(.01,30,10,1,7,1)==0
    s=pd.Timestamp('2026-01-02T17:00Z')
    e=augmented_events([], [s],100,.05,.17)
    assert screen(e,.001,0)['retained_profit']==pytest.approx(-.17)


def test_activity_expense_does_not_improve_consistency():
    from sim.blaze_one_percent import augmented_events
    events=[event(f'2026-01-{i:02}T12:00Z',1) for i in range(1,6)]
    e=augmented_events(events,[pd.Timestamp('2026-01-06T17:00Z')],100,0,.17)
    assert screen(e,.001,0)['consistency_ratio']>.2


def test_activity_days_exclude_calendar_execution_dates():
    from sim.blaze_one_percent import activity_stamps
    t=pd.DataFrame({'entry_time':['2026-01-05T17:00Z'],'exit_time':['2026-01-06T17:00Z']})
    assert [s.tz_convert('America/New_York').date().isoformat() for s in activity_stamps(t,'2026-01-07')]==['2026-01-07']

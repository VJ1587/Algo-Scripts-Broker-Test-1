"""Prospective intent and fill binding; no terminal or broker access."""

import sqlite3

import pytest

from risk_journal import RiskJournal


def intent(**changes):
    values = dict(ticket_id='ticket1',account='research',symbol='SYN',direction='long',
                  recorded_at='2026-01-01T00:00:00+00:00',stop='95',entries=['100'],lots=['2'],
                  value_per_point='10',currency='USD',product_source='SYNTHETIC')
    values.update(changes)
    return values


def bind(journal, **changes):
    args = dict(ticket_id='ticket1',account='research',position_id='42',entry='101',quantity='2',
                filled_at='2026-01-01T00:01:00+00:00',evidence_ref='SYNTHETIC deals',
                value_per_point='10',value_evidence_ref='SYNTHETIC contract conversion at fill')
    args.update(changes)
    return journal.bind_fill(**args)


def trade(**changes):
    values = dict(position_id=42,symbol='SYN',direction='long',entry_price=101,volume=2,
                  open_ts='2026-01-01T00:01:00+00:00',net=120,status='closed')
    values.update(changes)
    return values


def test_intent_and_actual_initial_risk_are_immutable(tmp_path):
    journal = RiskJournal(tmp_path/'risk.sqlite')
    journal.intent(intent())
    journal.intent(intent())
    with journal.connect() as db:
        import json
        assert json.loads(db.execute('SELECT payload FROM intents').fetchone()[0])['planned_initial_risk'] == '100'
    with pytest.raises(ValueError,match='Immutable'):
        journal.intent(intent(stop='94'))
    record = bind(journal)
    assert record['initial_risk'] == '120'  # actual entry 101, ORIGINAL stop 95, 2 x $10
    assert bind(journal) == record
    with pytest.raises(ValueError,match='immutable'):
        bind(journal,entry='102')


def test_unknown_old_and_changed_positions_remain_unavailable(tmp_path):
    journal = RiskJournal(tmp_path/'risk.sqlite')
    assert journal.enrich([trade()],account='research')[0]['net_r'] is None
    journal.intent(intent())
    bind(journal)
    for changes in ({'entry_price':102},{'volume':3},{'open_ts':'2026-01-01T00:02:00+00:00'}):
        result = journal.enrich([trade(**changes)],account='research')[0]
        assert result['initial_risk_status'] == 'fill reconciliation required'
        assert result['net_r'] is None
    assert journal.enrich([trade()],account='other')[0]['net_r'] is None


def test_no_retroactive_fill_binding_and_verified_net_r(tmp_path):
    journal = RiskJournal(tmp_path/'risk.sqlite')
    journal.intent(intent())
    with pytest.raises(ValueError,match='precedes'):
        bind(journal,filled_at='2025-12-31T00:00:00+00:00')
    bind(journal)
    result = journal.enrich([trade()],account='research')[0]
    assert result['net_r'] == 1
    assert result['original_stop'] == 95


def test_sampled_open_path_is_labeled_and_idempotent(tmp_path):
    path = tmp_path/'risk.sqlite'
    journal = RiskJournal(path)
    journal.intent(intent())
    bind(journal)
    rows = journal.enrich([trade(status='partly closed')],account='research')
    assert rows[0]['net_r'] is None
    for _ in range(2):
        journal.observe(rows,account='research',observed_at='2026-01-02T00:00:00+00:00')
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 1
    rows[0]['net'] = 121
    with pytest.raises(ValueError,match='conflicts'):
        journal.observe(rows,account='research',observed_at='2026-01-02T00:00:00+00:00')


def test_gate_unknown_contract_value_blocks_confirmation(tmp_path):
    import trade_gate as tg
    from tests.test_trade_gate import run_gate
    manual = tg.Account('f','Futures','manual')
    answers = ['y','','test reason','1','200000','0','200000','200000','0','0','none','1','stop=1.1040 lots=0.1,0.1,0.2','','m','CONFIRM']
    done,log,_,_ = run_gate(tmp_path,answers,[manual])
    assert not done
    assert log.iloc[-1]['decision'] == 'failed (nothing sent)'
    assert 'original-risk snapshot failed' in log.iloc[-1]['notes']

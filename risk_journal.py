"""Immutable entry intent and verified fill-risk journal. Standard library only.

No orders or terminal connection. Confirmed gate intents are prospective; actual
R requires explicit broker-fill binding. Never use a later trailing stop.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


def instant(value):
    result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timezone-aware timestamp required')
    return result.astimezone(timezone.utc)


class RiskJournal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS intents (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS fills (account TEXT NOT NULL, position TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(account,position))')
            db.execute('CREATE TABLE IF NOT EXISTS observations (account TEXT NOT NULL, position TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(account,position,observed_at))')

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    @staticmethod
    def encode(value):
        return json.dumps(value, sort_keys=True, default=str, allow_nan=False)

    def intent(self, payload):
        required = ('ticket_id', 'account', 'symbol', 'direction', 'recorded_at', 'stop',
                    'entries', 'lots', 'value_per_point', 'currency', 'product_source')
        if any(payload.get(k) is None for k in required):
            raise ValueError('Missing original-risk intent field')
        instant(payload['recorded_at'])
        v = Decimal(str(payload['value_per_point']))
        stop = Decimal(str(payload['stop']))
        if not v.is_finite() or v <= 0 or not stop.is_finite() or not payload['product_source']:
            raise ValueError('Verified finite account-currency contract value required')
        if len(payload['entries']) != len(payload['lots']) or not payload['entries']:
            raise ValueError('Entry/quantity mismatch')
        planned_risk = Decimal(0)
        for entry, quantity in zip(payload['entries'], payload['lots']):
            e, q = Decimal(str(entry)), Decimal(str(quantity))
            if not e.is_finite() or not q.is_finite() or q <= 0 or payload['direction'] not in ('long','short'):
                raise ValueError('Invalid entry/quantity/direction')
            if not (stop < e if payload['direction'] == 'long' else stop > e):
                raise ValueError('Invalid original stop direction')
            planned_risk += abs(e-stop)*q*v
        if 'planned_initial_risk' in payload and Decimal(str(payload['planned_initial_risk'])) != planned_risk:
            raise ValueError('Stored planned risk conflicts with entry components')
        payload = {**payload,'planned_initial_risk':str(planned_risk)}
        body = self.encode(payload)
        with self.connect() as db:
            existing = db.execute('SELECT payload FROM intents WHERE id=?', (payload['ticket_id'],)).fetchone()
            if existing and existing[0] != body:
                raise ValueError('Immutable intent conflicts with existing ticket')
            db.execute('INSERT OR IGNORE INTO intents VALUES (?,?)', (payload['ticket_id'], body))

    def bind_fill(self, *, ticket_id, account, position_id, entry, quantity,
                  filled_at, evidence_ref, value_per_point, value_evidence_ref, leg_index=0):
        """Bind the complete initial fill set once; partial exits never change it.

        One binding per broker position. Scale-ins/netting across intents require
        explicit reconstruction, not an inferred join. evidence_ref identifies
        a verified broker deal export; this command does not verify the broker.
        """
        with self.connect() as db:
            row = db.execute('SELECT payload FROM intents WHERE id=?', (ticket_id,)).fetchone()
            if not row:
                raise ValueError('Original intent unavailable')
            intent = json.loads(row[0])
            if account != intent['account'] or not evidence_ref or not value_evidence_ref:
                raise ValueError('Account match and fill evidence required')
            when = instant(filled_at)
            if when < instant(intent['recorded_at']):
                raise ValueError('Fill precedes original intent; retrospective inference refused')
            if not 0 <= leg_index < len(intent['entries']):
                raise ValueError('Invalid leg index')
            e, q, stop = Decimal(str(entry)), Decimal(str(quantity)), Decimal(str(intent['stop']))
            if not e.is_finite() or not q.is_finite() or q <= 0 or q > Decimal(str(intent['lots'][leg_index])):
                raise ValueError('Finite initial fill and quantity within intended leg required')
            if not (stop < e if intent['direction'] == 'long' else stop > e):
                raise ValueError('Actual fill invalidates original stop')
            actual_value = Decimal(str(value_per_point))
            if not actual_value.is_finite() or actual_value <= 0:
                raise ValueError('Positive verified account-currency value at fill required')
            risk = abs(e-stop) * q * actual_value
            payload = dict(ticket_id=ticket_id, account=account, position_id=str(position_id),
                           entry=str(e), quantity=str(q), original_stop=str(stop), initial_risk=str(risk),
                           filled_at=when.isoformat(), currency=intent['currency'], symbol=intent['symbol'],
                           direction=intent['direction'], evidence_ref=evidence_ref,
                           value_per_point=str(actual_value), value_evidence_ref=value_evidence_ref)
            body = self.encode(payload)
            old = db.execute('SELECT payload FROM fills WHERE account=? AND position=?', (account,str(position_id))).fetchone()
            if old and old[0] != body:
                raise ValueError('Initial fill binding is immutable; reconcile changed fill sets explicitly')
            db.execute('INSERT OR IGNORE INTO fills VALUES (?,?,?)', (account,str(position_id),body))
        return payload

    def enrich(self, trades, *, account):
        with self.connect() as db:
            for trade in trades:
                trade.update(initial_risk=None, net_r=None, initial_risk_status='unavailable')
                row = db.execute('SELECT payload FROM fills WHERE account=? AND position=?',
                                 (account,str(trade['position_id']))).fetchone()
                if not row:
                    continue
                fill = json.loads(row[0])
                # A changed aggregate position may contain additional entries or truncated history.
                same = (fill['symbol'] == trade['symbol'] and fill['direction'] == trade['direction']
                        and abs(Decimal(str(trade['entry_price']))-Decimal(fill['entry'])) <= Decimal('0.00000001')
                        and abs(Decimal(str(trade['volume']))-Decimal(fill['quantity'])) <= Decimal('0.00000001')
                        and instant(trade['open_ts']) == instant(fill['filled_at']))
                if not same:
                    trade['initial_risk_status'] = 'fill reconciliation required'
                    continue
                risk = Decimal(fill['initial_risk'])
                trade.update(initial_risk=float(risk), initial_risk_status='verified original fill',
                             original_stop=float(fill['original_stop']), risk_currency=fill['currency'])
                if trade['status'] == 'closed':
                    trade['net_r'] = float(Decimal(str(trade['net']))/risk)
        return trades

    def observe(self, trades, *, account, observed_at):
        """Prospective sampled broker P&L, not intrabar MFE or executable close P&L."""
        when = instant(observed_at).isoformat()
        with self.connect() as db:
            for trade in trades:
                if trade.get('initial_risk_status') != 'verified original fill' or trade['status'] == 'closed':
                    continue
                if instant(observed_at) < instant(trade['open_ts']):
                    raise ValueError('Observation precedes entry')
                payload = dict(account=account, position_id=str(trade['position_id']), observed_at=when,
                               available_at=when, state=trade['status'], source='sampled broker P&L',
                               initial_risk=trade['initial_risk'], original_stop=trade['original_stop'],
                               sampled_net_r=float(Decimal(str(trade['net']))/Decimal(str(trade['initial_risk']))),
                               includes_estimated_exit_costs=False, intrabar_path_known=False)
                body = self.encode(payload)
                old = db.execute('SELECT payload FROM observations WHERE account=? AND position=? AND observed_at=?',
                                 (account,str(trade['position_id']),when)).fetchone()
                if old and old[0] != body:
                    raise ValueError('Observation timestamp conflicts with recorded data')
                db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?)',
                           (account,str(trade['position_id']),when,body))


def capture_ticket(journal, ticket, spec, when):
    payload = dict(ticket_id=ticket.ticket_id, account=ticket.account.id, symbol=ticket.symbol,
                   direction=ticket.direction, recorded_at=str(when), stop=ticket.stop,
                   entries=ticket.entries, lots=ticket.lots, value_per_point=spec.value_per_point,
                   currency=ticket.account.currency, product_source=spec.source,
                   gate_version='0.2.0', scan_stamp=ticket.scan_stamp,
                   estimated_all_in_risk=ticket.risk, risk_budget=ticket.allowed,
                   equity=ticket.capital, execution_source=ticket.mode)
    journal.intent(payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--record-intent', type=Path, help='Prospective manual intent JSON')
    action.add_argument('--bind-fill', type=Path, help='Verified complete initial fill JSON')
    args = parser.parse_args(argv)
    journal = RiskJournal(args.database)
    payload = json.loads((args.record_intent or args.bind_fill).read_text(encoding='utf-8'))
    if args.record_intent:
        # Prevent retrospectively timestamped manual intent registration.
        age = (datetime.now(timezone.utc)-instant(payload['recorded_at'])).total_seconds()
        if not 0 <= age <= 300:
            raise ValueError('Manual intent timestamp must be within the preceding five minutes')
        journal.intent(payload)
    else:
        journal.bind_fill(**payload)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

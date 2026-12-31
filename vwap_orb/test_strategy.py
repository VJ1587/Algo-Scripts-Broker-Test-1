import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone

from strategy import Bar, Config, NY, Strategy, live_snapshot, load_bars, run, write_json


def bar(minute, o=101, h=102, l=100, c=101, v=100, day='2026-10-19'):
    start = datetime.fromisoformat(day+'T09:30:00').replace(tzinfo=NY)
    return Bar(start+timedelta(minutes=minute), o, h, l, c, v)


def opening(config=None, short=False):
    e = Strategy(config or Config(atr_length=2))
    for i in range(6):
        e.step(mirror(bar(i*5)) if short else bar(i*5))
    return e


def mirror(b):
    return Bar(b.time, 204-b.open, 204-b.low, 204-b.high, 204-b.close, b.volume)


def qualify(e, short=False):
    for b in [bar(30, 101, 103, 101, 102.5), bar(35, 102.5, 104.2, 102, 104)]:
        e.step(mirror(b) if short else b)


class StrategyTests(unittest.TestCase):
    def test_opening_range(self):
        e = opening()
        self.assertEqual((e.or_low, e.or_high, e.or_count), (100, 102, 6))
        self.assertEqual(e.vwap, 101)

    def test_break_alone_not_qualified(self):
        e = opening(); e.step(bar(30, 101, 103, 101, 102.5))
        self.assertIsNone(e.pending)
        self.assertEqual(e.direction, 1)

    def test_wick_extension_qualifies(self):
        e = opening(); qualify(e)
        self.assertIsNotNone(e.pending)
        self.assertIsNone(e.position)

    def test_no_retroactive_qualification_bar_fill(self):
        e = opening(); e.step(bar(30, 101, 104.2, 100.8, 103))
        self.assertIsNotNone(e.pending)
        self.assertIsNone(e.position)

    def test_first_subsequent_touch(self):
        e = opening(); qualify(e)
        limit=e.pending[1]; atr=e.atr; extreme=e.extreme
        e.step(bar(40, 103, 110, limit-0.01, 103))
        self.assertAlmostEqual(e.position['entry'], limit)
        self.assertAlmostEqual(e.position['atr'], atr)
        self.assertAlmostEqual(e.position['stop'], limit-atr)
        self.assertAlmostEqual(e.position['target'], extreme-0.1*atr)

    def test_target_closes_entire_position(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40, 103, 103, limit-0.01, 102))
        e.step(bar(45, 102, 105, 102, 104))
        self.assertIsNone(e.position)
        self.assertEqual(e.trades[-1]['reason'], 'target')

    def test_short_mirror(self):
        e=opening(short=True); qualify(e, short=True)
        limit=e.pending[1]
        e.step(mirror(bar(40, 103, 103, 204-limit-0.01, 102)))
        self.assertEqual(e.position['direction'], -1)
        self.assertGreater(e.position['stop'], e.position['entry'])
        self.assertLess(e.position['target'], e.position['entry'])

    def test_failed_qualification(self):
        e=opening(); e.step(bar(30,101,103,100.5,100.6))
        self.assertIsNone(e.pending)
        self.assertEqual(e.direction,0)
        self.assertTrue(e.rearm)

    def test_wick_through_vwap_allowed(self):
        e=opening(); e.step(bar(30,101,104.2,100.5,103))
        self.assertIsNotNone(e.pending)

    def test_single_position(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        entry=e.position.copy()
        e.step(bar(45,102,103,101.8,102))
        self.assertEqual(e.position, entry)

    def test_stop_first_ambiguity(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        e.step(bar(45,102,110,95,102))
        self.assertEqual(e.trades[-1]['reason'],'stop')

    def test_gap_stop_worse_open(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        e.step(bar(45,95,96,94,95))
        self.assertEqual(e.trades[-1]['exit'],95)

    def test_end_of_day(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        for m in range(45,390,5):
            e.step(bar(m,102,103,101.8,102))
        self.assertEqual(e.trades[-1]['reason'],'session_end')
        self.assertIsNone(e.pending)
        self.assertIsNone(e.position)

    def test_fees_point_value(self):
        e=opening(Config(atr_length=2,quantity=2,point_value=50,fee_per_unit_side=1.5))
        qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        e.step(bar(45,102,105,102,104))
        t=e.trades[-1]
        self.assertAlmostEqual(t['gross'],(t['exit']-t['entry'])*100)
        self.assertAlmostEqual(t['net'], t['gross']-6)

    def test_reentry_needs_range_return(self):
        e=opening(); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        e.step(bar(45,102,105,102,104))
        e.step(bar(50,104,105,103,104))
        self.assertIsNone(e.pending)
        e.step(bar(55,103,103,101,101))
        e.step(bar(60,101,105,101,104))
        self.assertIsNotNone(e.pending)

    def test_regime_needs_later_retest(self):
        e=opening()
        for m in (30,35,40):
            e.step(bar(m,100,101,99,99.5))
        self.assertNotEqual(e.regime,'sellers')
        self.assertEqual(e.regime_wait,-1)
        e.step(bar(45,100,102,99,99.5))
        self.assertEqual(e.regime,'sellers')

    def test_regime_does_not_move_atr_stop(self):
        e=opening(Config(atr_length=2,stop_atr=10)); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        stop=e.position['stop']
        for m in (45,50,55,60):
            e.step(bar(m,100,102,99,99.5))
        self.assertEqual(e.regime,'sellers')
        self.assertEqual(e.position['stop'],stop)

    def test_dst_eastern_not_central(self):
        self.assertEqual(bar(0,day='2026-10-19').time.astimezone(timezone.utc).hour,13)
        self.assertEqual(bar(0,day='2026-11-02').time.astimezone(timezone.utc).hour,14)

    def test_missing_open_rejected(self):
        with self.assertRaisesRegex(ValueError,'09:30'):
            Strategy().step(bar(5))

    def test_missing_bar_rejected(self):
        e=opening()
        with self.assertRaisesRegex(ValueError,'Missing'):
            e.step(bar(35))

    def test_partial_backtest_rejected(self):
        with self.assertRaisesRegex(ValueError,'liquidation'):
            run([bar(i*5) for i in range(6)])

    def test_naive_time_rejected(self):
        b=bar(0)
        with self.assertRaisesRegex(ValueError,'timezone'):
            Strategy().step(Bar(b.time.replace(tzinfo=None),101,102,100,101,100))

    def test_bad_volume_rejected(self):
        with self.assertRaisesRegex(ValueError,'volume'):
            Strategy().step(bar(0,v=0))

    def test_dual_breakout_ignored(self):
        e=opening(); e.step(bar(30,101,105,95,101))
        self.assertIsNone(e.pending)

    def test_fixed_atr_multiplier(self):
        e=opening(Config(atr_length=2,stop_atr=2)); qualify(e); limit=e.pending[1]
        e.step(bar(40,103,103,limit-0.01,102))
        self.assertAlmostEqual(e.position['entry']-e.position['stop'],2*e.position['atr'])

    def test_negative_buffer_rejected(self):
        with self.assertRaises(ValueError): Config(buffer_atr=-1)

    def test_current_snapshot_actionable(self):
        e=opening(); qualify(e)
        snap=live_snapshot(e,'DEMO',now=bar(40).time)
        self.assertEqual(snap['status'],'qualified')
        self.assertEqual(snap['zone'],e.pending[1])

    def test_historical_data_not_fresh_signal(self):
        e=opening(); qualify(e)
        self.assertEqual(live_snapshot(e,'DEMO',now=bar(65).time)['status'],'stale')

    def test_future_data_not_fresh_signal(self):
        e=opening(); qualify(e)
        self.assertEqual(live_snapshot(e,'DEMO',now=bar(35).time)['status'],'stale')

    def test_end_session_scan_not_actionable(self):
        e=opening(); qualify(e)
        self.assertEqual(live_snapshot(e,'DEMO',now=bar(390).time)['status'],'stale')

    def test_empty_input_rejected(self):
        with self.assertRaisesRegex(ValueError,'No bars'):
            run([])

    def test_incomplete_session_not_hidden_by_afterhours(self):
        with self.assertRaisesRegex(ValueError,'liquidation'):
            run([*[bar(i*5) for i in range(6)],bar(400)])

    def test_missing_end_bar_rejected_on_next_session(self):
        e=opening()
        with self.assertRaisesRegex(ValueError,'liquidation'):
            e.step(bar(0,day='2026-10-20'))

    def test_csv_round_trip_and_atomic_json(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'bars.csv'
            p.write_text('time,open,high,low,close,volume\n2026-10-19T13:30:00Z,101,102,100,101,10\n')
            b=load_bars(p)[0]
            self.assertEqual(b.time.astimezone(NY).hour,9)
            out=Path(directory)/'nested'/'scan.json'
            write_json(out,[{'symbol':'DEMO'}])
            self.assertEqual(json.loads(out.read_text()),[{'symbol':'DEMO'}])
            self.assertEqual(list(out.parent.glob('*.tmp')),[])

    def test_exact_range_width_qualifies(self):
        e=opening(); e.step(bar(30,101,104,101,103))
        self.assertIsNotNone(e.pending)

    def test_short_target_exit(self):
        e=opening(short=True); qualify(e,short=True); limit=e.pending[1]
        e.step(mirror(bar(40,103,103,204-limit-0.01,102)))
        e.step(mirror(bar(45,102,105,102,104)))
        self.assertEqual(e.trades[-1]['reason'],'target')
        self.assertGreater(e.trades[-1]['net'],0)


if __name__=='__main__': unittest.main()

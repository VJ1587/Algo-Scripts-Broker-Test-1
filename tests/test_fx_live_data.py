import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pandas as pd

from fx_live_data import capture, discover_cfds


class FeedTests(unittest.TestCase):
    def test_cfd_discovery_excludes_custom_and_respects_mapping(self):
        symbols = [SimpleNamespace(name='XAUUSD_QDM', custom=True),
                   SimpleNamespace(name='US500', custom=False),
                   SimpleNamespace(name='USOIL.cash', custom=False)]
        client = SimpleNamespace(mt5=SimpleNamespace(symbols_get=lambda: symbols))
        cfg = {'mt5': {'symbol_map': {'WTI': 'USOIL.cash'}},
               'other_instruments': [{'symbol': s, 'group': 'CFD'} for s in ['XAUUSD', 'SPX500', 'WTI']]}
        found, missing = discover_cfds(client, cfg)
        self.assertEqual(found, {'SPX500': 'US500', 'WTI': 'USOIL.cash'})
        self.assertEqual(set(missing), {'XAUUSD'})

    def test_closed_bars_only_and_pair_failure_isolation(self):
        now = pd.Timestamp.now(tz='UTC')
        boundary = now.floor('15min')
        frame = pd.DataFrame({'open': [1.] * 4, 'high': [2.] * 4,
                              'low': [.5] * 4, 'close': [1.5] * 4},
                             index=pd.date_range(boundary-pd.Timedelta(minutes=45), periods=4, freq='15min'))
        tick = SimpleNamespace(bid=1., ask=1.1, time=int(now.timestamp()), time_msc=int(now.timestamp()*1000))
        def rates(symbol, tf, count):
            if symbol == 'GBPUSD':
                raise RuntimeError('missing history')
            return frame
        client = SimpleNamespace(mt5=SimpleNamespace(terminal_info=lambda: SimpleNamespace(connected=True),
                                                     symbol_info_tick=lambda symbol: tick),
                                 mt5_symbol=lambda symbol: symbol, rates=rates,
                                 ts=lambda value: pd.Timestamp(value, unit='s', tz='UTC'))
        cfg = {'fx': {'majors': ['EURUSD', 'GBPUSD'], 'crosses': []},
               'fx_live': {'timeframe': 'M15', 'history_bars': 3, 'min_completed_bars': 3,
                           'refresh_seconds': 60, 'max_quote_age_seconds': 300, 'output_dir': 'feed'}}
        with TemporaryDirectory() as directory:
            result = capture(client, cfg, Path(directory))
            self.assertEqual(result['ready'], 1)
            self.assertEqual(result['pairs'][1]['status'], 'ERROR')
            saved = pd.read_csv(Path(directory)/'feed/EURUSD_M15.csv')
            self.assertEqual(len(saved), 3)
            self.assertTrue((pd.to_datetime(saved.available_at, utc=True) <= now).all())
            client.mt5.terminal_info = lambda: SimpleNamespace(connected=False)
            result = capture(client, cfg, Path(directory))
            self.assertEqual(result['ready'], 0)
            persisted = json.loads((Path(directory)/'feed/status.json').read_text())
            self.assertTrue(all(row['status'] == 'ERROR' for row in persisted['pairs']))


if __name__ == '__main__':
    unittest.main()

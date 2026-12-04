import unittest
from astro_trade.orderflow import OrderFlowError, build_snapshot, trade


class FootprintTests(unittest.TestCase):
    def setUp(self):
        self.trades = [trade(1704067200000, '100', '2', 'buy'),
                       trade(1704067201000, '101', '1', 'sell'),
                       trade(1704067202000, '102', '3', 'buy'),
                       trade(1704067203000, '99', '1', 'sell')]

    def test_time_bar_ohlc_counts_quote_and_profile(self):
        d = build_snapshot(self.trades, '1', 180)
        b = d['bars'][0]
        self.assertEqual((b['open'], b['high'], b['low'], b['close']), (100,102,99,99))
        self.assertEqual((b['trade_size']['count'], b['volume'], b['delta']), (4,7,3))
        levels = {x['price']:x for x in b['levels']}
        self.assertEqual(levels[100]['buy_quote'], 200)
        self.assertEqual(levels[101]['sell_quote'], 101)
        self.assertEqual(b['bar_profile']['poc'], 102)
        self.assertIsNone(b['complete'])

    def test_volume_bars_use_whole_records_no_double_count(self):
        d = build_snapshot(self.trades, '1', bar_type='volume', bar_threshold='3')
        self.assertEqual([b['volume'] for b in d['bars']], [3,3,1])
        self.assertEqual([b['complete'] for b in d['bars']], [True,True,False])
        self.assertEqual(sum(b['trade_size']['count'] for b in d['bars']), 4)
        self.assertEqual([b['cvd'] for b in d['bars']], [1,4,3])

    def test_range_bars_close_on_observed_range(self):
        d = build_snapshot(self.trades, '1', bar_type='range', bar_threshold='2')
        self.assertEqual([b['trade_size']['count'] for b in d['bars']], [3,1])
        self.assertTrue(d['bars'][0]['complete'])
        self.assertFalse(d['bars'][1]['complete'])
        self.assertEqual(d['bars'][1]['open'], 99)

    def test_overshoot_and_same_timestamp_starts(self):
        records = [trade(1704067200000, '100', '10', 'buy'), trade(1704067200000, '101', '9', 'sell')]
        d = build_snapshot(records, '1', bar_type='volume', bar_threshold='2')
        self.assertEqual(len(d['bars']), 2)
        self.assertEqual([b['volume'] for b in d['bars']], [10,9])
        self.assertTrue(all(b['complete'] for b in d['bars']))
        self.assertEqual(d['bars'][0]['start'], d['bars'][1]['start'])

    def test_bad_options_and_empty(self):
        for kw in ({'bar_type':'other'}, {'bar_threshold':'0'}, {'interval_seconds':15}):
            with self.assertRaises(OrderFlowError): build_snapshot([], '1', **kw)
        self.assertEqual(build_snapshot([], '1', bar_type='range')['bars'], [])


if __name__ == '__main__': unittest.main()

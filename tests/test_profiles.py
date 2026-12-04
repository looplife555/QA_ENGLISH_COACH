import unittest
from decimal import Decimal

from astro_trade.orderflow import OrderFlowError, build_snapshot, trade
from astro_trade.profiles import value_area


class SessionProfileTests(unittest.TestCase):
    def test_contiguous_value_area_and_poc_ties(self):
        area = value_area({100: 1, 101: 2, 102: 2, 103: 1})
        self.assertEqual(area, {'poc': 101, 'low': 100, 'high': 102, 'included': 5})
        gap = value_area({100: Decimal('7'), 102: Decimal('3')})
        self.assertEqual(gap['poc'], 100)
        self.assertEqual(gap['low'], 100)
        self.assertEqual(gap['high'], 100)
        self.assertIsNone(value_area({}))

    def test_range_fill_period_counts_and_session_volume(self):
        records = [trade('2024-01-01T00:00:00Z', '100', '1', 'buy'),
                   trade('2024-01-01T00:05:00Z', '102', '1', 'buy'),
                   trade('2024-01-01T00:35:00Z', '101', '1', 'sell'),
                   trade('2024-01-01T00:36:00Z', '103', '1', 'buy')]
        result = build_snapshot(records, '1', session_hour=18, tpo_minutes=30)
        p = result['session_profiles']['sessions'][0]
        self.assertEqual(p['start'], 1704045600000)  # Dec 31, 18:00 UTC
        self.assertEqual(p['observed_periods'], 2)
        self.assertEqual(p['expected_periods'], 48)
        self.assertEqual(p['total_tpo'], 6)
        self.assertEqual(p['tpo'], {'poc':101.0, 'value_area_low':100.0, 'value_area_high_exclusive':103.0})
        self.assertEqual([x['tpo'] for x in p['levels']], [1,2,2,1])
        self.assertEqual(p['total_volume'], 4)
        self.assertEqual(p['volume']['poc'], 101)
        self.assertEqual(result['composite_volume'], {'available':True, 'poc':101.0,
                         'value_area_low':100.0, 'value_area_high_exclusive':103.0})

    def test_missing_periods_not_fabricated_and_session_boundary(self):
        records = [trade('2024-01-01T17:59:59Z', '1', '2', 'buy'),
                   trade('2024-01-01T18:00:00Z', '2', '3', 'sell')]
        data = build_snapshot(records, '1', session_hour=18, tpo_minutes=60)['session_profiles']
        self.assertEqual(len(data['sessions']), 2)
        self.assertEqual([s['observed_periods'] for s in data['sessions']], [1,1])
        self.assertEqual([s['expected_periods'] for s in data['sessions']], [24,24])

    def test_latest_sessions_are_bounded_and_filters_apply(self):
        records = [trade(1704067200000 + i * 86400000, '100', '1', 'buy') for i in range(31)]
        data = build_snapshot(records, '1')['session_profiles']
        self.assertEqual(len(data['sessions']), 30)
        self.assertEqual(data['omitted_older_sessions'], 1)
        self.assertEqual(data['sessions'][0]['start'], 1704067200000 + 30 * 86400000)
        selected = build_snapshot(records, '1', side='sell')
        self.assertEqual(selected['session_profiles']['sessions'], [])
        self.assertTrue(selected['composite_volume']['available'])
        self.assertIsNone(selected['composite_volume']['poc'])

    def test_limit_and_input_validation(self):
        records = [trade('2024-01-01T00:00:00Z', '1', '1', 'buy'),
                   trade('2024-01-01T00:01:00Z', '2002', '1', 'sell')]
        result = build_snapshot(records, '1')
        session = result['session_profiles']['sessions'][0]
        self.assertFalse(result['composite_volume']['available'])
        self.assertFalse(session['available'])
        self.assertIn('larger price bucket', session['reason'])
        for kwargs in ({'session_hour':24}, {'session_hour':-1}, {'tpo_minutes':5}):
            with self.assertRaises(OrderFlowError):
                build_snapshot([], '1', **kwargs)


if __name__ == '__main__':
    unittest.main()

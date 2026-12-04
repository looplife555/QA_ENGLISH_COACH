import asyncio
import io
import json
import http.cookiejar
import unittest
from urllib.request import HTTPCookieProcessor, Request, build_opener
from unittest.mock import patch

from starlette.datastructures import UploadFile
from astro_trade.app import app, api_orderflow_binance, api_orderflow_csv
from desktop_astro_trade import LocalServer
from astro_trade.orderflow import (OrderFlowError, binance_trades, build_snapshot,
                                   fetch_binance_snapshot, parse_csv, trade)


class OrderFlowTests(unittest.TestCase):
    def setUp(self):
        self.trades = [trade('2024-01-01T00:01:01Z', '101', '2', 'buy'),
                       trade('2024-01-01T00:00:01Z', '100.5', '1', 'sell'),
                       trade('2024-01-01T00:00:02Z', '100.2', '3', 'buy')]

    def test_profile_footprint_delta_and_vwap(self):
        result = build_snapshot(self.trades, '1', 60)
        self.assertEqual(result['trade_count'], 3)
        self.assertEqual(result['volume'], 6)
        self.assertEqual(result['delta'], 4)
        self.assertAlmostEqual(result['vwap'], (101*2 + 100.5 + 100.2*3)/6)
        self.assertEqual(result['poc'], 100)
        self.assertEqual(result['profile'][1]['buy'], 3)
        self.assertEqual(result['profile'][1]['sell'], 1)
        self.assertEqual([b['cvd'] for b in result['bars']], [2, 4])
        self.assertEqual(result['tape'][0]['price'], 101)

    def test_filters_apply_to_trade_derived_statistics(self):
        result = build_snapshot(self.trades, '1', 60, '2', '2', 'buy')
        self.assertEqual(result['input_count'], 3)
        self.assertEqual(result['trade_count'], 1)
        self.assertEqual(result['volume'], 2)
        self.assertEqual(result['vwap'], 101)
        self.assertEqual(build_snapshot(self.trades, '1', 60, '100')['vwap'], None)
        with self.assertRaises(OrderFlowError):
            build_snapshot(self.trades, '1', 60, '3', '2')
        for bad in ('0', '-1', 'NaN', 'Infinity'):
            with self.assertRaises(OrderFlowError):
                build_snapshot(self.trades, bad)

    def test_advanced_trade_studies_and_diagonal_stacks(self):
        trades = [trade(1704067200000, '99', '1', 'sell'),
                  trade(1704067200001, '100', '1', 'sell'),
                  trade(1704067200002, '100', '4', 'buy'),
                  trade(1704067200003, '101', '1', 'sell'),
                  trade(1704067200004, '101', '4', 'buy'),
                  trade(1704067200005, '102', '4', 'buy')]
        result = build_snapshot(trades, '1', marker_size='4')
        bar = result['bars'][0]
        self.assertEqual(bar['delta_bar'], {'open': 0.0, 'high': 9.0, 'low': -2.0, 'close': 9.0})
        self.assertEqual(bar['trade_size']['count'], 6)
        self.assertEqual(bar['trade_size']['max'], 4)
        self.assertEqual(result['marker_count'], 3)
        self.assertEqual(bar['stacks'], [{'side':'buy', 'low':100.0, 'high':102.0, 'levels':3}])
        levels = {row['price']: row for row in bar['levels']}
        self.assertTrue(levels[100]['buy_stacked'])
        self.assertEqual(levels[100]['buy_ratio'], 4.0)
        self.assertIsNone(levels[99]['buy_ratio'])
        self.assertFalse(levels[99]['buy_imbalance'])
        self.assertLess(result['vwap_bands']['lower_1'], result['vwap'])
        self.assertGreater(result['vwap_bands']['upper_1'], result['vwap'])
        only_buys = build_snapshot(trades, '1', side='buy', marker_size='4')
        self.assertFalse(any(row['buy_imbalance'] for row in only_buys['bars'][0]['levels']))
        self.assertEqual(only_buys['bars'][0]['stacks'], [])
        for kwargs in ({'imbalance_ratio':'0.5'}, {'stack_length':1}, {'marker_size':'0'}):
            with self.assertRaises(OrderFlowError):
                build_snapshot(trades, '1', **kwargs)

    def test_stacks_break_on_missing_levels_and_sell_side(self):
        trades = [trade(1704067200000+i, str(p), str(q), side) for i,(p,q,side) in enumerate([
            (100,4,'sell'),(101,1,'buy'),(101,4,'sell'),(102,1,'buy'),
            (102,4,'sell'),(103,1,'buy'),(105,4,'sell'),(106,1,'buy')])]
        result = build_snapshot(trades, '1')
        self.assertEqual(result['bars'][0]['stacks'], [{'side':'sell', 'low':100., 'high':102., 'levels':3}])
        self.assertFalse(next(x for x in result['bars'][0]['levels'] if x['price'] == 105)['sell_stacked'])

    def test_time_window_and_observed_price_tpo(self):
        result = build_snapshot(self.trades, '1', 60, start='2024-01-01T00:00:00Z',
                                end='2024-01-01T00:01:00Z')
        self.assertEqual(result['trade_count'], 2)
        self.assertEqual(result['tpo_observed'], [{'price': 100, 'periods': 1}])
        both = build_snapshot(self.trades, '2', 60)
        self.assertEqual(both['tpo_observed'], [{'price': 100, 'periods': 2}])
        with self.assertRaises(OrderFlowError):
            build_snapshot(self.trades, '1', 60, start='2024-01-02T00:00:00Z', end='2024-01-01T00:00:00Z')

    def test_csv_validation_and_timezones(self):
        csv = b'timestamp,price,quantity,side\n2024-01-01T05:30:00+05:30,100,2,buy\n1704067201000,99,3,sell\n'
        parsed = parse_csv(csv)
        self.assertEqual(parsed[0]['timestamp'], 1704067200000)
        for invalid in [b'price,quantity,side\n1,1,buy', b'timestamp,price,quantity,side\n2024-01-01T00:00:00,1,1,buy',
                        b'timestamp,price,quantity,side\n1704067200000,1,1,unknown']:
            with self.assertRaises(OrderFlowError):
                parse_csv(invalid)

    def test_binance_maker_flag_is_opposite_aggressor(self):
        rows = [{'T':1704067200000,'p':'100','q':'1','m':True},
                {'T':1704067201000,'p':'101','q':'2','m':False}]
        parsed = binance_trades(rows)
        self.assertEqual([t['side'] for t in parsed], ['sell', 'buy'])
        with self.assertRaises(OrderFlowError):
            binance_trades([{'T':1, 'p':'1', 'q':'1', 'm':'false'}])

    @patch('astro_trade.orderflow.urlopen')
    def test_binance_requests_are_fixed_host_and_book_is_distinct(self, urlopen):
        class Response:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, n): return json.dumps(self.payload).encode()
        urlopen.side_effect = [Response([{'T':1704067200000,'p':'100','q':'2','m':False}]),
                               Response({'bids':[['99','3']], 'asks':[['101','4']], 'lastUpdateId':5})]
        symbol, trades, book = fetch_binance_snapshot('btcusdt')
        self.assertEqual(symbol, 'BTCUSDT')
        self.assertEqual(trades[0]['side'], 'buy')
        self.assertEqual(book['bids'], [[99., 3.]])
        self.assertIn('data-api.binance.vision/api/v3/aggTrades?', urlopen.call_args_list[0].args[0].full_url)
        with self.assertRaises(OrderFlowError):
            fetch_binance_snapshot('BTCUSDT&other=1')

    @patch('astro_trade.app.fetch_binance_snapshot')
    def test_api_source_provenance_and_failures(self, fetch):
        fetch.return_value = ('BTCUSDT', self.trades, {'bids': [], 'asks': [], 'last_update_id': 3})
        result = api_orderflow_binance('BTCUSDT', '1', 60, '0', '', 'all')
        self.assertIn('aggregate trades', result['source'])
        self.assertIn('not streaming', result['notice'])
        self.assertEqual(result['trade_count'], 3)
        fetch.side_effect = OrderFlowError('unavailable')
        self.assertEqual(api_orderflow_binance('BTCUSDT', '1', 60, '0', '', 'all').status_code, 502)
        self.assertEqual(api_orderflow_binance('BTCUSDT', '0', 60, '0', '', 'all').status_code, 400)

    def test_csv_http_round_trip(self):
        server = LocalServer(app)
        server.start()
        try:
            client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            client.open(server.url).close()
            body = (b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="trades.csv"\r\n'
                    b'Content-Type: text/csv\r\n\r\ntimestamp,price,quantity,side\n'
                    b'1704067200000,100,2,buy\n\r\n--test-boundary--\r\n')
            request = Request(f'http://127.0.0.1:{server.port}/api/orderflow/csv?price_step=1&session_hour=18&tpo_minutes=60&bar_type=volume&bar_threshold=2',
                              data=body, headers={'Content-Type':'multipart/form-data; boundary=test-boundary'})
            with client.open(request) as response:
                data = json.load(response)
            self.assertEqual(data['bars'][0]['levels'][0]['buy'], 2)
            self.assertEqual(data['session_profiles']['session_start_hour_utc'], 18)
            self.assertEqual(data['session_profiles']['tpo_minutes'], 60)
            self.assertEqual(data['bar_type'], 'volume')
            self.assertTrue(data['bars'][0]['complete'])
            self.assertIsNone(data['book'])
        finally:
            server.close()

    def test_csv_endpoint_does_not_invent_book(self):
        data = b'timestamp,price,quantity,side\n1704067200000,100,2,buy\n'
        upload = UploadFile(file=io.BytesIO(data), filename='trades.csv')
        result = asyncio.run(api_orderflow_csv(upload, '1', 60, '0', '', 'all'))
        self.assertIsNone(result['book'])
        self.assertEqual(result['volume'], 2)
        self.assertTrue(upload.file.closed)


if __name__ == '__main__':
    unittest.main()

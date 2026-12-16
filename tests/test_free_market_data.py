import json
import os
import unittest
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, build_opener
from unittest.mock import patch
from urllib.error import URLError

from astro_trade.app import app, api_alpha_daily, api_orderflow_coinbase
from desktop_astro_trade import LocalServer
from astro_trade.free_market_data import MarketDataError, fetch_alpha_daily, parse_alpha_daily
from astro_trade.orderflow import OrderFlowError, coinbase_trades, fetch_coinbase_snapshot


class Response:
    def __init__(self, payload): self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, n): return json.dumps(self.payload).encode()


def daily(open='10', high='12', low='9', close='11', volume='123'):
    return {'1. open': open, '2. high': high, '3. low': low, '4. close': close, '5. volume': volume}


class FreeMarketDataTests(unittest.TestCase):
    def test_coinbase_trade_maker_side_and_same_millisecond_order(self):
        rows = [{'time':'2024-01-01T00:00:00.000900Z', 'price':'101', 'size':'2', 'side':'sell'},
                {'time':'2024-01-01T00:00:00.000100Z', 'price':'100', 'size':'1', 'side':'buy'}]
        result = coinbase_trades(rows)
        self.assertEqual([t['side'] for t in result], ['sell','buy'])
        self.assertEqual([float(t['price']) for t in result], [100.,101.])
        self.assertEqual(result[0]['timestamp'], result[1]['timestamp'])
        with self.assertRaises(OrderFlowError):
            coinbase_trades([{'time':'2024-01-01T00:00:00Z', 'price':'1','size':'1','side':'other'}])

    @patch('astro_trade.orderflow.urlopen')
    def test_coinbase_fixed_host_l2_book_normalization_and_validation(self, request):
        request.side_effect = [Response([{'time':'2024-01-01T00:00:00Z','price':'100','size':'2','side':'sell'}]),
                               Response({'bids':[['98','1',4],['99','3',5]], 'asks':[['102','2',1],['101','4',2]],
                                         'sequence':42, 'auction_mode':True})]
        symbol, trades, book = fetch_coinbase_snapshot('btc-usd')
        self.assertEqual(symbol, 'BTC-USD')
        self.assertEqual(trades[0]['side'], 'buy')
        self.assertEqual(book['bids'], [[99.,3.],[98.,1.]])
        self.assertEqual(book['asks'], [[101.,4.],[102.,2.]])
        self.assertTrue(book['auction_mode'])
        self.assertEqual(request.call_args_list[1].args[0].full_url, 'https://api.exchange.coinbase.com/products/BTC-USD/book?level=2')
        with self.assertRaises(OrderFlowError):
            fetch_coinbase_snapshot('BTC-USD/../../x')
        self.assertEqual(request.call_count, 2)

    @patch('astro_trade.app.fetch_coinbase_snapshot')
    def test_coinbase_endpoint_no_fallback_and_provenance(self, fetch):
        fetch.return_value = ('BTC-USD', coinbase_trades([{'time':'2024-01-01T00:00:00Z','price':'100','size':'2','side':'sell'}]),
                              {'bids':[], 'asks':[], 'last_update_id':1, 'auction_mode':False})
        result = api_orderflow_coinbase('BTC-USD','1')
        self.assertIn('Coinbase', result['source'])
        self.assertEqual(result['trade_count'], 1)
        self.assertEqual(result['bars'][0]['levels'][0]['buy'], 2)
        self.assertEqual(api_orderflow_coinbase('bad/path','1').status_code, 400)
        fetch.side_effect = OrderFlowError('unavailable')
        self.assertEqual(api_orderflow_coinbase('BTC-USD','1').status_code, 502)

    def test_daily_parsing_sorts_and_rejects_nonfinite_or_broken_prices(self):
        result = parse_alpha_daily({'Time Series (Daily)': {'2024-02-02':daily(), '2024-02-01':daily('9','10','8','9','0')}})
        self.assertEqual([b['date'] for b in result], ['2024-02-01','2024-02-02'])
        for row in (daily(close='NaN'), daily(high='8'), daily(volume='-1')):
            with self.assertRaises(MarketDataError):
                parse_alpha_daily({'Time Series (Daily)':{'2024-02-01':row}})
        with self.assertRaises(MarketDataError) as e:
            parse_alpha_daily({'Information':'some internal provider message'})
        self.assertEqual(e.exception.status, 429)
        self.assertNotIn('internal provider message', str(e.exception))

    @patch('astro_trade.free_market_data.urlopen')
    def test_daily_fetch_key_is_not_exposed_and_invalid_symbols_do_not_request(self, request):
        request.return_value = Response({'Time Series (Daily)': {'2024-02-01':daily()}})
        with patch.dict(os.environ, {'ALPHAVANTAGE_API_KEY':'testsecret'}, clear=False):
            symbol, bars = fetch_alpha_daily('ibm')
            self.assertEqual(symbol, 'IBM')
            self.assertEqual(len(bars), 1)
            self.assertIn('apikey=testsecret', request.call_args.args[0].full_url)
            with self.assertRaises(MarketDataError):
                fetch_alpha_daily('IBM&function=anything')
            self.assertEqual(request.call_count, 1)
            request.side_effect = URLError('https://example.invalid/?apikey=testsecret')
            with self.assertRaises(MarketDataError) as e:
                fetch_alpha_daily('IBM')
            self.assertNotIn('testsecret', str(e.exception))

    @patch('astro_trade.app.fetch_coinbase_snapshot')
    @patch('astro_trade.app.fetch_alpha_daily')
    def test_both_routes_over_real_http(self, alpha, coinbase):
        alpha.return_value = ('IBM', parse_alpha_daily({'Time Series (Daily)': {'2024-02-01':daily()}}))
        coinbase.return_value = ('BTC-USD', coinbase_trades([{'time':'2024-01-01T00:00:00Z','price':'100','size':'2','side':'sell'}]),
                                 {'bids':[], 'asks':[], 'last_update_id':1, 'auction_mode':False})
        server = LocalServer(app)
        server.start()
        try:
            client = build_opener(HTTPCookieProcessor(CookieJar()))
            client.open(server.url).close()
            base = f'http://127.0.0.1:{server.port}'
            with client.open(base + '/api/market/alpha-daily?symbol=IBM') as response:
                self.assertEqual(json.load(response)['bars'][0]['close'], 11)
            with client.open(base + '/api/orderflow/coinbase?symbol=BTC-USD&price_step=1') as response:
                self.assertEqual(json.load(response)['trade_count'], 1)
        finally:
            server.close()

    @patch('astro_trade.app.fetch_alpha_daily')
    def test_daily_endpoint_labels_limits_and_redacts_key(self, fetch):
        fetch.return_value = ('IBM', parse_alpha_daily({'Time Series (Daily)': {'2024-02-01':daily()}}))
        result = api_alpha_daily('IBM')
        self.assertIn('Alpha Vantage', result['source'])
        self.assertIn('No ticks', result['notice'])
        self.assertNotIn('apikey', json.dumps(result))
        fetch.side_effect = MarketDataError('quota',429)
        self.assertEqual(api_alpha_daily('IBM').status_code, 429)


if __name__ == '__main__':
    unittest.main()

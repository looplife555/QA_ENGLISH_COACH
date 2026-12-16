"""Tests for GEX modes, order flow around key levels and whale alerts."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from astro_trade import gex_flow as gf


NOW_MS = int(datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)
              .timestamp() * 1000)


def inst(name, spot=96_500.0, iv=0.55, oi=10.0, volume=4.0, mark=0.01):
    info = gf.parse_instrument(name)
    return {**info, 'spot': spot, 'iv': iv, 'oi': oi, 'volume': volume,
            'mark': mark}


def sample_instruments():
    """A small chain: today (0DTE) + 30d, calls and puts around spot."""
    today = '06DEC26'      # 08:00 UTC, two hours after NOW_MS
    later = '05JAN27'
    return [
        inst(f'BTC-{today}-95000-C', oi=30.0, volume=9.0),
        inst(f'BTC-{today}-95000-P', oi=12.0, volume=3.0),
        inst(f'BTC-{today}-96500-C', oi=50.0, volume=20.0),
        inst(f'BTC-{today}-96500-P', oi=40.0, volume=15.0),
        inst(f'BTC-{today}-100000-C', oi=80.0, volume=6.0),
        inst(f'BTC-{today}-92500-P', oi=70.0, volume=5.0),
        inst(f'BTC-{later}-96500-C', oi=200.0, volume=8.0),
        inst(f'BTC-{later}-96500-P', oi=150.0, volume=7.0),
        inst(f'BTC-{later}-110000-C', oi=400.0, volume=2.0),
    ]


class InstrumentParseTest(unittest.TestCase):
    def test_parse_call(self):
        info = gf.parse_instrument('BTC-27DEC24-100000-C')
        self.assertEqual(info['currency'], 'BTC')
        self.assertEqual(info['strike'], 100000.0)
        self.assertEqual(info['right'], 'call')
        self.assertEqual(info['expiry'], '2024-12-27')

    def test_parse_put_single_digit_day(self):
        info = gf.parse_instrument('ETH-6JAN25-3000-P')
        self.assertEqual(info['expiry'], '2025-01-06')
        self.assertEqual(info['right'], 'put')

    def test_parse_rejects_garbage(self):
        for bad in ('', 'BTC', 'BTC-27XXX24-100000-C',
                    'BTC-31FEB24-100000-C', 'not-an-instrument'):
            with self.assertRaises(gf.GexError):
                gf.parse_instrument(bad)


class GammaTest(unittest.TestCase):
    def test_atm_beats_far_otm(self):
        atm = gf.gamma_bs(96_500, 96_500, 30 / 365, 0.55)
        otm = gf.gamma_bs(96_500, 130_000, 30 / 365, 0.55)
        self.assertGreater(atm, 0)
        self.assertGreater(atm, otm)

    def test_tiny_t_is_floored_not_infinite(self):
        value = gf.gamma_bs(96_500, 96_500, 0.0, 0.55)
        self.assertGreater(value, 0)
        self.assertLess(value, 1e6)


class BuildGexTest(unittest.TestCase):
    def test_0dte_filters_long_expiries(self):
        instruments = sample_instruments()
        payload = gf.build_gex('0dte', instruments, NOW_MS)
        # only the 10DEC26 instruments survive (6 of 9)
        self.assertEqual(payload['instruments'], 6)
        self.assertTrue(all(e['expiry'] == '2026-12-06'
                            for e in payload['expiries']))

    def test_synthetic_uses_volume_weight(self):
        instruments = sample_instruments()
        oi_based = gf.build_gex('static', instruments, NOW_MS)
        vol_based = gf.build_gex('synthetic', instruments, NOW_MS)
        # same strikes, different weights -> both computed, same coverage
        self.assertEqual([l['strike'] for l in oi_based['levels']],
                         [l['strike'] for l in vol_based['levels']])
        self.assertEqual(vol_based['instruments'], len(instruments))
        # the far-dated call has huge OI (400) but tiny volume (2): its
        # strike-level weight must differ between modes
        oi_weights = {l['strike']: l['weight'] for l in oi_based['levels']}
        vol_weights = {l['strike']: l['weight'] for l in vol_based['levels']}
        self.assertNotEqual(oi_weights, vol_weights)

    def test_signs_and_walls(self):
        payload = gf.build_gex('static', sample_instruments(), NOW_MS)
        self.assertIn('net_gex', payload)
        self.assertIsNotNone(payload['call_wall'])
        self.assertIsNotNone(payload['put_wall'])
        # put-heavy strikes carry negative gex, call-heavy positive
        by_strike = {l['strike']: l for l in payload['levels']}
        self.assertGreater(by_strike[110000.0]['gex'], 0)   # pure call
        self.assertLess(by_strike[92500.0]['gex'], 0)       # pure put
        # cumulative column matches running sum
        running = 0.0
        for level in payload['levels']:
            running += level['gex']
            self.assertAlmostEqual(level['cum_gex'], running, places=1)
        # levels sorted by strike
        strikes = [l['strike'] for l in payload['levels']]
        self.assertEqual(strikes, sorted(strikes))

    def test_no_usable_instruments_raises(self):
        with self.assertRaises(gf.GexError):
            gf.build_gex('0dte', [], NOW_MS)
        with self.assertRaises(gf.GexError):
            gf.build_gex('0dte', [inst('BTC-06DEC26-96500-C',
                                       oi=0, volume=0)], NOW_MS)

    def test_mode_validation(self):
        with self.assertRaises(gf.GexError):
            gf.build_gex('nonsense', sample_instruments(), NOW_MS)


class WhalesTest(unittest.TestCase):
    def _rows(self):
        return [
            {'trade_id': 'big', 'instrument_name': 'BTC-06DEC26-96500-C',
             'amount': 5.0, 'price': 0.02, 'index_price': 96_500.0,
             'iv': 55.0, 'side': 'buy', 'timestamp': NOW_MS - 60_000},
            {'trade_id': 'small', 'instrument_name': 'BTC-06DEC26-96500-P',
             'amount': 0.5, 'price': 0.02, 'index_price': 96_500.0,
             'iv': 55.0, 'side': 'sell', 'timestamp': NOW_MS - 30_000},
            {'trade_id': 'huge', 'instrument_name': 'BTC-05JAN27-110000-C',
             'amount': 20.0, 'price': 0.01, 'index_price': 96_500.0,
             'iv': 60.0, 'side': 'sell', 'timestamp': NOW_MS - 5_000},
        ]

    def test_threshold_filter_and_fields(self):
        with mock.patch.object(gf, '_fetch_trade_rows',
                               return_value=self._rows()):
            with mock.patch.dict(os.environ, {'ASTRO_GEX_WHALE_USD': '250000'}):
                payload = gf.whales('BTC')
        ids = [w['id'] for w in payload['whales']]
        self.assertEqual(ids, ['huge', 'big'])          # small filtered, desc
        big = payload['whales'][1]
        self.assertEqual(big['notional_usd'], 5.0 * 96_500.0)
        self.assertEqual(big['right'], 'call')
        self.assertEqual(big['side'], 'buy')
        self.assertEqual(payload['threshold_usd'], 250_000.0)

    def test_sorting_and_limit(self):
        with mock.patch.object(gf, '_fetch_trade_rows',
                               return_value=self._rows()):
            payload = gf.whales('BTC', limit=1)
        self.assertEqual(len(payload['whales']), 1)
        self.assertEqual(payload['whales'][0]['id'], 'huge')

    def test_symbol_validation(self):
        with self.assertRaises(gf.GexError):
            gf.whales('DOGE')


class FlowTest(unittest.TestCase):
    def test_band_balking_and_delta(self):
        gex_payload = {
            'spot': 96_500.0,
            'call_wall': 100_000.0,
            'put_wall': 92_500.0,
            'flip': None,
            'net_gex': 1.0,
            'levels': [
                {'strike': 100_000.0, 'gex': 500.0, 'weight': 10,
                 'cum_gex': 500.0, 'calls': 2, 'puts': 0},
                {'strike': 92_500.0, 'gex': -400.0, 'weight': 8,
                 'cum_gex': 100.0, 'calls': 0, 'puts': 2},
            ],
            'expiries': [], 'instruments': 4,
        }
        trades = [
            {'timestamp': NOW_MS, 'price': 100_050.0, 'quantity': 1.5,
             'side': 'buy'},        # inside 100k band (0.15% = 150)
            {'timestamp': NOW_MS, 'price': 99_900.0, 'quantity': 0.5,
             'side': 'sell'},       # inside band
            {'timestamp': NOW_MS, 'price': 98_000.0, 'quantity': 9.0,
             'side': 'buy'},        # outside every band
            {'timestamp': NOW_MS, 'price': 92_500.0, 'quantity': 2.0,
             'side': 'sell'},       # put wall touch
        ]
        with mock.patch.object(gf, 'gex', return_value=gex_payload):
            with mock.patch.object(gf, '_binance_trades',
                                   return_value=trades):
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop('ASTRO_GEX_MOCK', None)
                    payload = gf.flow_around('BTC', '0dte', band_pct=0.15)
        self.assertEqual(payload['source'], 'binance')
        by_strike = {l['strike']: l for l in payload['levels']}
        wall = by_strike[100_000.0]
        self.assertEqual(wall['count'], 2)
        self.assertAlmostEqual(wall['delta_qty'], 1.0, places=6)
        self.assertAlmostEqual(wall['imbalance'], 3.0, places=6)
        put = by_strike[92_500.0]
        self.assertEqual(put['count'], 1)
        self.assertEqual(put['delta_qty'], -2.0)

    def test_band_validation(self):
        with self.assertRaises(gf.GexError):
            gf.flow_around('BTC', '0dte', band_pct=99)
        with self.assertRaises(gf.GexError):
            gf.flow_around('DOGE', '0dte')


class MockModeTest(unittest.TestCase):
    def setUp(self):
        gf.reset_state()
        self._env = mock.patch.dict(
            os.environ, {'ASTRO_GEX_MOCK': '1'})
        self._env.start()
        self.addCleanup(self._env.stop)
        self.addCleanup(gf.reset_state)

    def test_status_reports_mock(self):
        status = gf.status()
        self.assertTrue(status['ok'])
        self.assertTrue(status['mock'])
        self.assertEqual(status['source'], 'mock')
        self.assertIn('Deribit', status['sources']['gex'])

    def test_gex_mock_modes_and_stable_strikes(self):
        for mode in ('0dte', 'synthetic', 'static'):
            first = gf.gex('BTC', mode)
            self.assertEqual(first['source'], 'mock')
            self.assertEqual(first['mode'], mode)
            self.assertGreater(first['spot'], 0)
            self.assertTrue(first['levels'])
            second = gf.gex('BTC', mode)
            self.assertEqual([l['strike'] for l in first['levels']],
                             [l['strike'] for l in second['levels']])

    def test_static_freezes_levels_for_the_day(self):
        first = gf.gex('BTC', 'static')
        second = gf.gex('BTC', 'static')
        self.assertEqual(first['frozen_at'], second['frozen_at'])
        self.assertEqual(first['levels'], second['levels'])

    def test_mock_whales_cross_threshold(self):
        payload = gf.whales('BTC')
        self.assertEqual(payload['source'], 'mock')
        self.assertTrue(payload['whales'])
        self.assertTrue(all(w['notional_usd'] >= payload['threshold_usd']
                            for w in payload['whales']))

    def test_mock_flow(self):
        payload = gf.flow_around('BTC', '0dte')
        self.assertEqual(payload['source'], 'mock')
        self.assertTrue(payload['levels'])
        self.assertTrue(any(l['count'] > 0 for l in payload['levels']))


class GexEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop_astro_trade import LocalServer
        from astro_trade.app import app
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ['ASTRO_CACHE_DIR'] = cls.tmp.name
        os.environ['ASTRO_GEX_MOCK'] = '1'
        gf.reset_state()
        cls.server = LocalServer(app)
        cls.server.start()
        from http.cookiejar import CookieJar
        from urllib.request import HTTPCookieProcessor, build_opener
        cls.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        cls.opener.open(cls.server.url, timeout=10).read()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()
        cls.tmp.cleanup()
        os.environ.pop('ASTRO_CACHE_DIR', None)
        os.environ.pop('ASTRO_GEX_MOCK', None)
        gf.reset_state()

    def _get(self, path):
        from urllib.error import HTTPError
        from urllib.request import Request
        request = Request(f'http://127.0.0.1:{self.server.port}{path}')
        try:
            with self.opener.open(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_status_endpoint(self):
        status, body = self._get('/api/gex/status')
        self.assertEqual(status, 200)
        self.assertTrue(body['ok'])
        self.assertTrue(body['mock'])
        self.assertIn('whale_threshold_usd', body)

    def test_gex_modes_endpoint(self):
        for mode in ('0dte', 'synthetic', 'static'):
            status, body = self._get(f'/api/gex?symbol=BTC&mode={mode}')
            self.assertEqual(status, 200, mode)
            self.assertEqual(body['mode'], mode)
            self.assertEqual(body['source'], 'mock')
            self.assertTrue(body['levels'])
            self.assertIn('call_wall', body)
            self.assertIn('put_wall', body)

    def test_gex_validation_errors(self):
        status, body = self._get('/api/gex?symbol=DOGE&mode=0dte')
        self.assertEqual(status, 400)
        self.assertIn('error', body)
        status, body = self._get('/api/gex?symbol=BTC&mode=nope')
        self.assertEqual(status, 400)

    def test_whales_endpoint(self):
        status, body = self._get('/api/gex/whales?currency=BTC')
        self.assertEqual(status, 200)
        self.assertIn('whales', body)
        self.assertIn('threshold_usd', body)
        if body['whales']:
            whale = body['whales'][0]
            for key in ('id', 'ts', 'side', 'notional_usd', 'strike',
                        'right', 'expiry', 'spot'):
                self.assertIn(key, whale)

    def test_flow_endpoint(self):
        status, body = self._get('/api/gex/flow?symbol=BTC&mode=0dte')
        self.assertEqual(status, 200)
        self.assertIn('levels', body)
        self.assertEqual(body['source'], 'mock')
        self.assertTrue(body['levels'])
        level = body['levels'][0]
        for key in ('strike', 'kind', 'gex', 'buy_qty', 'sell_qty',
                    'delta_qty', 'count'):
            self.assertIn(key, level)

    def test_flow_band_validation(self):
        status, body = self._get('/api/gex/flow?symbol=BTC&band_pct=99')
        self.assertEqual(status, 400)
        self.assertIn('error', body)


if __name__ == '__main__':
    unittest.main()

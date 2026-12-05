"""Tests for the US macro calendar, actuals providers and report-date signal."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from astro_trade import us_macro as um

PAST_NFP = '2026-11-06T13:30:00-05:00'      # jobs report: nfp, unemp, wage m/m
PAST_JOLTS = '2026-11-04T10:00:00-05:00'    # jolts (two-month lag)
PAST_CLAIMS = '2026-11-05T08:30:00-05:00'   # weekly claims (Thursday)
PAST_GDP = '2026-10-29T08:30:00-05:00'      # advance GDP q/q
PAST_RETAIL = '2026-11-17T08:30:00-05:00'   # retail sales m/m
PAST_PCE = '2026-11-27T08:30:00-05:00'      # core PCE m/m
PAST_CPI = '2026-11-12T08:30:00-05:00'      # CPI y/y
PAST_PPI = '2026-11-13T08:30:00-05:00'      # PPI y/y
PAST_HPI = '2026-11-24T09:00:00-05:00'      # house price index m/m
FUTURE_PMI = (datetime.now(timezone.utc) + timedelta(days=3)).strftime('%Y-%m-%dT10:00:00-05:00')


def ff_event(title, date_text, impact='High', forecast='', previous=''):
    return {'title': title, 'country': 'USD', 'date': date_text, 'impact': impact,
            'forecast': forecast, 'previous': previous}


def schedule_fixture():
    return [
        ff_event('Non-Farm Employment Change', PAST_NFP, 'High', '60K', '165K'),
        ff_event('Unemployment Rate', PAST_NFP, 'High', '4.2%', '4.2%'),
        ff_event('Average Hourly Earnings m/m', PAST_NFP, 'High', '0.3%', '0.4%'),
        ff_event('JOLTS Job Openings', PAST_JOLTS, 'Medium', '7.40M', '7.30M'),
        ff_event('Unemployment Claims', PAST_CLAIMS, 'Low', '215K', '218K'),
        ff_event('GDP q/q', PAST_GDP, 'High', '2.5%', '3.0%'),
        ff_event('Retail Sales m/m', PAST_RETAIL, 'High', '0.4%', '0.1%'),
        ff_event('Core PCE Price Index m/m', PAST_PCE, 'High', '0.2%', '0.2%'),
        ff_event('CPI y/y', PAST_CPI, 'High', '3.1%', '3.0%'),
        ff_event('PPI y/y', PAST_PPI, 'Medium', '4.5%', '4.4%'),
        ff_event('House Price Index m/m', PAST_HPI, 'Low', '0.2%', '0.3%'),
        ff_event('ISM Manufacturing PMI', FUTURE_PMI, 'Medium', '55.0', '55.5'),
        ff_event('ADP Non-Farm Employment Change', PAST_NFP, 'Low', '100K', '86K'),
        {'title': 'German Retail Sales m/m', 'country': 'EUR',
         'date': '2026-11-16T02:00:00-05:00', 'impact': 'Medium',
         'forecast': '1.0%', 'previous': '0.5%'},
        {'title': 'FOMC Member Bowman Speaks', 'country': 'USD',
         'date': '2026-11-18T10:00:00-05:00', 'impact': 'Low', 'forecast': '',
         'previous': ''},
    ]


def _months_back(year, month, back):
    index = year * 12 + (month - 1) - back
    return f'{index // 12:04d}-{index % 12 + 1:02d}'


def bls_fixture():
    # CPI index: yoy exactly (324.0 / 315.0 - 1) * 100 at the Oct-2026 ref.
    cpi = []
    for back in range(12, -1, -1):
        key = _months_back(2026, 10, back)
        value = 315.0 if back == 12 else 315.0 + (12 - back) * 0.75
        cpi.append([key, value])
    # PPI final demand index: yoy (157.5 / 150.0 - 1) * 100 = 5.0 at Oct-2026.
    ppi = []
    for back in range(12, -1, -1):
        key = _months_back(2026, 10, back)
        value = 150.0 if back == 12 else 150.0 + (12 - back) * 0.625
        ppi.append([key, value])
    # Payroll levels in thousands: Oct change = 159492 - 159400 = 92K.
    nfp = [[_months_back(2026, 10, back), level] for back, level in
           ((2, 159330.0), (1, 159400.0), (0, 159492.0))]
    # AHE level: Oct m/m = (38.20 / 38.10 - 1) * 100.
    wage = [[_months_back(2026, 10, back), value] for back, value in
            ((2, 38.00), (1, 38.10), (0, 38.20))]
    unemp = [[_months_back(2026, 10, back), value] for back, value in
             ((2, 4.2), (1, 4.2), (0, 4.1))]
    jolts = [[_months_back(2026, 9, back), value] for back, value in
             ((2, 7190.0), (1, 7525.0), (0, 7739.0))]
    return {
        'CUSR0000SA0': cpi,
        'WPSFD4': ppi,
        'CES0000000001': nfp,
        'CES0500000003': wage,
        'LNS14000000': unemp,
        'JTS000000000000000JOL': jolts,
    }


def fred_fixture(series_id):
    rows = {
        'A191RL1Q225SBEA': [('2025-10-01', '3.0'), ('2026-01-01', '1.8'),
                            ('2026-04-01', '2.1'), ('2026-07-01', '2.8')],
        'RSXFS': [('2026-09-01', '796.0'), ('2026-10-01', '800.0')],
        'PCEPI': [('2025-10-01', '100.0'), ('2026-10-01', '102.6')],
        'PCEPILFE': [('2026-09-01', '100.0'), ('2026-10-01', '100.3')],
        'ICSA': [('2026-10-24', '218000'), ('2026-10-31', '213000')],
        'FHFAUSPI': [('2026-09-01', '100.0'), ('2026-10-01', '100.4')],
    }
    return {'observations': [{'date': d, 'value': v} for d, v in rows.get(series_id, [])]}


def fake_http(url, method='GET', body=None, headers=None, timeout=15):
    if 'faireconomy.media' in url:
        if 'thisweek' in url:
            return schedule_fixture()
        return []
    if 'api.bls.gov' in url:
        return {'status': 'REQUEST_SUCCEEDED',
                'Results': {'series': [{'seriesID': key, 'data': [
                    {'year': k[:4], 'period': 'M' + k[5:],
                     'value': f'{value:g}'} for k, value in points]}
                    for key, points in bls_fixture().items()]}}
    if 'stlouisfed.org' in url:
        series_id = url.split('series_id=')[1].split('&')[0]
        return fred_fixture(series_id)
    raise AssertionError(f'unexpected url {url}')


class MacroModuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ['ASTRO_CACHE_DIR'] = self.tmp.name
        os.environ['FRED_API_KEY'] = 'test-key'
        os.environ.pop('US_MACRO_FF_URLS', None)
        self.addCleanup(os.environ.pop, 'ASTRO_CACHE_DIR', None)
        self.addCleanup(os.environ.pop, 'FRED_API_KEY', None)
        um.reset_state()
        um.HISTORY_DAYS = 100000
        patcher = mock.patch.object(um, '_http_json', side_effect=fake_http)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_parse_number_and_mapping(self):
        self.assertEqual(um.parse_number('7.44M'), 7440000.0)
        self.assertEqual(um.parse_number('92K'), 92000.0)
        self.assertEqual(um.parse_number('4.1%'), 4.1)
        self.assertEqual(um.parse_number('-0.3'), -0.3)
        self.assertIsNone(um.parse_number(''))
        self.assertEqual(um.map_event({'title': 'Non-Farm Employment Change'}),
                         ('nfp', 'level'))
        self.assertEqual(um.map_event({'title': 'Unemployment Claims'}),
                         ('claims', 'level'))
        self.assertIsNone(um.map_event({'title': 'CPI m/m'}))
        self.assertIsNone(um.map_event({'title': 'Crude Oil Inventories'}))

    def test_refresh_attaches_actuals_from_providers(self):
        result = um.refresh(force=True)
        by_key = {e['key']: e for e in result['events']}
        nfp = by_key[f"nfp|{datetime.fromisoformat(PAST_NFP).isoformat()}"]
        self.assertEqual(nfp['actual'], 92000.0)          # level change * 1000
        self.assertEqual(nfp['actual_source'], 'bls')
        self.assertGreater(nfp['surprise'], 0)
        self.assertEqual(nfp['verdict'], 'BUY')
        unemp = by_key[f"unemp|{datetime.fromisoformat(PAST_NFP).isoformat()}"]
        self.assertEqual(unemp['actual'], 4.1)
        self.assertLess(unemp['surprise'], 0)             # 4.1 vs 4.2 forecast
        self.assertEqual(unemp['contribution'] > 0, True)  # lower unemployment is bullish
        jolts = by_key[f"jolts|{datetime.fromisoformat(PAST_JOLTS).isoformat()}"]
        self.assertEqual(jolts['actual'], 7739000.0)       # Sep ref (two-month lag) * 1000
        claims = by_key[f"claims|{datetime.fromisoformat(PAST_CLAIMS).isoformat()}"]
        self.assertEqual(claims['actual'], 213000.0)
        self.assertEqual(claims['actual_source'], 'fred')
        gdp = by_key[f"gdp|{datetime.fromisoformat(PAST_GDP).isoformat()}"]
        self.assertAlmostEqual(gdp['actual'], 2.8)
        cpi = by_key[f"cpi|{datetime.fromisoformat(PAST_CPI).isoformat()}"]
        self.assertAlmostEqual(cpi['actual'], (324.0 / 315.0 - 1) * 100, places=6)
        ppi = by_key[f"ppi|{datetime.fromisoformat(PAST_PPI).isoformat()}"]
        self.assertAlmostEqual(ppi['actual'], 5.0, places=6)
        pce = by_key[f"pce|{datetime.fromisoformat(PAST_PCE).isoformat()}"]
        self.assertAlmostEqual(pce['actual'], 0.3, places=6)  # core m/m from PCEPILFE
        retail = by_key[f"retail|{datetime.fromisoformat(PAST_RETAIL).isoformat()}"]
        self.assertAlmostEqual(retail['actual'], (800.0 / 796.0 - 1) * 100, places=6)
        hpi = by_key[f"hpi|{datetime.fromisoformat(PAST_HPI).isoformat()}"]
        self.assertAlmostEqual(hpi['actual'], 0.4, places=6)
        wage = by_key[f"wage|{datetime.fromisoformat(PAST_NFP).isoformat()}"]
        self.assertAlmostEqual(wage['actual'], (38.20 / 38.10 - 1) * 100, places=6)
        # No free actuals source: stays pending and never fabricates.
        adp = by_key[f"adp|{datetime.fromisoformat(PAST_NFP).isoformat()}"]
        self.assertIsNone(adp['actual'])
        self.assertEqual(adp['verdict'], 'PENDING')
        # Future event must never receive an actual before release time.
        pmi = [e for e in result['events'] if e['indicator'] == 'pmi_mfg'][0]
        self.assertFalse(pmi['released'])
        self.assertIsNone(pmi['actual'])
        self.assertEqual(pmi['verdict'], 'PENDING')
        # Non-US events are filtered before mapping; unmapped US events are
        # kept out of scoring and reported separately.
        titles = {e['title'] for e in result['events']}
        self.assertNotIn('German Retail Sales m/m', titles)
        self.assertEqual(len(result['other_us_events']), 1)
        self.assertEqual(result['other_us_events'][0]['title'],
                         'FOMC Member Bowman Speaks')

    def test_signal_day_buy_and_sell(self):
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        signal = um.day_signal(jobs_date)
        self.assertIsNotNone(signal)
        self.assertEqual(signal['verdict'], 'BUY')
        labels = {c['label'] for c in signal['contributors']}
        self.assertIn('Non-Farm Payroll', labels)
        self.assertNotIn('Manufacturing PMI', labels)  # pending never contributes
        pce_date = datetime.fromisoformat(PAST_PCE).date().isoformat()
        pce_signal = um.day_signal(pce_date)
        self.assertEqual(pce_signal['verdict'], 'SELL')  # hot core PCE is bearish
        latest = um.latest_signal()
        self.assertEqual(latest['date'],
                         max(signal['date'], pce_date,
                             datetime.fromisoformat(PAST_CPI).date().isoformat(),
                             datetime.fromisoformat(PAST_RETAIL).date().isoformat(),
                             datetime.fromisoformat(PAST_HPI).date().isoformat()))

    def test_heatmap_orientation_and_dates(self):
        um.refresh(force=True)
        heat = um.heatmap(days=3650)
        self.assertEqual(len(heat['indicators']), 15)
        self.assertTrue(heat['dates'])
        cells = {(c['indicator'], c['date']): c for c in heat['cells']}
        cpi_day = datetime.fromisoformat(PAST_CPI).date().isoformat()
        # Soft CPI (below forecast) is a bullish, positive cell.
        self.assertGreater(cells[('cpi', cpi_day)]['score'], 0)
        nfp_day = datetime.fromisoformat(PAST_NFP).date().isoformat()
        self.assertGreater(cells[('nfp', nfp_day)]['score'], 0)
        self.assertGreater(cells[('unemp', nfp_day)]['score'], 0)
        # ADP has no actual: it never appears.
        self.assertFalse(any(ind == 'adp' for ind, _ in cells))

    def test_history_persists_across_reset(self):
        um.refresh(force=True)
        count = len(um.load_history())
        self.assertGreater(count, 8)
        um.reset_state()
        self.assertEqual(len(um.load_history()), count)
        # A second refresh must not duplicate events.
        um.refresh(force=True)
        self.assertEqual(len(um.load_history()), count)

    def test_calendar_error_without_sources(self):
        um.reset_state()
        self._clear_ff_snapshot()

        def broken(url, **kwargs):
            raise um.MacroError('offline', 503)

        with mock.patch.object(um, '_http_json', side_effect=broken):
            with self.assertRaises(um.MacroError):
                um.refresh(force=True)
            status = um.status()
        self.assertFalse(status['ok'])
        self.assertIn('error', status)

    @staticmethod
    def _clear_ff_snapshot():
        path = os.path.join(os.environ['ASTRO_CACHE_DIR'], 'us_macro_ff.json')
        if os.path.exists(path):
            os.remove(path)

    def test_calendar_window_and_status(self):
        um.refresh(force=True)
        cal = um.calendar(days_back=7)
        self.assertIn('events', cal)
        self.assertIn('sources', cal)
        self.assertEqual(cal['sources']['fred']['configured'], True)
        status = um.status()
        self.assertTrue(status['ok'])
        self.assertGreater(status['history_count'], 0)


class MacroEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop_astro_trade import LocalServer  # reuse the desktop harness
        from astro_trade.app import app
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ['ASTRO_CACHE_DIR'] = cls.tmp.name
        os.environ['FRED_API_KEY'] = 'test-key'
        os.environ.pop('US_MACRO_FF_URLS', None)
        um.reset_state()
        um.HISTORY_DAYS = 100000
        cls.server = LocalServer(app)
        cls.server.start()
        cls.opener = cls._cookie_opener()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()
        cls.tmp.cleanup()
        os.environ.pop('ASTRO_CACHE_DIR', None)
        os.environ.pop('FRED_API_KEY', None)

    @classmethod
    def _cookie_opener(cls):
        from http.cookiejar import CookieJar
        from urllib.request import HTTPCookieProcessor, build_opener
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        opener.open(cls.server.url, timeout=10).read()
        return opener

    def _get(self, path):
        from urllib.error import HTTPError
        from urllib.request import Request
        request = Request(f'http://127.0.0.1:{self.server.port}{path}')
        try:
            with self.opener.open(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_macro_endpoints(self):
        with mock.patch.object(um, '_http_json', side_effect=fake_http):
            status, body = self._get('/api/macro/status')
            self.assertEqual(status, 200)
            self.assertTrue(body['ok'])
            status, body = self._get('/api/macro/calendar?days_back=7')
            self.assertEqual(status, 200)
            self.assertIn('events', body)
            status, body = self._get('/api/macro/heatmap?days=120')
            self.assertEqual(status, 200)
            self.assertEqual(len(body['indicators']), 15)
            status, body = self._get('/api/macro/signal')
            self.assertIn(status, (200, 404))
            if status == 200:
                self.assertIn(body['verdict'], ('BUY', 'SELL', 'NEUTRAL'))
            status, body = self._get('/api/macro/heatmap?days=3')
            self.assertEqual(status, 400)
            status, body = self._get('/api/macro/signal?date=not-a-date')
            self.assertEqual(status, 400)

    def test_macro_calendar_honest_503(self):
        um.reset_state()
        path = os.path.join(os.environ['ASTRO_CACHE_DIR'], 'us_macro_ff.json')
        if os.path.exists(path):
            os.remove(path)

        def broken(url, **kwargs):
            raise um.MacroError('upstream down', 503)

        with mock.patch.object(um, '_http_json', side_effect=broken):
            status, body = self._get('/api/macro/calendar')
        self.assertEqual(status, 503)
        self.assertIn('error', body)
        self.assertNotIn('events', body)


if __name__ == '__main__':
    unittest.main()

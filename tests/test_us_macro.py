"""Tests for the US macro calendar, actuals providers and report-date signal."""
from __future__ import annotations

import json
import os
import tempfile
import time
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
        ff_event('Core CPI m/m', PAST_CPI, 'High', '0.3%', '0.3%'),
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
        ff_event('Fed Interest Rate Decision', PAST_NFP, 'High', '4.50%', '4.50%'),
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
    # Core CPI index (CUSR0000SA0L1E): Oct m/m = (339.900 / 338.896 - 1) * 100.
    core = []
    for back in range(12, -1, -1):
        key = _months_back(2026, 10, back)
        value = 330.0 + (12 - back) * 0.75
        if back == 1:
            value = 338.896
        elif back == 0:
            value = 339.900
        core.append([key, value])
    return {
        'CUSR0000SA0': cpi,
        'CUSR0000SA0L1E': core,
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
        # FF vintage titles (19y dataset evidence): all three are gdp,
        # the price-index siblings and other near-misses stay unmapped
        for title in ('Advance GDP q/q', 'Prelim GDP q/q', 'Final GDP q/q',
                      'Revised GDP q/q'):
            self.assertEqual(um.map_event({'title': title}), ('gdp', 'q/q'),
                             title)
        self.assertIsNone(um.map_event({'title': 'Advance GDP Price Index q/q'}))
        self.assertEqual(um.map_event({'title': 'HPI m/m'}), ('hpi', 'm/m'))
        self.assertEqual(um.map_event({'title': 'S&P/CS Composite-20 HPI y/y'}),
                         ('hpi', 'y/y'))
        self.assertIsNone(um.map_event({'title': 'PPI m/m'}))
        self.assertIsNone(um.map_event({'title': 'Mortgage Delinquencies'}))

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
        other_titles = {item['title'] for item in result['other_us_events']}
        self.assertEqual(other_titles,
                         {'FOMC Member Bowman Speaks',
                          'Fed Interest Rate Decision'})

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
        self.assertEqual(len(heat['indicators']), 16)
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
            self.assertEqual(len(body['indicators']), 16)
            status, body = self._get('/api/macro/signal')
            self.assertIn(status, (200, 404))
            if status == 200:
                self.assertIn(body['verdict'], ('BUY', 'SELL', 'NEUTRAL'))
                self.assertIn('gates', body)
                self.assertIn('plan', body)
                self.assertIn('regime', body)
                self.assertIn('tradable', body['gates'])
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


class BatchFeaturesTest(unittest.TestCase):
    """Batch A/B/C1: rolling z, fire flag, regime, composite, bundles, TE."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ['ASTRO_CACHE_DIR'] = self.tmp.name
        os.environ['FRED_API_KEY'] = 'test-key'
        os.environ.pop('US_MACRO_FF_URLS', None)
        os.environ.pop('TRADINGECONOMICS_API_KEY', None)
        self.addCleanup(os.environ.pop, 'ASTRO_CACHE_DIR', None)
        self.addCleanup(os.environ.pop, 'FRED_API_KEY', None)
        um.reset_state()
        um.HISTORY_DAYS = 100000
        patcher = mock.patch.object(um, '_http_json', side_effect=fake_http)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rolling_z_and_fire(self):
        raw = {'title': 'ISM Manufacturing PMI', 'date': '2026-10-02T10:00:00-05:00',
               'impact': 'High', 'forecast': '50.0', 'previous': '49.0'}
        # 14 tight priors (sd ~0.008) -> a +2.5 print is far outside the band.
        priors = [0.05 + (i % 3 - 1) * 0.01 for i in range(14)]
        history = [{'indicator': 'pmi_mfg', 'surprise': value, 'released': True,
                    'release_iso': f'2025-{(i % 9) + 1:02d}-01T00:00:00+00:00'}
                   for i, value in enumerate(priors)]
        z = um.rolling_z(priors, 2.5)
        self.assertIsNotNone(z)
        self.assertGreater(z, 50)
        self.assertIsNone(um.rolling_z([0.1] * 11, 1.0))   # thin history
        self.assertIsNone(um.rolling_z([0.0] * 20, 1.0))   # zero variance
        # CPI has a free actual (BLS): evaluate with deep priors -> z path
        cpi_raw = {'title': 'CPI y/y', 'date': '2026-11-12T08:30:00-05:00',
                   'impact': 'High', 'forecast': '3.1%', 'previous': '3.0%'}
        cpi_history = [{'indicator': 'cpi', 'surprise': value, 'released': True,
                        'release_iso': f'2025-{(i % 9) + 1:02d}-01T00:00:00+00:00'}
                       for i, value in enumerate(priors)]
        record = um.evaluate_event(cpi_raw, 'cpi', 'y/y', now_ts=time.time(),
                                   prior_history=cpi_history)
        self.assertIsNotNone(record['z'])
        self.assertTrue(record['fired'])
        self.assertEqual(record['size'], 1.0)
        # thin history: falls back to the fixed scale (0.25 pts on CPI)
        thin = um.evaluate_event(cpi_raw, 'cpi', 'y/y', now_ts=time.time())
        self.assertIsNone(thin['z'])
        expected_norm = min(3.0, (324.0 / 315.0 - 1) * 100 - 3.1) / 0.25
        self.assertAlmostEqual(thin['norm'], expected_norm, places=6)
        # soft surprise (|0.97| < FIRE_Z) stays below the intraday trigger
        self.assertFalse(thin['fired'])
        self.assertAlmostEqual(thin['size'],
                               min(1.0, 1.5 * abs(expected_norm)), places=6)

    def test_regime_detect_pure(self):
        n = 60
        returns = [0.01 if i % 2 == 0 else -0.01 for i in range(n)]
        state, corr = um.detect_regime(returns, [-v for v in returns])
        self.assertEqual(state, 'inflation')
        self.assertLess(corr, -0.9)
        state, corr = um.detect_regime(returns, list(returns))
        self.assertEqual(state, 'growth')
        self.assertGreater(corr, 0.9)
        mixed = [0.01 if (i // 4) % 2 == 0 else -0.01 for i in range(n)]
        state, corr = um.detect_regime(returns, mixed)
        self.assertIn(state, ('neutral', 'growth', 'inflation'))
        self.assertEqual(um.detect_regime([0.01] * 10, [0.01] * 10), (None, None))

    def test_signal_regime_flip_and_bundles(self):
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        plain = um.day_signal(jobs_date, regime={'state': 'unavailable'})
        self.assertEqual(plain['verdict'], 'BUY')
        self.assertGreater(plain['score'], 0)
        # labor bundle: nfp + unemp + wage share the release minute
        members = [b['members'] for b in plain['bundles']]
        self.assertTrue(any(len(names) >= 3 for names in members), members)
        # inflation regime flips growth-type signs -> same day turns SELL
        flipped = um.day_signal(jobs_date, regime={'state': 'inflation'})
        self.assertEqual(flipped['verdict'], 'SELL')
        self.assertLess(flipped['score'], 0)
        # neutral halves size but keeps the sign
        neutral = um.day_signal(jobs_date, regime={'state': 'neutral'})
        self.assertEqual(neutral['verdict'], 'BUY')
        self.assertAlmostEqual(neutral['score'], plain['score'] * 0.5, delta=1e-4)
        # regime block rides along
        self.assertEqual(plain['regime']['state'], 'unavailable')

    def test_composite_block_present(self):
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        signal = um.day_signal(jobs_date, regime={'state': 'unavailable'})
        composite = signal['composite']
        self.assertIsNotNone(composite)
        self.assertEqual(composite['half_life_days'], 7)
        self.assertEqual(composite['window_days'], 60)
        if composite['score'] is not None:
            self.assertGreaterEqual(composite['score'], -1.0)
            self.assertLessEqual(composite['score'], 1.0)
            self.assertIn(composite['verdict'], ('BUY', 'SELL', 'NEUTRAL'))

    def test_context_weights_and_core_cpi(self):
        self.assertEqual(um.BY_ID['adp']['weight'], 0.2)
        self.assertTrue(um.BY_ID['adp']['context'])
        self.assertEqual(um.BY_ID['hpi']['weight'], 0.1)
        self.assertTrue(um.BY_ID['hpi']['context'])
        self.assertEqual(um.BY_ID['mba']['weight'], 0.1)
        self.assertTrue(um.BY_ID['mba']['context'])
        self.assertFalse(um.BY_ID['nfp'].get('context'))
        self.assertEqual(um.map_event({'title': 'Core CPI m/m', 'country': 'USD'})[0],
                         'cpi_core')
        self.assertEqual(um.map_event({'title': 'Core CPI y/y', 'country': 'USD'})[0],
                         'cpi_core')
        result = um.refresh(force=True)
        core = [e for e in result['events']
                if e['indicator'] == 'cpi_core' and e['released']]
        self.assertTrue(core, 'core CPI event missing')
        event = core[0]
        self.assertEqual(event['actual_source'], 'bls')
        self.assertEqual(event['unit'], 'm/m')
        expected = (339.900 / 338.896 - 1.0) * 100
        self.assertAlmostEqual(event['actual'], expected, places=6)
        # headline CPI + core CPI pair bundle on the same minute
        cpi_date = datetime.fromisoformat(PAST_CPI).date().isoformat()
        signal = um.day_signal(cpi_date, regime={'state': 'unavailable'})
        self.assertTrue(any('Core CPI MoM' in b['members'] for b in signal['bundles']))

    def test_te_adapter(self):
        payload = [
            {'Event': 'ISM Manufacturing PMI', 'Country': 'United States',
             'Date': '2026-11-02T10:00:00', 'Actual': '54.1', 'Forecast': '50.0',
             'Previous': '49.0', 'Importance': 2},
            {'Event': 'ADP Non-Farm Employment Change', 'Country': 'United States',
             'Date': '2026-11-06T13:15:00', 'Actual': '180000', 'Forecast': '150000',
             'Previous': '140000', 'Importance': 2},
            {'Event': 'German IFO Business Climate', 'Country': 'Germany',
             'Date': '2026-11-02T09:00:00', 'Actual': '88.0', 'Forecast': '87.0',
             'Previous': '86.0', 'Importance': 2},
            {'Event': 'Unknown Stat', 'Country': 'United States',
             'Date': '2026-11-03T12:00:00', 'Actual': '1', 'Previous': '1'},
        ]

        def te_http(url, **kwargs):
            if 'tradingeconomics.com' in url:
                self.assertIn('c=test-te-key', url)
                self.assertIn('country=united%20states', url)
                return payload
            return fake_http(url, **kwargs)

        os.environ['TRADINGECONOMICS_API_KEY'] = 'test-te-key'
        try:
            with mock.patch.object(um, '_http_json', side_effect=te_http):
                rows = um.fetch_te(force=True)
        finally:
            os.environ.pop('TRADINGECONOMICS_API_KEY', None)
        self.assertIn(('pmi_mfg', 'index', '2026-11-02'), rows)
        self.assertIn(('adp', 'level', '2026-11-06'), rows)
        self.assertEqual(rows[('pmi_mfg', 'index', '2026-11-02')]['actual'], 54.1)
        # attach path: prime the cache and evaluate a past ISM release
        um._cache['te'] = (time.time(), rows)
        raw = {'title': 'ISM Manufacturing PMI', 'date': '2026-11-02T10:00:00-05:00',
               'impact': 'High', 'forecast': '50.0', 'previous': '49.0'}
        record = um.evaluate_event(raw, 'pmi_mfg', 'index', now_ts=time.time())
        self.assertEqual(record['actual'], 54.1)
        self.assertEqual(record['actual_source'], 'te')
        self.assertEqual(record['verdict'], 'BUY')
        self.assertTrue(record['fired'])
        # ADP (context-only) reports CONTEXT and can never flip the day verdict
        adp_raw = {'title': 'ADP Non-Farm Employment Change',
                   'date': '2026-11-06T13:15:00-05:00', 'impact': 'High',
                   'forecast': '150K', 'previous': '140K'}
        adp_record = um.evaluate_event(adp_raw, 'adp', 'level', now_ts=time.time())
        self.assertEqual(adp_record['actual'], 180000.0)
        self.assertEqual(adp_record['verdict'], 'CONTEXT')
        self.assertTrue(adp_record['context'])
        um._cache['te'] = (0.0, None)
        um.reset_state()

    def test_context_event_never_flips_day(self):
        """Even a huge ADP beat only prints CONTEXT: day verdict unaffected."""
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        baseline = um.day_signal(jobs_date, regime={'state': 'unavailable'})
        # inject an extreme ADP actual into a copy of history
        history = [dict(e) for e in um.load_history()]
        adp_key = f"adp|{datetime.fromisoformat(PAST_NFP).isoformat()}"
        for event in history:
            if event['key'] == adp_key:
                event['actual'] = 500000.0
                event['surprise'] = 400000.0
                event['released'] = True
        recomputed = um.recompute(history, None)
        self.assertTrue(recomputed[adp_key]['context'])
        signal = um.day_signal(jobs_date, history=history,
                               regime={'state': 'unavailable'})
        # context rows are excluded from the net: verdict must not change
        self.assertEqual(signal['verdict'], baseline['verdict'])
        self.assertAlmostEqual(signal['score'], baseline['score'], places=6)


class GatePlanTest(unittest.TestCase):
    """Ported trade gates, CPI regime fallback, TE backfill, Mode A plan."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ['ASTRO_CACHE_DIR'] = self.tmp.name
        os.environ['FRED_API_KEY'] = 'test-key'
        os.environ.pop('US_MACRO_FF_URLS', None)
        os.environ.pop('TRADINGECONOMICS_API_KEY', None)
        self.addCleanup(os.environ.pop, 'ASTRO_CACHE_DIR', None)
        self.addCleanup(os.environ.pop, 'FRED_API_KEY', None)
        um.reset_state()
        um.HISTORY_DAYS = 100000
        patcher = mock.patch.object(um, '_http_json', side_effect=fake_http)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_conflict_ratio_pure(self):
        self.assertEqual(um._conflict_ratio([]), 0.0)
        self.assertEqual(um._conflict_ratio([1.0, 2.0]), 0.0)
        self.assertEqual(um._conflict_ratio([-0.5, -1.0]), 0.0)
        self.assertAlmostEqual(um._conflict_ratio([1.0, -1.0]), 0.5)
        self.assertAlmostEqual(um._conflict_ratio([2.0, -0.5]), 0.2)

    def test_gates_weight_conflict_fomc(self):
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        claims_date = datetime.fromisoformat(PAST_CLAIMS).date().isoformat()

        # min cluster weight: a lone Low-impact claims release (0.5) is below
        # the 0.6 floor, and NEUTRAL adds the no-trade band reason.
        claims = um.day_signal(claims_date, regime={'state': 'unavailable'})
        reasons = claims['gates']['reasons']
        self.assertTrue(any('cluster weight' in r for r in reasons), reasons)
        self.assertTrue(any('no-trade band' in r for r in reasons), reasons)
        self.assertFalse(claims['gates']['tradable'])
        self.assertLess(claims['gates']['cluster_weight'], um.MIN_CLUSTER_WEIGHT)

        # FOMC day: the Fed decision fixture rides the jobs date.
        jobs = um.day_signal(jobs_date, regime={'state': 'unavailable'})
        self.assertTrue(jobs['gates']['fomc_day'])
        self.assertTrue(any('FOMC' in r for r in jobs['gates']['reasons']))
        self.assertFalse(jobs['gates']['tradable'])

        # conflict: inject two huge inflation beats onto the jobs date so the
        # negative flow outweighs 40% of the total.
        history = [dict(event) for event in um.load_history()]
        for indicator_id, unit in (('cpi', 'y/y'), ('cpi_core', 'm/m')):
            history.append({
                'key': f'{indicator_id}|2026-11-06T15:00:00+00:00',
                'indicator': indicator_id,
                'label': um.BY_ID[indicator_id]['label'],
                'title': um.BY_ID[indicator_id]['label'],
                'report_date': '2026-11-06',
                'release_iso': '2026-11-06T15:00:00+00:00',
                'released': True, 'actual': 3.25, 'forecast': 3.0,
                'previous': 3.0, 'impact': 'High', 'surprise': 0.25,
                'unit': unit})
        conflicted = um.day_signal(jobs_date, history=history,
                                   regime={'state': 'unavailable'})
        self.assertGreater(conflicted['gates']['conflict'], um.CONFLICT_MAX)
        self.assertTrue(any('conflict' in r
                            for r in conflicted['gates']['reasons']))

    def test_regime_cpi_level_fallback(self):
        um.refresh(force=True)
        regime = um.regime_status()
        # mock FRED has no DGS10 -> correlation unavailable -> CPI fallback
        self.assertEqual(regime['source'], 'cpi_level')
        self.assertEqual(regime['state'], 'growth')       # fixture CPI 2.86% < 3.0
        self.assertAlmostEqual(regime['cpi_yoy'], (324.0 / 315.0 - 1) * 100,
                               places=3)
        # push the last CPI above the threshold -> inflation regime
        history = um.load_history()
        for event in history:
            if event.get('indicator') == 'cpi' and event.get('unit') == 'y/y':
                event['actual'] = 3.5
        um.save_history(history)
        um._regime_cache.update(stamp=0.0, dataset=None, value=None)
        regime2 = um.regime_status()
        self.assertEqual(regime2['state'], 'inflation')
        self.assertEqual(regime2['source'], 'cpi_level')
        self.assertEqual(regime2['cpi_yoy'], 3.5)
        # no history at all -> stays unavailable (never guessed)
        other = tempfile.mkdtemp()
        old_dir = os.environ['ASTRO_CACHE_DIR']
        os.environ['ASTRO_CACHE_DIR'] = other
        try:
            um.reset_state()
            regime3 = um.regime_status()
            self.assertEqual(regime3['state'], 'unavailable')
            self.assertTrue(regime3['error'])
        finally:
            os.environ['ASTRO_CACHE_DIR'] = old_dir
            um.reset_state()

    def test_te_backfill_warms_history(self):
        payload = [
            {'Event': 'ISM Manufacturing PMI', 'Country': 'United States',
             'Date': '2026-11-02T10:00:00', 'Actual': '54.1', 'Forecast': '50.0',
             'Previous': '49.0', 'Importance': 2},
            {'Event': 'ADP Non-Farm Employment Change', 'Country': 'United States',
             'Date': '2026-11-06T13:15:00', 'Actual': '180000', 'Forecast': '100K',
             'Previous': '86K', 'Importance': 2},
            {'Event': 'Non-Farm Employment Change', 'Country': 'United States',
             'Date': '2026-11-06T13:30:00', 'Actual': '92K', 'Forecast': '60K',
             'Previous': '165K', 'Importance': 3},
        ]

        def te_http(url, **kwargs):
            if 'tradingeconomics.com' in url:
                return payload
            return fake_http(url, **kwargs)

        os.environ['TRADINGECONOMICS_API_KEY'] = 'test-te-key'
        try:
            with mock.patch.object(um, '_http_json', side_effect=te_http):
                result = um.refresh(force=True)
        finally:
            os.environ.pop('TRADINGECONOMICS_API_KEY', None)
        # only the past ISM is new: ADP and NFP are covered by the schedule
        self.assertEqual(len(result['backfilled']), 1)
        ism = result['backfilled'][0]
        self.assertEqual(ism['indicator'], 'pmi_mfg')
        self.assertTrue(ism['backfilled'])
        self.assertEqual(ism['actual'], 54.1)
        self.assertEqual(ism['actual_source'], 'te')
        history = um.load_history()
        nfp_keys = [e['key'] for e in history if e['indicator'] == 'nfp']
        self.assertEqual(len(nfp_keys), 1)                # no schedule duplicate
        ism_keys = [e['key'] for e in history if e['indicator'] == 'pmi_mfg'
                    and e.get('backfilled')]
        self.assertEqual(len(ism_keys), 1)
        self.assertEqual(result['sources']['te'].get('backfill'), 1)
        # second refresh must not duplicate the backfilled event
        with mock.patch.object(um, '_http_json', side_effect=te_http):
            again = um.refresh(force=True)
        self.assertEqual(again['backfilled'], [])
        history = um.load_history()
        ism_keys = [e['key'] for e in history if e['indicator'] == 'pmi_mfg'
                    and e.get('backfilled')]
        self.assertEqual(len(ism_keys), 1)

    def test_trade_plan_and_sizing(self):
        um.refresh(force=True)
        jobs_date = datetime.fromisoformat(PAST_NFP).date().isoformat()
        claims_date = datetime.fromisoformat(PAST_CLAIMS).date().isoformat()
        signal = um.day_signal(jobs_date, regime={'state': 'unavailable'})
        plan = signal['plan']
        self.assertIsNotNone(plan)
        self.assertEqual(plan['side'], 1)                # BUY day -> LONG
        self.assertEqual(plan['entry_offset_min'], 15)
        # fixtures are older than the intraday window: honest unavailable,
        # no network attempted, not tradable
        self.assertEqual(plan['confirm']['state'], 'unavailable')
        self.assertIsNone(plan['entry'])
        self.assertFalse(plan['tradable'])
        self.assertTrue(any('confirm unavailable' in reason
                            for reason in plan['gates']))
        # daily context comes from the dataset (offline)
        self.assertIn(plan['trend']['state'], ('above', 'below'))
        self.assertIsNotNone(plan['trend']['ema200'])
        self.assertIsNotNone(plan['trend']['atr14'])
        self.assertGreater(plan['trend']['atr14'], 0)
        # NEUTRAL day -> no plan
        claims = um.day_signal(claims_date, regime={'state': 'unavailable'})
        self.assertIsNone(claims['plan'])
        # sizing math: stop = 1.5 x ATR, leverage = risk / stop-fraction cap3
        distance, leverage, fraction = um._plan_sizing(100000.0, 2000.0)
        self.assertAlmostEqual(distance, 3000.0)
        self.assertAlmostEqual(fraction, 0.03)
        self.assertAlmostEqual(leverage, min(0.01 / 0.03, 3.0))
        _distance, leverage2, _fraction = um._plan_sizing(100000.0, 100.0)
        self.assertEqual(leverage2, 3.0)                  # capped
        self.assertEqual(um._plan_sizing(None, 2000.0), (None, None, None))
        self.assertEqual(um._plan_sizing(100000.0, None), (None, None, None))


class ProvenanceNarwhalTest(unittest.TestCase):
    """P1 point-in-time provenance + P3 Narwhal adapter (mocked)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ['ASTRO_CACHE_DIR'] = self.tmp.name
        os.environ['FRED_API_KEY'] = 'test-key'
        os.environ.pop('US_MACRO_FF_URLS', None)
        os.environ.pop('TRADINGECONOMICS_API_KEY', None)
        os.environ.pop('NARWHAL_API_KEY', None)
        os.environ.pop('US_MACRO_NARWHAL_BACKFILL_DAYS', None)
        self.addCleanup(os.environ.pop, 'ASTRO_CACHE_DIR', None)
        self.addCleanup(os.environ.pop, 'FRED_API_KEY', None)
        um.reset_state()
        um.HISTORY_DAYS = 100000
        patcher = mock.patch.object(um, '_http_json', side_effect=fake_http)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_capture_stamps_and_revisions(self):
        um.refresh(force=True)
        history = um.load_history()
        cpi = next(e for e in history
                   if e['indicator'] == 'cpi' and e['released'])
        self.assertTrue(cpi['forecast_captured_at'])
        self.assertTrue(cpi['actual_captured_at'])
        datetime.fromisoformat(cpi['forecast_captured_at'])
        datetime.fromisoformat(cpi['actual_captured_at'])
        first_forecast_stamp = cpi['forecast_captured_at']
        first_actual_stamp = cpi['actual_captured_at']

        # An unchanged re-refresh must NOT slide first-capture stamps forward.
        um.refresh(force=True)
        cpi2 = next(e for e in um.load_history()
                    if e['key'] == cpi['key'])
        self.assertEqual(cpi2['forecast_captured_at'], first_forecast_stamp)
        self.assertEqual(cpi2['actual_captured_at'], first_actual_stamp)

        # Consensus change: new value + new capture stamp (latest wins).
        original = schedule_fixture

        def changed_schedule():
            rows = original()
            for row in rows:
                if row.get('title') == 'CPI y/y':
                    row['forecast'] = '3.2%'
            return rows

        with mock.patch(f'{__name__}.schedule_fixture',
                        side_effect=changed_schedule):
            um.refresh(force=True)
        cpi3 = next(e for e in um.load_history() if e['key'] == cpi['key'])
        self.assertAlmostEqual(cpi3['forecast'], 3.2, places=6)
        self.assertNotEqual(cpi3['forecast_captured_at'], first_forecast_stamp)
        self.assertFalse(cpi3.get('revised'))

        # Publisher revision (BLS index changes): superseded value preserved.
        original_bls = bls_fixture

        def changed_bls():
            fixture = original_bls()
            points = fixture['CUSR0000SA0']
            points[-1] = [points[-1][0], points[-1][1] + 0.6]
            return fixture

        with mock.patch(f'{__name__}.bls_fixture',
                        side_effect=changed_bls):
            um.refresh(force=True)
        cpi4 = next(e for e in um.load_history() if e['key'] == cpi['key'])
        self.assertTrue(cpi4['revised'])
        self.assertEqual(cpi4['previous_revised_from'], cpi3['actual'])
        self.assertNotEqual(cpi4['actual'], cpi3['actual'])
        self.assertTrue(cpi4['versions'])
        last_version = cpi4['versions'][-1]
        self.assertEqual(last_version['actual'], cpi3['actual'])
        self.assertEqual(last_version['source'], 'bls')
        self.assertEqual(last_version['captured_at'],
                         cpi3['actual_captured_at'])

    def test_narwhal_adapter(self):
        um.reset_state()
        # not configured -> honest empty state
        self.assertEqual(um.fetch_narwhal(force=True), {})
        self.assertEqual(um._cache['last_error'].get('narwhal'),
                         'NARWHAL_API_KEY not set')
        self.assertFalse(um.status_sources()['narwhal']['configured'])

        list_payload = {
            'releases': [
                {'release_id': 'r-ism', 'name': 'ISM Manufacturing PMI',
                 'at': '2026-11-02T10:00:00Z', 'importance': 2},
                {'release_id': 'r-oil', 'name': 'Crude Oil Inventories',
                 'at': '2026-11-04T15:30:00Z'},
                {'release_id': 'r-nfp', 'name': 'Non-Farm Employment Change',
                 'at': '2026-11-06T13:30:00Z', 'importance': 3},
            ],
            'next_cursor': None}
        details = {
            'r-ism': {'release_id': 'r-ism', 'name': 'ISM Manufacturing PMI',
                      'at': '2026-11-02T10:00:00Z', 'version': 'v3',
                      'observed_at': '2026-11-03T10:00:00Z', 'importance': 2,
                      'values': [
                          {'measure': 'PMI', 'actual': '54.1',
                           'consensus': '50.0', 'previous': '49.0',
                           'provisional': False},
                          {'measure': 'PMI', 'actual': '999',
                           'consensus': '50.0', 'previous': '49.0',
                           'provisional': True}]},
            'r-nfp': {'release_id': 'r-nfp',
                      'name': 'Non-Farm Employment Change',
                      'at': '2026-11-06T13:30:00Z', 'version': 'final',
                      'observed_at': '2026-11-06T13:30:00Z', 'importance': 3,
                      'values': [
                          {'measure': 'Payrolls', 'actual': '92K',
                           'consensus': '60K', 'previous': '165K',
                           'provisional': False}]},
        }
        detail_calls = []

        def narwhal_http(url, **kwargs):
            if 'narwhalapi.com' in url:
                auth = (kwargs.get('headers') or {}).get('Authorization', '')
                self.assertTrue(auth.startswith('Bearer test-narwhal-key'))
                if '/calendar/' in url:
                    rid = url.split('/calendar/')[1].split('?')[0]
                    detail_calls.append(rid)
                    return details[rid]
                return list_payload
            return fake_http(url, **kwargs)

        os.environ['NARWHAL_API_KEY'] = 'test-narwhal-key'
        os.environ['US_MACRO_NARWHAL_SLEEP'] = '0'
        os.environ['US_MACRO_NARWHAL_BACKFILL_DAYS'] = '120'
        try:
            with mock.patch.object(um, '_http_json', side_effect=narwhal_http):
                rows = um.fetch_narwhal(force=True)
                # unmapped releases never cost a detail call
                self.assertNotIn('r-oil', detail_calls)
                self.assertIn(('pmi_mfg', 'index', '2026-11-02'), rows)
                self.assertEqual(
                    rows[('pmi_mfg', 'index', '2026-11-02')]['actual'], 54.1)
                self.assertEqual(
                    rows[('pmi_mfg', 'index', '2026-11-02')]['version'], 'v3')
                self.assertIn(('nfp', 'level', '2026-11-06'), rows)
                # provisional values are never accepted
                self.assertTrue(all(v['actual'] != 999 for v in rows.values()))

                # attach path: aggregator fills a release with no official source
                um._cache['narwhal'] = (time.time(), rows)
                raw = {'title': 'ISM Manufacturing PMI',
                       'date': '2026-11-02T10:00:00-05:00', 'impact': 'High',
                       'forecast': '50.0', 'previous': '49.0'}
                record = um.evaluate_event(raw, 'pmi_mfg', 'index',
                                           now_ts=time.time())
                self.assertEqual(record['actual'], 54.1)
                self.assertEqual(record['actual_source'], 'narwhal')
                self.assertEqual(record['actual_version'], 'v3')
                self.assertTrue(record['actual_observed_at'])

                # refresh: official publisher beats the aggregator, and the
                # past ISM backfills from Narwhal (not in the FF schedule)
                result = um.refresh(force=True)
            nfp = next(e for e in result['events']
                       if e['indicator'] == 'nfp' and e['released'])
            self.assertEqual(nfp['actual_source'], 'bls')
            nw_backfilled = [e for e in result['backfilled']
                             if e['indicator'] == 'pmi_mfg']
            self.assertEqual(len(nw_backfilled), 1)
            self.assertTrue(nw_backfilled[0]['backfilled'])
            self.assertEqual(nw_backfilled[0]['actual_source'], 'narwhal')
            self.assertEqual(nw_backfilled[0]['actual_version'], 'v3')
            sources = result['sources']
            self.assertTrue(sources['narwhal']['configured'])
        finally:
            os.environ.pop('NARWHAL_API_KEY', None)
            os.environ.pop('US_MACRO_NARWHAL_SLEEP', None)
            os.environ.pop('US_MACRO_NARWHAL_BACKFILL_DAYS', None)
            um.reset_state()

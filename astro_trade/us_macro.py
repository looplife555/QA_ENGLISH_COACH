"""US macro event calendar, actuals and a report-date surprise strategy.

Schedule and consensus come from the Forex Factory weekly JSON export
(faireconomy.media). Released actuals come from the BLS public API
(keyless) and, when FRED_API_KEY is set, FRED. Every provider failure is
surfaced honestly; values are never invented. Signals are informational
scoring of actual-vs-forecast surprises for risk assets, not advice.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE_LABEL = 'Forex Factory weekly calendar (faireconomy.media JSON)'
DOCS_URL = 'US_MACRO.md'
BLS_URL = 'https://api.bls.gov/publicAPI/v1/timeseries/data/'
FRED_URL = 'https://api.stlouisfed.org/fred/series/observations'
DEFAULT_FF_URLS = ('https://nfs.faireconomy.media/ff_calendar_thisweek.json',
                   'https://nfs.faireconomy.media/ff_calendar_nextweek.json')
FF_TTL = 1800.0
PROVIDER_TTL = 21600.0
TIMEOUT = 15.0
HISTORY_DAYS = 365
HISTORY_CAP = 10000
REL_FRAC = 0.02
IMPACT_MULTIPLIER = {'High': 1.0, 'Medium': 0.55, 'Low': 0.3}
BUY_THRESHOLD = 0.35
SELL_THRESHOLD = -0.35
Z_WINDOW = 36
Z_MIN_OBS = 12
FIRE_Z = 1.0
FIRE_MIN_WEIGHT = 0.3
COMPOSITE_HALF_LIFE = 7.0
COMPOSITE_WINDOW_DAYS = 60
COMPOSITE_THRESHOLD = 0.3
REGIME_WINDOW = 60
REGIME_THRESHOLD = 0.25
REGIME_TTL = 3600.0
TE_TTL = 1800.0
TE_URL = 'https://api.tradingeconomics.com/calendar'
TE_CHUNK_DAYS = 85
NARWHAL_URL = 'https://api.narwhalapi.com/v1/economics/calendar'
NARWHAL_TTL = 1800.0
NARWHAL_MAX_PAGES = 20
NARWHAL_MAX_DETAILS = int(os.environ.get('US_MACRO_NARWHAL_MAX_DETAILS', '300'))
NARWHAL_BACKFILL_DAYS_DEFAULT = 365
NARWHAL_NAME_HINTS = (
    'cpi', 'ppi', 'pce', 'payroll', 'non-farm', 'nonfarm', 'unemployment',
    'claims', 'jolts', 'gdp', 'retail sales', 'pmi', 'ism', 'mortgage',
    'house price', 'home price', 'wage', 'hourly earnings', 'adp',
    'employment change', 'job openings')
TE_BACKFILL_DAYS_DEFAULT = 365
MIN_CLUSTER_WEIGHT = 0.7
CONFLICT_MAX = 0.40
FOMC_PAT = r'fed interest rate decision|fomc (?:meeting|statement|press)'
CPI_REGIME_HI_DEFAULT = 3.0
PLAN_CONFIRM_MIN = 15
PLAN_ATR_MULT = 1.5
PLAN_RISK_PCT = 0.01
PLAN_MAX_LEV = 3.0
INTRADAY_LOOKBACK_DAYS = 10
PLAN_TF = '15m'

# alias (normalized title, unit) -> indicator id. Matching is exact after
# normalization so "CPI m/m" never silently scores as the CPI y/y row.
INDICATORS = [
    {'id': 'gdp', 'label': 'GDP Growth QoQ', 'category': 'growth', 'direction': 1,
     'weight': 1.2, 'scale': 0.4, 'freq': 'Q', 'offset': 1,
     'aliases': [('gdp q/q', 'q/q'), ('real gdp q/q', 'q/q'),
                 ('advance gdp q/q', 'q/q'), ('prelim gdp q/q', 'q/q'),
                 ('final gdp q/q', 'q/q'), ('revised gdp q/q', 'q/q')],
     'actuals': [{'src': 'fred', 'series': 'A191RL1Q225SBEA', 'kind': 'as_is',
                  'freq': 'Q', 'offset': 1}]},
    {'id': 'pmi_mfg', 'label': 'Manufacturing PMI', 'category': 'growth', 'direction': 1,
     'weight': 0.8, 'scale': 1.5, 'freq': 'M', 'offset': 1,
     'aliases': [('ism manufacturing pmi', 'index'), ('manufacturing pmi', 'index'),
                 ('s&p global manufacturing pmi', 'index'), ('final manufacturing pmi', 'index')],
     'actuals': []},
    {'id': 'pmi_svc', 'label': 'Services PMI', 'category': 'growth', 'direction': 1,
     'weight': 0.7, 'scale': 1.5, 'freq': 'M', 'offset': 1,
     'aliases': [('ism services pmi', 'index'), ('services pmi', 'index'),
                 ('s&p global services pmi', 'index'), ('final services pmi', 'index')],
     'actuals': []},
    {'id': 'retail', 'label': 'Retail Sales MoM', 'category': 'growth', 'direction': 1,
     'weight': 0.9, 'scale': 0.4, 'freq': 'M', 'offset': 1,
     'aliases': [('retail sales m/m', 'm/m'), ('core retail sales m/m', 'm/m')],
     'actuals': [{'src': 'fred', 'series': 'RSXFS', 'kind': 'mom', 'freq': 'M', 'offset': 1}]},
    {'id': 'cpi', 'label': 'CPI YoY', 'category': 'inflation', 'direction': -1,
     'weight': 1.5, 'scale': 0.25, 'freq': 'M', 'offset': 1,
     'aliases': [('cpi y/y', 'y/y')],
     'actuals': [{'src': 'bls', 'series': 'CUSR0000SA0', 'kind': 'yoy', 'freq': 'M',
                  'offset': 1}]},
    {'id': 'cpi_core', 'label': 'Core CPI MoM', 'category': 'inflation', 'direction': -1,
     'weight': 1.0, 'scale': 0.1, 'freq': 'M', 'offset': 1,
     'aliases': [('core cpi m/m', 'm/m'), ('core cpi y/y', 'y/y')],
     'actuals': [{'src': 'bls', 'series': 'CUSR0000SA0L1E', 'kind': 'mom', 'freq': 'M',
                  'offset': 1, 'unit': 'm/m'},
                 {'src': 'bls', 'series': 'CUSR0000SA0L1E', 'kind': 'yoy', 'freq': 'M',
                  'offset': 1, 'unit': 'y/y'}]},
    {'id': 'ppi', 'label': 'PPI YoY', 'category': 'inflation', 'direction': -1,
     'weight': 0.8, 'scale': 0.5, 'freq': 'M', 'offset': 1,
     'aliases': [('ppi y/y', 'y/y')],
     'actuals': [{'src': 'bls', 'series': 'WPSFD4', 'kind': 'yoy', 'freq': 'M', 'offset': 1}]},
    {'id': 'pce', 'label': 'PCE YoY', 'category': 'inflation', 'direction': -1,
     'weight': 1.2, 'scale': 0.2, 'freq': 'M', 'offset': 1,
     'aliases': [('pce y/y', 'y/y'), ('pce price index y/y', 'y/y'),
                 ('core pce price index y/y', 'y/y'), ('core pce price index m/m', 'm/m')],
     'actuals': [{'src': 'fred', 'series': 'PCEPI', 'kind': 'yoy', 'freq': 'M', 'offset': 1,
                  'unit': 'y/y'},
                 {'src': 'fred', 'series': 'PCEPILFE', 'kind': 'mom', 'freq': 'M', 'offset': 1,
                  'unit': 'm/m'}]},
    {'id': 'wage', 'label': 'Wage Growth', 'category': 'inflation', 'direction': -1,
     'weight': 0.8, 'scale': 0.2, 'freq': 'M', 'offset': 1,
     'aliases': [('average hourly earnings y/y', 'y/y'), ('average hourly earnings m/m', 'm/m'),
                 ('wage growth y/y', 'y/y')],
     'actuals': [{'src': 'bls', 'series': 'CES0500000003', 'kind': 'yoy', 'freq': 'M',
                  'offset': 1, 'unit': 'y/y'},
                 {'src': 'bls', 'series': 'CES0500000003', 'kind': 'mom', 'freq': 'M',
                  'offset': 1, 'unit': 'm/m'}]},
    {'id': 'unemp', 'label': 'Unemployment Rate', 'category': 'labor', 'direction': -1,
     'weight': 1.0, 'scale': 0.2, 'freq': 'M', 'offset': 1,
     'aliases': [('unemployment rate', 'level')],
     'actuals': [{'src': 'bls', 'series': 'LNS14000000', 'kind': 'level', 'freq': 'M',
                  'offset': 1}]},
    {'id': 'claims', 'label': 'Initial Jobless Claims', 'category': 'labor', 'direction': -1,
     'weight': 0.6, 'scale': 15000.0, 'freq': 'W', 'offset': 1,
     'aliases': [('unemployment claims', 'level'), ('initial jobless claims', 'level')],
     'actuals': [{'src': 'fred', 'series': 'ICSA', 'kind': 'level', 'freq': 'W', 'offset': 1}]},
    {'id': 'jolts', 'label': 'JOLTS Job Openings', 'category': 'labor', 'direction': 1,
     'weight': 0.6, 'scale': 300000.0, 'freq': 'M', 'offset': 2,
     'aliases': [('jolts job openings', 'level')],
     'actuals': [{'src': 'bls', 'series': 'JTS000000000000000JOL', 'kind': 'level',
                  'freq': 'M', 'offset': 2, 'value_scale': 1000.0}]},
    {'id': 'adp', 'label': 'ADP Non-Farm', 'category': 'labor', 'direction': 1,
     'weight': 0.9, 'scale': 40000.0, 'freq': 'M', 'offset': 1,
     'aliases': [('adp non-farm employment change', 'level'), ('adp nonfarm employment change',
                                                               'level')],
     'actuals': []},
    {'id': 'nfp', 'label': 'Non-Farm Payroll', 'category': 'labor', 'direction': 1,
     'weight': 1.5, 'scale': 50000.0, 'freq': 'M', 'offset': 1,
     'aliases': [('non-farm employment change', 'level'), ('non-farm payrolls', 'level'),
                 ('nonfarm payrolls', 'level')],
     'actuals': [{'src': 'bls', 'series': 'CES0000000001', 'kind': 'level_change',
                  'freq': 'M', 'offset': 1, 'value_scale': 1000.0}]},
    {'id': 'hpi', 'label': 'House Price Index', 'category': 'housing', 'direction': 1,
     'weight': 0.5, 'scale': 0.3, 'freq': 'M', 'offset': 1,
     'aliases': [('house price index m/m', 'm/m'),
                 ('house price index y/y', 'y/y'),
                 ('hpi m/m', 'm/m'), ('hpi y/y', 'y/y'),
                 ('s&p/cs composite-20 hpi y/y', 'y/y')],
     'actuals': [{'src': 'fred', 'series': 'FHFAUSPI', 'kind': 'mom', 'freq': 'M', 'offset': 1,
                  'unit': 'm/m'}]},
    {'id': 'mba', 'label': 'US MBA Mortgage', 'category': 'housing', 'direction': 1,
     'weight': 0.4, 'scale': 3.0, 'freq': 'M', 'offset': 1,
     'aliases': [('mba mortgage applications', 'level'), ('mba mortgage index', 'level')],
     'actuals': []},
]

BY_ID = {item['id']: item for item in INDICATORS}

# Regime classification: 'I' indicators keep their bearish-on-hot sign in every
# regime; 'G' indicators flip sign in an inflation regime (strong growth data
# becomes hawkish/bearish, weak labor becomes dovish/bullish). `inv` marks
# indicators where a higher print means a weaker economy.
INFLATION_IDS = {'cpi', 'cpi_core', 'ppi', 'pce', 'wage'}
INVERTED_IDS = {'unemp', 'claims'}
CONTEXT_IDS = {'adp', 'hpi', 'mba'}
for _item in INDICATORS:
    _item['regime_type'] = 'I' if _item['id'] in INFLATION_IDS else 'G'
    _item['inv'] = _item['id'] in INVERTED_IDS
    _item['context'] = _item['id'] in CONTEXT_IDS
# Context-only indicators (weak release-day alpha) can never flip a day verdict.
BY_ID['adp']['weight'] = 0.2
BY_ID['hpi']['weight'] = 0.1
BY_ID['mba']['weight'] = 0.1

_cache = {'ff': (0.0, None), 'bls': (0.0, None), 'fred': (0.0, None),
          'te': (0.0, None), 'history': None, 'last_error': {},
          'fomc': None, 'te_backfill': None, 'te_backfill_count': 0,
          'narwhal': (0.0, None), 'narwhal_backfill': None,
          'narwhal_backfill_count': 0, 'intraday': (0.0, None)}
_regime_cache = {'stamp': 0.0, 'dataset': None, 'value': None}


class MacroError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def cache_dir() -> Path:
    base = Path(os.environ.get('ASTRO_CACHE_DIR', 'data/cache'))
    base.mkdir(parents=True, exist_ok=True)
    return base


def reset_state():
    _cache['ff'] = (0.0, None)
    _cache['bls'] = (0.0, None)
    _cache['fred'] = (0.0, None)
    _cache['te'] = (0.0, None)
    _cache['history'] = None
    _cache['last_error'] = {}
    _cache['fomc'] = None
    _cache['te_backfill'] = None
    _cache['te_backfill_count'] = 0
    _cache['narwhal'] = (0.0, None)
    _cache['narwhal_backfill'] = None
    _cache['narwhal_backfill_count'] = 0
    _cache['intraday'] = (0.0, None)
    _regime_cache.update(stamp=0.0, dataset=None, value=None)


def _http_json(url, method='GET', body=None, headers=None, timeout=TIMEOUT):
    data = None
    merged = {'User-Agent': 'AstroTrade-USMacro/1.0', 'Accept': 'application/json'}
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        merged['Content-Type'] = 'application/json'
    if headers:
        merged.update(headers)
    request = Request(url, data=data, headers=merged, method=method)
    with urlopen(request, timeout=timeout) as response:
        raw = response.read().decode('utf-8', 'replace')
    if '<!DOCTYPE' in raw[:200].lower() or '<html' in raw[:200].lower():
        raise MacroError('Upstream returned an HTML block page instead of JSON (rate limit?)')
    return json.loads(raw)


def normalize_title(title):
    text = str(title or '').lower()
    text = text.replace('&', ' and ')
    text = re.sub(r'[^a-z0-9]+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

ALIAS_MAP = {}
for _item in INDICATORS:
    for _alias, _unit in _item['aliases']:
        ALIAS_MAP[normalize_title(_alias)] = (_item['id'], _unit)


def parse_number(value):
    """'7.44M' -> 7440000.0, '4.1%' -> 4.1, '92K' -> 92000.0, '' -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        return number if math.isfinite(number) else None
    text = str(value).strip().replace(',', '')
    if not text or text in {'-', '--', 'N/A', 'n/a'}:
        return None
    multiplier = 1.0
    if text[-1:] in 'kK':
        multiplier, text = 1e3, text[:-1]
    elif text[-1:] in 'mM':
        multiplier, text = 1e6, text[:-1]
    text = text.rstrip('%')
    try:
        number = float(text)
    except ValueError:
        return None
    number *= multiplier
    return number if math.isfinite(number) else None


def _ff_urls():
    raw = os.environ.get('US_MACRO_FF_URLS', '').strip()
    if raw:
        return tuple(part.strip() for part in raw.split(',') if part.strip())
    return DEFAULT_FF_URLS


def fetch_schedule(force=False):
    """Fetch and merge the FF weekly exports. Returns list of raw US events."""
    now = time.time()
    stamp, cached = _cache['ff']
    if not force and cached is not None and now - stamp < FF_TTL:
        return cached
    events_by_key = {}
    errors = []
    for url in _ff_urls():
        try:
            payload = _http_json(url)
        except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
            errors.append(f'{url}: {exc}')
            continue
        if not isinstance(payload, list):
            errors.append(f'{url}: unexpected payload')
            continue
        for raw in payload:
            if not isinstance(raw, dict) or raw.get('country') != 'USD':
                continue
            key = (raw.get('title'), raw.get('date'))
            events_by_key[key] = raw
    if not events_by_key:
        detail = '; '.join(errors) or 'no sources configured'
        _cache['last_error']['ff'] = detail
        if cached is None:
            raise MacroError(f'US macro calendar unavailable ({detail})', 503)
        return cached
    merged = sorted(events_by_key.values(), key=lambda item: item.get('date') or '')
    _cache['ff'] = (now, merged)
    _cache['last_error'].pop('ff', None)
    _snapshot_path = cache_dir() / 'us_macro_ff.json'
    try:
        _snapshot_path.write_text(json.dumps({'fetched_at': now, 'events': merged}),
                                  encoding='utf-8')
    except OSError:
        pass
    return merged


def _load_ff_snapshot():
    try:
        data = json.loads((cache_dir() / 'us_macro_ff.json').read_text(encoding='utf-8'))
        events = data.get('events')
        return events if isinstance(events, list) else None
    except (OSError, ValueError):
        return None


def _month_index(year, month, back):
    index = year * 12 + (month - 1) - back
    return index // 12, index % 12 + 1


def _quarter_key(year, month, back):
    quarter_index = (year * 4 + (month - 1) // 3) - back
    return f'{quarter_index // 4}-Q{quarter_index % 4 + 1}'


def _candidate_refs(freq, offset, release):
    if freq == 'M':
        refs = []
        for back in (offset, offset - 1, offset + 1):
            if back < 0:
                continue
            year, month = _month_index(release.year, release.month, back)
            refs.append(f'{year:04d}-{month:02d}')
        return refs
    if freq == 'Q':
        refs = []
        for back in (offset, offset - 1, offset + 1):
            if back < 0:
                continue
            refs.append(_quarter_key(release.year, release.month, back))
        return refs
    if freq == 'W':
        refs = []
        for days in (5, 6, 4, 7):
            refs.append((release - timedelta(days=days)).isoformat())
        return refs
    return []


def _ref_key_for(freq, key):
    """Normalize a provider date key to the reference-key format."""
    if freq == 'M' and len(key) >= 7 and key[4] == '-':
        return key[:7]
    if freq == 'Q' and len(key) >= 7 and key[4] == '-':
        month = int(key[5:7])
        return f'{key[:4]}-Q{month // 3 + 1}'
    return key


def _series_points(spec):
    """Transform a provider series into {ref_key: value} for one actuals spec."""
    src = spec['src']
    if src == 'bls':
        if not _cache['bls'][1]:
            fetch_bls()
        raw = _cache['bls'][1]
    else:
        if not _cache['fred'][1]:
            fetch_fred()
        raw = _cache['fred'][1]
    if not raw:
        return {}
    series = raw.get(spec['series'])
    if not isinstance(series, list) or not series:
        return {}
    kind = spec.get('kind', 'level')
    scale = float(spec.get('value_scale', 1.0))
    freq = spec.get('freq', 'M')
    points = []
    for key, value in series:
        if value is None or not isinstance(key, str):
            continue
        points.append((_ref_key_for(freq, key), value))
    points.sort(key=lambda item: item[0])
    transformed = []
    for index, (key, value) in enumerate(points):
        if kind == 'level':
            number = value * scale
        elif kind == 'as_is':
            number = value
        elif kind == 'level_change':
            if index == 0:
                continue
            number = (value - points[index - 1][1]) * scale
        elif kind == 'mom':
            if index == 0 or points[index - 1][1] == 0:
                continue
            number = (value / points[index - 1][1] - 1.0) * 100.0
        elif kind == 'yoy':
            lag = 12 if spec.get('freq') == 'M' else (4 if spec.get('freq') == 'Q' else 52)
            if index < lag or points[index - lag][1] == 0:
                continue
            number = (value / points[index - lag][1] - 1.0) * 100.0
        else:
            continue
        if math.isfinite(number):
            transformed.append((key, number))
    return dict(transformed)


def _bls_key(entry):
    period = str(entry.get('period') or '')
    year = entry.get('year')
    if not re.fullmatch(r'M\d{2}', period) or not str(year).isdigit():
        return None
    return f'{int(year):04d}-{period[1:]}'


def fetch_te(force=False):
    """Optional Trading Economics calendar rows (PMI/ADP/MBA actuals).

    Requires TRADINGECONOMICS_API_KEY. The adapter is defensive: any
    unexpected payload is surfaced as an honest error, never guessed at.
    """
    key = os.environ.get('TRADINGECONOMICS_API_KEY', '').strip()
    now = time.time()
    stamp, cached = _cache['te']
    if not key:
        _cache['last_error']['te'] = 'TRADINGECONOMICS_API_KEY not set'
        return cached if cached else {}
    if not force and cached is not None and now - stamp < TE_TTL:
        return cached
    today = datetime.now(timezone.utc).date()
    url = (f'{TE_URL}?c={key}&d1={(today - timedelta(days=7)).isoformat()}'
           f'&d2={(today + timedelta(days=14)).isoformat()}&country=united%20states')
    try:
        payload = _http_json(url)
    except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
        _cache['last_error']['te'] = str(exc)
        return cached if cached else {}
    try:
        rows = _te_ingest(payload, {})
    except MacroError as exc:
        _cache['last_error']['te'] = str(exc)
        return cached if cached else {}
    _cache['te'] = (now, rows)
    _cache['last_error'].pop('te', None)
    return rows


def _te_ingest(payload, rows):
    """Parse TE calendar rows into {(indicator, unit, utc_date): row}. Raises on junk."""
    if isinstance(payload, dict):
        message = (payload.get('Message') or payload.get('Error')
                   or payload.get('error') or json.dumps(payload)[:160])
        raise MacroError(f'Trading Economics: {message}', 502)
    if not isinstance(payload, list):
        raise MacroError('unexpected Trading Economics payload', 502)
    for row in payload:
        if not isinstance(row, dict):
            continue
        country = str(row.get('Country') or '').strip().lower()
        if country and country not in ('united states', 'usa', 'us'):
            continue
        title, date_text = row.get('Event'), row.get('Date')
        actual = parse_number(row.get('Actual'))
        if not title or not date_text or actual is None:
            continue
        mapped = map_event({'title': title})
        if mapped is None:
            continue
        utc_day = str(date_text)[:10]
        if len(utc_day) != 10 or utc_day[4] != '-':
            continue
        rows[(mapped[0], mapped[1], utc_day)] = {
            'actual': actual,
            'forecast': parse_number(row.get('Forecast')),
            'previous': parse_number(row.get('Previous')),
            'forecast_text': row.get('Forecast'),
            'previous_text': row.get('Previous'),
            'title': title,
            'date': str(date_text),
            'importance': row.get('Importance')}
    return rows


def _narwhal_headers(key):
    return {'Authorization': f'Bearer {key}', 'Accept': 'application/json'}


def _narwhal_sleep():
    try:
        seconds = float(os.environ.get('US_MACRO_NARWHAL_SLEEP', '0.15'))
    except ValueError:
        seconds = 0.15
    if seconds > 0:
        time.sleep(seconds)


def _narwhal_importance(raw):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return {3: 'High', 2: 'Medium', 1: 'Low'}.get(int(raw), 'Medium')
    text = str(raw or '').strip().lower()
    if text in ('high', '3'):
        return 'High'
    if text in ('low', '1'):
        return 'Low'
    return 'Medium'


def _narwhal_unit_ok(unit, value):
    """Reject a value whose measure clearly belongs to the other rate."""
    hint = ' '.join(str(value.get(field) or '')
                    for field in ('measure', 'unit', 'transformation')).lower()
    if 'mom' in hint or 'm/m' in hint:
        return unit == 'm/m'
    if 'yoy' in hint or 'y/y' in hint:
        return unit == 'y/y'
    return True


def _narwhal_name_candidate(name):
    """Cheap pre-filter so unmapped releases never cost a detail call."""
    lowered = str(name or '').lower()
    if map_event({'title': name}):
        return True
    return any(hint in lowered for hint in NARWHAL_NAME_HINTS)


def _narwhal_list_page(key, params):
    url = f'{NARWHAL_URL}?{urlencode(params)}'
    payload = _http_json(url, headers=_narwhal_headers(key))
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict):
        items = (payload.get('releases') or payload.get('data')
                 or payload.get('items') or [])
        if not items:
            message = (payload.get('Message') or payload.get('error')
                       or payload.get('message') or json.dumps(payload)[:160])
            raise MacroError(f'Narwhal: {message}', 502)
        cursor = payload.get('next_cursor') or payload.get('nextCursor')
        return items, cursor
    raise MacroError('unexpected Narwhal payload', 502)


def _narwhal_detail_rows(detail, rows):
    """Map one release detail into {(indicator, unit, utc_date): row}.

    Titles route through OUR ALIAS_MAP (never their label rules); only
    confirmed (non-provisional) actuals are accepted.
    """
    release_id = detail.get('release_id') or detail.get('id')
    name = detail.get('name') or detail.get('event')
    at = detail.get('at') or detail.get('date')
    if not release_id or not name or not at:
        return 0
    utc_day = str(at)[:10]
    if len(utc_day) != 10 or utc_day[4] != '-':
        return 0
    added = 0
    for value in detail.get('values') or []:
        if not isinstance(value, dict):
            continue
        if value.get('provisional') in (True, 1, '1', 'true', 'True'):
            continue  # publisher-unconfirmed prints are never scored
        actual = parse_number(value.get('actual'))
        if actual is None:
            continue
        measure = str(value.get('measure') or value.get('concept') or '').strip()
        mapped = None
        for title in (f'{name} {measure}'.strip(), name):
            candidate = map_event({'title': title})
            if candidate and _narwhal_unit_ok(candidate[1], value):
                mapped = candidate
                break
        if mapped is None:
            continue
        rows[(mapped[0], mapped[1], utc_day)] = {
            'actual': actual,
            'forecast': parse_number(value.get('consensus')),
            'previous': parse_number(value.get('previous')),
            'forecast_text': value.get('consensus'),
            'previous_text': value.get('previous'),
            'title': name,
            'date': str(at),
            'impact': _narwhal_importance(detail.get('importance')),
            'importance': detail.get('importance'),
            'version': detail.get('version'),
            'observed_at': detail.get('observed_at'),
            'previous_revised_from': parse_number(
                value.get('previous_revised_from')),
            'release_id': release_id}
        added += 1
    return added


def fetch_narwhal(force=False):
    """Optional Narwhal calendar window (actuals fallback + version metadata).

    Requires NARWHAL_API_KEY. The endpoint is unverifiable from restricted
    sandboxes, so every failure degrades to an honest status error.
    """
    key = os.environ.get('NARWHAL_API_KEY', '').strip()
    now = time.time()
    stamp, cached = _cache['narwhal']
    if not key:
        _cache['last_error']['narwhal'] = 'NARWHAL_API_KEY not set'
        return cached or {}
    if not force and cached is not None and now - stamp < NARWHAL_TTL:
        return cached
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=7)
    end = today + timedelta(days=14)
    rows = {}
    errors = []
    cursor = None
    pages = 0
    details = 0
    while pages < NARWHAL_MAX_PAGES and details < NARWHAL_MAX_DETAILS:
        params = {'countries': 'USA', 'start_date': start.isoformat(),
                  'end_date': end.isoformat(), 'limit': 100}
        if cursor:
            params['cursor'] = cursor
        try:
            items, cursor = _narwhal_list_page(key, params)
        except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
            errors.append(str(exc))
            break
        pages += 1
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get('name') or item.get('event')
            release_id = item.get('release_id') or item.get('id')
            if not release_id or not _narwhal_name_candidate(name):
                continue
            detail_url = f'{NARWHAL_URL}/{release_id}'
            try:
                detail = _http_json(detail_url, headers=_narwhal_headers(key))
            except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
                errors.append(str(exc))
                continue
            if isinstance(detail, dict) and 'values' not in detail                     and not detail.get('release_id'):
                errors.append(str(detail.get('Message') or detail.get('error')
                                  or 'Narwhal detail error'))
                continue
            details += 1
            _narwhal_detail_rows(detail, rows)
            _narwhal_sleep()
        if not cursor:
            break
    _cache['narwhal'] = (now, rows)
    if errors:
        _cache['last_error']['narwhal'] = errors[0][:200]
    else:
        _cache['last_error'].pop('narwhal', None)
    return rows


def backfill_narwhal(force=False):
    """One-time longer Narwhal pull (chunked) to warm history/z-scores."""
    key = os.environ.get('NARWHAL_API_KEY', '').strip()
    if not key:
        return {}
    cached = _cache.get('narwhal_backfill')
    if cached is not None and not force:
        return cached
    days = int(os.environ.get('US_MACRO_NARWHAL_BACKFILL_DAYS',
                              str(NARWHAL_BACKFILL_DAYS_DEFAULT)))
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=max(days, 90))
    rows = dict(_cache['narwhal'][1] or {})
    errors = []
    chunk_start = start
    details_budget = NARWHAL_MAX_DETAILS
    while chunk_start < today and details_budget > 0:
        chunk_end = min(chunk_start + timedelta(days=90), today)
        cursor = None
        pages = 0
        while pages < NARWHAL_MAX_PAGES:
            params = {'countries': 'USA', 'start_date': chunk_start.isoformat(),
                      'end_date': chunk_end.isoformat(), 'limit': 100}
            if cursor:
                params['cursor'] = cursor
            try:
                items, cursor = _narwhal_list_page(key, params)
            except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
                errors.append(str(exc))
                break
            pages += 1
            for item in items:
                if details_budget <= 0:
                    break
                if not isinstance(item, dict):
                    continue
                name = item.get('name') or item.get('event')
                release_id = item.get('release_id') or item.get('id')
                if not release_id or not _narwhal_name_candidate(name):
                    continue
                try:
                    detail = _http_json(f'{NARWHAL_URL}/{release_id}',
                                        headers=_narwhal_headers(key))
                except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
                    errors.append(str(exc))
                    continue
                if not isinstance(detail, dict):
                    continue
                details_budget -= 1
                _narwhal_detail_rows(detail, rows)
                _narwhal_sleep()
            if not cursor:
                break
        chunk_start = chunk_end
    _cache['narwhal'] = (time.time(), rows)
    _cache['narwhal_backfill'] = rows
    if errors:
        _cache['last_error']['narwhal_backfill'] = errors[0][:200]
    else:
        _cache['last_error'].pop('narwhal_backfill', None)
    return rows


def backfill_te(force=False):
    """Pull past TE actual+consensus rows (chunked) to warm-start rolling z.

    Runs once per process; rows merge into the TE attach cache. Insertion into
    history is guarded separately by _backfill_records (coverage dedupe).
    """
    key = os.environ.get('TRADINGECONOMICS_API_KEY', '').strip()
    if not key:
        return {}
    cached = _cache.get('te_backfill')
    if cached is not None and not force:
        return cached
    days = int(os.environ.get('US_MACRO_TE_BACKFILL_DAYS',
                              str(TE_BACKFILL_DAYS_DEFAULT)))
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=max(days, TE_CHUNK_DAYS))
    rows = {}
    errors = []
    chunk_start = start
    while chunk_start < today:
        chunk_end = min(chunk_start + timedelta(days=TE_CHUNK_DAYS), today)
        url = (f'{TE_URL}?c={key}&d1={chunk_start.isoformat()}'
               f'&d2={chunk_end.isoformat()}&country=united%20states')
        try:
            payload = _http_json(url)
            _te_ingest(payload, rows)
        except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
            errors.append(str(exc))
        chunk_start = chunk_end
    # keep the recent window rows too (upcoming-event actuals land there)
    stamp, window = _cache['te']
    if window:
        rows.update(window)
    _cache['te'] = (time.time(), rows)
    _cache['te_backfill'] = rows
    if errors:
        _cache['last_error']['te_backfill'] = errors[0][:200]
    else:
        _cache['last_error'].pop('te_backfill', None)
    return rows


def _backfill_records(rows, schedule, now_ts, prior_history):
    """Turn backfilled TE rows into history records, skipping covered releases."""
    covered = {(event.get('indicator'), event.get('report_date'))
               for event in (prior_history or [])}
    for raw in schedule or []:
        mapped = map_event(raw)
        if mapped:
            covered.add((mapped[0], str(raw.get('date') or '')[:10]))
    out = []
    importance_map = {3: 'High', 2: 'Medium', 1: 'Low'}
    for (indicator_id, unit, day), row in sorted(rows.items(),
                                                 key=lambda item: item[0][2]):
        if (indicator_id, day) in covered:
            continue
        if not row.get('title') or not row.get('date'):
            continue
        impact = row.get('impact')
        if impact not in ('High', 'Medium', 'Low'):
            try:
                impact = importance_map.get(int(row.get('importance') or 2),
                                            'Medium')
            except (TypeError, ValueError):
                impact = 'Medium'
        raw = {'title': row['title'], 'date': row['date'],
               'impact': impact,
               'forecast': row.get('forecast_text') if row.get('forecast_text')
               is not None else row.get('forecast'),
               'previous': row.get('previous_text') if row.get('previous_text')
               is not None else row.get('previous')}
        record = evaluate_event(raw, indicator_id, unit, now_ts, prior_history)
        if not record or not record.get('released') or record.get('actual') is None:
            continue
        record['backfilled'] = True
        covered.add((indicator_id, day))
        out.append(record)
    return out


def fetch_bls(force=False):
    """Batch-fetch BLS series (keyless, one query per cache window)."""
    now = time.time()
    stamp, cached = _cache['bls']
    if not force and cached is not None and now - stamp < PROVIDER_TTL:
        return cached
    series_ids = sorted({spec['series'] for item in INDICATORS for spec in item['actuals']
                         if spec['src'] == 'bls'})
    if not series_ids:
        return {}
    body = {'seriesid': series_ids,
            'startyear': str(datetime.now(timezone.utc).year - 4),
            'endyear': str(datetime.now(timezone.utc).year)}
    try:
        payload = _http_json(BLS_URL, method='POST', body=body)
    except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
        _cache['last_error']['bls'] = str(exc)
        if cached is None:
            return {}
        return cached
    if payload.get('status') != 'REQUEST_SUCCEEDED':
        _cache['last_error']['bls'] = str(payload.get('message') or payload.get('status'))
        if cached is None:
            return {}
        return cached
    result = {}
    for series in (payload.get('Results') or {}).get('series') or []:
        points = []
        for entry in series.get('data') or []:
            key = _bls_key(entry)
            value = parse_number(entry.get('value'))
            if key and value is not None:
                points.append([key, value])
        if points:
            result[series.get('seriesID')] = points
    _cache['bls'] = (now, result)
    _cache['last_error'].pop('bls', None)
    return result


def fetch_fred(force=False):
    key = os.environ.get('FRED_API_KEY', '').strip()
    if not key:
        _cache['last_error']['fred'] = 'FRED_API_KEY not set'
        return {}
    now = time.time()
    stamp, cached = _cache['fred']
    if not force and cached is not None and now - stamp < PROVIDER_TTL:
        return cached
    series_ids = sorted({spec['series'] for item in INDICATORS for spec in item['actuals']
                         if spec['src'] == 'fred'} | {'DGS10'})
    result = {}
    errors = []
    start = (datetime.now(timezone.utc) - timedelta(days=365 * 4)).date().isoformat()
    for series_id in series_ids:
        url = (f'{FRED_URL}?series_id={series_id}&api_key={key}&file_type=json'
               f'&observation_start={start}')
        try:
            payload = _http_json(url)
        except (MacroError, HTTPError, URLError, OSError, ValueError) as exc:
            errors.append(f'{series_id}: {exc}')
            continue
        points = []
        for row in payload.get('observations') or []:
            value = parse_number(row.get('value'))
            date_text = row.get('date')
            if value is not None and isinstance(date_text, str) and len(date_text) >= 7:
                points.append([date_text, value])
        if points:
            result[series_id] = points
        else:
            errors.append(f'{series_id}: no observations')
    if errors and not result:
        _cache['last_error']['fred'] = '; '.join(errors[:3])
        if cached is None:
            return {}
        return cached
    if errors:
        _cache['last_error']['fred'] = '; '.join(errors[:3])
    else:
        _cache['last_error'].pop('fred', None)
    _cache['fred'] = (now, result)
    return result


def _match_actual(spec, release_date, ff_previous):
    """Find the reference period whose transformed value belongs to this release."""
    points = _series_points(spec)
    if not points:
        return None, None
    refs = _candidate_refs(spec.get('freq', 'M'), int(spec.get('offset', 1)), release_date)
    best = None
    for rank, ref in enumerate(refs):
        value = points.get(ref)
        if value is None:
            continue
        distance = None
        if ff_previous is not None:
            predecessor = None
            keys = sorted(points)
            if ref in keys:
                position = keys.index(ref)
                if position > 0:
                    predecessor = points[keys[position - 1]]
            if predecessor is not None:
                distance = abs(predecessor - ff_previous)
        order = (0 if rank == 0 else 1, distance if distance is not None else math.inf)
        if best is None or order < best[0]:
            best = (order, ref, value)
    if best is None:
        return None, None
    return best[1], best[2]


def _attach_actual(event, indicator, unit, release_dt, now_ts):
    """Return (actual, source, ref, extras) or None.

    Priority: official publishers (BLS/FRED) first, then optional
    aggregators (Trading Economics, Narwhal) — a publisher value always
    beats a second-hand one.
    """
    if release_dt.timestamp() > now_ts + 60:
        return None  # never pre-commit an actual before the release time
    forecast = parse_number(event.get('forecast'))
    previous = parse_number(event.get('previous'))
    for spec in indicator['actuals']:
        if spec.get('unit', _default_unit(spec)) != unit:
            continue
        ref, value = _match_actual(spec, release_dt.date(), previous)
        if value is None:
            continue
        return value, spec['src'], ref, None
    utc_day = release_dt.astimezone(timezone.utc).date().isoformat()
    te_rows = _cache['te'][1] or {}
    te_hit = te_rows.get((indicator['id'], unit, utc_day))
    if te_hit is not None:
        return te_hit['actual'], 'te', None, None
    nw_rows = _cache['narwhal'][1] or {}
    nw_hit = nw_rows.get((indicator['id'], unit, utc_day))
    if nw_hit is not None:
        return nw_hit['actual'], 'narwhal', None, {
            'version': nw_hit.get('version'),
            'observed_at': nw_hit.get('observed_at'),
            'previous_revised_from': nw_hit.get('previous_revised_from')}
    return None


def _default_unit(spec):
    kind = spec.get('kind', 'level')
    if kind == 'yoy':
        return 'y/y'
    if kind == 'mom':
        return 'm/m'
    if kind == 'level_change':
        return 'level'
    if spec.get('freq') == 'Q' and kind == 'as_is':
        return 'q/q'
    return 'level'


def rolling_z(prior_surprises, surprise):
    """Standardize a surprise against the indicator's own recent surprises.

    Uses the last up to Z_WINDOW prior surprises (Z_MIN_OBS required);
    returns None until history is deep enough so early data falls back to
    the fixed per-indicator scale.
    """
    priors = [value for value in prior_surprises if value is not None][-Z_WINDOW:]
    if len(priors) < Z_MIN_OBS:
        return None
    mean = sum(priors) / len(priors)
    variance = sum((value - mean) ** 2 for value in priors) / (len(priors) - 1)
    sd = variance ** 0.5
    if not math.isfinite(sd) or sd <= 0:
        return None
    z = surprise / sd
    return z if math.isfinite(z) else None


def score_event(indicator, actual, forecast, previous, impact, z=None):
    """Return (surprise, quality, contribution, norm); z overrides the scale."""
    if actual is None or forecast is None:
        return None, None, None, None
    surprise = actual - forecast
    if z is not None:
        normalized = max(-3.0, min(3.0, z))
    else:
        scale = max(float(indicator['scale']),
                    REL_FRAC * max(abs(forecast), abs(previous or 0.0)))
        normalized = max(-3.0, min(3.0, surprise / scale)) if scale else 0.0
    quality = math.tanh(normalized)
    contribution = (indicator['weight']
                    * IMPACT_MULTIPLIER.get(str(impact or 'Medium'), 0.3)
                    * indicator['direction'] * quality)
    return surprise, quality, contribution, normalized


def evaluate_event(raw, indicator_id, unit, now_ts=None, prior_history=None):
    now_ts = now_ts if now_ts is not None else time.time()
    indicator = BY_ID[indicator_id]
    try:
        release_dt = datetime.fromisoformat(raw.get('date'))
    except (TypeError, ValueError):
        return None
    if release_dt.tzinfo is None:
        release_dt = release_dt.replace(tzinfo=timezone.utc)
    forecast = parse_number(raw.get('forecast'))
    previous = parse_number(raw.get('previous'))
    attached = _attach_actual(raw, indicator, unit, release_dt, now_ts)
    if attached:
        actual, actual_source, ref, extras = attached
    else:
        actual, actual_source, ref, extras = None, None, None, None
    extras = extras or {}
    captured_iso = datetime.fromtimestamp(now_ts, timezone.utc).isoformat()
    z = None
    if actual is not None and forecast is not None:
        priors = [e.get('surprise') for e in (prior_history or [])
                  if e.get('indicator') == indicator_id and e.get('released')
                  and e.get('surprise') is not None
                  and e.get('release_iso', '') < release_dt.isoformat()]
        z = rolling_z(priors, actual - forecast)
    surprise, quality, contribution, norm = score_event(
        indicator, actual, forecast, previous, raw.get('impact'), z=z)
    released = release_dt.timestamp() <= now_ts + 60
    context = bool(indicator.get('context'))
    fired = (not context and norm is not None
             and indicator['weight'] >= FIRE_MIN_WEIGHT and abs(norm) >= FIRE_Z)
    size = (round(min(1.0, indicator['weight'] * abs(norm)), 3)
            if norm is not None else None)
    verdict = 'NEUTRAL'
    if quality is not None:
        oriented = quality * indicator['direction']
        if oriented >= 0.25:
            verdict = 'BUY'
        elif oriented <= -0.25:
            verdict = 'SELL'
    if context and released and actual is not None:
        verdict = 'CONTEXT'
    return {
        'key': f"{indicator_id}|{release_dt.isoformat()}",
        'indicator': indicator_id,
        'label': indicator['label'],
        'title': raw.get('title'),
        'release_iso': release_dt.isoformat(),
        'report_date': str(raw.get('date') or '')[:10],
        'impact': str(raw.get('impact') or 'Medium'),
        'unit': unit,
        'forecast': forecast,
        'previous': previous,
        'actual': actual,
        'actual_source': actual_source,
        'actual_ref': ref,
        'forecast_captured_at': captured_iso if forecast is not None else None,
        'actual_captured_at': captured_iso if actual is not None else None,
        'actual_version': extras.get('version'),
        'actual_observed_at': extras.get('observed_at'),
        'previous_revised_from': extras.get('previous_revised_from'),
        'surprise': surprise,
        'quality': quality,
        'contribution': contribution,
        'direction': indicator['direction'],
        'weight': indicator['weight'],
        'z': z,
        'norm': norm,
        'fired': fired,
        'size': size,
        'context': context,
        'verdict': verdict if released and actual is not None else 'PENDING',
        'released': released,
        'mapped': True,
    }


def map_event(raw):
    unit_pair = ALIAS_MAP.get(normalize_title(raw.get('title')))
    if not unit_pair:
        return None
    return unit_pair


def load_history():
    if _cache['history'] is not None:
        return _cache['history']
    try:
        data = json.loads((cache_dir() / 'us_macro_history.json').read_text(encoding='utf-8'))
        events = data if isinstance(data, list) else []
    except (OSError, ValueError):
        events = []
    _cache['history'] = events
    return events


def save_history(events):
    cutoff = time.time() - HISTORY_DAYS * 86400
    kept = []
    for event in events:
        try:
            stamp = datetime.fromisoformat(event['release_iso']).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        if stamp >= cutoff:
            kept.append(event)
    kept.sort(key=lambda item: item['release_iso'])
    kept = kept[-HISTORY_CAP:]
    _cache['history'] = kept
    try:
        path = cache_dir() / 'us_macro_history.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(kept), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        pass
    return kept


def merge_history(records):
    """Upsert with point-in-time provenance (P1):

    - first-capture stamps are preserved while the value is unchanged, so a
      re-refresh never slides `*_captured_at` forward;
    - a changed released actual is treated as a *revision*: the superseded
      value is pushed onto `versions[]`, `revised`/`previous_revised_from`
      are set, and scoring keeps using the latest official value.
    """
    history = load_history()
    by_key = {event.get('key'): event for event in history}
    for record in records:
        if not record or not record.get('key'):
            continue
        existing = by_key.get(record['key'])
        if existing is None:
            by_key[record['key']] = record
            continue
        # Keep the richer record: an actual never reverts to pending.
        if existing.get('actual') is not None and record.get('actual') is None:
            continue
        merged = dict(record)
        if (merged.get('forecast') == existing.get('forecast')
                and existing.get('forecast_captured_at')):
            merged['forecast_captured_at'] = existing['forecast_captured_at']
        old_actual = existing.get('actual')
        new_actual = merged.get('actual')
        if old_actual is not None and new_actual is not None:
            if old_actual != new_actual:
                # Revision: preserve the superseded value as a version.
                versions = list(existing.get('versions') or [])
                entry = {'captured_at': existing.get('actual_captured_at'),
                         'actual': old_actual,
                         'source': existing.get('actual_source')}
                if existing.get('actual_version') is not None:
                    entry['version'] = existing['actual_version']
                versions.append(entry)
                merged['versions'] = versions[-5:]
                merged['revised'] = True
                merged['previous_revised_from'] = old_actual
            else:
                merged['actual_captured_at'] = (
                    existing.get('actual_captured_at')
                    or merged.get('actual_captured_at'))
                if existing.get('versions'):
                    merged['versions'] = existing['versions']
                if existing.get('revised'):
                    merged['revised'] = True
                if merged.get('previous_revised_from') is None:
                    merged['previous_revised_from'] = existing.get(
                        'previous_revised_from')
                for field in ('actual_version', 'actual_observed_at'):
                    if merged.get(field) is None and existing.get(field) is not None:
                        merged[field] = existing[field]
        by_key[record['key']] = merged
    return save_history(list(by_key.values()))


def refresh(force=False):
    """Fetch schedule + actuals and merge released events into history."""
    schedule = None
    errors = {}
    try:
        schedule = fetch_schedule(force=force)
    except MacroError as exc:
        errors['ff'] = str(exc)
        schedule = _load_ff_snapshot()
    fetch_bls(force=force)
    fetch_fred(force=force)
    fetch_te(force=force)
    fetch_narwhal(force=force)
    now_ts = time.time()
    prior_history = load_history()
    fomc_dates = set()
    for raw in schedule or []:
        if re.search(FOMC_PAT, str(raw.get('title') or '').lower()):
            day = str(raw.get('date') or '')[:10]
            if len(day) == 10 and day[4] == '-':
                fomc_dates.add(day)
    _cache['fomc'] = sorted(fomc_dates)
    backfilled = []
    if os.environ.get('TRADINGECONOMICS_API_KEY', '').strip():
        backfill_rows = backfill_te()
        if backfill_rows:
            backfilled = _backfill_records(backfill_rows, schedule,
                                           now_ts, prior_history)
            _cache['te_backfill_count'] = len(backfilled)
    if os.environ.get('NARWHAL_API_KEY', '').strip():
        narwhal_rows = backfill_narwhal()
        if narwhal_rows:
            nw_records = _backfill_records(
                narwhal_rows, schedule, now_ts, prior_history + backfilled)
            backfilled = backfilled + nw_records
            _cache['narwhal_backfill_count'] = len(nw_records)
    records = []
    others = []
    for raw in schedule or []:
        mapped = map_event(raw)
        if mapped is None:
            if raw.get('title'):
                others.append({'title': raw.get('title'), 'release_iso': raw.get('date'),
                               'impact': raw.get('impact'), 'forecast': raw.get('forecast'),
                               'previous': raw.get('previous'), 'mapped': False})
            continue
        indicator_id, unit = mapped
        record = evaluate_event(raw, indicator_id, unit, now_ts, prior_history)
        if record:
            records.append(record)
    history = merge_history(records + backfilled)
    merged_by_key = {event.get('key'): event for event in history}
    display_events = [merged_by_key.get(record.get('key'), record)
                      for record in records]
    result = {
        'events': display_events,
        'backfilled': backfilled,
        'fomc_days': sorted(fomc_dates),
        'other_us_events': others,
        'history_count': len(history),
        'sources': status_sources(),
    }
    if errors:
        result['errors'] = errors
    if schedule is None and not records:
        raise MacroError(errors.get('ff') or 'US macro calendar unavailable', 503)
    return result


def status_sources():
    states = {}
    for name in ('ff', 'bls', 'fred', 'te', 'narwhal'):
        stamp, payload = _cache[name]
        state = {'fetched': bool(payload), 'cached_at': stamp or None,
                 'error': _cache['last_error'].get(name)}
        if name == 'ff' and payload:
            state['events'] = len(payload)
        if name == 'bls' and payload:
            state['series'] = len(payload)
        if name == 'fred' and payload:
            state['series'] = len(payload)
        if name == 'fred':
            state['configured'] = bool(os.environ.get('FRED_API_KEY', '').strip())
        if name == 'te':
            state['configured'] = bool(
                os.environ.get('TRADINGECONOMICS_API_KEY', '').strip())
            if _cache.get('te_backfill_count'):
                state['backfill'] = _cache['te_backfill_count']
        if name == 'narwhal':
            state['configured'] = bool(
                os.environ.get('NARWHAL_API_KEY', '').strip())
            if _cache.get('narwhal_backfill_count'):
                state['backfill'] = _cache['narwhal_backfill_count']
        states[name] = state
    states['history'] = {'count': len(load_history())}
    return states


def _impact_rank(impact):
    return {'High': 0, 'Medium': 1}.get(impact, 2)


def _conflict_ratio(contributions):
    """min(positive, negative) / total — high means the day's releases disagree."""
    positive = sum(value for value in contributions if value > 0)
    negative = -sum(value for value in contributions if value < 0)
    total = positive + negative
    if total <= 0:
        return 0.0
    return min(positive, negative) / total


def recompute(history, regime_state=None):
    """Read-time authoritative metrics per event key.

    Rolling-z quality (falls back to the fixed scale before Z_MIN_OBS
    observations), regime-adjusted direction/size, and the fire flag.
    """
    flip = regime_state == 'inflation'
    half = 0.5 if regime_state == 'neutral' else 1.0
    out = {}
    for index, event in enumerate(history):
        indicator = BY_ID.get(event.get('indicator'))
        if indicator is None or not event.get('released'):
            continue
        if event.get('surprise') is None or event.get('actual') is None:
            continue
        priors = [e.get('surprise') for e in history[:index]
                  if e.get('indicator') == event['indicator'] and e.get('released')
                  and e.get('surprise') is not None]
        z = rolling_z(priors, event['surprise'])
        _surprise, quality, _base, norm = score_event(
            indicator, event['actual'], event['forecast'], event['previous'],
            event.get('impact'), z=z)
        if quality is None:
            continue
        direction = indicator['direction']
        if flip and indicator['regime_type'] == 'G':
            direction = -direction
        contribution = (indicator['weight']
                        * IMPACT_MULTIPLIER.get(str(event.get('impact') or 'Medium'), 0.3)
                        * direction * quality * half)
        norm_value = norm or 0.0
        out[event['key']] = {
            'quality': quality,
            'z': z,
            'norm': norm_value,
            'oriented': quality * direction,
            'direction': direction,
            'contribution': contribution,
            'fired': (not indicator.get('context')
                      and indicator['weight'] >= FIRE_MIN_WEIGHT
                      and abs(norm_value) >= FIRE_Z),
            'size': round(min(1.0, indicator['weight'] * abs(norm_value)) * half, 3),
            'context': bool(indicator.get('context')),
        }
    return out


def _pearson(xs, ys):
    count = len(xs)
    if count < 2:
        return None
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    sxx = sum((x - mean_x) ** 2 for x in xs)
    syy = sum((y - mean_y) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def detect_regime(returns, delta_yields, threshold=REGIME_THRESHOLD):
    """corr(returns, Δyields) over aligned pairs -> (state, corr).

    Returns (None, None) when the overlap is too short to judge — callers
    must treat that as 'unavailable' (no modifier), never as neutral.
    """
    pairs = [(r, d) for r, d in zip(returns, delta_yields)
             if r is not None and d is not None]
    if len(pairs) < 40:
        return None, None
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    corr = _pearson(xs, ys)
    if corr is None:
        return None, None
    if corr < -threshold:
        state = 'inflation'
    elif corr > threshold:
        state = 'growth'
    else:
        state = 'neutral'
    return state, corr


def asset_returns(dataset_key):
    """Daily returns from a named dataset (last ~65 bars)."""
    from .data import get_dataset
    try:
        bars = get_dataset(dataset_key)
    except Exception:
        return [], 'unknown'
    closes = []
    for bar in bars:
        try:
            closes.append((str(bar['date'])[:10], float(bar['close'])))
        except (KeyError, TypeError, ValueError):
            continue
    closes = closes[-65:]
    returns = []
    for (date_a, close_a), (date_b, close_b) in zip(closes, closes[1:]):
        if close_a and math.isfinite(close_a):
            returns.append((date_b, close_b / close_a - 1.0))
    kind = 'live' if dataset_key.endswith('_live') else 'synthetic'
    return returns, kind


def _fred_series(series_id):
    points = _cache['fred'][1] or {}
    return points.get(series_id) or []


def regime_status(dataset_key=None):
    """Market regime from FRED DGS10 changes vs dataset returns (60d).

    'unavailable' (no key / no overlap) means no modifier is applied.
    """
    now = time.time()
    dataset_key = dataset_key or os.environ.get('MACRO_REGIME_DATASET', 'btc')
    cached = _regime_cache.get('value')
    if (cached is not None and _regime_cache.get('dataset') == dataset_key
            and now - _regime_cache.get('stamp', 0.0) < REGIME_TTL):
        return dict(cached)
    block = {'state': 'unavailable', 'corr': None, 'window': REGIME_WINDOW,
             'threshold': REGIME_THRESHOLD, 'dataset': dataset_key,
             'dataset_kind': None, 'source': 'FRED DGS10 + dataset returns',
             'error': None, 'as_of': datetime.now(timezone.utc).isoformat()}
    if not os.environ.get('FRED_API_KEY', '').strip():
        block['error'] = 'FRED_API_KEY not set'
    else:
        fetch_fred()
        error = _cache['last_error'].get('fred')
        yields = [(str(point[0])[:10], point[1]) for point in _fred_series('DGS10')
                  if point[1] is not None]
        returns, kind = asset_returns(dataset_key)
        block['dataset_kind'] = kind
        if kind == 'synthetic':
            block['note'] = 'dataset is synthetic - regime is illustrative'
        if len(yields) < 41:
            block['error'] = error or 'DGS10 history unavailable'
        else:
            deltas = {}
            for (date_a, value_a), (date_b, value_b) in zip(yields, yields[1:]):
                deltas[date_b] = value_b - value_a
            aligned_r, aligned_d = [], []
            for date_text, ret in returns:
                delta = deltas.get(date_text)
                if delta is not None:
                    aligned_r.append(ret)
                    aligned_d.append(delta)
            state, corr = detect_regime(aligned_r, aligned_d)
            if state is None:
                block['error'] = error or 'not enough overlapping DGS10/dataset days'
            else:
                block['state'] = state
                block['corr'] = round(corr, 4)
                block['source'] = 'corr'
                block['error'] = None
    if block['state'] == 'unavailable':
        # Honest fallback: last released CPI YoY vs MACRO_CPI_REGIME_HI (3.0).
        # Released official data only — below the threshold behaves like 'growth'
        # (base directions, no modifier), so nothing is invented either way.
        hi = float(os.environ.get('MACRO_CPI_REGIME_HI', str(CPI_REGIME_HI_DEFAULT)))
        latest = None
        for event in load_history():
            if (event.get('indicator') == 'cpi' and event.get('released')
                    and event.get('unit') == 'y/y'
                    and event.get('actual') is not None):
                if latest is None or event.get('report_date', '') > latest['report_date']:
                    latest = event
        if latest is not None:
            actual = float(latest['actual'])
            block['state'] = 'inflation' if actual > hi else 'growth'
            block['source'] = 'cpi_level'
            block['cpi_yoy'] = round(actual, 3)
            block['cpi_date'] = latest.get('report_date')
            block['note'] = (f'last CPI YoY {actual:.1f}% vs {hi:g}% threshold '
                             '(correlation regime unavailable)')
            block['error'] = None
        else:
            block['error'] = block.get('error') or 'no released CPI in history'
    _regime_cache.update(stamp=now, dataset=dataset_key, value=block)
    return dict(block)


def _composite_block(history, recomputed, asof_date, regime_state):
    """7-day half-life composite over the last COMPOSITE_WINDOW_DAYS."""
    try:
        asof = datetime.fromisoformat(asof_date).date()
    except (TypeError, ValueError):
        return None
    numerator = denominator = 0.0
    for event in history:
        if not event.get('released') or event.get('surprise') is None:
            continue
        metrics = recomputed.get(event['key'])
        if metrics is None or metrics['context']:
            continue
        try:
            report = datetime.fromisoformat(str(event.get('report_date'))).date()
        except (TypeError, ValueError):
            continue
        age = (asof - report).days
        if age < 0 or age > COMPOSITE_WINDOW_DAYS:
            continue
        decay = 0.5 ** (age / COMPOSITE_HALF_LIFE)
        weight = (event.get('weight') or 0.0) * IMPACT_MULTIPLIER.get(
            str(event.get('impact') or 'Medium'), 0.3)
        numerator += weight * metrics['oriented'] * decay
        denominator += weight * decay
    if denominator <= 0:
        return {'score': None, 'verdict': None,
                'half_life_days': COMPOSITE_HALF_LIFE,
                'window_days': COMPOSITE_WINDOW_DAYS}
    score = numerator / denominator
    if regime_state == 'neutral':
        score *= 0.5
    score = max(-1.0, min(1.0, score))
    if score >= COMPOSITE_THRESHOLD:
        verdict = 'BUY'
    elif score <= -COMPOSITE_THRESHOLD:
        verdict = 'SELL'
    else:
        verdict = 'NEUTRAL'
    return {'score': round(score, 4), 'verdict': verdict,
            'half_life_days': COMPOSITE_HALF_LIFE,
            'window_days': COMPOSITE_WINDOW_DAYS}


def _bundle_block(released, recomputed):
    """Same-minute release bundles summed (labor reports, CPI pair, ...)."""
    buckets = {}
    for event in released:
        buckets.setdefault(event['release_iso'][:16], []).append(event)
    bundles = []
    for minute, members in sorted(buckets.items()):
        if len(members) < 2:
            continue
        total = sum(recomputed.get(event['key'], {}).get('contribution', 0.0)
                    for event in members)
        if total >= BUY_THRESHOLD:
            verdict = 'BUY'
        elif total <= SELL_THRESHOLD:
            verdict = 'SELL'
        else:
            verdict = 'NEUTRAL'
        bundles.append({'release_minute': minute, 'count': len(members),
                        'members': [event['label'] for event in members],
                        'contribution': round(total, 4), 'verdict': verdict})
    return bundles


def _daily_context(dataset_key, before_date):
    """EMA200 + ATR14 from daily bars strictly before the release day."""
    from .data import get_dataset
    try:
        bars = get_dataset(dataset_key)
    except Exception:
        return None
    rows = []
    for bar in bars:
        day = str(bar.get('date') or '')[:10]
        if not day or day >= before_date:
            continue
        try:
            close = float(bar['close'])
            high = float(bar.get('high', close))
            low = float(bar.get('low', close))
        except (TypeError, ValueError):
            continue
        if math.isfinite(close):
            rows.append((high, low, close))
    if not rows:
        return None
    kind = 'live' if dataset_key.endswith('_live') else 'synthetic'
    ema = None
    if len(rows) >= 200:
        ema = rows[0][2]
        k = 2.0 / 201.0
        for _high, _low, close in rows:
            ema = close * k + ema * (1.0 - k)
    atr = None
    if len(rows) >= 15:
        trs = []
        for index in range(1, len(rows)):
            high, low, close = rows[index]
            prev_close = rows[index - 1][2]
            trs.append(max(high - low, abs(high - prev_close),
                           abs(low - prev_close)))
        atr = sum(trs[-14:]) / 14.0
    return {'ema200': ema, 'atr14': atr, 'close': rows[-1][2],
            'bars': len(rows), 'dataset_kind': kind}


def _plan_sizing(entry, atr):
    """ATR stop distance + leverage cap (informational risk framing)."""
    if not entry or not atr or atr <= 0 or entry <= 0:
        return None, None, None
    distance = PLAN_ATR_MULT * atr
    risk_fraction = distance / entry
    leverage = min(PLAN_RISK_PCT / risk_fraction, PLAN_MAX_LEV) \
        if risk_fraction > 0 else None
    return distance, leverage, risk_fraction


def _intraday_opens(release_ts):
    """Recent 15m opens for the confirm window; (None, reason) when impossible."""
    now = time.time()
    age_days = (now - release_ts) / 86400.0
    if age_days < PLAN_CONFIRM_MIN / 1440.0:
        return None, 'confirm pending (entry not reached)'
    if age_days > INTRADAY_LOOKBACK_DAYS:
        return None, 'intraday history window exceeded'
    stamp, cached = _cache['intraday']
    if cached is None or now - stamp > 600:
        from .live import fetch_live_series
        dataset = os.environ.get('MACRO_PLAN_DATASET', 'btc_live')
        try:
            bars = fetch_live_series(dataset, tf=PLAN_TF, days=14,
                                     allow_synthetic=False)
        except Exception:
            bars = []
        _cache['intraday'] = (now, bars or [])
        cached = bars or []
    if not cached:
        return None, 'intraday prices unavailable'
    return cached, None


def _confirm_state(release_ts, side, bars):
    """Did BTC already move in the signal direction in the first 15 minutes?"""
    t0 = release_ts
    t1 = release_ts + PLAN_CONFIRM_MIN * 60

    def open_asof_after(ts):
        for bar in bars:
            moment = bar.get('date')
            try:
                epoch = moment.timestamp() if hasattr(moment, 'timestamp') \
                    else datetime.fromisoformat(str(moment)).timestamp()
            except (TypeError, ValueError):
                continue
            if epoch >= ts:
                try:
                    return float(bar.get('open', bar.get('close')))
                except (TypeError, ValueError):
                    return None
        return None

    entry = open_asof_after(t0)
    later = open_asof_after(t1)
    if not entry or not later or entry <= 0:
        return {'state': 'unavailable', 'reaction': None, 'entry': None,
                'error': 'confirm bars unavailable'}
    reaction = later / entry - 1.0
    agree = (reaction > 0) if side > 0 else (reaction < 0)
    return {'state': 'agree' if agree else 'disagree',
            'reaction': round(reaction, 6), 'entry': entry, 'error': None}


def _trade_plan(date_text, released, recomputed, verdict, gates_block):
    """Mode A plan for the day's dominant release (informational, not advice)."""
    if verdict not in ('BUY', 'SELL'):
        return None
    candidates = [event for event in released
                  if not recomputed[event['key']]['context']]
    if not candidates:
        return None
    primary = max(candidates,
                  key=lambda event: abs(recomputed[event['key']]['contribution']))
    metrics = recomputed[primary['key']]
    side = 1 if verdict == 'BUY' else -1
    try:
        release_ts = datetime.fromisoformat(primary['release_iso']).timestamp()
    except (TypeError, ValueError):
        return None
    dataset = os.environ.get('MACRO_REGIME_DATASET', 'btc')
    ctx = _daily_context(dataset, date_text)
    trend_state = 'unavailable'
    ema = atr = ref_close = None
    dataset_kind = None
    if ctx:
        dataset_kind = ctx.get('dataset_kind')
        ema = ctx.get('ema200')
        atr = ctx.get('atr14')
        ref_close = ctx.get('close')
        if ema is not None and ref_close is not None:
            trend_state = 'above' if ref_close >= ema else 'below'
    bars, confirm_error = _intraday_opens(release_ts)
    if confirm_error:
        confirm = {'state': 'unavailable', 'reaction': None, 'entry': None,
                   'error': confirm_error}
    else:
        confirm = _confirm_state(release_ts, side, bars)
    entry = confirm.get('entry')
    distance, leverage, risk_fraction = _plan_sizing(entry, atr)
    stop = None
    if distance and entry:
        stop = {'distance': round(distance, 2),
                'long': round(entry - distance, 2),
                'short': round(entry + distance, 2)}
    plan_gates = list(gates_block.get('reasons') or [])
    if confirm['state'] == 'disagree':
        plan_gates.append('15m confirm disagrees')
    elif confirm['state'] == 'unavailable':
        plan_gates.append(f"15m confirm unavailable ({confirm.get('error')})")
    if trend_state == 'unavailable':
        plan_gates.append('daily trend unavailable')
    elif side > 0 and trend_state == 'below':
        plan_gates.append('below daily EMA200 (long blocked)')
    elif side < 0 and trend_state == 'above':
        plan_gates.append('above daily EMA200 (short blocked)')
    return {
        'release_iso': primary['release_iso'],
        'label': primary['label'],
        'indicator': primary['indicator'],
        'side': side,
        'entry_offset_min': PLAN_CONFIRM_MIN,
        'confirm': confirm,
        'trend': {'state': trend_state,
                  'ema200': round(ema, 2) if ema is not None else None,
                  'atr14': round(atr, 2) if atr is not None else None,
                  'ref_close': round(ref_close, 2) if ref_close is not None else None,
                  'dataset': dataset, 'dataset_kind': dataset_kind},
        'entry': round(entry, 2) if entry else None,
        'stop': stop,
        'sizing': {'risk_pct': PLAN_RISK_PCT, 'max_lev': PLAN_MAX_LEV,
                   'suggested_lev': round(leverage, 2)
                   if leverage is not None else None,
                   'risk_fraction': round(risk_fraction, 5)
                   if risk_fraction is not None else None},
        'gates': plan_gates,
        'tradable': not plan_gates,
        'note': 'informational plan, not financial advice',
    }


def day_signal(date_text, history=None, regime=None):
    history = history if history is not None else load_history()
    regime_block = regime if isinstance(regime, dict) else regime_status()
    regime_state = regime_block.get('state')
    if regime_state not in ('inflation', 'growth', 'neutral'):
        regime_state = None
    recomputed = recompute(history, regime_state)
    released = [event for event in history
                if event.get('report_date') == date_text and event.get('released')
                and event['key'] in recomputed]
    if not released:
        return None
    # Context-only rows are displayed but never enter the day net (A4).
    net = sum(recomputed[event['key']]['contribution'] for event in released
              if not recomputed[event['key']]['context'])
    if net >= BUY_THRESHOLD:
        verdict = 'BUY'
    elif net <= SELL_THRESHOLD:
        verdict = 'SELL'
    else:
        verdict = 'NEUTRAL'
    confidence = min(99, round(100 * abs(net) / (abs(net) + 0.9)))
    contributors = []
    for event in released:
        metrics = recomputed[event['key']]
        if metrics['context']:
            event_verdict = 'CONTEXT'
        elif metrics['oriented'] >= 0.25:
            event_verdict = 'BUY'
        elif metrics['oriented'] <= -0.25:
            event_verdict = 'SELL'
        else:
            event_verdict = 'NEUTRAL'
        contributors.append(
            {'label': event['label'], 'indicator': event['indicator'],
             'contribution': round(metrics['contribution'], 4),
             'verdict': event_verdict, 'actual': event['actual'],
             'forecast': event['forecast'], 'surprise': event['surprise'],
             'unit': event['unit'], 'impact': event['impact'],
             'z': round(metrics['z'], 3) if metrics['z'] is not None else None,
             'fired': metrics['fired'], 'size': metrics['size'],
             'context': metrics['context']})
    contributors.sort(key=lambda item: -abs(item['contribution']))
    # Trade gates (ported semantics: cluster floor, conflict share, FOMC day,
    # no-trade band) — informational; the verdict itself never changes.
    scored_main = [recomputed[event['key']] for event in released
                   if not recomputed[event['key']]['context']]
    net_values = [metrics['contribution'] for metrics in scored_main]
    conflict = _conflict_ratio(net_values)
    cluster_weight = sum(BY_ID[event['indicator']]['weight'] for event in released
                         if not recomputed[event['key']]['context'])
    fomc_day = date_text in (_cache.get('fomc') or [])
    reasons = []
    if cluster_weight < MIN_CLUSTER_WEIGHT - 1e-9:
        reasons.append(f'cluster weight {cluster_weight:.2f} < {MIN_CLUSTER_WEIGHT:g}')
    if conflict > CONFLICT_MAX:
        reasons.append(f'releases conflict {conflict:.2f} > {CONFLICT_MAX:g}')
    if fomc_day:
        reasons.append('FOMC day')
    if verdict == 'NEUTRAL':
        reasons.append('score inside no-trade band')
    gates = {'tradable': not reasons, 'reasons': reasons,
             'conflict': round(conflict, 3),
             'cluster_weight': round(cluster_weight, 3),
             'fomc_day': fomc_day}
    plan = _trade_plan(date_text, released, recomputed, verdict, gates)
    return {'date': date_text, 'verdict': verdict, 'score': round(net, 4),
            'confidence': confidence, 'released': len(released),
            'contributors': contributors,
            'bundles': _bundle_block(released, recomputed),
            'regime': regime_block,
            'composite': _composite_block(history, recomputed, date_text,
                                          regime_state),
            'gates': gates,
            'plan': plan}


def latest_signal():
    history = load_history()
    dates = sorted({event['report_date'] for event in history
                    if event.get('released') and event.get('contribution') is not None},
                   reverse=True)
    for date_text in dates[:7]:
        signal = day_signal(date_text, history)
        if signal:
            return signal
    return None


def heatmap(days=30):
    history = load_history()
    regime_block = regime_status()
    regime_state = regime_block.get('state')
    if regime_state not in ('inflation', 'growth', 'neutral'):
        regime_state = None
    recomputed = recompute(history, regime_state)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).date().isoformat()
    cells_by = {}
    dates = set()
    for event in history:
        metrics = recomputed.get(event['key'])
        if metrics is None:
            continue
        if event['report_date'] < cutoff:
            continue
        dates.add(event['report_date'])
        oriented = metrics['oriented']
        if metrics['context']:
            verdict = 'CONTEXT'
        elif oriented >= 0.25:
            verdict = 'BUY'
        elif oriented <= -0.25:
            verdict = 'SELL'
        else:
            verdict = 'NEUTRAL'
        existing = cells_by.get((event['indicator'], event['report_date']))
        if existing is None or abs(oriented) >= abs(existing['score']):
            cells_by[(event['indicator'], event['report_date'])] = {
                'score': round(oriented, 4), 'actual': event['actual'],
                'forecast': event['forecast'], 'surprise': event['surprise'],
                'unit': event['unit'], 'verdict': verdict,
                'fired': metrics['fired'], 'size': metrics['size'],
                'z': round(metrics['z'], 3) if metrics['z'] is not None else None,
                'label': event['label'], 'title': event['title']}
    dates_sorted = sorted(dates)
    cells = [{'indicator': key[0], 'date': key[1], **value}
             for key, value in cells_by.items()]
    return {'days': int(days), 'dates': dates_sorted,
            'indicators': [{'id': item['id'], 'label': item['label'],
                            'category': item['category']} for item in INDICATORS],
            'cells': cells}


def calendar(days_back=7):
    refreshed = refresh()
    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=int(days_back))).isoformat()
    events = [event for event in refreshed['events'] if event['report_date'] >= start]
    events.sort(key=lambda item: item['release_iso'])
    refreshed['events'] = events
    return refreshed


def status():
    try:
        refreshed = refresh()
        return {'ok': True, 'sources': refreshed['sources'],
                'history_count': refreshed['history_count'],
                'errors': refreshed.get('errors')}
    except MacroError as exc:
        return {'ok': False, 'error': str(exc), 'sources': status_sources(),
                'history_count': len(load_history())}

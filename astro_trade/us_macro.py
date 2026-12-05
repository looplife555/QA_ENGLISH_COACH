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

# alias (normalized title, unit) -> indicator id. Matching is exact after
# normalization so "CPI m/m" never silently scores as the CPI y/y row.
INDICATORS = [
    {'id': 'gdp', 'label': 'GDP Growth QoQ', 'category': 'growth', 'direction': 1,
     'weight': 1.2, 'scale': 0.4, 'freq': 'Q', 'offset': 1,
     'aliases': [('gdp q/q', 'q/q'), ('real gdp q/q', 'q/q')],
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
     'aliases': [('house price index m/m', 'm/m'), ('house price index y/y', 'y/y')],
     'actuals': [{'src': 'fred', 'series': 'FHFAUSPI', 'kind': 'mom', 'freq': 'M', 'offset': 1,
                  'unit': 'm/m'}]},
    {'id': 'mba', 'label': 'US MBA Mortgage', 'category': 'housing', 'direction': 1,
     'weight': 0.4, 'scale': 3.0, 'freq': 'M', 'offset': 1,
     'aliases': [('mba mortgage applications', 'level'), ('mba mortgage index', 'level')],
     'actuals': []},
]

BY_ID = {item['id']: item for item in INDICATORS}
_cache = {'ff': (0.0, None), 'bls': (0.0, None), 'fred': (0.0, None), 'history': None,
          'last_error': {}}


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
    _cache['history'] = None
    _cache['last_error'] = {}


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
        raw = _cache['bls'][1]
    else:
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
                         if spec['src'] == 'fred'})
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
        return value, spec['src'], ref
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


def score_event(indicator, actual, forecast, previous, impact):
    if actual is None or forecast is None:
        return None, None, None
    surprise = actual - forecast
    scale = max(float(indicator['scale']),
                REL_FRAC * max(abs(forecast), abs(previous or 0.0)))
    normalized = max(-3.0, min(3.0, surprise / scale)) if scale else 0.0
    quality = math.tanh(normalized)
    contribution = (indicator['weight']
                    * IMPACT_MULTIPLIER.get(str(impact or 'Medium'), 0.3)
                    * indicator['direction'] * quality)
    return surprise, quality, contribution


def evaluate_event(raw, indicator_id, unit, now_ts=None):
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
        actual, actual_source, ref = attached
    else:
        actual, actual_source, ref = None, None, None
    surprise, quality, contribution = score_event(indicator, actual, forecast, previous,
                                                 raw.get('impact'))
    released = release_dt.timestamp() <= now_ts + 60
    verdict = 'NEUTRAL'
    if quality is not None:
        oriented = quality * indicator['direction']
        if oriented >= 0.25:
            verdict = 'BUY'
        elif oriented <= -0.25:
            verdict = 'SELL'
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
        'surprise': surprise,
        'quality': quality,
        'contribution': contribution,
        'direction': indicator['direction'],
        'weight': indicator['weight'],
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
    history = load_history()
    by_key = {event.get('key'): event for event in history}
    for record in records:
        if not record or not record.get('key'):
            continue
        existing = by_key.get(record['key'])
        # Keep the richer record: an actual never reverts to pending.
        if existing and existing.get('actual') is not None and record.get('actual') is None:
            continue
        by_key[record['key']] = record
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
    now_ts = time.time()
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
        record = evaluate_event(raw, indicator_id, unit, now_ts)
        if record:
            records.append(record)
    history = merge_history(records)
    result = {
        'events': records,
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
    for name in ('ff', 'bls', 'fred'):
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
        states[name] = state
    states['history'] = {'count': len(load_history())}
    return states


def _impact_rank(impact):
    return {'High': 0, 'Medium': 1}.get(impact, 2)


def day_signal(date_text, history=None):
    history = history if history is not None else load_history()
    released = [event for event in history
                if event.get('report_date') == date_text and event.get('released')
                and event.get('contribution') is not None]
    if not released:
        return None
    net = sum(event['contribution'] for event in released)
    if net >= BUY_THRESHOLD:
        verdict = 'BUY'
    elif net <= SELL_THRESHOLD:
        verdict = 'SELL'
    else:
        verdict = 'NEUTRAL'
    confidence = min(99, round(100 * abs(net) / (abs(net) + 0.9)))
    contributors = sorted(
        ({'label': event['label'], 'indicator': event['indicator'],
          'contribution': round(event['contribution'], 4),
          'verdict': event['verdict'], 'actual': event['actual'],
          'forecast': event['forecast'], 'surprise': event['surprise'],
          'unit': event['unit'], 'impact': event['impact']}
         for event in released),
        key=lambda item: -abs(item['contribution']))
    return {'date': date_text, 'verdict': verdict, 'score': round(net, 4),
            'confidence': confidence, 'released': len(released),
            'contributors': contributors}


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
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).date().isoformat()
    cells_by = {}
    dates = set()
    for event in history:
        if not event.get('released') or event.get('quality') is None:
            continue
        if event['report_date'] < cutoff:
            continue
        dates.add(event['report_date'])
        oriented = event['quality'] * event['direction']
        existing = cells_by.get((event['indicator'], event['report_date']))
        if existing is None or abs(oriented) >= abs(existing['score']):
            cells_by[(event['indicator'], event['report_date'])] = {
                'score': round(oriented, 4), 'actual': event['actual'],
                'forecast': event['forecast'], 'surprise': event['surprise'],
                'unit': event['unit'], 'verdict': event['verdict'],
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

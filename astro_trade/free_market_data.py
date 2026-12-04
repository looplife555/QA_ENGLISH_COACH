"""Public/free market-data adapters with explicit limitations and no fallback."""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ALPHA_VANTAGE_URL = 'https://www.alphavantage.co/query'


class MarketDataError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def validate_equity_symbol(symbol):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9._-]{0,19}', symbol):
        raise MarketDataError('Invalid equity symbol', 400)
    return symbol


def parse_alpha_daily(data):
    if not isinstance(data, dict):
        raise MarketDataError('Unexpected Alpha Vantage response')
    if 'Note' in data or 'Information' in data:
        raise MarketDataError('Alpha Vantage quota, demo-key or plan limit reached; try later or configure your own key.', 429)
    if 'Error Message' in data:
        raise MarketDataError('Alpha Vantage rejected the symbol or request.', 400)
    series = data.get('Time Series (Daily)')
    if not isinstance(series, dict) or not series:
        raise MarketDataError('No daily equity bars returned by Alpha Vantage')
    bars = []
    try:
        for day, row in series.items():
            day = date.fromisoformat(day).isoformat()
            if not isinstance(row, dict):
                raise ValueError('bad row')
            values = {name: float(row[field]) for name, field in
                      [('open', '1. open'), ('high', '2. high'), ('low', '3. low'),
                       ('close', '4. close'), ('volume', '5. volume')]}
            if any(not math.isfinite(value) for value in values.values()):
                raise ValueError('non-finite value')
            if (min(values['open'], values['high'], values['low'], values['close']) <= 0
                    or values['volume'] < 0 or values['low'] > values['high']
                    or not values['low'] <= values['open'] <= values['high']
                    or not values['low'] <= values['close'] <= values['high']):
                raise ValueError('invalid OHLCV values')
            bars.append({'date': day, **values})
    except (ValueError, TypeError, KeyError, OverflowError):
        raise MarketDataError('Invalid daily bar in Alpha Vantage response') from None
    bars.sort(key=lambda bar: bar['date'])
    return bars[-100:]


def fetch_alpha_daily(symbol):
    symbol = validate_equity_symbol(symbol)
    # The public demo key is suitable for IBM only. A user's own free key is
    # read locally from an environment variable, never accepted in a URL/UI.
    key = os.environ.get('ALPHAVANTAGE_API_KEY', '').strip() or 'demo'
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', key):
        raise MarketDataError('Invalid local Alpha Vantage key configuration', 500)
    params = urlencode({'function': 'TIME_SERIES_DAILY', 'symbol': symbol,
                        'outputsize': 'compact', 'apikey': key})
    req = Request(f'{ALPHA_VANTAGE_URL}?{params}',
                  headers={'User-Agent': 'AstroTrade/1.0', 'Accept': 'application/json'})
    try:
        with urlopen(req, timeout=8) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise MarketDataError('Alpha Vantage response is too large')
        data = json.loads(raw)
    except (HTTPError, URLError, OSError, ValueError) as exc:
        # No exception string: HTTP errors can include the upstream key URL.
        if isinstance(exc, MarketDataError):
            raise
        raise MarketDataError('Alpha Vantage is unavailable or returned invalid data') from None
    return symbol, parse_alpha_daily(data)

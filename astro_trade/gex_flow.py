"""GEX (gamma exposure), order flow around key levels, options whale alerts.

Free real-time sources for the crypto market (no API keys):
  * **Deribit public REST** — option book summaries (mark IV, open interest,
    volume, mark price) and recent option trades for BTC/ETH/SOL. Drives the
    three GEX modes and the whale alerts.
  * **Binance public data-api** — aggregate spot trades (via
    `orderflow.fetch_binance_snapshot`) for the order flow around the GEX
    key levels.

GEX modes:
  ``0dte``      OI-weighted gamma of expiries within the next 24 hours.
  ``synthetic`` gamma weighted by recent trade volume instead of stored OI —
                positioning inferred from live flow, fresh without waiting
                for OI updates.
  ``static``    OI-weighted gamma across all expiries, frozen at the first
                fetch of each UTC day (stable reference levels).

Math (see GEX_FLOW.md):
  Black-Scholes gamma per BTC:  Γ = φ(d1) / (S · σ · √T)     [1/$]
  signed strike exposure per 1% spot move:
      gex = ± weight × Γ × S² × 0.01        [$ per 1% move; calls +, puts −]
  Deribit option amounts are denominated in BTC, so no contract multiplier.

Whale alerts: option trades whose underlying notional
  (amount BTC × index price) ≥ ASTRO_GEX_WHALE_USD (default $250,000).

Mock mode: `ASTRO_GEX_MOCK=1` serves a deterministic seeded chain, trades
and flow so the dashboard and tests work without network egress. Every
mock payload is labelled ``source: "mock"`` and never mixed with live data.

All network access goes through the `_http_json` / `_binance_trades` seams
so tests can patch them.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

DERIBIT_URL = 'https://www.deribit.com/api/v2/public'
SUPPORTED = ('BTC', 'ETH', 'SOL')
BINANCE_SYMBOL = {'BTC': 'BTCUSDT', 'ETH': 'ETHUSDT', 'SOL': 'SOLUSDT'}

TTL_CHAIN = 45.0        # seconds: option book summary
TTL_WHALES = 4.0        # seconds: recent option trades
TTL_FLOW = 12.0         # seconds: Binance trades for level flow
MIN_GAP_CHAIN = 2.0     # pacing between chain calls
MIN_GAP_WHALES = 2.0
MIN_GAP_FLOW = 5.0

DEFAULT_WHALE_USD = 250_000.0
DEFAULT_BAND_PCT = 0.15
FLOW_LEVELS_MAX = 8
T_FLOOR_YEARS = 1.0 / (365.0 * 24.0)     # 1 hour: keeps 0DTE gamma finite
IV_FLOOR = 0.01

_MONTHS = {m: i + 1 for i, m in enumerate(
    ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN',
     'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'))}
_INSTRUMENT_RE = re.compile(
    r'^([A-Z]{2,10})-(\d{1,2})([A-Z]{3})(\d{2})-([\d.]+)-([CP])$')


class GexError(ValueError):
    """Upstream or input failure. `status` is the HTTP status to report."""
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


_cache: dict[str, tuple[float, object]] = {}
_last_call: dict[str, float] = {}
_static_snapshots: dict[str, tuple[str, dict]] = {}


# --------------------------------------------------------------- helpers ----

def mock_enabled() -> bool:
    return os.environ.get('ASTRO_GEX_MOCK', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def whale_threshold() -> float:
    raw = os.environ.get('ASTRO_GEX_WHALE_USD', '').strip()
    if not raw:
        return DEFAULT_WHALE_USD
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_WHALE_USD
    return value if value > 0 else DEFAULT_WHALE_USD


def validate_symbol(symbol) -> str:
    text = str(symbol or '').strip().upper()
    if text not in SUPPORTED:
        raise GexError(
            f'symbol must be one of {", ".join(SUPPORTED)}', status=400)
    return text


def validate_mode(mode) -> str:
    text = str(mode or '0dte').strip().lower()
    if text not in ('0dte', 'synthetic', 'static'):
        raise GexError('mode must be 0dte, synthetic or static', status=400)
    return text


def _pace(name: str, gap: float) -> None:
    now = time.monotonic()
    wait = _last_call.get(name, 0.0) + gap - now
    if wait > 0:
        time.sleep(wait)
    _last_call[name] = time.monotonic()


def _cached(key: str, ttl: float):
    entry = _cache.get(key)
    if entry and entry[0] > time.monotonic():
        return entry[1]
    return None


def _store(key: str, ttl: float, data) -> None:
    _cache[key] = (time.monotonic() + ttl, data)


def _http_json(path: str, params: dict | None = None, timeout: float = 8.0):
    """GET JSON from a public endpoint (patchable seam for tests)."""
    url = f'{DERIBIT_URL}/{path}'
    if params:
        url = f'{url}?{urlencode(params)}'
    req = Request(url, headers={
        'User-Agent': 'AstroTrade/1.0', 'Accept': 'application/json'})
    try:
        with urlopen(req, timeout=timeout) as response:
            return json.loads(response.read(3_000_001))
    except (HTTPError, URLError, OSError, ValueError) as exc:
        raise GexError(
            f'Deribit {path} unavailable ({type(exc).__name__})') from None


def _binance_trades(symbol: str):
    """Recent aggregate trades for the flow band (patchable seam)."""
    from .orderflow import fetch_binance_snapshot, OrderFlowError
    try:
        _binance, trades, _book = fetch_binance_snapshot(
            BINANCE_SYMBOL[symbol])
        return trades
    except OrderFlowError as exc:
        raise GexError(f'Binance flow unavailable ({exc})') from None


def reset_state() -> None:
    """Clear caches and the frozen static snapshot (tests)."""
    _cache.clear()
    _last_call.clear()
    _static_snapshots.clear()


# ------------------------------------------------------------ instruments ----

def parse_instrument(name: str) -> dict:
    """`BTC-27DEC24-100000-C` -> currency/expiry/strike/right."""
    match = _INSTRUMENT_RE.match(str(name or '').strip().upper())
    if not match:
        raise GexError(f'unparsable instrument name: {name!r}', status=400)
    currency, day, mon, year, strike, right = match.groups()
    month = _MONTHS.get(mon)
    if month is None:
        raise GexError(f'unparsable expiry month in {name!r}', status=400)
    try:
        # Instrument names carry only the date; Deribit daily options
        # settle at 08:00 UTC, so interpret the date as 08:00 UTC.
        expiry = datetime(2000 + int(year), month, int(day), 8, 0,
                          tzinfo=timezone.utc)
    except ValueError as exc:
        raise GexError(f'unparsable expiry in {name!r}', status=400) from exc
    try:
        strike_value = float(strike)
    except ValueError as exc:
        raise GexError(f'unparsable strike in {name!r}', status=400) from exc
    return {'currency': currency, 'expiry_ms': int(expiry.timestamp() * 1000),
            'expiry': expiry.date().isoformat(), 'strike': strike_value,
            'right': 'call' if right == 'C' else 'put'}


def gamma_bs(spot: float, strike: float, t_years: float, iv: float) -> float:
    """Black-Scholes gamma per1 unit of underlying (call == put)."""
    if spot <= 0 or strike <= 0:
        return 0.0
    t = max(float(t_years), T_FLOOR_YEARS)
    sigma = max(float(iv), IV_FLOOR)
    vol = sigma * math.sqrt(t)
    if vol <= 0:
        return 0.0
    d1 = (math.log(spot / strike) + 0.5 * sigma * sigma * t) / vol
    phi = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    return phi / (spot * vol)


# ------------------------------------------------------------------ chain ----

def _fetch_chain_rows(currency: str) -> list[dict]:
    key = f'chain:{currency}'
    hit = _cached(key, TTL_CHAIN)
    if hit is not None:
        return hit
    if mock_enabled():
        rows = _mock_chain(currency)
    else:
        _pace('chain', MIN_GAP_CHAIN)
        payload = _http_json('get_book_summary_by_currency', {
            'currency': currency, 'kind': 'option', 'expired': 'false'})
        raw = payload.get('result') if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise GexError('unexpected Deribit chain response')
        rows = raw
    _store(key, TTL_CHAIN, rows)
    return rows


def _chain_instruments(rows: list[dict], now_ms: int) -> list[dict]:
    """Normalize raw Deribit rows into instruments with gamma inputs."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            info = parse_instrument(row.get('instrument_name', ''))
            spot = float(row.get('underlying_price')
                         or row.get('index_price') or 0)
            iv = float(row.get('mark_iv') or 0) / 100.0
            oi = float(row.get('open_interest') or 0)
            volume = float(row.get('volume') or 0)
            mark = float(row.get('mark_price') or 0)
        except (TypeError, ValueError, GexError):
            continue
        if spot <= 0 or info['strike'] <= 0 or info['expiry_ms'] <= now_ms:
            continue
        if iv <= 0:
            iv = None          # fall back to an IV estimate below
        out.append({**info, 'spot': spot, 'iv': iv, 'oi': oi,
                    'volume': volume, 'mark': mark})
    return out


def _estimate_iv(inst: dict, all_strikes: list[float]) -> float:
    """ATM-IV fallback when an instrument lacks mark_iv: smile-nearest."""
    ivs = [i['iv'] for i in all_strikes if i.get('iv')]
    if not ivs:
        return 0.60            # last-resort default (documented)
    nearest = min(
        (i for i in all_strikes if i.get('iv')),
        key=lambda i: abs(i['strike'] - inst['strike']))
    return nearest['iv']


def build_gex(mode: str, instruments: list[dict], now_ms: int) -> dict:
    """Aggregate per-strike signed gamma exposure for one mode."""
    mode = validate_mode(mode)
    by_strike: dict[float, dict] = defaultdict(
        lambda: {'gex': 0.0, 'weight': 0.0, 'calls': 0, 'puts': 0})
    expiries: dict[str, dict] = defaultdict(
        lambda: {'instruments': 0, 'gex': 0.0})
    used = 0
    for inst in instruments:
        if mode == '0dte' and inst['expiry_ms'] > now_ms + 24 * 3600 * 1000:
            continue
        weight = inst['volume'] if mode == 'synthetic' else inst['oi']
        if weight <= 0:
            continue
        iv = inst['iv'] if inst.get('iv') else _estimate_iv(
            inst, instruments)
        t_years = (inst['expiry_ms'] - now_ms) / (365.0 * 24 * 3600 * 1000)
        gamma = gamma_bs(inst['spot'], inst['strike'], t_years, iv)
        if gamma <= 0:
            continue
        sign = 1.0 if inst['right'] == 'call' else -1.0
        gex = sign * weight * gamma * inst['spot'] ** 2 * 0.01
        bucket = by_strike[round(inst['strike'], 4)]
        bucket['gex'] += gex
        bucket['weight'] += weight
        bucket['calls' if inst['right'] == 'call' else 'puts'] += 1
        expiry_bucket = expiries[inst['expiry']]
        expiry_bucket['instruments'] += 1
        expiry_bucket['gex'] += gex
        used += 1
    if not used:
        raise GexError('no usable instruments for this mode', status=502)

    strikes = sorted(by_strike)
    levels = []
    cumulative = 0.0
    flip = None
    prev_sign = 0
    for strike in strikes:
        gex = by_strike[strike]['gex']
        cumulative += gex
        sign = 1 if cumulative > 0 else (-1 if cumulative < 0 else 0)
        if prev_sign and sign and sign != prev_sign and flip is None:
            flip = strike
        if sign:
            prev_sign = sign
        levels.append({
            'strike': strike,
            'gex': round(gex, 2),
            'cum_gex': round(cumulative, 2),
            'weight': round(by_strike[strike]['weight'], 4),
            'calls': by_strike[strike]['calls'],
            'puts': by_strike[strike]['puts'],
        })
    net = cumulative
    call_wall = max(strikes, key=lambda s: by_strike[s]['gex'])
    put_wall = min(strikes, key=lambda s: by_strike[s]['gex'])
    return {
        'net_gex': round(net, 2),
        'flip': flip,
        'call_wall': round(call_wall, 2),
        'put_wall': round(put_wall, 2),
        'levels': levels,
        'expiries': [
            {'expiry': expiry, 'instruments': data['instruments'],
             'gex': round(data['gex'], 2)}
            for expiry, data in sorted(expiries.items())],
        'instruments': used,
    }


def key_levels(gex: dict) -> list[dict]:
    """Levels most useful for order flow: walls, flip, largest |gex|."""
    picked: dict[float, dict] = {}
    for name in ('call_wall', 'put_wall', 'flip'):
        strike = gex.get(name)
        if strike is not None:
            picked[float(strike)] = {'kind': name}
    ranked = sorted(gex['levels'], key=lambda lv: -abs(lv['gex']))
    for level in ranked:
        if len(picked) >= FLOW_LEVELS_MAX:
            break
        picked.setdefault(float(level['strike']), {'kind': 'gex'})
    out = []
    for strike, meta in picked.items():
        level = next((lv for lv in gex['levels']
                      if float(lv['strike']) == strike), None)
        if level is None:
            continue
        out.append({**level, 'kind': meta['kind']})
    return sorted(out, key=lambda lv: -lv['strike'])


def gex(symbol='BTC', mode='0dte') -> dict:
    """Full GEX payload for one symbol/mode (cached, mock-aware)."""
    symbol = validate_symbol(symbol)
    mode = validate_mode(mode)
    now_ms = int(time.time() * 1000)
    rows = _fetch_chain_rows(symbol)
    instruments = _chain_instruments(rows, now_ms)
    if not instruments:
        raise GexError('Deribit chain has no usable option rows', status=502)
    computed = build_gex(mode, instruments, now_ms)
    spot = instruments[0]['spot']
    source = 'mock' if mock_enabled() else 'deribit'

    if mode == 'static':
        day = datetime.now(timezone.utc).date().isoformat()
        stored = _static_snapshots.get(symbol)
        if stored and stored[0] == day:
            _day, frozen_at, frozen = stored
            computed = {**computed, **frozen, 'frozen_at': frozen_at}
        else:
            frozen_at = datetime.now(timezone.utc).isoformat(
                timespec='seconds')
            _static_snapshots[symbol] = (day, frozen_at, computed)
            computed = {**computed, 'frozen_at': frozen_at}

    return {
        'symbol': symbol,
        'mode': mode,
        'spot': round(spot, 2),
        'source': source,
        'as_of': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'whale_threshold_usd': whale_threshold(),
        **computed,
    }


# ---------------------------------------------------------------- whales ----

def _fetch_trade_rows(currency: str) -> list[dict]:
    key = f'whales:{currency}'
    hit = _cached(key, TTL_WHALES)
    if hit is not None:
        return hit
    if mock_enabled():
        rows = _mock_trades(currency)
    else:
        _pace('whales', MIN_GAP_WHALES)
        payload = _http_json('get_last_trades_by_currency', {
            'currency': currency, 'kind': 'option', 'count': 100,
            'include_old': 'true'})
        raw = payload.get('result') if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise GexError('unexpected Deribit trades response')
        rows = raw
    _store(key, TTL_WHALES, rows)
    return rows


def whales(currency='BTC', limit=50) -> dict:
    """Option trades above the whale notional threshold (stateless)."""
    currency = validate_symbol(currency)
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise GexError('limit must be an integer', status=400) from None
    limit = max(1, min(limit, 100))
    threshold = whale_threshold()
    now_ms = int(time.time() * 1000)
    out = []
    for row in _fetch_trade_rows(currency):
        if not isinstance(row, dict):
            continue
        try:
            info = parse_instrument(row.get('instrument_name', ''))
            amount = float(row.get('amount') or 0)
            price = float(row.get('price') or 0)
            index_price = float(row.get('index_price')
                                or row.get('mark_price') or 0)
            iv = float(row.get('iv') or 0)
            side = str(row.get('side') or '').lower()
            ts_ms = int(row.get('timestamp') or 0)
            trade_id = str(row.get('trade_id') or row.get('id') or '')
        except (TypeError, ValueError, GexError):
            continue
        if amount <= 0 or index_price <= 0 or side not in ('buy', 'sell'):
            continue
        notional = amount * index_price
        if notional < threshold:
            continue
        out.append({
            'id': trade_id or f'{ts_ms}-{row.get("instrument_name")}',
            'ts': datetime.fromtimestamp(
                ts_ms / 1000, tz=timezone.utc).isoformat(timespec='seconds'),
            'ts_ms': ts_ms,
            'side': side,
            'notional_usd': round(notional, 0),
            'premium_usd': round(price * amount * index_price, 0),
            'amount_btc': round(amount, 4),
            'strike': info['strike'],
            'right': info['right'],
            'expiry': info['expiry'],
            'iv': round(iv, 4) if iv > 0 else None,
            'spot': round(index_price, 2),
            'instrument': row.get('instrument_name'),
            'age_s': max(0, round((now_ms - ts_ms) / 1000)),
        })
    out.sort(key=lambda w: -w['ts_ms'])
    return {
        'currency': currency,
        'threshold_usd': threshold,
        'source': 'mock' if mock_enabled() else 'deribit',
        'as_of': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'whales': out[:limit],
    }


# ------------------------------------------------------------------ flow ----

def flow_around(symbol='BTC', mode='0dte',
                band_pct: float = DEFAULT_BAND_PCT) -> dict:
    """Order flow (Binance aggregate trades) inside a band around each
    GEX key level: buy/sell volume, delta and imbalance per level."""
    symbol = validate_symbol(symbol)
    try:
        band_pct = float(band_pct)
    except (TypeError, ValueError):
        raise GexError('band_pct must be a number', status=400) from None
    if not 0.01 <= band_pct <= 5.0:
        raise GexError('band_pct must be between 0.01 and 5.0', status=400)

    gex_payload = gex(symbol, mode)
    levels = key_levels(gex_payload)

    key = f'flow:{symbol}'
    hit = _cached(key, TTL_FLOW)
    if hit is not None:
        trades, source = hit
    elif mock_enabled():
        trades, source = _mock_flow_trades(symbol, levels), 'mock'
    else:
        _pace('flow', MIN_GAP_FLOW)
        trades, source = _binance_trades(symbol), 'binance'
    _store(key, TTL_FLOW, (trades, source))

    window_lo = min((t['timestamp'] for t in trades), default=0)
    window_hi = max((t['timestamp'] for t in trades), default=0)
    out_levels = []
    for level in levels:
        center = float(level['strike'])
        band = center * band_pct / 100.0
        buy = sell = 0.0
        buy_notional = sell_notional = 0.0
        count = 0
        for trade in trades:
            price = float(trade['price'])
            if abs(price - center) > band:
                continue
            qty = float(trade['quantity'])
            count += 1
            if trade['side'] == 'buy':
                buy += qty
                buy_notional += qty * price
            else:
                sell += qty
                sell_notional += qty * price
        total = buy + sell
        out_levels.append({
            'strike': level['strike'],
            'kind': level['kind'],
            'gex': level['gex'],
            'band_usd': round(band, 2),
            'buy_qty': round(buy, 6),
            'sell_qty': round(sell, 6),
            'buy_notional': round(buy_notional, 0),
            'sell_notional': round(sell_notional, 0),
            'delta_qty': round(buy - sell, 6),
            'count': count,
            'imbalance': round(buy / sell, 2) if sell > 0 else (
                None if buy == 0 else 'inf'),
        })
    return {
        'symbol': symbol,
        'mode': mode,
        'band_pct': band_pct,
        'spot': gex_payload['spot'],
        'levels': out_levels,
        'window': {'from_ms': window_lo, 'to_ms': window_hi,
                   'trades': len(trades)},
        'source': source,
        'as_of': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }


# ---------------------------------------------------------------- status ----

def status() -> dict:
    """Honest provider state for the dashboard status line."""
    chain_age = None
    entry = _cache.get('chain:BTC') or _cache.get('chain:ETH')
    if entry:
        chain_age = round(max(0.0, entry[0] - time.monotonic()), 1)
    source = 'mock' if mock_enabled() else 'deribit'
    return {
        'ok': True,
        'source': source,
        'mock': mock_enabled(),
        'supported': list(SUPPORTED),
        'modes': ['0dte', 'synthetic', 'static'],
        'whale_threshold_usd': whale_threshold(),
        'default_band_pct': DEFAULT_BAND_PCT,
        'chain_cache_age_s': chain_age,
        'sources': {
            'gex': 'Deribit public REST (no key)',
            'whales': 'Deribit public REST (no key)',
            'flow': 'Binance public data-api (no key)',
        },
    }


# ------------------------------------------------------------------ mock ----

def _mock_rng(tag: str) -> random.Random:
    return random.Random(f'astrotrade-gex:{tag}')


def _mock_spot(currency: str) -> float:
    return {'BTC': 96_500.0, 'ETH': 3_400.0, 'SOL': 185.0}.get(
        currency, 100.0)


def _mock_chain(currency: str) -> list[dict]:
    """Deterministic fake Deribit rows for demo/tests (labelled mock)."""
    rng = _mock_rng(f'chain:{currency}')
    spot = _mock_spot(currency)
    step = {'BTC': 2_500.0, 'ETH': 100.0, 'SOL': 5.0}.get(currency, 1.0)
    now = datetime.now(timezone.utc)
    from datetime import timedelta
    # Names carry only the date (parsed as 08:00 UTC), so the mock's 0DTE
    # expiry is tomorrow's date when today's 08:00 UTC already passed.
    today = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if today <= now:
        today = today + timedelta(days=1)
    expiries = [
        (today, 0.85),                                    # 0DTE-ish
        (today + timedelta(days=7), 1.05),
        (today + timedelta(days=30), 1.25),
    ]
    rows = []
    for expiry, iv_base in expiries:
        for offset in range(-8, 9):
            strike = round((spot + offset * step) / step) * step
            if strike <= 0:
                continue
            moneyness = abs(strike - spot) / spot
            iv = iv_base + moneyness * 1.6 + rng.uniform(-0.03, 0.03)
            base_oi = max(2.0, rng.lognormvariate(3.2, 0.7))
            for right in ('C', 'P'):
                rows.append({
                    'instrument_name':
                        f'{currency}-{expiry.strftime("%d%b%y").upper()}-'
                        f'{strike:g}-{right}',
                    'underlying_price': spot,
                    'mark_iv': round(iv * 100, 2),
                    'open_interest': round(base_oi * rng.uniform(0.5, 1.6),
                                           2),
                    'volume': round(base_oi * rng.uniform(0.1, 2.0), 2),
                    'mark_price': round(
                        spot * (0.01 + moneyness * 0.4) * rng.uniform(
                            0.8, 1.2) / spot, 6),
                })
    return rows


def _mock_trades(currency: str) -> list[dict]:
    rng = _mock_rng(f'trades:{currency}')
    spot = _mock_spot(currency)
    now_ms = int(time.time() * 1000)
    step = {'BTC': 2_500.0, 'ETH': 100.0, 'SOL': 5.0}.get(currency, 1.0)
    rows = []
    for index in range(60):
        age_ms = rng.randint(0, 15 * 60 * 1000)
        notional = rng.choice([
            rng.uniform(60_000, 240_000),      # below threshold
            rng.uniform(250_000, 1_900_000),   # whales
        ])
        amount = max(0.01, notional / spot)
        strike = round((spot + rng.randint(-4, 4) * step) / step) * step
        from datetime import timedelta
        expiry = datetime.now(timezone.utc).replace(
            hour=8, minute=0, second=0, microsecond=0)
        if expiry.timestamp() * 1000 <= now_ms - age_ms:
            expiry = expiry + timedelta(days=7)
        rows.append({
            'trade_id': f'mock-{currency}-{index}',
            'instrument_name':
                f'{currency}-{expiry.strftime("%d%b%y").upper()}-'
                f'{strike:g}-{rng.choice(("C", "P"))}',
            'amount': round(amount, 4),
            'price': round(rng.uniform(0.005, 0.06), 6),
            'index_price': round(spot * rng.uniform(0.997, 1.003), 2),
            'iv': round(rng.uniform(45, 95), 2),
            'side': rng.choice(('buy', 'sell')),
            'timestamp': now_ms - age_ms,
        })
    return rows


def _mock_flow_trades(symbol: str, levels: list[dict]) -> list[dict]:
    """Deterministic synthetic trades clustered around the key levels."""
    rng = _mock_rng(f'flow:{symbol}')
    now_ms = int(time.time() * 1000)
    trades = []
    for level in levels:
        center = float(level['strike'])
        bias = 1.35 if level['gex'] > 0 else 0.75     # buyers crowd walls
        for index in range(rng.randint(8, 22)):
            price = center * rng.uniform(0.999, 1.001)
            side = 'buy' if rng.random() < bias * 0.5 else 'sell'
            trades.append({
                'timestamp': now_ms - rng.randint(0, 10 * 60 * 1000),
                'price': round(price, 2),
                'quantity': round(rng.uniform(0.01, 0.6), 4),
                'side': side,
            })
    return trades

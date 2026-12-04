"""Order-flow snapshots from actual trade records, never inferred from candles.

Binance's public aggregate trades combine fills from the same taker order at
one price. They are not a complete tick history or a continuous live feed.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .profiles import composite_volume_profile, session_profiles

MAX_TRADES = 100_000
MAX_CSV_BYTES = 10_000_000
BINANCE_URL = "https://data-api.binance.vision/api/v3"
COINBASE_URL = "https://api.exchange.coinbase.com/products"


class OrderFlowError(ValueError):
    pass


def number(value, name, *, positive=False):
    try:
        v = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise OrderFlowError(f"Invalid {name}") from None
    if not v.is_finite() or abs(v) > Decimal('1e15') or v.as_tuple().exponent < -12:
        raise OrderFlowError(f"Invalid {name}")
    if v < 0 or (positive and v == 0):
        raise OrderFlowError(f"{name} must be {'positive' if positive else 'non-negative'}")
    return v


def timestamp_ms(value):
    s = str(value).strip()
    try:
        if s.isdigit():
            result = int(s)  # Explicitly milliseconds, not seconds.
        else:
            dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                raise ValueError('timezone required')
            result = int(dt.timestamp() * 1000)
        if not 0 <= result <= 253402300799999:
            raise ValueError('timestamp out of range')
        return result
    except (ValueError, OverflowError, OSError):
        raise OrderFlowError('Timestamp must be UTC milliseconds or an ISO timestamp with timezone') from None


def trade(timestamp, price, quantity, side):
    side = str(side).strip().lower()
    if side not in ('buy', 'sell'):
        raise OrderFlowError('Trade side must be buy or sell (aggressor)')
    return {'timestamp': timestamp_ms(timestamp), 'price': number(price, 'price', positive=True),
            'quantity': number(quantity, 'quantity', positive=True), 'side': side}


def parse_csv(data: bytes):
    if len(data) > MAX_CSV_BYTES:
        raise OrderFlowError('CSV exceeds 10 MB')
    try:
        reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline=''))
        required = {'timestamp', 'price', 'quantity', 'side'}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise OrderFlowError('CSV must have timestamp,price,quantity,side headers')
        rows = []
        for line, row in enumerate(reader, 2):
            if len(rows) >= MAX_TRADES:
                raise OrderFlowError(f'CSV exceeds {MAX_TRADES} trades')
            try:
                rows.append(trade(row['timestamp'], row['price'], row['quantity'], row['side']))
            except (OrderFlowError, KeyError, TypeError) as exc:
                raise OrderFlowError(f'CSV line {line}: {exc}') from None
        if not rows:
            raise OrderFlowError('CSV contains no trades')
        return rows
    except UnicodeDecodeError:
        raise OrderFlowError('CSV must be UTF-8') from None


def binance_trades(records):
    if not isinstance(records, list):
        raise OrderFlowError('Unexpected Binance trade response')
    out = []
    for row in records:
        try:
            if not isinstance(row['m'], bool):
                raise ValueError('missing maker flag')
            # Buyer is maker -> seller was the taker/aggressor.
            out.append(trade(row['T'], row['p'], row['q'], 'sell' if row['m'] else 'buy'))
        except (KeyError, TypeError, ValueError) as exc:
            raise OrderFlowError(f'Invalid Binance trade: {exc}') from None
    return out


def validate_binance_symbol(symbol):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r'[A-Z0-9]{3,25}', symbol):
        raise OrderFlowError('Symbol must contain 3–25 letters or digits')
    return symbol


def fetch_binance_snapshot(symbol):
    symbol = validate_binance_symbol(symbol)
    def get(path, params):
        req = Request(f'{BINANCE_URL}/{path}?{urlencode(params)}',
                      headers={'User-Agent': 'AstroTrade/1.0', 'Accept': 'application/json'})
        try:
            with urlopen(req, timeout=8) as response:
                return json.loads(response.read(2_000_001))
        except (HTTPError, URLError, OSError, ValueError) as exc:
            raise OrderFlowError(f'Binance {path} unavailable ({type(exc).__name__})') from None
    # These are separate REST snapshots, not an atomically synchronized stream.
    raw_trades = get('aggTrades', {'symbol': symbol, 'limit': 1000})
    raw_book = get('depth', {'symbol': symbol, 'limit': 100})
    try:
        bids = [[float(number(p, 'bid price', positive=True)), float(number(q, 'bid size'))]
                for p, q in raw_book['bids']]
        asks = [[float(number(p, 'ask price', positive=True)), float(number(q, 'ask size'))]
                for p, q in raw_book['asks']]
        book = {'bids': bids, 'asks': asks, 'last_update_id': raw_book['lastUpdateId']}
    except (KeyError, TypeError, ValueError):
        raise OrderFlowError('Unexpected Binance order book response') from None
    return symbol, binance_trades(raw_trades), book


def validate_coinbase_product(product):
    product = product.strip().upper()
    if not re.fullmatch(r'[A-Z0-9]{2,20}-[A-Z0-9]{2,20}', product):
        raise OrderFlowError('Coinbase product must look like BTC-USD')
    return product


def coinbase_trades(records):
    if not isinstance(records, list):
        raise OrderFlowError('Unexpected Coinbase trade response')
    out = []
    # REST trades are newest first; reverse before the stable timestamp sort,
    # preserving trade order when multiple timestamps land in one millisecond.
    for row in reversed(records):
        try:
            maker_side = row['side']
            if maker_side not in ('buy', 'sell'):
                raise ValueError('invalid maker side')
            out.append(trade(row['time'], row['price'], row['size'],
                             'sell' if maker_side == 'buy' else 'buy'))
        except (KeyError, TypeError, ValueError) as exc:
            raise OrderFlowError(f'Invalid Coinbase trade: {exc}') from None
    return out


def fetch_coinbase_snapshot(product):
    product = validate_coinbase_product(product)
    def get(path):
        req = Request(f'{COINBASE_URL}/{product}/{path}',
                      headers={'User-Agent': 'AstroTrade/1.0', 'Accept': 'application/json'})
        try:
            with urlopen(req, timeout=8) as response:
                raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise OrderFlowError('Coinbase response is too large')
            return json.loads(raw)
        except (HTTPError, URLError, OSError, ValueError) as exc:
            # Never report the request URL or upstream response to the UI.
            raise OrderFlowError(f'Coinbase data unavailable ({type(exc).__name__})') from None
    # REST snapshots are separate requests and are not synchronized.
    raw_trades = get('trades?limit=1000')
    raw_book = get('book?level=2')
    try:
        def levels(rows, reverse):
            normalized = [[float(number(row[0], 'book price', positive=True)),
                           float(number(row[1], 'book size'))] for row in rows]
            return sorted(normalized, key=lambda row: row[0], reverse=reverse)[:100]
        auction_mode = raw_book.get('auction_mode', False)
        if not isinstance(auction_mode, bool):
            raise ValueError('invalid auction flag')
        book = {'bids': levels(raw_book['bids'], True), 'asks': levels(raw_book['asks'], False),
                'last_update_id': raw_book['sequence'], 'auction_mode': auction_mode}
    except (KeyError, TypeError, IndexError, ValueError):
        raise OrderFlowError('Unexpected Coinbase order book response') from None
    return product, coinbase_trades(raw_trades), book


def build_snapshot(trades, price_step, interval_seconds=60, min_size='0', max_size=None,
                   side='all', start=None, end=None, imbalance_ratio='3',
                   stack_length=3, marker_size='10', session_hour=0, tpo_minutes=30,
                   bar_type='time', bar_threshold='100'):
    step = number(price_step, 'price step', positive=True)
    minimum = number(min_size, 'minimum size')
    maximum = number(max_size, 'maximum size') if max_size not in (None, '') else None
    ratio = number(imbalance_ratio, 'imbalance ratio', positive=True)
    marker_threshold = number(marker_size, 'marker size', positive=True)
    if ratio < 1 or ratio > 1000:
        raise OrderFlowError('Imbalance ratio must be between 1 and 1000')
    if not isinstance(stack_length, int) or not 2 <= stack_length <= 20:
        raise OrderFlowError('Stack length must be between 2 and 20')
    if not isinstance(session_hour, int) or not 0 <= session_hour <= 23:
        raise OrderFlowError('UTC session start hour must be 0–23')
    if tpo_minutes not in (15, 30, 60):
        raise OrderFlowError('TPO period must be 15, 30, or 60 minutes')
    if maximum is not None and maximum < minimum:
        raise OrderFlowError('Maximum size must be at least minimum size')
    if side not in ('all', 'buy', 'sell'):
        raise OrderFlowError('Side filter must be all, buy or sell')
    if interval_seconds not in (60, 180, 300, 900, 1800, 3600, 7200, 14400):
        raise OrderFlowError('Invalid interval')
    if bar_type not in ('time', 'volume', 'range'):
        raise OrderFlowError('Invalid bar type')
    threshold = number(bar_threshold, 'bar threshold', positive=True)
    start_ms = timestamp_ms(start) if start else None
    end_ms = timestamp_ms(end) if end else None
    if start_ms is not None and end_ms is not None and end_ms <= start_ms:
        raise OrderFlowError('End time must be after start time')
    filtered = sorted((t for t in trades if t['quantity'] >= minimum
                       and (maximum is None or t['quantity'] <= maximum)
                       and (side == 'all' or t['side'] == side)
                       and (start_ms is None or t['timestamp'] >= start_ms)
                       and (end_ms is None or t['timestamp'] < end_ms)), key=lambda t: t['timestamp'])
    # Profile and footprint levels are the lower edge of price_step buckets.
    def new_level():
        return {'buy': Decimal(0), 'sell': Decimal(0), 'buy_quote': Decimal(0),
                'sell_quote': Decimal(0), 'count': 0}
    profiles = defaultdict(new_level)
    bars = {}
    active_bar = None
    next_bar_id = 0
    value = Decimal(0)
    squared_value = Decimal(0)
    total = Decimal(0)
    cumulative = Decimal(0)
    for t in filtered:
        level = (t['price'] / step).to_integral_value(rounding=ROUND_FLOOR) * step
        bucket = t['timestamp'] // (interval_seconds * 1000) * interval_seconds * 1000
        if bar_type == 'time':
            key = bucket
        else:
            if active_bar is None or active_bar['complete']:
                next_bar_id += 1
                active_bar = None
            key = next_bar_id
        if key not in bars:
            bars[key] = {'start': bucket if bar_type == 'time' else t['timestamp'],
                         'levels': defaultdict(new_level), 'volume': Decimal(0), 'delta': Decimal(0),
                         'delta_high': Decimal(0), 'delta_low': Decimal(0), 'notional': Decimal(0),
                         'count': 0, 'max_size': Decimal(0), 'open': t['price'], 'high': t['price'],
                         'low': t['price'], 'close': t['price'], 'complete': False}
        bar = bars[key]
        if bar_type != 'time':
            active_bar = bar
        bar['high'] = max(bar['high'], t['price'])
        bar['low'] = min(bar['low'], t['price'])
        bar['close'] = t['price']
        bar['last_trade'] = t['timestamp']
        for target in (profiles[level], bar['levels'][level]):
            target[t['side']] += t['quantity']
            target[t['side'] + '_quote'] += t['quantity'] * t['price']
            target['count'] += 1
        qty = t['quantity']
        delta = qty if t['side'] == 'buy' else -qty
        bar['volume'] += qty
        if bar_type == 'volume' and bar['volume'] >= threshold:
            bar['complete'] = True
        elif bar_type == 'range' and bar['high'] - bar['low'] >= threshold:
            bar['complete'] = True
        bar['delta'] += delta
        bar['delta_high'] = max(bar['delta_high'], bar['delta'])
        bar['delta_low'] = min(bar['delta_low'], bar['delta'])
        bar['count'] += 1
        bar['max_size'] = max(bar['max_size'], qty)
        bar['notional'] += t['price'] * qty
        value += t['price'] * qty
        squared_value += t['price'] * t['price'] * qty
        total += qty
        cumulative += delta
    def rows(levels):
        return [{'price': float(p), 'buy': float(v['buy']), 'sell': float(v['sell']),
                 'volume': float(v['buy'] + v['sell']), 'delta': float(v['buy'] - v['sell']),
                 'buy_quote': float(v['buy_quote']), 'sell_quote': float(v['sell_quote']),
                 'count': v['count']} for p, v in sorted(levels.items(), reverse=True)]
    profile = rows(profiles)
    poc = max(profile, key=lambda row: row['volume'])['price'] if profile else None
    running = Decimal(0)
    bar_rows = []
    for bar in bars.values():
        running += bar['delta']
        levels = bar['levels']
        flags = {}
        for p, v in levels.items():
            lower_sell = levels[p - step]['sell'] if p - step in levels else Decimal(0)
            upper_buy = levels[p + step]['buy'] if p + step in levels else Decimal(0)
            buy_ratio = v['buy'] / lower_sell if lower_sell > 0 else None
            sell_ratio = v['sell'] / upper_buy if upper_buy > 0 else None
            flags[p] = {'buy_ratio': float(buy_ratio) if buy_ratio is not None else None,
                        'sell_ratio': float(sell_ratio) if sell_ratio is not None else None,
                        'buy_imbalance': buy_ratio is not None and buy_ratio >= ratio,
                        'sell_imbalance': sell_ratio is not None and sell_ratio >= ratio,
                        'buy_stacked': False, 'sell_stacked': False}
        stacks = []
        # Consecutive price buckets in the same direction form a stack. Missing
        # levels break a stack, even if another flagged level is nearby.
        for direction in ('buy', 'sell'):
            run = []
            def finish_run():
                if len(run) >= stack_length:
                    for level in run:
                        flags[level][direction + '_stacked'] = True
                    stacks.append({'side': direction, 'low': float(run[0]),
                                   'high': float(run[-1]), 'levels': len(run)})
            for p in sorted(flags):
                if flags[p][direction + '_imbalance']:
                    if run and p - run[-1] != step:
                        finish_run()
                        run = []
                    run.append(p)
                else:
                    finish_run()
                    run = []
            finish_run()
        level_rows = rows(levels)
        # Preserve Decimal keys for exact adjacency checks; do not compare floats.
        for p, row in zip(sorted(levels, reverse=True), level_rows):
            row.update(flags[p])
        profile_info = composite_volume_profile(levels, step)
        bar_rows.append({'start': bar['start'], 'last_trade': bar['last_trade'],
                         'open': float(bar['open']), 'high': float(bar['high']),
                         'low': float(bar['low']), 'close': float(bar['close']),
                         'complete': bar['complete'] if bar_type != 'time' else None,
                         'bar_profile': profile_info, 'volume': float(bar['volume']),
                         'delta': float(bar['delta']), 'cvd': float(running),
                         'delta_bar': {'open': 0.0, 'high': float(bar['delta_high']),
                                       'low': float(bar['delta_low']), 'close': float(bar['delta'])},
                         'trade_size': {'count': bar['count'], 'average': float(bar['volume'] / bar['count']),
                                        'max': float(bar['max_size'])},
                         'vwap': float(bar['notional'] / bar['volume']),
                         'stacks': stacks, 'levels': level_rows})
    # Count observed price buckets once per time interval. This excludes
    # unobserved prices and is not the conventional high-to-low bar TPO.
    tpo_counts = defaultdict(int)
    for bar in bars.values():
        for level in bar['levels']:
            tpo_counts[level] += 1
    tpo = [{'price': float(price), 'periods': count}
           for price, count in sorted(tpo_counts.items(), reverse=True)]
    mean = value / total if total else None
    variance = max(Decimal(0), squared_value / total - mean * mean) if total else None
    deviation = variance.sqrt() if variance is not None else None
    markers = [t for t in filtered if t['quantity'] >= marker_threshold]
    def display_trade(t):
        return {'timestamp': t['timestamp'], 'price': float(t['price']),
                'quantity': float(t['quantity']), 'side': t['side']}
    return {'trade_count': len(filtered), 'input_count': len(trades), 'price_step': float(step),
            'tpo_observed': tpo, 'session_profiles': session_profiles(filtered, step, session_hour, tpo_minutes),
            'composite_volume': composite_volume_profile(profiles, step),
            'interval_seconds': interval_seconds, 'bar_type': bar_type, 'bar_threshold': float(threshold),
            'volume': float(total), 'delta': float(cumulative),
            'vwap': float(mean) if mean is not None else None,
            'vwap_bands': {'stddev': float(deviation), 'upper_1': float(mean + deviation),
                           'lower_1': float(mean - deviation), 'upper_2': float(mean + 2*deviation),
                           'lower_2': float(mean - 2*deviation)} if mean is not None else None,
            'poc': poc, 'imbalance_ratio': float(ratio), 'stack_length': stack_length,
            'marker_size': float(marker_threshold), 'marker_count': len(markers),
            'markers': [display_trade(t) for t in markers[-100:][::-1]],
            'profile': profile, 'bars': bar_rows,
            'tape': [display_trade(t) for t in filtered[-100:][::-1]]}

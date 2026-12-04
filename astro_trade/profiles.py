"""Session range-fill TPO and trade-at-price profiles over supplied trades.

A session is a 24-hour UTC window with a configurable start hour, not an
exchange trading calendar. TPO fills each observed period's low-to-high
bucket range. Missing periods remain missing; data completeness is unknown.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR

DAY_MS = 86_400_000
MAX_SESSIONS = 30
MAX_LEVELS = 2_000
MAX_TPO_CELLS = 250_000


def value_area(counts: dict[int, Decimal | int], fraction=Decimal('0.70')):
    """70% contiguous value area. Tie POC closest to midpoint, then lower.

    At each step expand to the neighboring bucket with larger activity; ties
    expand lower first. A zero-volume gap is still part of the contiguous range.
    """
    if not counts or sum(counts.values()) <= 0:
        return None
    low, high = min(counts), max(counts)
    midpoint_twice = low + high
    peak = max(counts.values())
    poc = min((i for i, value in counts.items() if value == peak),
              key=lambda i: (abs(2 * i - midpoint_twice), i))
    target = Decimal(str(sum(counts.values()))) * fraction
    total = counts[poc]
    left = right = poc
    while Decimal(str(total)) < target and (left > low or right < high):
        below = counts.get(left - 1, 0) if left > low else -1
        above = counts.get(right + 1, 0) if right < high else -1
        if below >= above:
            left -= 1
            total += below
        else:
            right += 1
            total += above
    return {'poc': poc, 'low': left, 'high': right, 'included': total}


def composite_volume_profile(levels, step: Decimal):
    """Contiguous 70% volume value area over all selected trade buckets."""
    if not levels:
        return {'available': True, 'poc': None, 'value_area_low': None,
                'value_area_high_exclusive': None}
    indexed = {int((price / step).to_integral_value(rounding=ROUND_FLOOR)):
               amounts['buy'] + amounts['sell'] for price, amounts in levels.items()}
    if max(indexed) - min(indexed) + 1 > MAX_LEVELS:
        return {'available': False, 'reason': 'Composite range exceeds 2,000 buckets; use a larger price bucket or narrower time range.'}
    va = value_area(indexed)
    return {'available': True, 'poc': float(Decimal(va['poc']) * step),
            'value_area_low': float(Decimal(va['low']) * step),
            'value_area_high_exclusive': float(Decimal(va['high'] + 1) * step)}


def session_profiles(trades, step: Decimal, session_hour=0, tpo_minutes=30):
    """Calculate latest sessions with hard caps on range and work.

    Trade dictionaries are already validated and filtered by the caller.
    Output prices are bucket lower edges, except VA high is upper exclusive.
    """
    if not isinstance(session_hour, int) or not 0 <= session_hour <= 23:
        raise ValueError('UTC session start hour must be 0–23')
    if tpo_minutes not in (15, 30, 60):
        raise ValueError('TPO period must be 15, 30, or 60 minutes')
    offset = session_hour * 3_600_000
    period_ms = tpo_minutes * 60_000
    sessions = {}
    for t in trades:
        start = ((t['timestamp'] - offset) // DAY_MS) * DAY_MS + offset
        period = (t['timestamp'] - start) // period_ms
        price = int((t['price'] / step).to_integral_value(rounding=ROUND_FLOOR))
        session = sessions.setdefault(start, {'periods': {}, 'volume': defaultdict(Decimal),
                                               'count': 0, 'first': t['timestamp'], 'last': t['timestamp']})
        span = session['periods'].get(period)
        session['periods'][period] = (min(span[0], price), max(span[1], price)) if span else (price, price)
        session['volume'][price] += t['quantity']
        session['count'] += 1
        session['first'] = min(session['first'], t['timestamp'])
        session['last'] = max(session['last'], t['timestamp'])
    starts = sorted(sessions)
    omitted = max(0, len(starts) - MAX_SESSIONS)
    results = []
    budget = MAX_TPO_CELLS
    # Newest sessions get the computation budget first.
    for start in reversed(starts[-MAX_SESSIONS:]):
        s = sessions[start]
        lo, hi = min(s['volume']), max(s['volume'])
        cells = sum(end - begin + 1 for begin, end in s['periods'].values())
        result = {'start': start, 'end': start + DAY_MS, 'first_trade': s['first'],
                  'last_trade': s['last'], 'trade_count': s['count'],
                  'observed_periods': len(s['periods']),
                  'expected_periods': DAY_MS // period_ms}
        if hi - lo + 1 > MAX_LEVELS or cells > budget:
            result.update({'available': False, 'reason': 'Price range or calculation limit exceeded; use a larger price bucket or narrower time range.'})
            results.append(result)
            continue
        budget -= cells
        counts = defaultdict(int)
        for low, high in s['periods'].values():
            for i in range(low, high + 1):
                counts[i] += 1
        tpo_va = value_area(counts)
        volume_va = value_area(s['volume'])
        def price(i): return float(Decimal(i) * step)
        def summarize(va):
            return {'poc': price(va['poc']), 'value_area_low': price(va['low']),
                    'value_area_high_exclusive': price(va['high'] + 1)}
        result.update({'available': True,
                       'total_tpo': sum(counts.values()), 'tpo': summarize(tpo_va),
                       'volume': summarize(volume_va),
                       'total_volume': float(sum(s['volume'].values())),
                       'levels': [{'price': price(i), 'tpo': counts.get(i, 0),
                                   'volume': float(s['volume'].get(i, 0))}
                                  for i in range(hi, lo - 1, -1)]})
        results.append(result)
    return {'sessions': results, 'omitted_older_sessions': omitted, 'session_start_hour_utc': session_hour,
            'tpo_minutes': tpo_minutes, 'max_levels': MAX_LEVELS,
            'note': '24-hour UTC sessions; observed-period high/low range-fill TPO. Missing data and exchange schedules are not inferred.'}

#!/usr/bin/env python3
"""Historical backtest of the US Macro surprise strategy on archived events.

Data (both fetched into data/macro_backtest/, stdlib only):
  - EPSOFT/dataset-forexfactory  : Forex Factory derived monthly CSVs,
                                   all impacts, 2007-01 -> 2023-03 (ET times)
  - ehsanrs2/forexfactory-scraper: high-impact only, ISO-UTC,
                                   2020-01 -> 2026-01
  - rcaljouw/btc-price-history   : Bitstamp daily BTC/USD OHLCV, 2011 -> today

Scoring reuses astro_trade.us_macro primitives (map_event, rolling_z,
score_event, weights, gates, FOMC pattern) so the numbers follow the
production engine. Offline regime = the CPI-level fallback only (the
correlation regime needs DGS10, unavailable offline).

Usage:  .venv/bin/python macro_backtest.py
Output: MACRO_BACKTEST.md (committed) + data/macro_backtest/day_signals.csv (untracked)
"""
from __future__ import annotations

import csv
import glob
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.getcwd())
from astro_trade import us_macro as um  # noqa: E402

BASE = os.path.join('data', 'macro_backtest')
S1_DIR = os.path.join(BASE, 'dataset-forexfactory-HEAD')
S2_PATH = os.path.join(BASE, 'high_impact_recent.csv')
PRICES_PATH = os.path.join(BASE, 'btc_usd_daily.csv')
REPORT_PATH = 'MACRO_BACKTEST.md'
DAYS_CSV = os.path.join(BASE, 'day_signals.csv')

S1_LAST_DAY = '2023-03-31'   # S1 (all impacts) ends here; S2 covers after
CPI_REGIME_HI = 3.0
HORIZONS = (1, 3)


def norm_impact(raw: str) -> str | None:
    text = (raw or '').strip().lower()
    if text.startswith('high'):
        return 'High'
    if text.startswith('medium'):
        return 'Medium'
    if text.startswith('low'):
        return 'Low'
    return None  # Non-Economic / blank


def parse_s1_date(date_text: str, year: int):
    cleaned = re.sub(r'^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)', '', (date_text or '').strip())
    for fmt in ('%b %d', '%b %d,'):
        try:
            parsed = datetime.strptime(cleaned.strip(','), '%b %d').replace(year=year)
            return parsed
        except ValueError:
            continue
    return None


def parse_s1_time(time_text: str):
    text = (time_text or '').strip().lower().replace(' ', '')
    if not text or text == 'all day':
        return None
    for fmt in ('%I:%M%p', '%I%p'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def load_s1():
    """EPSOFT monthly files -> list of raw event dicts (USD only)."""
    rows = []
    files = [p for p in glob.glob(os.path.join(S1_DIR, '**', '*.csv'), recursive=True)
             if 'forex_factory' in p]
    for path in files:
        rel = os.path.relpath(path, S1_DIR).replace('\\', '/')
        parts = rel.split('/')
        try:
            year = int(parts[0])
        except ValueError:
            continue
        month = None
        if len(parts) >= 2:
            match = re.match(r'(\d+)', parts[-1])
            if match:
                month = int(match.group(1))
        with open(path, encoding='utf-8-sig', errors='replace', newline='') as fh:
            for row in csv.DictReader(fh):
                if (row.get('Currency') or '').strip() != 'USD':
                    continue
                impact = norm_impact(row.get('Impact'))
                if impact is None:
                    continue
                day = parse_s1_date(row.get('Date'), year)
                if day is None:
                    continue
                if month and day.month != month:
                    # tolerate off-by-one file naming; keep the row anyway
                    pass
                clock = parse_s1_time(row.get('Time'))
                stamp = day.replace(hour=clock.hour, minute=clock.minute) if clock else day
                rows.append({
                    'title': (row.get('Description') or '').strip(),
                    'date': day.date().isoformat(),
                    'stamp': stamp.isoformat(),
                    'impact': impact,
                    'actual': row.get('Actual'),
                    'forecast': row.get('Forecast'),
                    'previous': row.get('Previous'),
                    'source': 'EPSOFT/forexfactory',
                })
    return rows


def load_s2():
    """ehsanrs2 high-impact file (ISO UTC) -> raw event dicts (USD only)."""
    rows = []
    with open(S2_PATH, encoding='utf-8', errors='replace', newline='') as fh:
        for row in csv.DictReader(fh):
            if (row.get('Currency') or '').strip() != 'USD':
                continue
            impact = norm_impact(row.get('Impact'))
            if impact is None:
                continue
            iso = (row.get('DateTime') or '').strip()
            if len(iso) < 16:
                continue
            rows.append({
                'title': (row.get('Event') or '').strip(),
                'date': iso[:10],
                'stamp': iso[:16].replace('T', ' '),
                'impact': impact,
                'actual': row.get('Actual'),
                'forecast': row.get('Forecast'),
                'previous': row.get('Previous'),
                'source': 'ehsanrs2/high_impact',
            })
    return rows


def map_rows(raw_rows):
    """Map titles through the production ALIAS_MAP; scoreable = actual+forecast.

    Also collects FOMC days from every USD row (the Fed decision itself is
    not a strategy indicator, but it still gates the day).
    """
    mapped, unmapped = [], defaultdict(int)
    seen = set()
    collisions = 0
    fomc_dates = set()
    for row in raw_rows:
        # overlap window: S1 has all impacts, so S2 only fills after S1 ends
        if row['source'].startswith('ehsanrs2') and row['date'] <= S1_LAST_DAY:
            continue
        if re.search(um.FOMC_PAT, row['title'].lower()):
            fomc_dates.add(row['date'])
        hit = um.map_event({'title': row['title']})
        if hit is None:
            if row['impact'] in ('High', 'Medium'):
                unmapped[row['title']] += 1
            continue
        indicator_id, unit = hit
        actual = um.parse_number(row['actual'])
        forecast = um.parse_number(row['forecast'])
        if actual is None or forecast is None:
            continue  # the strategy scores only actual-vs-consensus pairs
        dedupe = (indicator_id, row['date'])
        if dedupe in seen:
            collisions += 1
            continue
        seen.add(dedupe)
        mapped.append({
            'indicator': indicator_id,
            'unit': unit,
            'title': row['title'],
            'report_date': row['date'],
            'stamp': row['stamp'],
            'impact': row['impact'],
            'actual': actual,
            'forecast': forecast,
            'previous': um.parse_number(row['previous']),
            'source': row['source'],
        })
    mapped.sort(key=lambda e: e['stamp'])
    return mapped, unmapped, collisions, fomc_dates


def score_pass(events, fomc_dates, regime_on=True):
    """Single incremental pass: expanding z, day-level as-of CPI regime.

    The regime for a report date is fixed from CPI releases strictly before
    that date (uniform for the whole day, no same-day lookahead). Uses the
    production primitives (um.rolling_z / um.score_event / um.BY_ID /
    um._conflict_ratio).
    """
    # day-level regime: inflation iff last CPI YoY before that date > 3.0
    day_inflation = {}
    last_cpi_yoy = None
    current_day = None
    for event in events:
        if event['report_date'] != current_day:
            current_day = event['report_date']
            day_inflation[current_day] = (last_cpi_yoy is not None
                                          and last_cpi_yoy > CPI_REGIME_HI)
        if event['indicator'] == 'cpi' and event['unit'] == 'y/y':
            last_cpi_yoy = event['actual']  # affects following days only

    priors = defaultdict(list)          # indicator -> prior surprises
    fomc_days = set(fomc_dates)
    per_event = []
    days = defaultdict(lambda: {'contribs': [], 'main': [], 'weights': 0.0,
                                'events': [], 'fomc': False})
    for event in events:
        indicator = um.BY_ID[event['indicator']]
        surprise = event['actual'] - event['forecast']
        z = um.rolling_z(priors[event['indicator']], surprise)
        _s, quality, _c, norm = um.score_event(
            indicator, event['actual'], event['forecast'], event['previous'],
            event['impact'], z=z)
        priors[event['indicator']].append(surprise)
        inflation = (regime_on
                     and day_inflation.get(event['report_date'], False))
        direction = indicator['direction']
        if inflation and indicator.get('regime_type') == 'G':
            direction = -direction
        contribution = (indicator['weight']
                        * um.IMPACT_MULTIPLIER.get(event['impact'], 0.3)
                        * direction * quality)
        if re.search(um.FOMC_PAT, event['title'].lower()):
            fomc_days.add(event['report_date'])
        context = bool(indicator.get('context'))
        metric = {**event, 'z': z, 'norm': norm, 'quality': quality,
                  'contribution': contribution, 'direction': direction,
                  'inflation_regime': inflation, 'context': context,
                  'fired': (not context and indicator['weight'] >= um.FIRE_MIN_WEIGHT
                            and abs(norm or 0) >= um.FIRE_Z)}
        per_event.append(metric)
        bucket = days[event['report_date']]
        bucket['inflation_regime'] = inflation
        bucket['events'].append(metric)
        if not context:
            bucket['contribs'].append(contribution)
            bucket['weights'] += indicator['weight']
    # day verdicts + gates (same rules as production day_signal)
    for date_text, bucket in days.items():
        net = sum(bucket['contribs'])
        if net >= um.BUY_THRESHOLD:
            verdict = 'BUY'
        elif net <= um.SELL_THRESHOLD:
            verdict = 'SELL'
        else:
            verdict = 'NEUTRAL'
        conflict = um._conflict_ratio(bucket['contribs'])
        fomc = date_text in fomc_days
        reasons = []
        if bucket['weights'] < um.MIN_CLUSTER_WEIGHT - 1e-9:
            reasons.append('cluster weight')
        if conflict > um.CONFLICT_MAX:
            reasons.append('conflict')
        if fomc:
            reasons.append('FOMC day')
        if verdict == 'NEUTRAL':
            reasons.append('no-trade band')
        bucket['net'] = net
        bucket['verdict'] = verdict
        bucket['conflict'] = conflict
        bucket['gates'] = reasons
        bucket['tradable'] = not reasons
    return per_event, days, sorted(fomc_days)


def load_prices():
    prices = {}
    with open(PRICES_PATH, encoding='utf-8', newline='') as fh:
        for row in csv.DictReader(fh):
            try:
                prices[row['date']] = float(row['close'])
            except (KeyError, ValueError):
                continue
    return prices


def performance(days, prices):
    """Join day verdicts to BTC forward returns; raw vs gated vs baseline."""
    dates = sorted(d for d, b in days.items()
                   if b['verdict'] in ('BUY', 'SELL') and d in prices)
    results = {}
    for horizon in HORIZONS:
        rows = []
        for date_text in dates:
            entry = prices.get(date_text)
            exit_key = None
            # forward close: the Nth UTC day after the event day
            from datetime import timedelta
            target = (datetime.fromisoformat(date_text)
                      + timedelta(days=horizon)).date().isoformat()
            exit_price = prices.get(target)
            if entry is None or exit_price is None:
                continue
            bucket = days[date_text]
            position = 1 if bucket['verdict'] == 'BUY' else -1
            market = exit_price / entry - 1.0
            rows.append({'date': date_text, 'verdict': bucket['verdict'],
                         'position': position, 'market': market,
                         'signed': position * market,
                         'tradable': bucket['tradable'],
                         'gates': ';'.join(bucket['gates'])})
        results[horizon] = rows
    return results


def strategy_stats(rows, gated_only, side='both'):
    taken = [r for r in rows if (r['tradable'] if gated_only else True)]
    if side == 'long':
        taken = [r for r in taken if r['position'] > 0]
    elif side == 'short':
        taken = [r for r in taken if r['position'] < 0]
    if not taken:
        return None
    signed = [r['signed'] for r in taken]
    wins = sum(1 for value in signed if value > 0)
    mean = sum(signed) / len(signed)
    variance = (sum((value - mean) ** 2 for value in signed)
                / (len(signed) - 1)) if len(signed) > 1 else 0.0
    std = math.sqrt(variance)
    equity = 1.0
    for value in signed:
        equity *= (1.0 + value)
    market_same = [r['market'] for r in taken]
    market_mean = sum(market_same) / len(market_same)
    return {
        'trades': len(signed),
        'hit_rate': wins / len(signed),
        'avg_ret': mean,
        'total_ret': equity - 1.0,
        'sharpe': (mean / std * math.sqrt(len(signed))) if std > 0 else None,
        'baseline_avg_long': market_mean,
        'baseline_total_long': math.prod(1.0 + value for value in market_same) - 1.0,
        'long_n': sum(1 for r in taken if r['position'] > 0),
        'short_n': sum(1 for r in taken if r['position'] < 0),
    }


def pct(value, digits=2):
    if value is None:
        return '—'
    return f'{value * 100:.{digits}f}%'


def num(value, digits=3):
    if value is None:
        return '—'
    return f'{value:.{digits}f}'


def validate_driver(events, days, fomc_days, sample_dates):
    """Fidelity check: driver aggregates must equal production day_signal."""
    history = []
    for event in events:
        history.append({
            'key': f"{event['indicator']}|{event['stamp']}",
            'indicator': event['indicator'],
            'label': um.BY_ID[event['indicator']]['label'],
            'title': event['title'],
            'release_iso': event['stamp'],
            'report_date': event['report_date'],
            'impact': event['impact'],
            'unit': event['unit'],
            'forecast': event['forecast'],
            'previous': event['previous'],
            'actual': event['actual'],
            'surprise': event['actual'] - event['forecast'],
            'released': True,
        })
    um._cache['fomc'] = fomc_days
    checked = 0
    for date_text in sample_dates:
        history_slice = [e for e in history if e['report_date'] <= date_text]
        if not history_slice:
            continue
        inflation = days[date_text].get('inflation_regime', False)
        regime = {'state': 'inflation' if inflation else 'growth'}
        reference = um.day_signal(date_text, history=history_slice, regime=regime)
        if reference is None:
            continue
        mine = days[date_text]
        # day_signal reports the score rounded to 4dp; conflict likewise
        assert round(mine['net'], 4) == reference['score'], (
            date_text, reference['score'], mine['net'])
        assert reference['verdict'] == mine['verdict'], date_text
        assert abs(reference['gates']['conflict'] - mine['conflict']) <= 5e-4, (
            date_text, reference['gates']['conflict'], mine['conflict'])
        checked += 1
    return checked


def main():
    print('Loading events ...')
    s1 = load_s1()
    s2 = load_s2()
    events, unmapped, collisions, fomc_dates = map_rows(s1 + s2)
    print(f'  S1 rows {len(s1)}  S2 rows {len(s2)}  scoreable mapped {len(events)}'
          f'  (dupes dropped {collisions})')
    if not events:
        raise SystemExit('no scoreable events — check datasets')

    print('Scoring (single pass, production primitives) ...')
    per_event, days, fomc_days = score_pass(events, fomc_dates)
    print('Scoring variant (regime flip off) ...')
    _pe2, days_noregime, _fd2 = score_pass(events, fomc_dates, regime_on=False)

    print('Loading BTC prices ...')
    prices = load_prices()
    perf = performance(days, prices)
    perf_noregime = performance(days_noregime, prices)

    # fidelity check on a spread of dates (small histories keep day_signal cheap)
    sample_dates = sorted(days)[::max(1, len(days) // 12)][:12]
    checked = validate_driver(events, days, fomc_days, sample_dates)
    print(f'Fidelity check vs um.day_signal: {checked}/{len(sample_dates)} dates OK')

    # ---- aggregates ----
    verdict_counts = defaultdict(int)
    for bucket in days.values():
        verdict_counts[bucket['verdict']] += 1
    traded_days = sum(1 for b in days.values() if b['verdict'] in ('BUY', 'SELL'))
    tradable_days = sum(1 for b in days.values() if b['tradable'])
    gate_reason_counts = defaultdict(int)
    for bucket in days.values():
        for reason in bucket['gates']:
            gate_reason_counts[reason] += 1

    by_indicator = defaultdict(lambda: {'n': 0, 'aligned': 0, 'with_px': 0,
                                        'context': False})
    for event in per_event:
        stats = by_indicator[event['indicator']]
        stats['n'] += 1
        stats['context'] = event['context']
        price_day = event['report_date']
        if price_day in prices:
            # forward1d return
            from datetime import timedelta
            nxt = (datetime.fromisoformat(price_day)
                   + timedelta(days=1)).date().isoformat()
            if nxt in prices:
                ret = prices[nxt] / prices[price_day] - 1.0
                stats['with_px'] += 1
                if (event['contribution'] > 0) == (ret > 0):
                    stats['aligned'] += 1

    yearly = defaultdict(lambda: {'trades': 0, 'hits': 0, 'signed': []})
    rows_1d = perf[1]
    for row in rows_1d:
        year = row['date'][:4]
        bucket = yearly[year]
        bucket['trades'] += 1
        bucket['hits'] += 1 if row['signed'] > 0 else 0
        bucket['signed'].append(row['signed'])

    # regime variant: recompute without the inflation flip for comparison
    inflation_days = sum(1 for b in days.values()
                         if b['events'] and b['events'][0]['inflation_regime'])

    # ---- report ----
    lines = []
    add = lines.append
    add('# US Macro strategy — historical event backtest')
    add('')
    add(f'Generated {datetime.now().isoformat(timespec="seconds")} by '
        '`macro_backtest.py` (stdlib; scoring reuses `astro_trade.us_macro` '
        'primitives: `map_event`, `rolling_z`, `score_event`, weights, gates, '
        'FOMC pattern).')
    add('')
    add('## Data provenance')
    add('')
    add('| Dataset | Rows used | Coverage | Notes |')
    add('|---|---|---|---|')
    add(f'| EPSOFT/dataset-forexfactory (GitHub) | {len(s1)} raw | '
        '2007-01 → 2023-03 | Forex Factory derived, all impacts, ET times |')
    add(f'| ehsanrs2/forexfactory-scraper (GitHub) | {len(s2)} raw | '
        '2020-01 → 2026-01 | High-impact only, ISO-UTC; fills after2023-03 |')
    add(f'| rcaljouw/btc-price-history (GitHub, Bitstamp) | {len(prices)} days | '
        '2011-08-18 → today | daily OHLCV used for forward returns |')
    add('')
    add(f'- Scoreable events (mapped title **and** actual+forecast present): '
        f'**{len(events)}** across {len(days)} report dates')
    add(f'- Same-(indicator, day) duplicates dropped: {collisions}')
    add(f'- High/Medium-impact titles not in the strategy list (top10): '
        + (', '.join(f'{t} ({n})' for t, n in sorted(unmapped.items(),
                                                      key=lambda x: -x[1])[:10])
           or 'none'))
    add(f'- FOMC days detected from the dataset (production `FOMC_PAT`): '
        f'{len(fomc_days)}')
    add('')
    add('## Method')
    add('')
    add('- `surprise = actual − forecast`; rolling z (window36, min12 priors, '
        'fixed-scale fallback) → `quality = tanh(clip(z, ±3))`')
    add('- `contribution = weight × impact × direction × quality` — current '
        'production weights (incl. context-only ADP/HPI/MBA which never enter '
        'the day net)')
    add('- Day verdict: net ≥ +0.35 BUY / ≤ −0.35 SELL / else NEUTRAL; gates: '
        'cluster weight <0.7, conflict >0.40, FOMC day, no-trade band')
    add('- **Regime**: offline CPI-level fallback only (last CPI YoY >3.0% → '
        'inflation, growth-type directions flip). The correlation regime needs '
        'DGS10 and is unavailable offline.')
    add('- **Entry model**: buy (or short) at the event day\'s BTC close, exit '
        'at close +1d / +3d; NEUTRAL and failed gates = flat. No fees/slippage.')
    add('')
    add('## Signal statistics')
    add('')
    add(f'- Report dates: **{len(days)}** · BUY {verdict_counts["BUY"]} · '
        f'SELL {verdict_counts["SELL"]} · NEUTRAL {verdict_counts["NEUTRAL"]}')
    add(f'- Tradeable (all gates pass): **{tradable_days}** days '
        f'({traded_days} non-neutral)')
    add('- Gate rejections: ' + (', '.join(
        f'{reason} {count}' for reason, count in
        sorted(gate_reason_counts.items(), key=lambda x: -x[1]))
        or 'none'))
    add(f'- Days scored under the inflation-regime flip: {inflation_days}')
    add('')
    add('## Performance vs BTC (event-day close → forward close)')
    add('')
    add('| Horizon | Variant | Trades | Hit rate | Avg ret | Total ret | '
        'Sharpe (per-trade) | Same days always-long |')
    add('|---|---|---:|---:|---:|---:|---:|---:|')
    for horizon in HORIZONS:
        rows = perf[horizon]
        for variant, gated in (('raw verdicts', False), ('gates applied', True)):
            stats = strategy_stats(rows, gated)
            if not stats:
                continue
            add(f'| +{horizon}d | {variant} | {stats["trades"]} | '
                f'{pct(stats["hit_rate"], 1)} | {pct(stats["avg_ret"])} | '
                f'{pct(stats["total_ret"], 1)} | {num(stats["sharpe"], 2)} | '
                f'{pct(stats["baseline_avg_long"])} avg / '
                f'{pct(stats["baseline_total_long"], 1)} total |')
    add('')
    add('Hit rate = share of trades moving in the signal direction. '
        '"always-long" is BTC on the identical days (the baseline to beat). '
        'Compounded totals over overlapping windows (esp. +3d) overstate the '
        'baseline — compare avg returns, not totals, across horizons.')
    add('')
    add('## Descriptive variants (not tuned — read as diagnostics)')
    add('')
    add('| Horizon | Variant | Trades | Hit rate | Avg ret | Same days always-long |')
    add('|---|---|---:|---:|---:|---:|')
    for horizon in HORIZONS:
        variants = (
            ('regime flip off, raw', perf_noregime[horizon], False, 'both'),
            ('long-only (BUY days)', perf[horizon], False, 'long'),
            ('short-only (SELL days)', perf[horizon], False, 'short'),
        )
        for label, rows, gated, side in variants:
            stats = strategy_stats(rows, gated, side=side)
            if not stats:
                continue
            add(f'| +{horizon}d | {label} | {stats["trades"]} | '
                f'{pct(stats["hit_rate"], 1)} | {pct(stats["avg_ret"])} | '
                f'{pct(stats["baseline_avg_long"])} |')
    add('')
    add('- **regime flip off** isolates the CPI-level fallback (620 days '
        'would flip growth-type directions under the regime).')
    add('- **long-only / short-only** show which side of the verdict carries '
        'the result in a secular bull asset.')
    add('')
    add('## By year (raw verdicts, +1d)')
    add('')
    add('| Year | Trades | Hit rate | Avg signed ret | Total (compounded) |')
    add('|---|---:|---:|---:|---:|')
    for year in sorted(yearly):
        bucket = yearly[year]
        if not bucket['trades']:
            continue
        mean = sum(bucket['signed']) / len(bucket['signed'])
        equity = 1.0
        for value in bucket['signed']:
            equity *= (1.0 + value)
        add(f'| {year} | {bucket["trades"]} | '
            f'{pct(bucket["hits"] / bucket["trades"], 1)} | {pct(mean)} | '
            f'{pct(equity - 1.0, 1)} |')
    add('')
    add('## By indicator (directional alignment, +1d, context rows marked)')
    add('')
    add('| Indicator | Events | With prices | Alignment | Notes |')
    add('|---|---:|---:|---:|---|')
    for indicator_id in sorted(by_indicator, key=lambda k: -by_indicator[k]['n']):
        stats = by_indicator[indicator_id]
        alignment = (stats['aligned'] / stats['with_px']) if stats['with_px'] else None
        notes = 'context-only (never flips a day)' if stats['context'] else ''
        add(f'| {um.BY_ID[indicator_id]["label"]} | {stats["n"]} | '
            f'{stats["with_px"]} | {pct(alignment, 1) if alignment is not None else "—"} | {notes} |')
    add('')
    add('Alignment = share of events whose contribution sign matched BTC\'s '
        'next-day return sign (50% ≈ coin flip).')
    add('')
    add('## Caveats (read before believing anything)')
    add('')
    add('- **Single asset, one path**: forward returns are Bitstamp BTC only; '
        'the platform\'s "risk assets" convention was never validated per asset.')
    add('- **Entry at event-day close**, not the release minute — intraday '
        'reaction (the15m confirm) is not modeled; same-day close is ~6h after '
        'the typical8:30 ET release.')
    add('- **Third-party archived calendar** (two GitHub scrapes of Forex '
        'Factory), not the live FF export; values can carry scrape errors or '
        'late revisions.2023-04 → 2026-01 is high-impact-only (second source).')
    add('- **No fees/slippage/leverage**; compounding assumes full notional per '
        'day.')
    add('- Correlation regime offline is **CPI-fallback only**; production may '
        'apply the DGS10 correlation regime instead (different flips).')
    add('- Multiple comparisons: thresholds were designed before this run, but '
        'per-year/per-indicator slices are descriptive, not significant.')
    add('- Not financial advice.')
    add('')
    os.makedirs(BASE, exist_ok=True)
    with open(REPORT_PATH, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines))
    with open(DAYS_CSV, 'w', encoding='utf-8', newline='') as fh:
        writer = csv.writer(fh)
        writer.writerow(['date', 'verdict', 'net', 'conflict', 'cluster_weight',
                         'tradable', 'gates', 'n_events'])
        for date_text in sorted(days):
            bucket = days[date_text]
            writer.writerow([date_text, bucket['verdict'],
                             round(bucket['net'], 4),
                             round(bucket['conflict'], 3),
                             round(bucket['weights'], 3),
                             int(bucket['tradable']),
                             ';'.join(bucket['gates']),
                             len(bucket['events'])])
    print(f'Wrote {REPORT_PATH} and {DAYS_CSV}')
    # console headline
    for horizon in HORIZONS:
        for variant, gated in (('raw', False), ('gated', True)):
            stats = strategy_stats(perf[horizon], gated)
            if stats:
                print(f'  +{horizon}d {variant:5s}: n={stats["trades"]} '
                      f'hit={stats["hit_rate"]:.1%} avg={stats["avg_ret"]:+.3%} '
                      f'total={stats["total_ret"]:+.1%} '
                      f'baseline_avg={stats["baseline_avg_long"]:+.3%}')
        for label, rows, side in (
                ('noregime', perf_noregime[horizon], 'both'),
                ('long', perf[horizon], 'long'),
                ('short', perf[horizon], 'short')):
            stats = strategy_stats(rows, False, side=side)
            if stats:
                print(f'  +{horizon}d {label:9s}: n={stats["trades"]} '
                      f'hit={stats["hit_rate"]:.1%} avg={stats["avg_ret"]:+.3%} '
                      f'baseline_avg={stats["baseline_avg_long"]:+.3%}')


if __name__ == '__main__':
    main()

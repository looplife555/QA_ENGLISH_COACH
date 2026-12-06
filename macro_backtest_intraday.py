#!/usr/bin/env python3
"""Intraday pre-event backtest of the US Macro strategy — the live method.

Models the user's live trading rules exactly:
  * ENTRY: market order 3 minutes before the event announcement
           (sensitivity at 2 and 5 minutes — the "2-5 min before" band).
  * TP/SL: pre-calculated at entry from pre-event volatility — never touched
           after. Primary preset: SL = TP = 1.0 x sigma_10, where sigma_10 is
           the 10-minute vol implied by the last 120 one-minute returns before
           entry. A full TP/SL grid (0.5/1.0/1.5/2.0 x sigma_10) is reported
           so live levels can be mapped to the numbers.
  * EXIT: whichever of TP/SL hits first within 10 minutes of entry
          (same-bar TP+SL => SL, conservative); otherwise a hard time exit
          at entry + 10 minutes. A trade never lives longer than 10 minutes.

Direction (live-feasible, pre-entry information only):
  V1 primary  — partial same-day net from releases strictly before entry;
                |net| >= 0.35, partial conflict <= 0.40, no FOMC day.
                (The production cluster-weight gate is a full-day concept,
                 so it is recorded but not applied pre-entry.)
  V2 secondary — previous report-date verdict carried over (production
                 day_signal verdict incl. all its gates).

Data: archived FF events (macro_backtest loaders) x Bitstamp BTC/USD 1-min
bars (alessiostomeo/btc-cycle-data, 2012-2026, UTC). Scoring reuses
astro_trade.us_macro primitives.

Usage:  .venv/bin/python macro_backtest_intraday.py
Output: MACRO_BACKTEST_INTRADAY.md + data/macro_backtest/intraday_trades.csv
"""
from __future__ import annotations

import csv
import glob
import gzip
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.getcwd())
from astro_trade import us_macro as um  # noqa: E402
from macro_backtest import (  # noqa: E402
    load_s1, load_s2, map_rows, score_pass,
)

NY = ZoneInfo('America/New_York')
MIN_DIR = os.path.join('data', 'macro_backtest', 'btc-cycle', 'bitstamp', '1min')
REPORT_PATH = 'MACRO_BACKTEST_INTRADAY.md'
TRADES_CSV = os.path.join('data', 'macro_backtest', 'intraday_trades.csv')

ENTRY_OFFSETS = (2, 3, 5)       # minutes before the announcement
PRIMARY_OFFSET = 3
SIG_WINDOW = 120                # minutes of returns for pre-event vol
MIN_RETURNS = 60
HOLD_MIN = 10                   # hard session limit
GRID = (0.5, 1.0, 1.5, 2.0)     # TP/SL multipliers of sigma_10
PRIMARY_M = 1.0
FEE_RTP = (0.0, 0.0005, 0.001)  # round-trip fee scenarios: 0 / 5bp / 10bp
NET_FEE = 0.001                 # headline net assumption (10 bp round trip)


# ---------------------------------------------------------------- events ----

def normalize_stamps(events):
    """ET wall-clock (S1) / UTC (S2) -> true UTC, then chronological order."""
    for event in events:
        if event['source'].startswith('ehsanrs2'):
            stamp = datetime.fromisoformat(
                event['stamp'].replace(' ', 'T')).replace(tzinfo=timezone.utc)
        else:
            stamp = datetime.fromisoformat(event['stamp']).replace(tzinfo=NY)
        event['stamp_utc'] = stamp.astimezone(timezone.utc)
        event['stamp'] = event['stamp_utc'].isoformat()
    events.sort(key=lambda e: e['stamp_utc'])
    return events


# ------------------------------------------------------------- minute bars ---

def needed_minutes(events):
    """Minute epochs every event needs: sigma window + entry->exit path."""
    minutes = set()
    for event in events:
        t = event['stamp_utc']
        start = t - timedelta(minutes=SIG_WINDOW + max(ENTRY_OFFSETS) + 1)
        end = t + timedelta(minutes=HOLD_MIN + 1)
        cur = start.replace(second=0, microsecond=0)
        while cur <= end:
            minutes.add(int(cur.timestamp()) // 60)
            cur += timedelta(minutes=1)
    return minutes


def load_minute_bars(wanted):
    """Stream yearly gz files once; keep only wanted minute epochs."""
    bars = {}
    files = sorted(glob.glob(os.path.join(MIN_DIR, '*.csv.gz')))
    if not files:
        raise SystemExit(f'no minute files in {MIN_DIR}')
    for path in files:
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            header = fh.readline()
            if not header.startswith('datetime_utc'):
                raise SystemExit(f'unexpected header in {path}: {header!r}')
            for line in fh:
                # fast pre-filter on the date prefix before full parse
                epoch = _minute_epoch(line)
                if epoch is None:
                    continue
                if epoch in wanted:
                    parts = line.split(',')
                    bars[epoch] = (float(parts[1]), float(parts[2]),
                                   float(parts[3]), float(parts[4]))
    return bars


def _minute_epoch(line):
    # '2024-06-07 12:30:00+00:00,...'
    if len(line) < 20 or line[4] != '-' or line[10] != ' ':
        return None
    try:
        stamp = datetime(int(line[0:4]), int(line[5:7]), int(line[8:10]),
                         int(line[11:13]), int(line[14:16]),
                         tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(stamp.timestamp()) // 60


# ------------------------------------------------------- signal assembly ----

def partial_net(events_by_date, fomc_days):
    """Prefix nets per date (non-context contributions, UTC order)."""
    prefixes = {}
    for date_text, day_events in events_by_date.items():
        net = 0.0
        weight = 0.0
        contribs = []
        prefix = []
        for event in day_events:
            if not event['context']:
                net += event['contribution']
                weight += um.BY_ID[event['indicator']]['weight']
                contribs.append(event['contribution'])
            prefix.append({
                'at': event['stamp_utc'],
                'net': net,
                'weight': weight,
                'conflict': um._conflict_ratio(contribs),
                'fomc': date_text in fomc_days,
            })
        prefixes[date_text] = prefix
    return prefixes


def net_as_of(prefix, moment):
    """Partial net/conflict at a pre-entry moment (releases <= moment)."""
    net, weight, conflict, any_ = 0.0, 0.0, 0.0, False
    for step in prefix:
        if step['at'] <= moment:
            net, weight, conflict, any_ = (step['net'], step['weight'],
                                           step['conflict'], True)
        else:
            break
    return net, weight, conflict, any_


# ------------------------------------------------------------- simulation ---

def simulate(entry_px, path_bars, deadline_px, direction, m_tp, m_sl,
             sigma10):
    """Walk minute bars; return (outcome, exit_px, hold_min).

    Levels: TP/SL = entry x (1 ± multiplier x sigma10) — pre-calculated at
    entry from pre-event vol, resting orders, never modified.
    """
    tp = entry_px * (1 + direction * m_tp * sigma10)
    sl = entry_px * (1 - direction * m_sl * sigma10)
    for idx, (_o, high, low, _c) in enumerate(path_bars, start=1):
        hit_sl = (low <= sl) if direction > 0 else (high >= sl)
        hit_tp = (high >= tp) if direction > 0 else (low <= tp)
        if hit_sl:                       # conservative when both in one bar
            return 'SL', sl, idx
        if hit_tp:
            return 'TP', tp, idx
    return 'TIME', deadline_px, HOLD_MIN


def excursions(entry_px, path_bars, deadline_px, direction):
    highs = [bar[1] for bar in path_bars] + [deadline_px]
    lows = [bar[2] for bar in path_bars] + [deadline_px]
    if direction > 0:
        mfe = (max(highs) - entry_px) / entry_px
        mae = (entry_px - min(lows)) / entry_px
    else:
        mfe = (entry_px - min(lows)) / entry_px
        mae = (max(highs) - entry_px) / entry_px
    return mfe, mae


def pre_event_vol(bars, entry_epoch):
    """Stdev of the last SIG_WINDOW one-minute log returns before entry."""
    # closes of minutes [entry-SIG_WINDOW-1 .. entry-1] -> exactly
    # SIG_WINDOW returns, the newest one ending at the entry instant
    closes = []
    for minute in range(entry_epoch - SIG_WINDOW - 1, entry_epoch):
        bar = bars.get(minute)
        if bar is not None:
            closes.append((minute, bar[3]))
    returns = []
    for (m1, c1), (m2, c2) in zip(closes, closes[1:]):
        if m2 - m1 == 1 and c1 > 0 and c2 > 0:
            returns.append(math.log(c2 / c1))
    if len(returns) < MIN_RETURNS:
        return None, len(returns)
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(var), len(returns)


def pct(values, q):
    if not values:
        return float('nan')
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def mean(values):
    return sum(values) / len(values) if values else float('nan')


# ------------------------------------------------------------------ run -----

def main():
    print('Loading events ...')
    raw = load_s1() + load_s2()
    events, unmapped, collisions, fomc_dates = map_rows(raw)
    events = normalize_stamps(events)
    print(f'  scoreable {len(events)}  FOMC dates {len(fomc_dates)}')

    print('Scoring (production primitives, UTC order) ...')
    per_event, days, fomc_days = score_pass(events, set(fomc_dates))
    # fidelity: full-day prefix net must equal the production day net
    events_by_date = defaultdict(list)
    for event in per_event:
        events_by_date[event['report_date']].append(event)
    prefixes = partial_net(events_by_date, fomc_days)
    for date_text, bucket in days.items():
        prefix = prefixes[date_text]
        assert abs(prefix[-1]['net'] - bucket['net']) < 1e-9, date_text
    print(f'  day-net fidelity: {len(days)} dates OK')

    # data-coverage filter: minute files span 2012-01-01 .. end of 2026
    data_start = datetime(2012, 1, 1, tzinfo=timezone.utc)
    data_end = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
    covered = [e for e in per_event if data_start <= e['stamp_utc'] <= data_end]
    print(f'  events with minute-data coverage: {len(covered)} '
          f'(excluded pre-2012: {len(per_event) - len(covered)})')

    print('Loading minute bars (streaming yearly gz) ...')
    wanted = needed_minutes(covered)
    bars = load_minute_bars(wanted)
    print(f'  kept {len(bars):,} minute bars for {len(wanted):,} wanted minutes')

    # previous report-date verdicts for V2
    sorted_dates = sorted(days)
    prior_verdict = {}
    for idx, date_text in enumerate(sorted_dates):
        if idx == 0:
            continue
        prior = days[sorted_dates[idx - 1]]
        prior_verdict[date_text] = prior

    trades = []
    skipped = defaultdict(int)
    window_moves = []           # signal-independent window moves (baseline)
    trade_keys = set()

    for offset in ENTRY_OFFSETS:
        for event in covered:
            date_text = event['report_date']
            if offset != PRIMARY_OFFSET:
                # sensitivity runs reuse the same trade records; only primary
                # offset is stored in the trades list (grid/sensitivity below
                # recompute on the fly for the primary offset only)
                pass
            if offset != PRIMARY_OFFSET:
                continue
            t_event = event['stamp_utc']
            entry_t = t_event - timedelta(minutes=offset)
            entry_epoch = int(entry_t.replace(second=0, microsecond=0)
                              .timestamp()) // 60
            path_bars = [bars.get(entry_epoch + i)
                         for i in range(1, HOLD_MIN)]
            deadline_bar = bars.get(entry_epoch + HOLD_MIN)
            entry_bar = bars.get(entry_epoch)
            if entry_bar is None or deadline_bar is None or \
                    any(b is None for b in path_bars):
                skipped['missing minute bars'] += 1
                continue
            sigma, n_ret = pre_event_vol(bars, entry_epoch)
            if sigma is None:
                skipped['insufficient vol window'] += 1
                continue
            sigma10 = sigma * math.sqrt(HOLD_MIN)
            if sigma10 <= 0:
                skipped['zero vol'] += 1
                continue
            entry_px = entry_bar[0]
            if entry_px <= 0:
                skipped['bad entry price'] += 1
                continue

            # ---- V1: partial same-day net before entry ------------------
            net, weight, conflict, has_prior = net_as_of(
                prefixes[date_text], entry_t)
            v1_signal = 0
            v1_gates_ok = False
            if has_prior and abs(net) >= um.BUY_THRESHOLD and \
                    conflict <= um.CONFLICT_MAX and date_text not in fomc_days:
                v1_signal = 1 if net > 0 else -1
                v1_gates_ok = True

            # ---- V2: previous report-date verdict ------------------------
            prior = prior_verdict.get(date_text)
            v2_signal = 0
            if prior is not None and prior['tradable'] and \
                    prior['verdict'] in ('BUY', 'SELL'):
                v2_signal = 1 if prior['verdict'] == 'BUY' else -1

            # signal-independent window move (baseline / sizing)
            time_move = (deadline_bar[0] - entry_px) / entry_px
            window_moves.append(time_move)

            if v1_signal == 0 and v2_signal == 0:
                skipped['no pre-entry signal (V1 and V2)'] += 1
                continue

            # one record per (event, offset): store V1 and V2 outcomes
            for source, signal, net_v, conflict_v in (
                    ('V1', v1_signal, net, conflict),
                    ('V2', v2_signal, None, None)):
                if signal == 0:
                    continue
                key = (event['stamp'].isoformat() if isinstance(
                    event['stamp'], datetime) else event['stamp'],
                       event['indicator'], source)
                if offset == PRIMARY_OFFSET and key in trade_keys:
                    continue
                trade_keys.add(key)
                outcome, exit_px, hold = simulate(
                    entry_px, path_bars, deadline_bar[0], signal,
                    PRIMARY_M, PRIMARY_M, sigma10)
                gross = signal * (exit_px - entry_px) / entry_px
                mfe, mae = excursions(entry_px, path_bars,
                                      deadline_bar[0], signal)
                # grid outcomes for sizing (primary offset only)
                grid = {}
                for m_tp in GRID:
                    for m_sl in GRID:
                        g_out, g_exit, _g_hold = simulate(
                            entry_px, path_bars, deadline_bar[0], signal,
                            m_tp, m_sl, sigma10)
                        g_pnl = signal * (g_exit - entry_px) / entry_px
                        grid[(m_tp, m_sl)] = (g_out, g_pnl)
                trades.append({
                    'offset': offset,
                    'source': source,
                    'date': date_text,
                    'time_utc': event['stamp_utc'].isoformat(),
                    'indicator': event['indicator'],
                    'label': um.BY_ID[event['indicator']]['label'],
                    'impact': event['impact'],
                    'title': event['title'],
                    'signal': signal,
                    'partial_net': net_v,
                    'partial_conflict': conflict_v,
                    'entry_px': entry_px,
                    'sigma10_pct': sigma10 * 100,
                    'sl_px': entry_px * (1 - signal * PRIMARY_M * sigma10),
                    'tp_px': entry_px * (1 + signal * PRIMARY_M * sigma10),
                    'outcome': outcome,
                    'exit_px': exit_px,
                    'hold_min': hold,
                    'gross': gross,
                    'mfe': mfe,
                    'mae': mae,
                    'time_move': time_move,
                    'grid': grid,
                    'n_returns': n_ret,
                })

    # ---- offset sensitivity (V1 only, on the fly) ------------------------
    sensitivity = {}
    for offset in ENTRY_OFFSETS:
        if offset == PRIMARY_OFFSET:
            continue
        v1 = []
        for event in covered:
            date_text = event['report_date']
            t_event = event['stamp_utc']
            entry_t = t_event - timedelta(minutes=offset)
            entry_epoch = int(entry_t.replace(second=0, microsecond=0)
                              .timestamp()) // 60
            entry_bar = bars.get(entry_epoch)
            deadline_bar = bars.get(entry_epoch + HOLD_MIN)
            path_bars = [bars.get(entry_epoch + i) for i in range(1, HOLD_MIN)]
            if entry_bar is None or deadline_bar is None or \
                    any(b is None for b in path_bars):
                continue
            net, _w, conflict, has_prior = net_as_of(
                prefixes[date_text], entry_t)
            if not (has_prior and abs(net) >= um.BUY_THRESHOLD and
                    conflict <= um.CONFLICT_MAX and date_text not in fomc_days):
                continue
            signal = 1 if net > 0 else -1
            sigma, _n = pre_event_vol(bars, entry_epoch)
            if sigma is None:
                continue
            sigma10 = sigma * math.sqrt(HOLD_MIN)
            entry_px = entry_bar[0]
            outcome, exit_px, _hold = simulate(
                entry_px, path_bars, deadline_bar[0], signal,
                PRIMARY_M, PRIMARY_M, sigma10)
            v1.append((outcome, signal * (exit_px - entry_px) / entry_px))
        sensitivity[offset] = v1

    # ---- aggregate -------------------------------------------------------
    def summarize(rows, fee=NET_FEE):
        if not rows:
            return None
        outs = defaultdict(int)
        pnls, nets, holds = [], [], []
        for row in rows:
            outs[row['outcome']] += 1
            pnls.append(row['gross'])
            nets.append(row['gross'] - fee)
            holds.append(row['hold_min'])
        return {
            'n': len(rows),
            'tp': outs['TP'], 'sl': outs['SL'], 'time': outs['TIME'],
            'win': outs['TP'] / len(rows),
            'win_decisive': outs['TP'] / (outs['TP'] + outs['SL'])
            if (outs['TP'] + outs['SL']) else float('nan'),
            'avg_gross': mean(pnls),
            'avg_net': mean(nets),
            'median_gross': pct(pnls, 0.5),
            'avg_hold': mean(holds),
        }

    by_source = {src: [t for t in trades if t['source'] == src]
                 for src in ('V1', 'V2')}
    stats = {src: summarize(rows) for src, rows in by_source.items()}

    # fee sensitivity
    fee_table = {}
    for src, rows in by_source.items():
        fee_table[src] = [(f, summarize(rows, fee=f)['avg_net'])
                          for f in FEE_RTP if rows]

    # grid matrices (per source)
    matrices = {}
    for src, rows in by_source.items():
        matrix = {}
        for m_tp in GRID:
            for m_sl in GRID:
                cells = [t['grid'][(m_tp, m_sl)] for t in rows]
                wins = sum(1 for out, _p in cells if out == 'TP')
                avg_pnl = mean([p for _o, p in cells])
                matrix[(m_tp, m_sl)] = (wins / len(cells) if cells
                                        else float('nan'), avg_pnl)
        matrices[src] = matrix

    # MFE/MAE percentiles per source
    exc = {src: {'mfe': [t['mfe'] for t in rows],
                 'mae': [t['mae'] for t in rows],
                 'abs_time': [abs(t['time_move']) for t in rows]}
           for src, rows in by_source.items()}

    # by year (primary source = V1)
    yearly = defaultdict(list)
    for t in by_source['V1']:
        yearly[t['date'][:4]].append(t)

    # baseline window stats
    base_moves = window_moves
    base = {
        'n': len(base_moves),
        'avg': mean(base_moves),
        'pct_up': sum(1 for m in base_moves if m > 0) / len(base_moves),
        'avg_abs': mean([abs(m) for m in base_moves]),
        'p50_abs': pct([abs(m) for m in base_moves], 0.5),
        'p90_abs': pct([abs(m) for m in base_moves], 0.9),
    }

    # ---- trades CSV ------------------------------------------------------
    os.makedirs(os.path.dirname(TRADES_CSV), exist_ok=True)
    with open(TRADES_CSV, 'w', encoding='utf-8', newline='') as fh:
        writer = csv.writer(fh)
        writer.writerow(['source', 'date', 'time_utc', 'indicator', 'impact',
                         'signal', 'partial_net', 'entry_px', 'sigma10_pct',
                         'sl_px', 'tp_px', 'outcome', 'exit_px', 'hold_min',
                         'gross_pct', 'net10bp_pct', 'mfe_pct', 'mae_pct'])
        for t in trades:
            writer.writerow([
                t['source'], t['date'], t['time_utc'], t['indicator'],
                t['impact'], t['signal'],
                '' if t['partial_net'] is None else round(t['partial_net'], 4),
                round(t['entry_px'], 2), round(t['sigma10_pct'], 4),
                round(t['sl_px'], 2), round(t['tp_px'], 2), t['outcome'],
                round(t['exit_px'], 2), t['hold_min'],
                round(t['gross'] * 100, 4),
                round((t['gross'] - NET_FEE) * 100, 4),
                round(t['mfe'] * 100, 4), round(t['mae'] * 100, 4)])

    # ---- report ----------------------------------------------------------
    write_report(events=per_event, covered=covered, days=days,
                 stats=stats, by_source=by_source, matrices=matrices,
                 exc=exc, yearly=yearly, base=base, skipped=skipped,
                 sensitivity=sensitivity, fee_table=fee_table,
                 fomc_days=fomc_days, bars=len(bars))

    # ---- console headline ------------------------------------------------
    print(f'\nminute bars: {len(bars):,}   trades: {len(trades)}')
    for src in ('V1', 'V2'):
        s = stats[src]
        if not s:
            print(f'  {src}: no trades')
            continue
        print(f'  {src}: n={s["n"]}  TP/SL/TIME={s["tp"]}/{s["sl"]}/{s["time"]}'
              f'  win={s["win"]:.1%}  avg_gross={s["avg_gross"] * 100:+.3f}%'
              f'  avg_net(10bp)={s["avg_net"] * 100:+.3f}%'
              f'  avg_hold={s["avg_hold"]:.1f}min')
    print(f'  baseline window ({base["n"]} events): avg {base["avg"] * 100:+.4f}%'
          f'  pct_up={base["pct_up"]:.1%}  avg_abs={base["avg_abs"] * 100:.3f}%')
    print(f'wrote {REPORT_PATH} and {TRADES_CSV}')


def fmt_pct(value, digits=3, sign=True):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return '—'
    return f'{value * 100:+.{digits}f}%' if sign else f'{value * 100:.{digits}f}%'


def write_report(*, events, covered, days, stats, by_source, matrices, exc,
                 yearly, base, skipped, sensitivity, fee_table, fomc_days,
                 bars):
    lines = []
    add = lines.append
    add('# Intraday pre-event backtest — entry before the announcement, '
        'TP/SL pre-set, ≤10 min session')
    add('')
    add(f'Generated {datetime.now().isoformat(timespec="seconds")} by '
        '`macro_backtest_intraday.py`. This models the **live method as '
        'stated**: entry 2–5 min before the event, TP/SL calculated and set '
        'at entry, hard exit within 10 minutes.')
    add('')
    add('## Data')
    add('')
    add('| Input | Source | Coverage |')
    add('|---|---|---|')
    add('| Events (times to the minute, ET for pre-2023 rows, UTC after) | '
        'EPSOFT/dataset-forexfactory + ehsanrs2/forexfactory-scraper '
        '(GitHub) | 2007-01 → 2026-01 |')
    add(f'| BTC/USD **1-minute** bars (UTC) | alessiostomeo/btc-cycle-data '
        f'(GitHub, derived from ff137/bitstamp-btcusd-minute-data) | '
        f'2012 → 2026, {bars:,} bars pulled around event windows |')
    add('')
    add(f'- Scoreable events: {len(events)} total · **{len(covered)}** fall '
        'inside minute-data coverage (2012+) and drive every number below')
    add(f'- Minute data verified by the dataset README as continuous, no '
        'gaps/duplicates2012–2026')
    add('')
    add('## Method (exactly the stated live rules)')
    add('')
    add('- **Entry**: market order at `event time − 3 min` (sensitivity at '
        '−2 and −5 min below). Fill assumed at the minute bar open — no '
        'slippage; fees reported separately.')
    add('- **TP/SL pre-calculated**: `σ₁₀ = σ₁min × √10` from the **last120 '
        'one-minute returns before entry** (≥60 required). Primary preset '
        '`SL = TP = 1.0 × σ₁₀`, set as resting orders at entry and never '
        'modified. A full grid (0.5/1.0/1.5/2.0 × σ₁₀) is reported so live '
        'levels can be chosen from data.')
    add('- **Session ≤ 10 min**: minute bars walked from `entry+1` to '
        '`entry+9`; if neither level hit, **hard time exit at entry+10**. '
        'If TP and SL sit inside the same bar, the **SL is assumed first** '
        '(conservative).')
    add('- **Direction (pre-entry information only)**:')
    add('  - **V1 (primary)** — partial same-day net from releases strictly '
        'before entry; trade when |net| ≥ 0.35, partial conflict ≤ 0.40, '
        'not an FOMC day. (Production\'s cluster-weight gate is a full-day '
        'concept; it is not applicable pre-entry.)')
    add('  - **V2 (secondary)** — previous report-date verdict (production '
        '`day_signal` incl. all gates) carried into the session; NEUTRAL '
        'days skip.')
    add('- Direction sign from the net/verdict; long if BUY, short if SELL.')
    add('')
    add('## Trade funnel')
    add('')
    add(f'- Events in minute-data coverage: {len(covered)}')
    for reason, count in sorted(skipped.items(), key=lambda x: -x[1]):
        add(f'- skipped — {reason}: {count}')
    add(f'- **V1 trades (primary offset −3 min)**: {stats["V1"]["n"] if stats["V1"] else 0}')
    add(f'- **V2 trades**: {stats["V2"]["n"] if stats["V2"] else 0}')
    add('')
    add('## Headline results (entry −3 min, SL = TP = 1.0 × σ₁₀)')
    add('')
    add('| Signal | Trades | TP | SL | Time exit | Win % (TP/all) | '
        'Win % (TP/(TP+SL)) | Avg gross | Avg net (10 bp) | Avg hold |')
    add('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for src in ('V1', 'V2'):
        s = stats[src]
        if not s:
            add(f'| {src} | 0 | — | — | — | — | — | — | — | — |')
            continue
        add(f'| {src} | {s["n"]} | {s["tp"]} | {s["sl"]} | {s["time"]} | '
            f'{s["win"] * 100:.1f}% | {s["win_decisive"] * 100:.1f}% | '
            f'{fmt_pct(s["avg_gross"])} | {fmt_pct(s["avg_net"])} | '
            f'{s["avg_hold"]:.1f} min |')
    add('')
    add('"Avg net" subtracts a **10 bp round-trip fee assumption** (5 bp per '
        'side). Adjust with the fee table below.')
    add('')
    add('### Fee sensitivity (avg net per trade)')
    add('')
    add('| Signal | 0 bp | 5 bp | 10 bp |')
    add('|---|---:|---:|---:|')
    for src in ('V1', 'V2'):
        row = fee_table.get(src) or []
        cells = {f: v for f, v in row}
        add(f'| {src} | ' + ' | '.join(
            fmt_pct(cells.get(f)) for f in FEE_RTP) + ' |')
    add('')
    add('## TP/SL grid (win % / avg gross, entry −3 min)')
    add('')
    add('Rows = TP multiple of σ₁₀, columns = SL multiple of σ₁₀. Read your '
        'live TP/SL choice off this table.')
    add('')
    for src in ('V1', 'V2'):
        if not by_source[src]:
            continue
        add(f'### {src} (n = {len(by_source[src])})')
        add('')
        add('| TP \\ SL | ' + ' | '.join(f'{m}×' for m in GRID) + ' |')
        add('|---|' + '---:|' * len(GRID))
        for m_tp in GRID:
            cells = []
            for m_sl in GRID:
                win, avg = matrices[src][(m_tp, m_sl)]
                cells.append(f'{win * 100:.0f}% / {fmt_pct(avg, 2)}')
            add(f'| {m_tp}× | ' + ' | '.join(cells) + ' |')
        add('')
    add('## Excursions inside the 10-minute window (sizing evidence)')
    add('')
    add('| Signal | Metric | p10 | p25 | p50 | p75 | p90 |')
    add('|---|---|---:|---:|---:|---:|---:|')
    for src in ('V1', 'V2'):
        if not exc[src]['mfe']:
            continue
        for name, key in (('MFE (favorable)', 'mfe'),
                          ('MAE (adverse)', 'mae'),
                          ('|10-min net move|', 'abs_time')):
            values = exc[src][key]
            add(f'| {src} | {name} | ' + ' | '.join(
                fmt_pct(pct(values, q), 2, sign=False)
                for q in (0.10, 0.25, 0.50, 0.75, 0.90)) + ' |')
    add('')
    add(f'All-event window moves (signal-independent, n={base["n"]}): '
        f'avg {fmt_pct(base["avg"], 4)} · %up {base["pct_up"] * 100:.1f}% · '
        f'avg |move| {fmt_pct(base["avg_abs"], 3, sign=False)} · '
        f'p50 |move| {fmt_pct(base["p50_abs"], 3, sign=False)} · '
        f'p90 |move| {fmt_pct(base["p90_abs"], 3, sign=False)}.')
    add('')
    add('## Entry-offset sensitivity (V1, SL = TP = 1.0 × σ₁₀)')
    add('')
    add('| Entry | Trades | Win % | Avg gross | Avg net (10 bp) |')
    add('|---|---:|---:|---:|---:|')
    s3 = stats['V1']
    if s3:
        add(f'| −3 min (primary) | {s3["n"]} | {s3["win"] * 100:.1f}% | '
            f'{fmt_pct(s3["avg_gross"])} | {fmt_pct(s3["avg_net"])} |')
    for offset in ENTRY_OFFSETS:
        rows = sensitivity.get(offset)
        if not rows:
            continue
        avg_g = mean([p for _o, p in rows])
        win = sum(1 for o, _p in rows if o == 'TP') / len(rows)
        add(f'| −{offset} min | {len(rows)} | {win * 100:.1f}% | '
            f'{fmt_pct(avg_g)} | {fmt_pct(avg_g - NET_FEE)} |')
    add('')
    add('## By year (V1, primary offset, primary preset)')
    add('')
    add('| Year | Trades | TP | SL | Time | Win % | Avg gross | Avg net (10 bp) |')
    add('|---|---:|---:|---:|---:|---:|---:|---:|')
    for year in sorted(yearly):
        s = summarize_rows = _summarize_simple(yearly[year])
        add(f'| {year} | {s["n"]} | {s["tp"]} | {s["sl"]} | {s["time"]} | '
            f'{s["win"] * 100:.1f}% | {fmt_pct(s["avg_gross"])} | '
            f'{fmt_pct(s["avg_gross"] - NET_FEE)} |')
    add('')
    add('## Caveats')
    add('')
    add('- **Fill model**: bar-open entry and level fills assume liquidity at '
        'the quoted price; real spreads widen sharply in the seconds around '
        'high-impact releases — live fills will be worse than modeled.')
    add('- Fees are a flat round-trip assumption; use your venue\'s real '
        'taker/maker schedule.')
    add('- **σ₁₀ is estimated from pre-event minutes only** (live-feasible), '
        'so it does not know the coming news scale — vol expands after big '
        'events, which is exactly when TP/SL get tested.')
    add('- V1 requires an already-fired partial net before entry, so it only '
        'trades later releases after earlier ones moved the day (by design — '
        'pre-entry you cannot know the upcoming print).')
    add('- Minute bars are Bitstamp BTC/USD; other venues diverge slightly.')
    add('- Same-bar TP+SL is resolved as SL (worst case); no intrabar path '
        'information exists at 1-minute granularity.')
    add('- Not financial advice.')
    add('')
    with open(REPORT_PATH, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines))


def _summarize_simple(rows):
    outs = defaultdict(int)
    for row in rows:
        outs[row['outcome']] += 1
    n = len(rows) or 1
    return {
        'n': len(rows), 'tp': outs['TP'], 'sl': outs['SL'],
        'time': outs['TIME'], 'win': outs['TP'] / n,
        'avg_gross': mean([r['gross'] for r in rows]),
    }


if __name__ == '__main__':
    main()

"""Backtest all AstroTrade strategies against a modelled BTC/USD decline.

The user's scenario: BTC fell from ~82k to ~59k over the last ~2 months
(-28%). No exchange API is reachable here, so this script models that
exact decline: a seeded random walk that starts at 82k and ends at 59k
over `--days` calendar days, at daily, 4-hour and hourly bars.

For each timeframe it runs the full strategy lineup and reports return,
max drawdown, Sharpe, trades and win rate - the question being: which
strategies protect capital or profit during a sustained 28% decline,
and which ones get caught holding through the drop?

Usage:
    .venv/bin/python backtest_drop.py [--days 60] [--fee 10]
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from datetime import datetime, timedelta, timezone

from astro_trade import default_strategies, run_backtest
from astro_trade.data import TIMEFRAMES


def model_drop(tf: str, start: float, end: float, days: int, seed: int = 11) -> list[dict]:
    """Seeded random walk that starts at `start` and finishes at `end`.

    BTC-like volatility (annualized ~55%), scaled per bar length, with a
    mild intraday volatility pattern. After the walk the whole series is
    rescaled so it lands exactly on `end` - the decline scenario is
    exact and the path stays smooth. Returns bars in the same
    {date, close} shape as synthetic_series_tf.
    """
    rng = random.Random(seed)
    hours = TIMEFRAMES[tf]["hours"]
    bars_per_day = len(hours)
    n = bars_per_day * days
    bars_per_year = bars_per_day * 365
    vol_per_step = 0.55 / math.sqrt(bars_per_year)

    # Negative drift so the walk trends down from start to end.
    drift = (end / start) ** (1.0 / n) - 1.0

    price = start
    prices: list[float] = []
    for i in range(days):
        for h in hours:
            vol_mult = 1.0 + 0.3 * math.sin(2.0 * math.pi * (h - 8) / 24.0)
            shock = rng.gauss(0.0, vol_per_step * vol_mult)
            price *= math.exp(drift + shock)
            prices.append(price)

    # Rescale so the final close is exactly the target price.
    scale = end / prices[-1]
    prices = [p * scale for p in prices]

    end_dt = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    bars = []
    for i in range(days):
        day0 = end_dt - timedelta(days=days - 1 - i)
        for j, h in enumerate(hours):
            bars.append({"date": day0 + timedelta(hours=h),
                         "close": prices[i * bars_per_day + j]})
    return bars


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=60, help="calendar days of the decline")
    ap.add_argument("--start", type=float, default=82_000.0, help="start price")
    ap.add_argument("--end", type=float, default=59_000.0, help="end price")
    ap.add_argument("--fee", type=float, default=10.0, help="fee in bps per trade")
    ap.add_argument("--out", default="data/backtest_btc_drop.csv")
    args = ap.parse_args()

    strategies = default_strategies()
    print(f"AstroTrade - modelled decline {args.start:,.0f} -> {args.end:,.0f} "
          f"({(args.end / args.start - 1) * 100:.1f}%), {args.days} days, fee {args.fee} bps")
    print(f"Buy & Hold reference: {(args.end / args.start - 1) * 100:.1f}% "
          f"with a max drawdown of ~{(1 - args.end / args.start) * 100:.1f}%\n")

    rows: list[dict] = []
    for tf in ("1d", "4h", "1h"):
        prices = model_drop(tf, args.start, args.end, args.days)
        rep = run_backtest(prices, strategies=strategies,
                           initial_cash=10_000.0, fee_bps=args.fee)
        label = TIMEFRAMES[tf]["label"]
        print(f"===== {label} ({tf}) - {len(prices)} bars =====")
        print(f"{'Strategy':34s} {'Return':>8s} {'MaxDD':>7s} {'Sharpe':>6s} "
              f"{'Trades':>6s} {'Win%':>6s} {'PF':>6s}")
        entries = [(s.label, s.metrics) for s in rep.results]
        entries.append(("Combined (vote)", rep.combined.metrics))
        for name, m in entries:
            pf = m["profit_factor"]
            pf_s = f"{pf:.2f}" if pf != "inf" else "inf"
            print(f"{name:34s} {m['total_return_pct']:8.1f} {m['max_drawdown_pct']:7.1f} "
                  f"{m['sharpe']:6.2f} {m['trades']:6d} {m['win_rate_pct']:6.1f} {pf_s:>6s}")
            rows.append({
                "timeframe": tf, "strategy": name,
                "return_pct": m["total_return_pct"],
                "max_dd_pct": m["max_drawdown_pct"],
                "sharpe": m["sharpe"],
                "trades": m["trades"],
                "win_rate_pct": m["win_rate_pct"],
                "profit_factor": pf,
            })
        print()

    with open(args.out, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved: {args.out} ({len(rows)} rows)")


if __name__ == "__main__":
    main()

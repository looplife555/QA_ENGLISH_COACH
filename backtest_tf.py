"""Backtest all AstroTrade strategies on BTC/USD across timeframes.

Runs every strategy (plus the combined vote and buy & hold) on 1 year of
synthetic BTC/USD data at daily, 4-hour and hourly bars, prints a
comparison table and writes results to data/backtest_btc_1y_timeframes.csv.

Usage:
    .venv/bin/python backtest_tf.py [--tf 1d,4h,1h] [--days 365] [--fee 10]

Note: data is synthetic (seeded) because no exchange API is available in
this environment - upload real BTC/USD CSVs via the dashboard to backtest
against live history.
"""
from __future__ import annotations

import argparse
import csv
import os
from datetime import datetime, timedelta, timezone

from astro_trade import default_strategies, run_backtest
from astro_trade.data import TIMEFRAMES, synthetic_series_tf


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tf", default="1d,4h,1h", help="comma-separated timeframes")
    ap.add_argument("--days", type=int, default=365, help="days of data (1 year)")
    ap.add_argument("--fee", type=float, default=10.0, help="fee in bps per trade")
    ap.add_argument("--out", default="data/backtest_btc_1y_timeframes.csv")
    args = ap.parse_args()

    timeframes = [tf.strip() for tf in args.tf.split(",") if tf.strip()]
    for tf in timeframes:
        if tf not in TIMEFRAMES:
            raise SystemExit(f"Unknown timeframe {tf!r}; available: {list(TIMEFRAMES)}")

    # 1 year of BTC/USD ending today.
    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=args.days)

    strategies = default_strategies()
    rows: list[dict] = []

    header = ("timeframe", "strategy", "return_pct", "cagr_pct", "max_dd_pct",
              "sharpe", "trades", "win_rate_pct", "profit_factor")

    print(f"AstroTrade - BTC/USD backtest, {args.days} days, fee {args.fee} bps")
    print(f"window: {start.date()} -> {end.date()}\n")

    for tf in timeframes:
        prices = synthetic_series_tf(tf, start=start, days=args.days,
                                     start_price=90_000.0, vol_annual=0.55, seed=11)
        report = run_backtest(prices, strategies=default_strategies(),
                              initial_cash=10_000.0, fee_bps=args.fee)
        entries = [(s.label, s.metrics) for s in report.results]
        entries.append(("Combined (vote)", report.combined.metrics))
        entries.append(("Buy & Hold", report.buy_and_hold))

        label = TIMEFRAMES[tf]["label"]
        print(f"===== {label} ({tf}) - {len(prices)} bars =====")
        print(f"{'Strategy':26s} {'Return':>8s} {'CAGR':>7s} {'MaxDD':>7s} "
              f"{'Sharpe':>6s} {'Trades':>6s} {'Win%':>6s} {'PF':>5s}")
        for name, m in entries:
            pf = m["profit_factor"]
            pf_s = f"{pf:.2f}" if pf != "inf" else "inf"
            print(f"{name:26s} {m['total_return_pct']:8.1f} {m['cagr_pct']:7.1f} "
                  f"{m['max_drawdown_pct']:7.1f} {m['sharpe']:6.2f} "
                  f"{m['trades']:6d} {m['win_rate_pct']:6.1f} {pf_s:>5s}")
            rows.append({
                "timeframe": tf, "strategy": name,
                "return_pct": m["total_return_pct"],
                "cagr_pct": m["cagr_pct"],
                "max_dd_pct": m["max_drawdown_pct"],
                "sharpe": m["sharpe"],
                "trades": m["trades"],
                "win_rate_pct": m["win_rate_pct"],
                "profit_factor": pf,
            })
        print()

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved: {args.out} ({len(rows)} rows)")


if __name__ == "__main__":
    main()

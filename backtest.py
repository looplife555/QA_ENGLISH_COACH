"""AstroTrade Backtest CLI.

Run a backtest on historical or live data from the command line, without
starting the web dashboard.

Usage:
    python backtest.py                          # Live BTC, daily, default fee
    python backtest.py --dataset sol_live       # Live SOL
    python backtest.py --mode historical --tf 5m --start 2025-01-01 --end 2025-06-01
    python backtest.py --dataset eth_live --tf 1h --fee 5
    python backtest.py --top 10                 # Show top 10 strategies

Requirements:
    pip install pyephem fastapi uvicorn python-multipart
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone, timedelta

from astro_trade.data import DATASETS, TIMEFRAMES
from astro_trade.engine import run_backtest
from astro_trade.live import LIVE_COINS, fetch_live_series, fetch_historical_series
from astro_trade.strategies import default_strategies


def resolve_prices(dataset: str, mode: str, tf: str,
                   start: str | None, end: str | None) -> list[dict]:
    """Resolve a dataset into price points based on mode and parameters."""
    if mode == "historical":
        if dataset not in LIVE_COINS:
            print(f"Error: historical mode requires a live dataset (got {dataset!r})")
            sys.exit(1)
        try:
            start_dt = (datetime.fromisoformat(start) if start
                        else datetime.now(timezone.utc) - timedelta(days=90))
            end_dt = (datetime.fromisoformat(end) if end
                      else datetime.now(timezone.utc))
        except ValueError:
            print("Error: bad date format. Use ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS)")
            sys.exit(1)
        return fetch_historical_series(dataset, tf, start_dt, end_dt)
    else:  # live
        if dataset in LIVE_COINS:
            return fetch_live_series(dataset, tf=tf, days=365)
        if dataset in DATASETS:
            cfg = DATASETS[dataset]
            from astro_trade.data import synthetic_series_tf
            return synthetic_series_tf(tf, days=cfg.get("days", 1460),
                                       start_price=cfg["start_price"],
                                       vol_annual=cfg["vol"], seed=cfg["seed"])
        print(f"Error: unknown dataset {dataset!r}")
        sys.exit(1)


def print_report(report, dataset: str, mode: str, tf: str,
                 n_prices: int, fee: float) -> None:
    """Print a formatted backtest report to the console."""
    print(f"\n{'=' * 70}")
    print(f"  AstroTrade Backtest Report")
    print(f"  Dataset: {dataset}  |  Mode: {mode}  |  TF: {tf}  |  Bars: {n_prices}")
    print(f"  Fee: {fee} bps  |  Strategies: {len(report.results)}")
    print(f"{'=' * 70}")

    # Buy & Hold
    bh = report.buy_and_hold
    print(f"\n  Buy & Hold: {bh['total_return_pct']:+.2f}%  "
          f"| CAGR: {bh['cagr_pct']:+.2f}%  |  DD: {bh['max_drawdown_pct']:.1f}%  "
          f"| Sharpe: {bh['sharpe']}")

    # Combined
    c = report.combined
    cm = c.metrics
    print(f"\n  Combined: {cm['total_return_pct']:+.2f}%  "
          f"| CAGR: {cm['cagr_pct']:+.2f}%  |  "
          f"Max DD: {cm['max_drawdown_pct']:.1f}%  |  "
          f"Sharpe: {cm['sharpe']}  |  "
          f"Trades: {cm['trades']}  |  Win: {cm['win_rate_pct']}%")

    # Top strategies
    sorted_strats = sorted(report.results, key=lambda r: r.metrics.get("total_return_pct", 0),
                           reverse=True)
    print(f"\n  {'Strategy':<28} {'Return%':>10} {'CAGR%':>10} {'DD%':>8} {'Trades':>7} {'Win%':>6}")
    print(f"  {'-' * 75}")
    for r in sorted_strats[:15]:
        m = r.metrics
        name = r.label[:27]
        print(f"  {name:<28} {m['total_return_pct']:>+10.2f} {m['cagr_pct']:>+10.2f} "
              f"{m['max_drawdown_pct']:>8.1f} {m['trades']:>7} {m['win_rate_pct']:>6}")

    print(f"\n{'=' * 70}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="AstroTrade Backtest CLI — run strategy backtests from the command line",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python backtest.py                                    Live BTC, daily
  python backtest.py --dataset sol_live --tf 1h        Live SOL, hourly
  python backtest.py --mode historical --start 2025-01-01 --end 2025-03-01
  python backtest.py --mode historical --tf 5m --start 2025-11-01 --end 2025-11-30
  python backtest.py --dataset eth_live --mode historical --tf 15m --start 2025-11-01 --end 2025-11-15
""")
    parser.add_argument("--dataset", default="btc_live",
                        help="Dataset ID (e.g. btc_live, eth_live, sol_live, btc, eth)")
    parser.add_argument("--mode", choices=["live", "historical"], default="live",
                        help="Data mode: live (current) or historical (date range)")
    parser.add_argument("--tf", choices=list(TIMEFRAMES.keys()), default="1d",
                        help="Timeframe: 5m, 15m, 30m, 1h, 4h, 1d")
    parser.add_argument("--start", default=None,
                        help="Start date (historical mode) — ISO format YYYY-MM-DD")
    parser.add_argument("--end", default=None,
                        help="End date (historical mode) — ISO format YYYY-MM-DD")
    parser.add_argument("--fee", type=float, default=10.0,
                        help="Round-trip fee in basis points (default: 10)")
    parser.add_argument("--cash", type=float, default=10_000.0,
                        help="Initial cash (default: 10000)")

    args = parser.parse_args()

    if args.dataset not in DATASETS and args.dataset not in LIVE_COINS:
        print(f"Error: unknown dataset {args.dataset!r}")
        print(f"  Available synthetic: {list(DATASETS.keys())}")
        print(f"  Available live: {list(LIVE_COINS.keys())}")
        sys.exit(1)

    print(f"Fetching {args.dataset} ({args.mode}, {args.tf})...", flush=True)
    prices = resolve_prices(args.dataset, args.mode, args.tf, args.start, args.end)
    print(f"  Got {len(prices)} bars: {prices[0]['date']} → {prices[-1]['date']}", flush=True)

    print("Running 39 strategies...", flush=True)
    strategies = default_strategies()
    report = run_backtest(prices, strategies=strategies,
                          initial_cash=args.cash, fee_bps=args.fee)

    print_report(report, args.dataset, args.mode, args.tf,
                 len(prices), args.fee)


if __name__ == "__main__":
    main()

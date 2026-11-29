"""AstroTrade Live Feed CLI.

Fetch live crypto prices from multiple sources and show the consensus
direction across all strategies, without starting the web dashboard.

Usage:
    python live_feed.py                          # Live BTC, daily
    python live_feed.py --dataset sol_live       # Live SOL
    python live_feed.py --dataset eth_live --tf 1h
    python live_feed.py --dataset btc_live --tf 5m
    python live_feed.py --all                    # Show all 12 coins at 1d

Requirements:
    pip install pyephem fastapi uvicorn python-multipart
"""
from __future__ import annotations

import argparse
import sys

from astro_trade.data import TIMEFRAMES
from astro_trade.engine import live_direction
from astro_trade.live import LIVE_COINS, fetch_live_series, fetch_panchang, panchang_summary
from astro_trade.strategies import default_strategies


def print_direction(dataset: str, tf: str, fee: float, days: int) -> None:
    """Fetch live data and print the consensus direction."""
    print(f"Fetching {dataset} ({tf}, last {days} bars)...", flush=True)
    prices = fetch_live_series(dataset, tf=tf, days=days)
    if not prices:
        print(f"  Error: no data returned for {dataset}")
        return
    print(f"  Got {len(prices)} bars: {prices[0]['date']} → {prices[-1]['date']}", flush=True)

    strategies = default_strategies()
    result = live_direction(prices, strategies=strategies, fee_bps=fee)

    dir_str = result["direction"]
    conf = result["confidence"]
    score = result["score"]
    counts = result["counts"]
    price = result["price"]
    date_str = result["date"]

    emoji = "🟢" if dir_str == "BUY" else "🔴" if dir_str == "SELL" else "⚪"
    print(f"\n{'=' * 70}")
    print(f"  AstroTrade Live Direction")
    print(f"{'=' * 70}")
    print(f"  Dataset: {dataset}  |  TF: {tf}  |  Date: {date_str}")
    print(f"  Price:   ${price:,.4f}")
    print(f"  Direction: {emoji} {dir_str}  (confidence {conf*100:.0f}%, score {score:+.2f})")
    print(f"  Votes: BUY {counts['buy']}  |  SELL {counts['sell']}  |  HOLD {counts['hold']}"
          f"  (of {result['strategies_total']} strategies)")

    # Per-strategy breakdown
    signals = result.get("signals", [])
    buys = [s for s in signals if s["action"] == "BUY"]
    sells = [s for s in signals if s["action"] == "SELL"]

    print(f"\n  BUY ({len(buys)}):")
    for s in sorted(buys, key=lambda x: x["confidence"], reverse=True)[:8]:
        print(f"    {s['label']:<30} conf={s['confidence']:.2f}  {s['reason']}")
    if not buys:
        print("    (none)")

    print(f"\n  SELL ({len(sells)}):")
    for s in sorted(sells, key=lambda x: x["confidence"], reverse=True)[:8]:
        print(f"    {s['label']:<30} conf={s['confidence']:.2f}  {s['reason']}")
    if not sells:
        print("    (none)")

    # Panchang
    pc = result.get("panchang", {})
    if pc and pc.get("tithi"):
        print(f"\n  Panchang ({pc.get('date', '?')}):")
        print(f"    Tithi: {pc['tithi']}  |  Nakshatra: {pc['nakshatra']}  |  "
              f"Yoga: {pc['yoga']}  |  Karana: {pc['karana']}")
        print(f"    Yoga auspicious: {pc.get('yoga_auspicious')}  |  "
              f"Karana favorable: {pc.get('karana_favorable')}")

    print(f"\n{'=' * 70}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="AstroTrade Live Feed CLI — show live consensus direction from the command line",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python live_feed.py                                    Live BTC, daily
  python live_feed.py --dataset sol_live                 Live SOL, daily
  python live_feed.py --dataset eth_live --tf 1h         Live ETH, hourly
  python live_feed.py --dataset btc_live --tf 5m         Live BTC, 5-minute
  python live_feed.py --all                              All 12 coins at daily
""")
    parser.add_argument("--dataset", default="btc_live",
                        help="Dataset ID (default: btc_live). See --list for options.")
    parser.add_argument("--tf", choices=list(TIMEFRAMES.keys()), default="1d",
                        help="Timeframe: 5m, 15m, 30m, 1h, 4h, 1d")
    parser.add_argument("--fee", type=float, default=10.0,
                        help="Round-trip fee in basis points (default: 10)")
    parser.add_argument("--days", type=int, default=120,
                        help="Number of bars to fetch (default: 120)")
    parser.add_argument("--all", action="store_true",
                        help="Show direction for all 12 live coins at the chosen timeframe")
    parser.add_argument("--list", action="store_true",
                        help="List available datasets and exit")

    args = parser.parse_args()

    if args.list:
        print("Available live datasets:")
        for key, coin in LIVE_COINS.items():
            print(f"  {key:12s} {coin['name']}  (8 sources, no key)")
        return

    if args.all:
        for key in LIVE_COINS:
            print_direction(key, args.tf, args.fee, args.days)
            print()
    else:
        if args.dataset not in LIVE_COINS:
            print(f"Error: unknown dataset {args.dataset!r}")
            print(f"  Available: {list(LIVE_COINS.keys())}")
            sys.exit(1)
        print_direction(args.dataset, args.tf, args.fee, args.days)


if __name__ == "__main__":
    main()

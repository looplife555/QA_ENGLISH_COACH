"""Backtest all AstroTrade strategies against every major BTC/USDT drop.

Defines the major historical BTC/USDT declines (2018 crypto winter,
COVID-19, May 2021 China crackdown, 2022 bear market, Terra/LUNA,
FTX collapse, Aug 2024 yen-carry crash, 2025-2026 bear market and the
recent 82k -> 59k drop), models each as a seeded random walk between the
documented start/end prices and dates, and runs the full strategy lineup
(26 strategies + combined vote) at daily, 4-hour and hourly bars.

For each crash it reports return, max drawdown, Sharpe, trades and win
rate per strategy, plus a cross-crash summary of which strategies are
most resilient in declines.

Usage:
    .venv/bin/python backtest_crashes.py [--fee 10]
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from datetime import datetime, timedelta, timezone

from astro_trade import default_strategies, run_backtest
from astro_trade.data import TIMEFRAMES

# Major BTC/USDT drop periods (peak -> trough), from public history:
# 2018 crypto winter, COVID-19, May 2021 China crackdown, 2022 bear
# market, Terra/LUNA, FTX collapse, Aug 2024 yen-carry crash,
# 2025-2026 bear market, and the recent 82k -> 59k drop.
CRASH_PERIODS = [
    ("2018 Crypto Winter", "2017-12-17", "2018-12-15", 19_783.0, 3_100.0),
    ("COVID-19 Black Thursday", "2020-03-01", "2020-03-13", 9_000.0, 3_850.0),
    ("May 2021 China Crackdown", "2021-04-14", "2021-07-20", 64_800.0, 29_300.0),
    ("2022 Bear Market", "2021-11-08", "2022-11-22", 67_567.0, 15_480.0),
    ("Terra/LUNA Collapse", "2022-05-05", "2022-05-13", 40_000.0, 26_000.0),
    ("FTX Collapse", "2022-11-02", "2022-11-22", 21_000.0, 15_480.0),
    ("Aug 2024 Yen-Carry Crash", "2024-07-29", "2024-08-05", 70_000.0, 49_000.0),
    ("2025-2026 Bear Market", "2025-10-06", "2026-11-28", 124_753.0, 59_000.0),
    ("Recent 2-Month Drop", "2026-09-29", "2026-11-28", 82_000.0, 59_000.0),
]


def model_crash(start_price: float, end_price: float,
                start_dt: datetime, end_dt: datetime,
                tf: str, seed: int = 11) -> list[dict]:
    """Seeded random walk from start_price to end_price between two dates.

    BTC-like volatility scaled per bar, mild intraday volatility pattern.
    The walk is rescaled so the final close is exactly `end_price`, so
    the documented peak-to-trough move is reproduced exactly.
    """
    rng = random.Random(seed)
    hours = TIMEFRAMES[tf]["hours"]
    bars_per_day = len(hours)
    total_days = (end_dt - start_dt).days
    n = bars_per_day * (total_days + 1)
    bars_per_year = bars_per_day * 365
    vol_per_step = 0.55 / math.sqrt(bars_per_year)

    drift = (end_price / start_price) ** (1.0 / n) - 1.0

    price = start_price
    prices: list[float] = []
    for i in range(total_days + 1):
        day0 = start_dt + timedelta(days=i)
        for h in hours:
            vol_mult = 1.0 + 0.3 * math.sin(2.0 * math.pi * (h - 8) / 24.0)
            shock = rng.gauss(0.0, vol_per_step * vol_mult)
            price *= math.exp(drift + shock)
            prices.append(price)

    # Rescale so the final close is exactly the trough price.
    scale = end_price / prices[-1]
    prices = [p * scale for p in prices]

    bars = []
    for i in range(total_days + 1):
        day0 = start_dt + timedelta(days=i)
        for j, h in enumerate(hours):
            bars.append({"date": day0 + timedelta(hours=h),
                         "close": prices[i * bars_per_day + j]})
    return bars


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fee", type=float, default=10.0, help="fee in bps per trade")
    ap.add_argument("--out", default="data/backtest_btc_crashes.csv")
    ap.add_argument("--report", default="backtest_report_crashes.md")
    args = ap.parse_args()

    strategies = default_strategies()
    strategy_labels = [s.label for s in strategies]

    print(f"AstroTrade - crash-period backtest, {len(CRASH_PERIODS)} drop periods, "
          f"fee {args.fee} bps\n")

    rows: list[dict] = []
    report_lines: list[str] = []
    report_lines.append("# AstroTrade — Backtest Across All Major BTC/USDT Drop Periods\n")
    report_lines.append("Each historical drop is modelled as a seeded random walk between "
                        "the documented peak and trough prices/dates, then the full 26-strategy "
                        "lineup (plus combined vote and buy & hold) is backtested at 1d / 4h / 1h.\n")
    report_lines.append("## The Major Drop Periods\n")
    report_lines.append("| # | Crash | Peak date | Trough date | Peak $ | Trough $ | Drop % | Days |")
    report_lines.append("|---|-------|-----------|-------------|-------:|----------:|-------:|-----:|")
    for i, (name, sd, ed, sp, ep) in enumerate(CRASH_PERIODS, 1):
        drop = (ep / sp - 1) * 100
        days = (datetime.fromisoformat(ed) - datetime.fromisoformat(sd)).days
        report_lines.append(f"| {i} | {name} | {sd} | {ed} | {sp:,.0f} | {ep:,.0f} | "
                            f"**{drop:.1f}%** | {days} |")
    report_lines.append("")

    for name, sd, ed, sp, ep in CRASH_PERIODS:
        start_dt = datetime.fromisoformat(sd).replace(tzinfo=timezone.utc)
        end_dt = datetime.fromisoformat(ed).replace(tzinfo=timezone.utc)
        drop_pct = (ep / sp - 1) * 100
        days = (end_dt - start_dt).days

        report_lines.append(f"## {name} ({sd} → {ed}, {sp:,.0f} → {ep:,.0f}, "
                            f"**{drop_pct:.1f}%** over {days} days)\n")
        report_lines.append(f"Buy & Hold reference: **{drop_pct:.1f}%** "
                            f"(max drawdown ~{abs(drop_pct):.1f}%).\n")
        report_lines.append("| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |")
        report_lines.append("|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|")

        for tf in ("1d", "4h", "1h"):
            prices = model_crash(sp, ep, start_dt, end_dt, tf)
            rep = run_backtest(prices, strategies=strategies,
                               initial_cash=10_000.0, fee_bps=args.fee)
            for s, r in zip(strategies, rep.results):
                row = {"crash": name, "timeframe": tf, "strategy": s.label,
                       "return_pct": r.metrics["total_return_pct"],
                       "max_dd_pct": r.metrics["max_drawdown_pct"],
                       "sharpe": r.metrics["sharpe"],
                       "trades": r.metrics["trades"],
                       "win_rate_pct": r.metrics["win_rate_pct"],
                       "profit_factor": r.metrics["profit_factor"]}
                rows.append(row)
            # Combined vote row.
            combo = {"crash": name, "timeframe": tf, "strategy": "Combined (vote)",
                     "return_pct": rep.combined.metrics["total_return_pct"],
                     "max_dd_pct": rep.combined.metrics["max_drawdown_pct"],
                     "sharpe": rep.combined.metrics["sharpe"],
                     "trades": rep.combined.metrics["trades"],
                     "win_rate_pct": rep.combined.metrics["win_rate_pct"],
                     "profit_factor": rep.combined.metrics["profit_factor"]}
            rows.append(combo)

        # Build the per-crash table from the collected rows.
        by_tf: dict[str, dict[str, dict]] = {
            tf: {r["strategy"]: r for r in rows if r["crash"] == name and r["timeframe"] == tf}
            for tf in ("1d", "4h", "1h")
        }
        for i, label in enumerate(strategy_labels, 1):
            def cell(tf: str, key: str) -> str:
                r = by_tf[tf].get(label)
                if r is None:
                    return "—"
                v = r[key]
                return f"{float(v):+.1f}"
            ret_cells = " | ".join(cell(tf, "return_pct") for tf in ("1d", "4h", "1h"))
            dd_cells = " | ".join(cell(tf, "max_dd_pct") for tf in ("1d", "4h", "1h"))
            report_lines.append(f"| {i} | {label} | {ret_cells} | {dd_cells} |")
        # Combined + Buy & Hold rows.
        combo_cells = " | ".join(
            f"**{float(by_tf[tf]['Combined (vote)']['return_pct']):+.1f}**"
            for tf in ("1d", "4h", "1h") if "Combined (vote)" in by_tf[tf])
        combo_dd = " | ".join(
            f"{float(by_tf[tf]['Combined (vote)']['max_dd_pct']):.1f}"
            for tf in ("1d", "4h", "1h") if "Combined (vote)" in by_tf[tf])
        report_lines.append(f"| 27 | **Combined (vote)** | {combo_cells} | {combo_dd} |")
        bh_cells = " | ".join(f"**{drop_pct:.1f}**" for _ in ("1d", "4h", "1h"))
        report_lines.append(f"| — | **Buy & Hold** | {bh_cells} | "
                            f"{' | '.join(f'{abs(drop_pct):.1f}' for _ in ('1d','4h','1h'))} |")
        report_lines.append("")

        print(f"== {name} ({sd} -> {ed}, {drop_pct:.1f}%, {days}d) ==")
        for tf in ("1d", "4h", "1h"):
            rep_rows = [r for r in rows if r["crash"] == name and r["timeframe"] == tf]
            print(f"  {tf}: {len(rep_rows)} strategies - "
                  f"best {max(r['return_pct'] for r in rep_rows):+.1f}%, "
                  f"worst {min(r['return_pct'] for r in rep_rows):+.1f}%")
        print()

    # ---- Cross-crash summary: resilience ranking ----
    report_lines.append("---\n")
    report_lines.append("## Cross-Crash Resilience Summary (return across all 9 crashes)\n")
    report_lines.append("Average and best/worst return across the 9 drop periods at each "
                        "timeframe. Strategies that stay positive or lose the least during "
                        "declines are highlighted.\n")
    report_lines.append("| # | Strategy | Avg 1d % | Avg 4h % | Avg 1h % | Positive in (1d/4h/1h) crashes |")
    report_lines.append("|---|----------|---------:|---------:|---------:|-------------------------------:|")

    summary: list[tuple[str, list[float], list[float], list[float], list[int]]] = []
    for label in strategy_labels:
        avg = []
        pos = []
        for tf in ("1d", "4h", "1h"):
            vals = [r["return_pct"] for r in rows
                    if r["crash"] in {c[0] for c in CRASH_PERIODS}
                    and r["timeframe"] == tf and r["strategy"] == label]
            avg.append(sum(vals) / len(vals) if vals else 0.0)
            pos.append(sum(1 for v in vals if v > 0))
        summary.append((label, avg[0], avg[1], avg[2], pos))

    summary.sort(key=lambda t: (t[1] + t[2] + t[3]), reverse=True)
    for i, (label, a1, a4, a1h, pos) in enumerate(summary, 1):
        report_lines.append(f"| {i} | {label} | {a1:+.1f} | {a4:+.1f} | {a1h:+.1f} | "
                            f"{pos[0]}/{pos[1]}/{pos[2]} |")
    report_lines.append("")
    report_lines.append("**Reading the table:** positive average = the strategy is net "
                        "profitable across the declines; higher 'Positive in' counts = "
                        "more crashes where it stayed green.\n")

    report = "\n".join(report_lines)
    with open(args.report, "w") as f:
        f.write(report)
    with open(args.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nSaved: {args.out} ({len(rows)} rows)")
    print(f"Saved: {args.report}")


if __name__ == "__main__":
    main()

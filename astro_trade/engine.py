"""Backtest engine: runs strategies over price data and scores them.

Astrological signals are day-driven: each calendar day gets one ephemeris
snapshot, the strategy is consulted once, and the resulting position
transition executes at that day's first bar close (no look-ahead bias -
astrological events are dated in advance). Works on daily or intraday
bars; Sharpe is annualized by the bar frequency. Long/flat only.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .ephemeris import compute_day
from .strategies import Action, Signal, Strategy, default_strategies


@dataclass
class Trade:
    entry_date: datetime
    exit_date: datetime | None
    entry_price: float
    exit_price: float | None
    return_pct: float | None
    reason: str

    def to_dict(self) -> dict:
        return {
            "entry_date": self.entry_date.date().isoformat(),
            "exit_date": self.exit_date.date().isoformat() if self.exit_date else None,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "return_pct": round(self.return_pct, 2) if self.return_pct is not None else None,
            "reason": self.reason,
        }


@dataclass
class StrategyResult:
    name: str
    label: str
    description: str
    equity: list[dict] = field(default_factory=list)  # [{date, value, price}]
    trades: list[Trade] = field(default_factory=list)
    signals: list[dict] = field(default_factory=list)  # dated signals with reason
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "metrics": self.metrics,
            "equity": self.equity,
            "trades": [t.to_dict() for t in self.trades],
            "signals": self.signals,
        }


@dataclass
class BacktestReport:
    results: list[StrategyResult]
    buy_and_hold: dict
    combined: StrategyResult

    def to_dict(self) -> dict:
        return {
            "strategies": [r.to_dict() for r in self.results],
            "combined": self.combined.to_dict(),
            "buy_and_hold": self.buy_and_hold,
        }


def _metrics(equity: list[dict], trades: list[Trade], initial: float,
             bars_per_year: int = 365) -> dict:
    """Return standard performance metrics from an equity curve."""
    if not equity:
        return {}
    final = equity[-1]["value"]
    total_ret = (final / initial - 1.0) * 100.0
    start_d = datetime.fromisoformat(equity[0]["date"])
    end_d = datetime.fromisoformat(equity[-1]["date"])
    years = max((end_d - start_d).days / 365.25, 1e-9)
    cagr = ((final / initial) ** (1.0 / years) - 1.0) * 100.0

    # Max drawdown on the equity curve.
    peak, mdd = equity[0]["value"], 0.0
    for pt in equity:
        peak = max(peak, pt["value"])
        mdd = min(mdd, pt["value"] / peak - 1.0)
    mdd *= 100.0

    # Per-bar returns -> Sharpe, annualized by bars-per-year.
    daily: list[float] = []
    for prev, cur in zip(equity, equity[1:]):
        if prev["value"] > 0:
            daily.append(cur["value"] / prev["value"] - 1.0)
    sharpe = 0.0
    if len(daily) > 2:
        n = len(daily)
        mean = sum(daily) / n
        var = sum((r - mean) ** 2 for r in daily) / (n - 1)
        sharpe = (mean / math.sqrt(var)) * math.sqrt(bars_per_year) if var > 0 else 0.0

    closed = [t for t in trades if t.return_pct is not None]
    wins = [t for t in closed if t.return_pct > 0]
    win_rate = 100.0 * len(wins) / len(closed) if closed else 0.0
    gross_win = sum(t.return_pct for t in wins)
    gross_loss = -sum(t.return_pct for t in closed if t.return_pct <= 0)
    profit_factor = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    exposure = sum(1 for pt in equity if pt["in_market"]) / len(equity) * 100.0 if equity else 0.0

    return {
        "total_return_pct": round(total_ret, 2),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(mdd, 2),
        "sharpe": round(sharpe, 2),
        "trades": len(trades),
        "win_rate_pct": round(win_rate, 1),
        "profit_factor": round(profit_factor, 2) if profit_factor != float("inf") else "inf",
        "exposure_pct": round(exposure, 1),
    }


def _group_by_day(prices: list[dict]) -> list[tuple]:
    """Group bars by calendar day: [(day_date, [bars...]), ...]."""
    groups: list[tuple] = []
    for p in prices:
        d = p["date"].date()
        if groups and groups[-1][0] == d:
            groups[-1][1].append(p)
        else:
            groups.append((d, [p]))
    return groups


def _run_one(name: str, label: str, description: str, strategy: Strategy,
             prices: list[dict], astro_by_day: dict, groups: list[tuple],
             initial: float, fee_bps: float, bars_per_year: int = 365) -> StrategyResult:
    """Run one strategy. Astrological signals are day-driven: the strategy is
    consulted once per calendar day and the resulting position transition is
    executed at the close of that day's FIRST bar (the earliest possible
    execution), while equity is tracked at every bar's close."""
    cash, shares = initial, 0.0
    position = False
    equity: list[dict] = []
    trades: list[Trade] = []
    signals_out: list[dict] = []
    open_trade: Trade | None = None

    fee = 1.0 + fee_bps / 10000.0
    history: list[float] = []
    for day_date, bars in groups:
        a = astro_by_day[day_date]
        first_price = bars[0]["close"]
        history.append(first_price)
        sig = strategy.on_day(a, first_price, history)

        if sig.action == Action.BUY and not position:
            shares = cash / (first_price * fee)
            cash = 0.0
            position = True
            open_trade = Trade(a.date, None, first_price, None, None, sig.reason)
            signals_out.append({"date": day_date.isoformat(), "action": "BUY",
                                "confidence": sig.confidence, "reason": sig.reason})
        elif sig.action == Action.SELL and position:
            cash = shares * first_price * fee
            shares = 0.0
            position = False
            open_trade.exit_date = a.date
            open_trade.exit_price = first_price
            open_trade.return_pct = (first_price / open_trade.entry_price - 1.0) * 100.0
            trades.append(open_trade)
            open_trade = None
            signals_out.append({"date": day_date.isoformat(), "action": "SELL",
                                "confidence": sig.confidence, "reason": sig.reason})

        for bar in bars:
            value = cash + shares * bar["close"]
            equity.append({
                "date": day_date.isoformat(),
                "value": round(value, 2),
                "price": bar["close"],
                "in_market": position,
            })
    # Close any open trade at the last price for metric completeness.
    if open_trade is not None and equity:
        last_price = equity[-1]["price"]
        open_trade.exit_date = astro_by_day[groups[-1][0]].date
        open_trade.exit_price = last_price
        open_trade.return_pct = (last_price / open_trade.entry_price - 1.0) * 100.0
        trades.append(open_trade)

    return StrategyResult(
        name=name, label=label, description=description,
        equity=equity, trades=trades, signals=signals_out,
        metrics=_metrics(equity, trades, initial, bars_per_year),
    )


def _clone(strat: Strategy) -> Strategy:
    """A fresh copy of a strategy with its state reset (for the combined vote,
    which must not consume the state of the per-strategy runs)."""
    import copy

    clone = copy.deepcopy(strat)
    clone.reset()
    return clone


def _combined_result(strategies: list[Strategy], results: list[StrategyResult],
                     prices: list[dict], astro_by_day: dict, groups: list[tuple],
                     initial: float, fee_bps: float,
                     bars_per_year: int = 365) -> StrategyResult:
    """Aggregate: confidence-weighted vote across all strategies (day-driven,
    like _run_one, on fresh strategy clones)."""
    cash, shares = initial, 0.0
    position = False
    equity: list[dict] = []
    trades: list[Trade] = []
    signals_out: list[dict] = []
    fee = 1.0 + fee_bps / 10000.0
    open_trade: Trade | None = None
    history: list[float] = []
    clones = [_clone(s) for s in strategies]

    for day_date, bars in groups:
        a = astro_by_day[day_date]
        first_price = bars[0]["close"]
        history.append(first_price)
        # Confidence-weighted vote across all strategies (fresh clones so
        # the per-strategy runs keep their state).
        score = 0.0
        notes: list[str] = []
        for strat in clones:
            sig = strat.on_day(a, first_price, history)
            if sig.action == Action.BUY:
                score += sig.confidence
                notes.append(f"{strat.label}: buy")
            elif sig.action == Action.SELL:
                score -= sig.confidence
                notes.append(f"{strat.label}: sell")
        # Require ~2 strategies' worth of agreement (score threshold 1.5) to
        # avoid churn from low-confidence single-strategy signals.
        if score >= 1.5 and not position:
            shares = cash / (first_price * fee)
            cash = 0.0
            position = True
            open_trade = Trade(a.date, None, first_price, None, None, "Combined vote: " + "; ".join(notes))
            signals_out.append({"date": day_date.isoformat(), "action": "BUY",
                                "confidence": round(score, 2), "reason": "Combined vote: " + "; ".join(notes)})
        elif score <= -1.5 and position:
            cash = shares * first_price * fee
            shares = 0.0
            position = False
            open_trade.exit_date = a.date
            open_trade.exit_price = first_price
            open_trade.return_pct = (first_price / open_trade.entry_price - 1.0) * 100.0
            trades.append(open_trade)
            open_trade = None
            signals_out.append({"date": day_date.isoformat(), "action": "SELL",
                                "confidence": round(score, 2), "reason": "Combined vote: " + "; ".join(notes)})

        for bar in bars:
            value = cash + shares * bar["close"]
            equity.append({
                "date": day_date.isoformat(),
                "value": round(value, 2),
                "price": bar["close"],
                "in_market": position,
            })
    if open_trade is not None and equity:
        last_price = equity[-1]["price"]
        open_trade.exit_date = astro_by_day[groups[-1][0]].date
        open_trade.exit_price = last_price
        open_trade.return_pct = (last_price / open_trade.entry_price - 1.0) * 100.0
        trades.append(open_trade)

    return StrategyResult(
        name="combined", label="Combined (vote)",
        description="Confidence-weighted vote across all strategies.",
        equity=equity, trades=trades, signals=signals_out,
        metrics=_metrics(equity, trades, initial, bars_per_year),
    )


def _infer_bars_per_year(prices: list[dict]) -> int:
    """Estimate bars per year from the median spacing between consecutive bars."""
    if len(prices) < 2:
        return 365
    gaps = [(prices[i + 1]["date"] - prices[i]["date"]).total_seconds() / 3600.0
            for i in range(len(prices) - 1)]
    gaps = sorted(g for g in gaps if g > 0)
    if not gaps:
        return 365
    median_gap = gaps[len(gaps) // 2]
    return max(1, round(24.0 * 365.25 / median_gap))


def run_backtest(
    prices: list[dict],
    strategies: list[Strategy] | None = None,
    initial_cash: float = 10_000.0,
    fee_bps: float = 10.0,
    bars_per_year: int | None = None,
) -> BacktestReport:
    """Run every strategy (and the combined vote) over price data.

    Works on daily or intraday bars: astrological snapshots are computed
    once per calendar day and signals execute at that day's first bar.
    """
    strategies = strategies or default_strategies()
    if bars_per_year is None:
        bars_per_year = _infer_bars_per_year(prices)
    groups = _group_by_day(prices)
    astro_by_day = {
        d: compute_day(datetime(d.year, d.month, d.day, tzinfo=timezone.utc))
        for d, _ in groups
    }

    results: list[StrategyResult] = []
    for strat in strategies:
        res = _run_one(strat.name, strat.label, strat.description, strat,
                       prices, astro_by_day, groups, initial_cash, fee_bps, bars_per_year)
        results.append(res)

    # Buy & hold benchmark.
    bh_return = (prices[-1]["close"] / prices[0]["close"] - 1.0) * 100.0
    bh_equity = []
    for p in prices:
        bh_equity.append({
            "date": p["date"].date().isoformat(),
            "value": round(initial_cash * p["close"] / prices[0]["close"], 2),
            "price": p["close"],
            "in_market": True,
        })
    bh_metrics = _metrics(bh_equity, [], initial_cash, bars_per_year)
    bh_metrics["total_return_pct"] = round(bh_return, 2)

    combined = _combined_result(strategies, results, prices, astro_by_day, groups,
                                initial_cash, fee_bps, bars_per_year)
    return BacktestReport(results=results, buy_and_hold=bh_metrics, combined=combined)

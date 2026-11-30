"""Backtest engine: runs strategies over price data and scores them.

Astrological signals are day-driven: each calendar day gets one ephemeris
snapshot, the strategy is consulted once, and the resulting position
transition executes at that day's first bar close (no look-ahead bias -
astrological events are dated in advance). Works on daily or intraday
bars; Sharpe is annualized by the bar frequency. Long/flat only.
"""
from __future__ import annotations

import inspect
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .ephemeris import compute_day, compute_moon_day
from .indicators import vwap as compute_vwap
from .strategies import Action, Signal, Strategy, default_strategies
from .stoploss import StopLossManager, StopLossConfig, default_config, intraday_config


@dataclass
class Trade:
    entry_date: datetime
    exit_date: datetime | None
    entry_price: float
    exit_price: float | None
    return_pct: float | None
    reason: str
    timeframe: str = ""
    bars_held: int = 0
    entry_confidence: float = 0.0
    exit_confidence: float = 0.0
    pnl: float | None = None
    stop_loss_price: float | None = None
    take_profit_price: float | None = None
    exit_type: str = "strategy"

    def to_dict(self) -> dict:
        return {
            "entry_date": self.entry_date.date().isoformat(),
            "entry_timestamp": self.entry_date.isoformat(),
            "exit_date": self.exit_date.date().isoformat() if self.exit_date else None,
            "exit_timestamp": self.exit_date.isoformat() if self.exit_date else None,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "return_pct": round(self.return_pct, 2) if self.return_pct is not None else None,
            "reason": self.reason,
            "timeframe": self.timeframe,
            "bars_held": self.bars_held,
            "entry_confidence": self.entry_confidence,
            "exit_confidence": self.exit_confidence,
            "pnl": round(self.pnl, 2) if self.pnl is not None else None,
            "stop_loss_price": round(self.stop_loss_price, 2) if self.stop_loss_price is not None else None,
            "take_profit_price": round(self.take_profit_price, 2) if self.take_profit_price is not None else None,
            "exit_type": self.exit_type,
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
             bars_per_year: int = 365, risk_free_rate: float = 0.0) -> dict:
    """Return comprehensive performance metrics from an equity curve.

    Includes the full risk-adjusted comparison matrix:
    - Total return, CAGR
    - Sharpe ratio (risk-free rate adjustable, annualized by bars_per_year)
    - Sortino ratio (downside deviation only)
    - Calmar ratio (CAGR / Max Drawdown)
    - Max drawdown (%) and drawdown duration (bars + calendar days)
    - Win rate, profit factor, average win/loss
    - Exposure, trade count
    """
    if not equity:
        return {}
    final = equity[-1]["value"]
    total_ret = (final / initial - 1.0) * 100.0
    start_d = datetime.fromisoformat(equity[0]["date"])
    end_d = datetime.fromisoformat(equity[-1]["date"])
    years = max((end_d - start_d).days / 365.25, 1e-9)
    cagr = ((final / initial) ** (1.0 / years) - 1.0) * 100.0

    # Max drawdown on the equity curve + duration tracking.
    peak = equity[0]["value"]
    mdd = 0.0
    peak_idx = 0
    trough_idx = 0
    for i, pt in enumerate(equity):
        if pt["value"] > peak:
            peak = pt["value"]
            peak_idx = i
        dd = pt["value"] / peak - 1.0
        if dd < mdd:
            mdd = dd
            trough_idx = i
    mdd *= 100.0
    dd_duration_bars = trough_idx - peak_idx if trough_idx > peak_idx else 0
    dd_duration_days = (end_d - start_d).days * (dd_duration_bars / max(len(equity), 1))

    # Per-bar returns -> Sharpe & Sortino, annualized by bars_per_year.
    daily: list[float] = []
    for prev, cur in zip(equity, equity[1:]):
        if prev["value"] > 0:
            daily.append(cur["value"] / prev["value"] - 1.0)
    sharpe = 0.0
    sortino = 0.0
    rf_per_bar = risk_free_rate / bars_per_year if risk_free_rate > 0 else 0.0
    if len(daily) > 2:
        n = len(daily)
        mean = sum(daily) / n
        var = sum((r - mean) ** 2 for r in daily) / (n - 1)
        std = math.sqrt(var) if var > 0 else 0.0
        # Sharpe: (mean - rf) / std * sqrt(bars_per_year)
        sharpe = ((mean - rf_per_bar) / std) * math.sqrt(bars_per_year) if std > 0 else 0.0
        # Sortino: only downside deviation (returns below target).
        downside = [r for r in daily if r < rf_per_bar]
        if downside:
            dd_var = sum((r - rf_per_bar) ** 2 for r in downside) / len(downside)
            dd_std = math.sqrt(dd_var) if dd_var > 0 else 0.0
            sortino = ((mean - rf_per_bar) / dd_std) * math.sqrt(bars_per_year) if dd_std > 0 else 0.0

    # Calmar: CAGR / Max Drawdown (annualized return per unit of drawdown).
    calmar = cagr / abs(mdd) if mdd < 0 else 0.0

    closed = [t for t in trades if t.return_pct is not None]
    wins = [t for t in closed if t.return_pct > 0]
    losses = [t for t in closed if t.return_pct <= 0]
    win_rate = 100.0 * len(wins) / len(closed) if closed else 0.0
    gross_win = sum(t.return_pct for t in wins)
    gross_loss = -sum(t.return_pct for t in losses)
    profit_factor = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    avg_win = gross_win / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    exposure = sum(1 for pt in equity if pt["in_market"]) / len(equity) * 100.0 if equity else 0.0

    return {
        "total_return_pct": round(total_ret, 2),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(mdd, 2),
        "max_drawdown_duration_bars": dd_duration_bars,
        "max_drawdown_duration_days": round(dd_duration_days, 1),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(calmar, 2),
        "trades": len(trades),
        "win_rate_pct": round(win_rate, 1),
        "profit_factor": round(profit_factor, 2) if profit_factor != float("inf") else "inf",
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "exposure_pct": round(exposure, 1),
    }




def compare_strategies(results: list[StrategyResult],
                       benchmark: dict | None = None) -> list[dict]:
    """Compare strategies using the full risk-adjusted matrix.

    Returns a list of comparison rows, one per strategy, sorted by a
    composite robustness score. Each row includes:
    - name, label, and all metrics
    - vs_benchmark_return: return difference vs benchmark
    - vs_benchmark_drawdown: drawdown difference vs benchmark
    - robustness_score: weighted composite of Sharpe, Sortino, Calmar,
      and drawdown duration (higher = more robust).

    The robustness score emphasizes risk-adjusted consistency over raw
    return, matching the principle that "Strategy B may be more robust
    even with lower return."
    """
    rows: list[dict] = []
    for r in results:
        m = r.metrics
        if not m:
            continue
        row = {
            "name": r.name,
            "label": r.label,
            **m,
        }
        if benchmark:
            row["vs_benchmark_return_pct"] = round(
                m["total_return_pct"] - benchmark.get("total_return_pct", 0), 2)
            row["vs_benchmark_drawdown_pct"] = round(
                m["max_drawdown_pct"] - benchmark.get("max_drawdown_pct", 0), 2)
            row["vs_benchmark_sharpe"] = round(
                m["sharpe"] - benchmark.get("sharpe", 0), 2)
        else:
            row["vs_benchmark_return_pct"] = None
            row["vs_benchmark_drawdown_pct"] = None
            row["vs_benchmark_sharpe"] = None

        # Composite robustness score (0-100).
        # Weights: Sharpe (25%), Sortino (20%), Calmar (20%),
        # Win rate (15%), Profit factor (10%), Drawdown duration (10%).
        sharpe_score = max(0.0, min(m["sharpe"] / 3.0, 1.0)) * 25.0
        sortino_score = max(0.0, min(m["sortino"] / 3.0, 1.0)) * 20.0
        calmar_score = max(0.0, min(m["calmar"] / 3.0, 1.0)) * 20.0
        winrate_score = (m["win_rate_pct"] / 100.0) * 15.0
        pf = m["profit_factor"]
        pf_val = float(pf) if isinstance(pf, str) and pf != "inf" else (
            999.0 if pf == "inf" else (pf if isinstance(pf, (int, float)) else 0.0))
        pf_score = max(0.0, min(pf_val / 2.0, 1.0)) * 10.0
        # Drawdown duration: shorter is better. Cap at 100 bars = 0 score.
        dd_dur = m.get("max_drawdown_duration_bars", 0)
        dd_dur_score = max(0.0, (1.0 - min(dd_dur / 100.0, 1.0))) * 10.0
        row["robustness_score"] = round(
            sharpe_score + sortino_score + calmar_score +
            winrate_score + pf_score + dd_dur_score, 1)

        rows.append(row)

    rows.sort(key=lambda x: x["robustness_score"], reverse=True)
    return rows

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


def _accepts_vwap(strategy: Strategy) -> bool:
    """Check whether a strategy's on_day() accepts the vwap parameter."""
    try:
        sig = inspect.signature(strategy.on_day)
        return "vwap" in sig.parameters
    except (ValueError, TypeError):
        return False


def _executions(strategy: Strategy, prices: list[dict], astro_by_day: dict,
                groups: list[tuple], moon_cache: dict):
    """Yield (snapshot, exec_price, bars, exec_vwap) for a strategy.

    Day-driven strategies get one execution per calendar day (snapshot from
    the full ephemeris, executed at the day's first bar close). Intraday
    strategies get one execution per bar (Moon-only snapshot, executed at
    that bar's close) so they can act on lunar transitions within a day.

    ``exec_vwap`` is the volume-weighted average price for the execution
    bar (or day-group), available to strategies that need it (e.g. Gann
    methods, which use VWAP as the canonical price input).
    """
    if strategy.intraday:
        full_ephem = strategy.full_ephemeris
        for point in prices:
            dt = point["date"]
            if full_ephem:
                # Full ephemeris at each bar for strategies that need all
                # 7 planets (outer-planet aspects, etc.).
                if dt not in moon_cache:
                    moon_cache[dt] = compute_day(dt)
            else:
                if dt not in moon_cache:
                    moon_cache[dt] = compute_moon_day(dt)
            bar_vwap = point.get("vwap", point["close"])
            yield moon_cache[dt], point["close"], [point], bar_vwap
    else:
        for day_date, bars in groups:
            # VWAP for the day: volume-weighted typical price across all
            # bars in the day group.
            num = 0.0
            den = 0.0
            for bar in bars:
                h = bar.get("high", bar.get("close", 0.0))
                l = bar.get("low", bar.get("close", 0.0))
                c = bar.get("close", 0.0)
                v = bar.get("volume", 0.0)
                typical = (h + l + c) / 3.0
                if v > 0:
                    num += typical * v
                    den += v
                else:
                    num += typical
                    den += 1.0
            day_vwap = (num / den) if den > 0 else bars[0]["close"]
            yield astro_by_day[day_date], bars[0]["close"], bars, day_vwap


def _run_one(name: str, label: str, description: str, strategy: Strategy,
             prices: list[dict], astro_by_day: dict, groups: list[tuple],
             initial: float, fee_bps: float, bars_per_year: int = 365,
             moon_cache: dict | None = None, timeframe: str = "1d") -> StrategyResult:
    """Run one strategy. Day-driven strategies are consulted once per calendar
    day and execute at that day's first bar close; intraday strategies are
    consulted at every bar with a Moon-only snapshot and execute at that
    bar's close. Equity is tracked at every bar's close."""
    cash, shares = initial, 0.0
    position = False
    equity: list[dict] = []
    trades: list[Trade] = []
    signals_out: list[dict] = []
    open_trade: Trade | None = None
    entry_bar_idx = -1
    entry_cash = initial
    moon_cache = moon_cache if moon_cache is not None else {}

    # Stop-loss manager: tighter config for intraday, standard for daily.
    sl_config = intraday_config() if strategy.intraday else default_config()
    sl_manager = StopLossManager(sl_config, label=label)

    fee = 1.0 + fee_bps / 10000.0
    history: list[float] = []
    vwap_history: list[float] = []
    last_snapshot = None
    # Tell the strategy how many executions it will see (used by Buy &
    # Hold to detect the last bar). Day-driven strategies see one call
    # per calendar day; intraday strategies see one call per bar.
    _total_executions = len(groups) if not strategy.intraday else len(prices)
    strategy.state["total_bars"] = _total_executions
    # Deactivate stop-loss for strategies that opt out (e.g. Buy & Hold).
    if not getattr(strategy, "use_stop_loss", True):
        sl_manager.active = False
    for a, price, bars, bar_vwap in _executions(strategy, prices, astro_by_day, groups, moon_cache):
        last_snapshot = a
        history.append(price)
        vwap_history.append(bar_vwap)

        # --- Stop-loss check at the execution price (before strategy) ---
        if position and sl_manager.active:
            sl_exit, sl_reason = sl_manager.on_bar(price, a, history)
            if sl_exit:
                cash = shares * price / fee
                shares = 0.0
                position = False
                open_trade.exit_date = a.date
                open_trade.exit_price = price
                open_trade.return_pct = ((price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
                open_trade.exit_confidence = 0.0
                open_trade.bars_held = len(equity) - entry_bar_idx
                open_trade.pnl = cash - entry_cash
                open_trade.exit_type = "stop_loss"
                open_trade.reason = sl_reason
                trades.append(open_trade)
                open_trade = None
                sl_manager.on_sell()
                strategy.notify_exit("stop_loss")
                signals_out.append({"date": a.date.date().isoformat(), "action": "SELL",
                                    "confidence": 0.0, "reason": sl_reason})

        if _accepts_vwap(strategy):
            sig = strategy.on_day(a, price, history, vwap=bar_vwap, vwap_history=vwap_history)
        else:
            sig = strategy.on_day(a, price, history)

        if sig.action == Action.BUY and not position:
            entry_cash = cash
            shares = cash / (price * fee)
            cash = 0.0
            position = True
            entry_bar_idx = len(equity)
            open_trade = Trade(a.date, None, price, None, None, sig.reason,
                               timeframe=timeframe, entry_confidence=sig.confidence)
            sl_manager.on_buy(price, a, history)
            # Use signal-provided SL if available, otherwise use the SL manager.
            if sig.sl_price is not None:
                open_trade.stop_loss_price = sig.sl_price
                # Override the SL manager with the signal-provided price.
                sl_manager.sl_price = sig.sl_price
            else:
                open_trade.stop_loss_price = sl_manager.current_sl()
            # Store signal-provided TP.
            if sig.tp_price is not None:
                open_trade.take_profit_price = sig.tp_price
            signals_out.append({"date": a.date.date().isoformat(), "action": "BUY",
                                "confidence": sig.confidence, "reason": sig.reason,
                                "tp_price": sig.tp_price, "sl_price": sig.sl_price})
        elif sig.action == Action.SELL and position:
            cash = shares * price / fee
            shares = 0.0
            position = False
            open_trade.exit_date = a.date
            open_trade.exit_price = price
            open_trade.return_pct = ((price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
            open_trade.exit_confidence = sig.confidence
            open_trade.bars_held = len(equity) - entry_bar_idx
            open_trade.pnl = cash - entry_cash
            open_trade.exit_type = "strategy"
            trades.append(open_trade)
            open_trade = None
            sl_manager.on_sell()
            strategy.notify_exit("strategy")
            signals_out.append({"date": a.date.date().isoformat(), "action": "SELL",
                                "confidence": sig.confidence, "reason": sig.reason})

        # --- Equity loop with TP + SL checks on remaining bars ---
        for i, bar in enumerate(bars):
            # bars[0] was the execution price (already checked above).
            if i > 0 and position and sl_manager.active:
                # --- Take-profit check ---
                tp_hit = False
                if open_trade and open_trade.take_profit_price is not None:
                    if bar["close"] >= open_trade.take_profit_price:
                        tp_hit = True
                        tp_price_hit = open_trade.take_profit_price
                        tp_reason = f"Take-profit hit: {bar['close']} >= TP {tp_price_hit}"

                # --- Stop-loss check ---
                sl_exit, sl_reason = sl_manager.on_bar(bar["close"], a, history)

                if tp_hit:
                    cash = shares * tp_price_hit / fee
                    shares = 0.0
                    position = False
                    open_trade.exit_date = a.date
                    open_trade.exit_price = tp_price_hit
                    open_trade.return_pct = ((tp_price_hit / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
                    open_trade.exit_confidence = 0.0
                    open_trade.bars_held = len(equity) - entry_bar_idx
                    open_trade.pnl = cash - entry_cash
                    open_trade.exit_type = "take_profit"
                    open_trade.reason = tp_reason
                    trades.append(open_trade)
                    open_trade = None
                    sl_manager.on_sell()
                    strategy.notify_exit("take_profit")
                elif sl_exit:
                    cash = shares * bar["close"] / fee
                    shares = 0.0
                    position = False
                    open_trade.exit_date = a.date
                    open_trade.exit_price = bar["close"]
                    open_trade.return_pct = ((bar["close"] / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
                    open_trade.exit_confidence = 0.0
                    open_trade.bars_held = len(equity) - entry_bar_idx
                    open_trade.pnl = cash - entry_cash
                    open_trade.exit_type = "stop_loss"
                    open_trade.reason = sl_reason
                    trades.append(open_trade)
                    open_trade = None
                    sl_manager.on_sell()
                    strategy.notify_exit("stop_loss")
            value = cash + shares * bar["close"]
            equity.append({
                "date": a.date.date().isoformat(),
                "value": round(value, 2),
                "price": bar["close"],
                "in_market": position,
            })
            # Also signal TP/SL on the execution bar for UI display.
            if i == 0 and position and open_trade:
                if open_trade.take_profit_price is not None:
                    signals_out.append({"date": a.date.date().isoformat(),
                                        "action": "TP_SET",
                                        "confidence": 0.0,
                                        "reason": f"TP set at {open_trade.take_profit_price:.2f}",
                                        "tp_price": open_trade.take_profit_price,
                                        "sl_price": open_trade.stop_loss_price})
    # Close any open trade at the last price for metric completeness.
    if open_trade is not None and equity:
        last_price = equity[-1]["price"]
        open_trade.exit_date = last_snapshot.date
        open_trade.exit_price = last_price
        open_trade.return_pct = ((last_price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
        open_trade.bars_held = len(equity) - entry_bar_idx
        open_trade.pnl = (cash + shares * last_price) - entry_cash
        open_trade.exit_type = "end_of_data"
        strategy.notify_exit("end_of_data")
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
                     bars_per_year: int = 365,
                     moon_cache: dict | None = None,
                     timeframe: str = "1d") -> StrategyResult:
    """Aggregate: confidence-weighted vote across all strategies (day-driven,
    on fresh strategy clones). Intraday strategies contribute their
    first-bar state to the vote; their full per-bar signals are used in
    their own per-strategy run."""
    cash, shares = initial, 0.0
    position = False
    equity: list[dict] = []
    trades: list[Trade] = []
    signals_out: list[dict] = []
    fee = 1.0 + fee_bps / 10000.0
    open_trade: Trade | None = None
    entry_bar_idx = -1
    entry_cash = initial
    history: list[float] = []
    vwap_history: list[float] = []
    moon_cache = moon_cache if moon_cache is not None else {}
    clones = [_clone(s) for s in strategies]

    # Stop-loss manager for the combined vote position.
    sl_config = default_config()
    sl_manager = StopLossManager(sl_config, label="Combined")

    for day_date, bars in groups:
        a = astro_by_day[day_date]
        first_price = bars[0]["close"]
        first_dt = bars[0]["date"]
        if first_dt not in moon_cache:
            moon_cache[first_dt] = compute_moon_day(first_dt)
        moon_a = moon_cache[first_dt]
        history.append(first_price)
        day_vwap = bars[0].get("vwap", first_price)
        vwap_history.append(day_vwap)

        # --- Stop-loss check at the execution price (before vote) ---
        if position and sl_manager.active:
            sl_exit, sl_reason = sl_manager.on_bar(first_price, a, history)
            if sl_exit:
                cash = shares * first_price / fee
                shares = 0.0
                position = False
                open_trade.exit_date = a.date
                open_trade.exit_price = first_price
                open_trade.return_pct = ((first_price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
                open_trade.exit_confidence = 0.0
                open_trade.bars_held = len(equity) - entry_bar_idx
                open_trade.pnl = cash - entry_cash
                open_trade.exit_type = "stop_loss"
                open_trade.reason = sl_reason
                trades.append(open_trade)
                open_trade = None
                sl_manager.on_sell()
                signals_out.append({"date": day_date.isoformat(), "action": "SELL",
                                    "confidence": 0.0, "reason": sl_reason})

        # Confidence-weighted vote across all strategies (fresh clones so
        # the per-strategy runs keep their state).
        score = 0.0
        notes: list[str] = []
        for strat in clones:
            # Intraday strategies with full_ephemeris need the full snapshot;
            # others get the lightweight Moon-only snapshot.
            if strat.intraday and not strat.full_ephemeris:
                snap = moon_a
            else:
                snap = a
            bar_vwap_cv = bars[0].get("vwap", first_price)
            if _accepts_vwap(strat):
                sig = strat.on_day(snap, first_price, history,
                                    vwap=bar_vwap_cv, vwap_history=vwap_history)
            else:
                sig = strat.on_day(snap, first_price, history)
            if sig.action == Action.BUY:
                score += sig.confidence
                notes.append(f"{strat.label}: buy")
            elif sig.action == Action.SELL:
                score -= sig.confidence
                notes.append(f"{strat.label}: sell")
        # Require ~2 strategies' worth of agreement (score threshold 1.5) to
        # avoid churn from low-confidence single-strategy signals.
        if score >= 1.5 and not position:
            entry_cash = cash
            shares = cash / (first_price * fee)
            cash = 0.0
            position = True
            entry_bar_idx = len(equity)
            open_trade = Trade(a.date, None, first_price, None, None,
                               "Combined vote: " + "; ".join(notes),
                               timeframe=timeframe, entry_confidence=round(score, 2))
            sl_manager.on_buy(first_price, a, history)
            open_trade.stop_loss_price = sl_manager.current_sl()
            signals_out.append({"date": day_date.isoformat(), "action": "BUY",
                                "confidence": round(score, 2), "reason": "Combined vote: " + "; ".join(notes)})
        elif score <= -1.5 and position:
            cash = shares * first_price / fee
            shares = 0.0
            position = False
            open_trade.exit_date = a.date
            open_trade.exit_price = first_price
            open_trade.return_pct = ((first_price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
            open_trade.exit_confidence = round(abs(score), 2)
            open_trade.bars_held = len(equity) - entry_bar_idx
            open_trade.pnl = cash - entry_cash
            open_trade.exit_type = "strategy"
            trades.append(open_trade)
            open_trade = None
            sl_manager.on_sell()
            signals_out.append({"date": day_date.isoformat(), "action": "SELL",
                                "confidence": round(abs(score), 2), "reason": "Combined vote: " + "; ".join(notes)})

        # --- Equity loop with SL checks on remaining bars ---
        for i, bar in enumerate(bars):
            if i > 0 and position and sl_manager.active:
                sl_exit, sl_reason = sl_manager.on_bar(bar["close"], a, history)
                if sl_exit:
                    cash = shares * bar["close"] / fee
                    shares = 0.0
                    position = False
                    open_trade.exit_date = a.date
                    open_trade.exit_price = bar["close"]
                    open_trade.return_pct = ((bar["close"] / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
                    open_trade.exit_confidence = 0.0
                    open_trade.bars_held = len(equity) - entry_bar_idx
                    open_trade.pnl = cash - entry_cash
                    open_trade.exit_type = "stop_loss"
                    open_trade.reason = sl_reason
                    trades.append(open_trade)
                    open_trade = None
                    sl_manager.on_sell()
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
        open_trade.return_pct = ((last_price / open_trade.entry_price) / (fee * fee) - 1.0) * 100.0
        open_trade.bars_held = len(equity) - entry_bar_idx
        open_trade.pnl = (cash + shares * last_price) - entry_cash
        open_trade.exit_type = "end_of_data"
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
    timeframe: str = "1d",
    stop_loss_config: StopLossConfig | None = None,
) -> BacktestReport:
    """Run every strategy (and the combined vote) over price data.

    Works on daily or intraday bars: astrological snapshots are computed
    once per calendar day and signals execute at that day's first bar.

    stop_loss_config: optional StopLossConfig to override the default
    per-strategy SL settings.  By default, intraday strategies use
    intraday_config() and day-driven strategies use default_config().
    """
    strategies = strategies or default_strategies()
    if bars_per_year is None:
        bars_per_year = _infer_bars_per_year(prices)
    groups = _group_by_day(prices)
    astro_by_day = {
        d: compute_day(datetime(d.year, d.month, d.day, tzinfo=timezone.utc))
        for d, _ in groups
    }
    moon_cache: dict = {}  # bar datetime -> Moon-only snapshot (intraday strategies)

    results: list[StrategyResult] = []
    for strat in strategies:
        res = _run_one(strat.name, strat.label, strat.description, strat,
                       prices, astro_by_day, groups, initial_cash, fee_bps,
                       bars_per_year, moon_cache, timeframe=timeframe)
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
                                initial_cash, fee_bps, bars_per_year, moon_cache,
                                timeframe=timeframe)
    return BacktestReport(results=results, buy_and_hold=bh_metrics, combined=combined)


def live_direction(
    prices: list[dict],
    strategies: list[Strategy] | None = None,
    fee_bps: float = 10.0,
    vote_threshold: float = 1.5,
) -> dict:
    """Evaluate every strategy at the *latest* bar and return a live
    consensus direction (BUY / SELL / HOLD) for intraday / margin use.

    This is the "what should I do today" signal. Each strategy is fed
    the full price history so its stateful logic (MA crosses, phase
    tracking, panchang gates) is correct, and the *last* signal each
    strategy produces is captured. Those are combined with the same
    confidence-weighted vote the backtest uses, yielding one bullet
    direction plus the per-strategy breakdown for the live session.

    Returns a dict with: direction, confidence, score, price, date,
    timeframe, counts, panchang, and per-strategy signals.
    """
    strategies = strategies or default_strategies()
    if not prices:
        return {"error": "no price data"}

    groups = _group_by_day(prices)
    astro_by_day = {
        d: compute_day(datetime(d.year, d.month, d.day, tzinfo=timezone.utc))
        for d, _ in groups
    }
    moon_cache: dict = {}

    last_bar = prices[-1]
    current_price = last_bar["close"]
    current_dt = last_bar["date"]

    per_strategy: list[dict] = []
    for strat in strategies:
        history: list[float] = []
        vwap_history: list[float] = []
        last_sig: Signal | None = None
        # Track the strategy's *position state* (long/flat) rather than its
        # last edge signal. Strategies emit BUY/SELL only on transitions, so
        # the last signal is often HOLD even while the strategy is long.
        in_market = False
        for a, price, _bars, bar_vwap in _executions(strat, prices, astro_by_day,
                                                     groups, moon_cache):
            history.append(price)
            vwap_history.append(bar_vwap)
            if _accepts_vwap(strat):
                last_sig = strat.on_day(a, price, history,
                                        vwap=bar_vwap,
                                        vwap_history=vwap_history)
            else:
                last_sig = strat.on_day(a, price, history)
            if last_sig.action == Action.BUY:
                in_market = True
            elif last_sig.action == Action.SELL:
                in_market = False
        # The position-state action: BUY if long, SELL if flat.
        action = "BUY" if in_market else "SELL"
        per_strategy.append({
            "name": strat.name,
            "label": strat.label,
            "description": strat.description,
            "intraday": strat.intraday,
            "action": action,
            "confidence": round(last_sig.confidence if last_sig else 0.0, 3),
            "reason": last_sig.reason if last_sig else "",
        })

    buy_score = sum(s["confidence"] for s in per_strategy if s["action"] == "BUY")
    sell_score = sum(s["confidence"] for s in per_strategy if s["action"] == "SELL")
    net = buy_score - sell_score
    n_buy = sum(1 for s in per_strategy if s["action"] == "BUY")
    n_sell = sum(1 for s in per_strategy if s["action"] == "SELL")
    n_hold = sum(1 for s in per_strategy if s["action"] == "HOLD")

    if net >= vote_threshold:
        direction = "BUY"
    elif net <= -vote_threshold:
        direction = "SELL"
    else:
        direction = "HOLD"

    # Confidence: combines the confidence-weighted net vote with the
    # raw count of strategies agreeing with the direction. This prevents
    # a 100% confidence when a small number of high-confidence strategies
    # outweigh many zero-confidence strategies on the opposite side.
    total_conf = buy_score + sell_score
    total_strategies = n_buy + n_sell
    if direction == "BUY":
        n_agree = n_buy
    elif direction == "SELL":
        n_agree = n_sell
    else:
        n_agree = 0
    conf_ratio = abs(net) / total_conf if total_conf > 0 else 0.0
    count_ratio = n_agree / total_strategies if total_strategies > 0 else 0.0
    confidence = round(conf_ratio * count_ratio, 3)

    # Today's panchang (local, from ephemeris) - the drivers of the
    # panchang-based strategies, shown next to the direction bullet.
    try:
        from .panchang import compute_panchang
        pc = compute_panchang(current_dt)
        panchang = {
            "date": current_dt.date().isoformat(),
            "tithi": pc.tithi,
            "nakshatra": pc.nakshatra,
            "nakshatra_pada": pc.nakshatra_pada,
            "yoga": pc.yoga,
            "karana": pc.karana,
            "vara": pc.vara,
            "yoga_auspicious": pc.yoga_auspicious,
            "karana_favorable": pc.karana_favorable,
            "is_new_moon": pc.is_new_moon,
            "is_full_moon": pc.is_full_moon,
            "summary": pc.summary(),
            "source": "local ephemeris",
        }
    except Exception:
        panchang = {}

    return {
        "direction": direction,
        "confidence": confidence,
        "score": round(net, 3),
        "buy_score": round(buy_score, 3),
        "sell_score": round(sell_score, 3),
        "counts": {"buy": n_buy, "sell": n_sell, "hold": n_hold},
        "price": current_price,
        "date": current_dt.date().isoformat(),
        "datetime": current_dt.isoformat(),
        "strategies_total": len(per_strategy),
        "panchang": panchang,
        "signals": per_strategy,
    }

"""AstroTrade web dashboard.

A small FastAPI app: pick a dataset, run the astrological backtest, and
interactively inspect price charts, strategy equity, signals and the
upcoming astro event calendar. Serves on 0.0.0.0 so it works as a live
preview; all assets are self-contained (no CDN).

Run:  python run_astro_trade.py   (opens http://localhost:8100)
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .data import DATASETS, get_dataset, load_csv, synthetic_series, synthetic_series_tf, TIMEFRAMES
from .engine import run_backtest, live_direction, compare_strategies, _metrics, _infer_bars_per_year
from .data_cache import get_cached, store_cached, is_cached, cache_info, list_cache, clear_cache
from .stoploss import StopLossManager, default_config, intraday_config, assess_astro_risk
from .ephemeris import compute_day, next_events
from .charting import (transform_chart, compute_indicator, apply_scale,
                       CHART_TYPES, DRAWING_TOOLS, INDICATORS, SCALE_TYPES, GRAPH_DRAW_TYPES,
                       fibonacci_levels, fibonacci_fan, gann_fan, pitchfork,
                       linear_regression_channel, raff_regression_channel, zigzag, gann_grid)
from .live import (fetch_panchang, panchang_summary, live_dataset_choices,
                   fetch_live_series, fetch_live_price, fetch_binance_klines, LIVE_COINS,
                   fetch_historical_series)
from .panchang import muhurta_timings
from .strategies import default_strategies

UPLOAD_DIR = Path(os.environ.get("ASTRO_UPLOAD_DIR", "data/uploads"))

app = FastAPI(title="AstroTrade - Financial Astrology Strategy Lab")

# Cache of uploaded datasets: name -> price points.
_uploads: dict[str, list[dict]] = {}


def _dataset_choices() -> list[dict]:
    choices = [{"id": k, "name": v["name"]} for k, v in DATASETS.items()]
    # Live Binance sources (real BTC/USDT & ETH/USDT, no API key).
    choices.extend(live_dataset_choices())
    for name, rows in _uploads.items():
        span = (rows[-1]["date"] - rows[0]["date"]).days
        choices.append({"id": name, "name": f"{name} (uploaded, {span}d)"})
    return choices


@app.get("/api/datasets")
def api_datasets():
    return {"datasets": _dataset_choices()}


@app.get("/api/panchang")
def api_panchang(city: str = "mumbai"):
    """Today's Vedic Panchang from Nitya Panchangam (free, no API key).

    Returns tithi, nakshatra, yoga, karana, sunrise/sunset and muhurta
    (rahu kalam, yamagandam, abhijit) plus Sun/Moon longitudes - the
    daily planetary options the Vedic strategies are built around.
    Falls back to None (HTTP 503) if the free API is unreachable.
    """
    data = fetch_panchang(city=city)
    if data is None:
        return JSONResponse({"error": "Panchang service unreachable"}, status_code=503)
    return {"panchang": panchang_summary(data)}


@app.get("/api/calendar")
def api_calendar(days: int = 60):
    events = next_events(datetime.now(timezone.utc), days=days)
    return {
        "events": [
            {"date": e["date"].date().isoformat(), "kind": e["kind"], "detail": e["detail"]}
            for e in events
        ]
    }


@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    # Strip any path components and reject traversal / control chars.
    raw_name = os.path.basename(file.filename or "upload.csv")
    name = raw_name.replace(".csv", "").replace(".", "_").replace("", "_").strip()
    if not name or name in ("_", "..") or any(c in name for c in ("\x00",)):
        return JSONResponse({"error": "Invalid filename"}, status_code=400)
    path = UPLOAD_DIR / f"{name}.csv"
    content = await file.read()
    path.write_bytes(content)
    try:
        rows = load_csv(str(path))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    _uploads[name] = rows
    return {"ok": True, "dataset": name, "rows": len(rows),
            "start": rows[0]["date"].date().isoformat(),
            "end": rows[-1]["date"].date().isoformat()}


@app.get("/api/backtest")
def api_backtest(dataset: str = "btc", fee: float = 10.0,
                 mode: str = "live", tf: str = "1d",
                 start: str | None = None, end: str | None = None):
    """Run a backtest. mode='live' fetches current data; mode='historical'
    fetches a date range. tf can be 5m/15m/30m/1h/4h/1d."""
    fee = max(0.0, min(10000.0, fee))
    if tf not in TIMEFRAMES:
        return JSONResponse({"error": f"Unknown timeframe {tf!r}"}, status_code=400)
    # Parse start/end dates (applicable to all modes and dataset types).
    start_dt = None
    end_dt = None
    if start:
        try:
            start_dt = datetime.fromisoformat(start)
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return JSONResponse({"error": "Bad start date format, use ISO (YYYY-MM-DD)"}, status_code=400)
    if end:
        try:
            end_dt = datetime.fromisoformat(end)
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return JSONResponse({"error": "Bad end date format, use ISO (YYYY-MM-DD)"}, status_code=400)

    # Cache key for this dataset + timeframe + date range.
    cache_start = start.split("T")[0] if start else None
    cache_end = end.split("T")[0] if end else None

    # Check the local cache first — if data was fetched before for this
    # exact dataset + timeframe + date range, load it instead of
    # re-fetching from the API.
    cached_prices = get_cached(dataset, tf, cache_start, cache_end)
    cache_source = None
    if cached_prices:
        prices = cached_prices
        cache_source = "cache"
        # Apply date filtering to the cached data (same as fresh fetch).
        if start_dt is not None or end_dt is not None:
            filtered: list[dict] = []
            for p in prices:
                pd = p["date"]
                if pd.tzinfo is None:
                    pd = pd.replace(tzinfo=timezone.utc)
                if start_dt is not None and pd < start_dt:
                    continue
                if end_dt is not None and pd > end_dt:
                    continue
                filtered.append(p)
            prices = filtered
    else:
        # No cache — fetch from the API/source, then store to cache.
        if mode == "historical":
            if dataset in LIVE_COINS:
                if start_dt is None:
                    start_dt = datetime.now(timezone.utc) - timedelta(days=90)
                if end_dt is None:
                    end_dt = datetime.now(timezone.utc)
                prices = fetch_historical_series(dataset, tf, start_dt, end_dt)
            elif dataset in DATASETS:
                cfg = DATASETS[dataset]
                prices = synthetic_series_tf(tf, days=cfg.get("days", 1460),
                                             start_price=cfg["start_price"],
                                             vol_annual=cfg["vol"], seed=cfg["seed"])
            elif dataset in _uploads:
                prices = _uploads[dataset]
            else:
                return JSONResponse({"error": f"Unknown dataset {dataset!r}"}, status_code=400)
        else:  # live mode
            if dataset in DATASETS or dataset in LIVE_COINS:
                if dataset in DATASETS:
                    cfg = DATASETS[dataset]
                    prices = synthetic_series_tf(tf, days=cfg.get("days", 1460),
                                                 start_price=cfg["start_price"],
                                                 vol_annual=cfg["vol"], seed=cfg["seed"])
                else:
                    prices = fetch_live_series(dataset, tf=tf, days=365)
            elif dataset in _uploads:
                prices = _uploads[dataset]
            else:
                return JSONResponse({"error": f"Unknown dataset {dataset!r}"}, status_code=400)

    # Apply date-range filtering to ALL dataset types (synthetic, live,
    # uploaded).  This lets users test any sub-period of a multi-year
    # dataset, and prevents "future" trades from appearing when the
    # synthetic series spans years ahead.
    if cache_source is None:
        # Only filter and cache if we did a fresh fetch (not from cache).
        if start_dt is not None or end_dt is not None:
            filtered: list[dict] = []
            for p in prices:
                pd = p["date"]
                if pd.tzinfo is None:
                    pd = pd.replace(tzinfo=timezone.utc)
                if start_dt is not None and pd < start_dt:
                    continue
                if end_dt is not None and pd > end_dt:
                    continue
                filtered.append(p)
            prices = filtered
        # Store the fetched data to the local cache so future runs with
        # different strategies reuse it without re-fetching.
        if prices and len(prices) > 1:
            src_name = "synthetic" if dataset in DATASETS else (
                "live" if dataset in LIVE_COINS else "uploaded")
            store_cached(dataset, tf, cache_start, cache_end, prices, src_name)

    # Fresh strategies for every run (they are stateful).
    strategies = default_strategies()
    report = run_backtest(prices, strategies=strategies, initial_cash=10_000.0,
                          fee_bps=fee, timeframe=tf)

    # Astro calendar overlay for the chart (phases + retrogrades).
    first, last = prices[0]["date"], prices[-1]["date"]
    overlay: list[dict] = []
    for i in range((last - first).days + 1):
        day = compute_day(first + timedelta(days=i))
        if day.is_new_moon or day.is_full_moon:
            overlay.append({
                "date": day.date.date().isoformat(),
                "kind": "eclipse" if day.is_eclipse else ("new" if day.is_new_moon else "full"),
            })

    merc_retro: list[str] = []
    prev = None
    for i in range((last - first).days + 1):
        day = compute_day(first + timedelta(days=i))
        r = day.retrogrades["Mercury"]
        today = (first + timedelta(days=i)).date().isoformat()
        if r and prev is False:
            merc_retro.append(today + "|start")
        if not r and prev is True:
            merc_retro.append(today + "|end")
        prev = r

    return {
        "dataset": dataset,
        "range": {"start": first.date().isoformat(), "end": last.date().isoformat()},
        "timeframe": tf,
        "report": report.to_dict(),
        "overlay": {"moon_phases": overlay, "mercury_retro": merc_retro},
        "cache": cache_info(dataset, tf, cache_start, cache_end),
    }



# ---------------------------------------------------------------------------
# Live session state (module-level, keyed by "dataset:tf")
# ---------------------------------------------------------------------------
_live_sessions: dict[str, dict] = {}


def _get_live_session(dataset: str, tf: str, fee_bps: float) -> dict:
    """Get or create a live session for a dataset + timeframe.

    A session holds:
    - price_history: rolling list of {"date", "close"} bars
    - events: list of signal events {"date", "price", "type", "strategy", "reason", "sl_price"}
    - position: current open position dict or None
    - sl_manager: StopLossManager for the current position
    - strategies: fresh strategy instances (cloned on each session start)
    - history_closes: list of close prices for indicator warmup
    - last_tick: last fetched tick price/timestamp
    """
    key = f"{dataset}:{tf}"
    sess = _live_sessions.get(key)
    if sess is not None:
        return sess

    # Fresh strategies for the session.
    from .strategies import default_strategies
    strategies = default_strategies()

    # Fetch initial history (last 365 bars at the timeframe).
    if dataset in DATASETS:
        cfg = DATASETS[dataset]
        prices = synthetic_series_tf(tf, days=365,
                                     start_price=cfg["start_price"],
                                     vol_annual=cfg["vol"], seed=cfg["seed"])
        source = "synthetic"
        is_live = False
    elif dataset in LIVE_COINS:
        prices, source, is_live = _live_prices(dataset, tf, 365)
    elif dataset in _uploads:
        prices = _uploads[dataset][-365:]
        source = "uploaded"
        is_live = False
    else:
        prices = synthetic_series_tf(tf, days=365, seed=11)
        source = "synthetic"
        is_live = False

    if not prices:
        prices = synthetic_series_tf(tf, days=365, seed=11)
        source = "synthetic"
        is_live = False

    sess = {
        "price_history": list(prices[-300:]),  # rolling window for the chart
        "events": [],
        "position": None,
        "sl_manager": None,
        "strategies": strategies,
        "history_closes": [p["close"] for p in prices],
        "history_vwaps": [p.get("vwap", p["close"]) for p in prices],
        "last_tick": None,
        "source": source,
        "is_live": is_live,
        "fee": fee_bps,
        "tf": tf,
        "dataset": dataset,
        "trade_history": [],        # structured trade records
        "peak_equity": initial_equity if "initial_equity" in dir() else 10000.0,
        "buy_threshold": 1.5,      # configurable buy score threshold
        "cooldown_bars": 2,        # bars to wait before re-entry after exit
        "cooldown_countdown": 0,
        "max_drawdown_pct": 25.0,  # circuit breaker: max DD before stopping
        "halted": False,            # circuit breaker halted
        "follow_strategy": None,   # name of a specific strategy to follow
        "tp_price": None,          # take-profit price for current position
        "entry_cash": 10000.0,
    }
    _live_sessions[key] = sess
    return sess


@app.get("/api/live/session")
def api_live_session(dataset: str = "btc", tf: str = "1h",
                     fee: float = 10.0):
    """Real-time live session: fetches the latest tick, evaluates all
    strategies, checks stop-loss, and returns the price chart data with
    BUY/SELL/SL marker events.

    Each poll appends the latest tick to the rolling price history,
    runs every strategy on the latest bar, and manages a live position
    with stop-loss. The response includes:
    - price_history: the rolling price series for the chart
    - events: list of BUY/SELL/SL marker events (date, price, type, strategy, reason, sl_price)
    - position: current open position {entry_price, entry_date, sl_price, entry_confidence} or None
    - signal_counts: buy/sell/hold counts from the latest strategy evaluation
    - price: the latest tick price
    - date: the latest tick timestamp
    - source: data source name
    - is_live: whether the data is real-time
    """
    fee_bps = max(0.0, min(10000.0, fee))
    if tf not in TIMEFRAMES:
        return JSONResponse({"error": f"Unknown timeframe {tf!r}"}, status_code=400)

    sess = _get_live_session(dataset, tf, fee_bps)

    # --- Fetch the latest tick price ---
    tick_price = None
    tick_date = None
    if dataset in LIVE_COINS:
        live_price = fetch_live_price(dataset)
        if live_price is not None:
            tick_price, source = live_price
            tick_date = datetime.now(timezone.utc)
            sess["is_live"] = True
            sess["source"] = source

    if tick_price is None:
        # No live tick available — use the last bar's close as the latest.
        if sess["price_history"]:
            tick_price = sess["price_history"][-1]["close"]
            tick_date = sess["price_history"][-1]["date"]
        else:
            return JSONResponse({"error": "No price data available"}, status_code=400)

    # --- Append the tick to the rolling history ---
    sess["price_history"].append({"date": tick_date, "close": tick_price})
    sess["history_closes"].append(tick_price)
    # Keep the rolling window manageable (last 300 bars).
    if len(sess["price_history"]) > 300:
        sess["price_history"] = sess["price_history"][-300:]

    # --- Evaluate strategies on the latest bar ---
    from .ephemeris import compute_day, compute_moon_day
    groups = _group_by_day_local(sess["price_history"])
    last_dt = tick_date
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)

    # Build the astro snapshot for the latest day.
    try:
        day_key = last_dt.date()
        full_day = compute_day(datetime(day_key.year, day_key.month, day_key.day, tzinfo=timezone.utc))
    except Exception:
        full_day = compute_moon_day(last_dt)

    # Compute VWAP for the latest tick. For live ticks we use the close
    # as a proxy; for historical bars we use the stored vwap.
    tick_vwap = tick_price
    if sess["history_vwaps"]:
        # Use the last few bars to estimate VWAP for the current tick.
        tail = sess["history_vwaps"][-5:] if len(sess["history_vwaps"]) >= 5 else sess["history_vwaps"]
        tick_vwap = sum(tail) / len(tail)

    # Evaluate each strategy on the latest bar.
    from .engine import _accepts_vwap
    from .strategies import Action
    per_strategy_signals = []
    buy_score = 0.0
    sell_score = 0.0

    for strat in sess["strategies"]:
        # Use full snapshot for day-driven strategies and for intraday
        # strategies that need the full ephemeris (full_ephemeris=True).
        # Other intraday strategies get the lightweight Moon-only snapshot.
        if strat.intraday and not strat.full_ephemeris:
            snap = compute_moon_day(last_dt)
        else:
            snap = full_day

        # Reset strategy state each poll to avoid stale signals building up.
        strat.reset()
        strat.state["total_bars"] = len(sess["price_history"])

        # Pass VWAP to strategies that accept it.
        if _accepts_vwap(strat):
            sig = strat.on_day(snap, tick_price, sess["history_closes"],
                                vwap=tick_vwap, vwap_history=sess["history_vwaps"])
        else:
            sig = strat.on_day(snap, tick_price, sess["history_closes"])

        action = "BUY" if sig.action == Action.BUY else (
            "SELL" if sig.action == Action.SELL else "HOLD")
        per_strategy_signals.append({
            "name": strat.name,
            "label": strat.label,
            "action": action,
            "confidence": round(sig.confidence, 3),
            "reason": sig.reason,
            "tp_price": round(sig.tp_price, 2) if sig.tp_price is not None else None,
            "sl_price": round(sig.sl_price, 2) if sig.sl_price is not None else None,
        })
        if action == "BUY":
            buy_score += sig.confidence
        elif action == "SELL":
            sell_score -= sig.confidence

    # --- Manage position + TP + SL ---
    fee_factor = 1.0 + fee_bps / 10000.0
    position = sess["position"]
    sl_mgr = sess["sl_manager"]
    n_buy = sum(1 for s in per_strategy_signals if s["action"] == "BUY")
    n_sell = sum(1 for s in per_strategy_signals if s["action"] == "SELL")
    n_hold = len(per_strategy_signals) - n_buy - n_sell

    # Check if any strategy signals SELL while in position.
    strategy_sell = any(s["action"] == "SELL" for s in per_strategy_signals)

    # Determine entry signal: either the followed strategy, or combined vote.
    def _should_buy() -> bool:
        follow = sess.get("follow_strategy")
        if follow:
            for s in per_strategy_signals:
                if s["name"] == follow and s["action"] == "BUY":
                    return True
            return False
        return buy_score >= sess.get("buy_threshold", 1.5)

    # --- TP check (before SL) ---
    if position is not None:
        tp_price = position.get("tp_price")
        if tp_price is not None and tick_price >= tp_price:
            # Take-profit hit.
            ret = ((tick_price / position["entry_price"]) / (fee_factor * fee_factor) - 1.0) * 100.0
            position["exit_price"] = tick_price
            position["exit_date"] = tick_date
            position["exit_reason"] = f"Take-profit hit: {tick_price} >= TP {tp_price}"
            position["exit_type"] = "take_profit"
            position["return_pct"] = ret
            sess["events"].append({
                "date": tick_date.isoformat(),
                "price": tick_price,
                "type": "TP_HIT",
                "strategy": position.get("strategy_label", "Live"),
                "reason": position["exit_reason"],
                "sl_price": position.get("sl_price"),
            })
            sess["trade_history"].append(position)
            sess["position"] = None
            sess["sl_manager"] = None
            sess["tp_price"] = None
            sess["cooldown_countdown"] = sess.get("cooldown_bars", 2)
            position = None
            if sl_mgr is not None:
                sl_mgr.on_sell()

    # --- SL check ---
    if position is not None and sl_mgr is not None and sl_mgr.active:
        sl_exit, sl_reason = sl_mgr.on_bar(tick_price, full_day, sess["history_closes"])
        if sl_exit:
            position["exit_price"] = tick_price
            position["exit_date"] = tick_date
            position["exit_reason"] = sl_reason
            position["exit_type"] = "stop_loss"
            position["return_pct"] = ((tick_price / position["entry_price"]) / (fee_factor * fee_factor) - 1.0) * 100.0
            sess["events"].append({
                "date": tick_date.isoformat(),
                "price": tick_price,
                "type": "SELL",
                "strategy": "Stop-Loss",
                "reason": sl_reason,
                "sl_price": sl_mgr.sl_price,
            })
            sess["trade_history"].append(position)
            sess["position"] = None
            sess["sl_manager"] = None
            sess["tp_price"] = None
            sess["cooldown_countdown"] = sess.get("cooldown_bars", 2)
            position = None
            sl_mgr.on_sell()

    # --- Strategy SELL exit ---
    if position is not None and strategy_sell:
        position["exit_price"] = tick_price
        position["exit_date"] = tick_date
        position["exit_reason"] = "Strategy SELL signal"
        position["exit_type"] = "strategy"
        position["return_pct"] = ((tick_price / position["entry_price"]) / (fee_factor * fee_factor) - 1.0) * 100.0
        seller = next((s for s in per_strategy_signals if s["action"] == "SELL"), None)
        sess["events"].append({
            "date": tick_date.isoformat(),
            "price": tick_price,
            "type": "SELL",
            "strategy": seller["label"] if seller else "Strategy",
            "reason": seller["reason"] if seller else "Strategy SELL",
            "sl_price": position.get("sl_price"),
        })
        sess["trade_history"].append(position)
        sess["position"] = None
        sess["sl_manager"] = None
        sess["tp_price"] = None
        sess["cooldown_countdown"] = sess.get("cooldown_bars", 2)
        position = None
        if sl_mgr is not None:
            sl_mgr.on_sell()

    # --- Re-entry cooldown ---
    if sess["cooldown_countdown"] > 0:
        sess["cooldown_countdown"] -= 1

    # --- Circuit breaker: check max drawdown ---
    if not sess["halted"] and sess["trade_history"]:
        total_pnl = sum(t.get("return_pct", 0) for t in sess["trade_history"])
        if total_pnl < -sess.get("max_drawdown_pct", 25.0):
            sess["halted"] = True
            sess["events"].append({
                "date": tick_date.isoformat(),
                "price": tick_price,
                "type": "HALT",
                "strategy": "Circuit Breaker",
                "reason": f"Max drawdown exceeded: {total_pnl:.1f}%",
                "sl_price": None,
            })

    # --- Entry: open a new position ---
    if (position is None and not sess["halted"]
            and sess["cooldown_countdown"] <= 0
            and _should_buy()):
        entry_price = tick_price
        sl_cfg = intraday_config() if any(s.intraday for s in sess["strategies"]) else default_config()
        sl_mgr = StopLossManager(sl_cfg, label="Live")
        sl_mgr.on_buy(entry_price, full_day, sess["history_closes"])

        # Determine TP/SL: prefer signal-provided, fall back to SL manager.
        tp_price = None
        sl_price = sl_mgr.current_sl()

        # Look for signal-provided TP/SL from the agreeing strategies.
        for s in per_strategy_signals:
            if s["action"] == "BUY":
                if tp_price is None and s.get("tp_price") is not None:
                    tp_price = s["tp_price"]
                if sl_price == sl_mgr.current_sl() and s.get("sl_price") is not None:
                    sl_price = s["sl_price"]

        if tp_price is not None:
            sl_mgr.sl_price = sl_price

        position = {
            "entry_price": entry_price,
            "entry_date": tick_date,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "entry_confidence": round(buy_score, 2),
            "strategy_label": "Combined" if not sess.get("follow_strategy") else sess.get("follow_strategy"),
        }
        sess["position"] = position
        sess["sl_manager"] = sl_mgr
        sess["tp_price"] = tp_price

        # Record the BUY event.
        buyers = [s for s in per_strategy_signals if s["action"] == "BUY"]
        top_buyer = buyers[0] if buyers else None
        event_type = "BUY"
        if tp_price is not None:
            event_type = "BUY_TP_SET"
        sess["events"].append({
            "date": tick_date.isoformat(),
            "price": tick_price,
            "type": event_type,
            "strategy": top_buyer["label"] if top_buyer else "Combined",
            "reason": f"Combined vote ({n_buy} buy signals)" if top_buyer else "Combined vote",
            "sl_price": sl_price,
            "tp_price": tp_price,
        })

    # Trim events to the last 100.
    if len(sess["events"]) > 100:
        sess["events"] = sess["events"][-100:]

    return {
        "dataset": dataset,
        "timeframe": tf,
        "price": tick_price,
        "date": tick_date.isoformat(),
        "source": sess["source"],
        "is_live": sess["is_live"],
        "price_history": [
            {"date": p["date"].isoformat(), "close": p["close"]}
            for p in sess["price_history"]
        ],
        "events": sess["events"],
        "position": sess["position"],
        "trade_history": sess["trade_history"][-20:],  # last 20 trades
        "signal_counts": {"buy": n_buy, "sell": n_sell, "hold": n_hold},
        "signals": per_strategy_signals,
        "buy_score": round(buy_score, 2),
        "sell_score": round(sell_score, 2),
        "halted": sess["halted"],
        "cooldown_countdown": sess["cooldown_countdown"],
        "follow_strategy": sess.get("follow_strategy"),
    }


def _group_by_day_local(prices: list[dict]) -> list[tuple]:
    """Group bars by calendar day (local helper for live session)."""
    groups: list[tuple] = []
    for p in prices:
        d = p["date"].date() if hasattr(p["date"], "date") else p["date"]
        if groups and groups[-1][0] == d:
            groups[-1][1].append(p)
        else:
            groups.append((d, [p]))
    return groups


def _tf_bar_minutes(tf: str) -> int:
    """Return the bar width in minutes for a timeframe key."""
    return {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}.get(tf, 60)


def _live_prices(dataset: str, tf: str, days: int) -> tuple[list[dict], str, bool]:
    """Resolve a dataset into price points at a given timeframe, with
    the series ending on *today*.

    For live datasets, after fetching the kline series (which contains
    only *closed* candles), the real-time ticker price is fetched and
    appended as a new bar so strategies evaluate on the current price.
    Returns (prices, source_name, is_live).
    """
    # Start date so the generated series ends on today.
    today = datetime.now(timezone.utc).date()
    start = datetime(today.year, today.month, today.day) - timedelta(days=days)

    if dataset in LIVE_COINS:
        coin = LIVE_COINS[dataset]
        live = fetch_live_series(dataset, tf=tf, days=days)
        source = "network"
        if not live:
            source = "synthetic"
            live = synthetic_series_tf(tf, start=start, days=days,
                                       start_price=coin["default_price"],
                                       vol_annual=0.70, seed=11)
        # Append the real-time ticker price as the latest bar.
        lp = fetch_live_price(dataset)
        if lp:
            price, src_name = lp
            last_dt = live[-1]["date"]
            # Place the live price at a time after the last closed bar.
            bar_min = _tf_bar_minutes(tf)
            live_dt = last_dt + timedelta(minutes=bar_min)
            live.append({"date": live_dt, "close": price})
            source = src_name
            is_live = True
            return live, source, is_live
        return live, source, False
    if dataset in DATASETS:
        cfg = DATASETS[dataset]
        return synthetic_series_tf(tf, start=start, days=days,
                                   start_price=cfg["start_price"],
                                   vol_annual=cfg["vol"], seed=cfg["seed"]), "synthetic", False
    # Uploaded dataset at daily granularity - reuse as-is.
    if dataset in _uploads:
        return _uploads[dataset], "upload", False
    # Unknown -> default to synthetic BTC so the panel still works.
    return synthetic_series_tf(tf, start=start, days=days, start_price=90_000.0,
                               vol_annual=0.55, seed=11), "synthetic", False


@app.get("/api/compare")
def api_compare(dataset: str = "btc", tf: str = "1d", fee: float = 10.0,
                start: str | None = None, end: str | None = None,
                rf: float = 0.0):
    """Strategy comparison using the full risk-adjusted matrix.

    Runs a backtest and returns all strategies ranked by a composite
    robustness score (Sharpe, Sortino, Calmar, win rate, profit factor,
    drawdown duration). Includes benchmark comparison (Buy & Hold).

    risk-free rate (rf) is annualized and subtracted from returns when
    computing Sharpe/Sortino. Default 0% (no risk-free rate).
    """
    fee_bps = max(0.0, min(10000.0, fee))
    if tf not in TIMEFRAMES:
        return JSONResponse({"error": f"Unknown timeframe {tf!r}"}, status_code=400)
    prices, source, is_live = _live_prices(dataset, tf, 365)
    if not prices:
        return JSONResponse({"error": "no price data available"}, status_code=503)
    strategies = default_strategies()
    report = run_backtest(prices, strategies=strategies, initial_cash=10000,
                          fee_bps=fee_bps, timeframe=tf)
    # Recompute metrics with risk-free rate if provided.
    bars_per_year = _infer_bars_per_year(prices)
    for r in report.results:
        r.metrics = _metrics(r.equity, r.trades, 10000, bars_per_year, risk_free_rate=rf)
    report.buy_and_hold = _metrics(
        [{"date": p["date"].isoformat(), "value": 10000 * p["close"] / prices[0]["close"],
          "price": p["close"], "in_market": True} for p in prices],
        [], 10000, bars_per_year, risk_free_rate=rf)
    report.buy_and_hold["total_return_pct"] = round(
        (prices[-1]["close"] / prices[0]["close"] - 1.0) * 100.0, 2)
    comparison = compare_strategies(report.results, benchmark=report.buy_and_hold)
    return {
        "comparison": comparison,
        "benchmark": report.buy_and_hold,
        "dataset": dataset,
        "timeframe": tf,
        "source": source,
        "is_live": is_live,
        "bars": len(prices),
        "risk_free_rate": rf,
    }


# ---------------------------------------------------------------------------
# Chart types / tools catalog (Sierra Chart + ExoCharts)
# ---------------------------------------------------------------------------

@app.get("/api/chart/types")
def api_chart_types():
    """List all available chart types, drawing tools, indicators,
    scale types, and graph draw types — replicated from Sierra Chart
    and ExoCharts."""
    return {
        "chart_types": CHART_TYPES,
        "drawing_tools": DRAWING_TOOLS,
        "indicators": INDICATORS,
        "scale_types": SCALE_TYPES,
        "graph_draw_types": GRAPH_DRAW_TYPES,
    }


@app.get("/api/chart")
def api_chart(dataset: str = "btc", tf: str = "1d",
              chart_type: str = "candlestick",
              scale: str = "linear",
              indicators: str = "",
              drawings: str = ""):
    """Chart data with chart types, indicators, scale, and drawings.

    Parameters:
        dataset: dataset id (btc, etc.)
        tf: timeframe (5m, 15m, 30m, 1h, 4h, 1d)
        chart_type: candlestick, ohlc_bar, line, mountain, heikin_ashi,
            point_and_figure, kagi, renko, three_line_break, price_volume,
            candle_price_volume
        scale: linear or log
        indicators: comma-separated indicator names (vwap, bollinger_bands,
            macd, atr, volume_profile, tpo_profile, cvd, open_interest,
            net_longs_shorts, footprint)
        drawings: comma-separated drawing tool specs. Each spec is
            "tool:high:low" or "tool:high:low:x1:y1:x2:y2" etc.
            Example: "fib_retracement:110:90,gann_fan:110:90"
    """
    if tf not in TIMEFRAMES:
        return JSONResponse({"error": f"Unknown timeframe {tf!r}"}, status_code=400)

    prices, source, is_live = _live_prices(dataset, tf, 365)
    if not prices:
        return JSONResponse({"error": "no price data available"}, status_code=503)

    # Apply chart type transformation
    chart_data = transform_chart(prices, chart_type)

    # Compute indicators
    ind_names = [i.strip() for i in indicators.split(",") if i.strip()]
    indicator_data: dict[str, list] = {}
    for name in ind_names:
        try:
            indicator_data[name] = compute_indicator(prices, name)
        except Exception as exc:
            return JSONResponse({"error": f"Indicator {name!r} failed: {exc}"}, status_code=400)

    # Compute drawings
    drawing_results: list[dict] = []
    drawing_specs = [d.strip() for d in drawings.split(",") if d.strip()]
    for spec in drawing_specs:
        parts = spec.split(":")
        tool = parts[0] if parts else ""
        try:
            if tool in ("fib_retracement", "fib_fan"):
                if len(parts) >= 3:
                    high = float(parts[1])
                    low = float(parts[2])
                    if tool == "fib_retracement":
                        drawing_results.append({"tool": tool, "data": fibonacci_levels(high, low)})
                    else:
                        drawing_results.append({"tool": tool, "data": fibonacci_fan(high, low)})
            elif tool == "gann_fan":
                if len(parts) >= 3:
                    high = float(parts[1])
                    low = float(parts[2])
                    drawing_results.append({"tool": tool, "data": gann_fan(high, low)})
            elif tool in ("pitchfork", "pitchfork_schiff", "pitchfork_modified"):
                if len(parts) >= 3:
                    high = float(parts[1])
                    low = float(parts[2])
                    variant = "standard"
                    if tool == "pitchfork_schiff":
                        variant = "schiff"
                    elif tool == "pitchfork_modified":
                        variant = "modified_schiff"
                    # If x indices provided, use them; otherwise use 0, n/2, n
                    x_points = [float(parts[3]), float(parts[4]), float(parts[5])] if len(parts) >= 6 else [0, 50, 100]
                    drawing_results.append({"tool": tool, "data": pitchfork(high, low, x_points, variant)})
            elif tool == "linear_regression":
                period = int(parts[1]) if len(parts) >= 2 else 20
                closes = [p["close"] for p in prices]
                drawing_results.append({"tool": tool, "data": linear_regression_channel(closes, period)})
            elif tool == "raff_channel":
                period = int(parts[1]) if len(parts) >= 2 else 20
                closes = [p["close"] for p in prices]
                drawing_results.append({"tool": tool, "data": raff_regression_channel(closes, period)})
            elif tool == "zigzag":
                threshold = float(parts[1]) if len(parts) >= 2 else 0.05
                closes = [p["close"] for p in prices]
                drawing_results.append({"tool": tool, "data": zigzag(closes, threshold)})
            elif tool == "gann_grid":
                price = float(parts[1]) if len(parts) >= 2 else prices[-1]["close"]
                high = float(parts[2]) if len(parts) >= 3 else max(p["high"] for p in prices)
                low = float(parts[3]) if len(parts) >= 4 else min(p["low"] for p in prices)
                rings = int(parts[4]) if len(parts) >= 5 else 3
                drawing_results.append({"tool": tool, "data": gann_grid(price, high, low, rings)})
        except (ValueError, IndexError) as exc:
            drawing_results.append({"tool": tool, "error": str(exc)})

    # Apply scale to price values if log scale
    scaled_prices = prices
    if scale == "log":
        for p in prices:
            p["_log_close"] = math.log(max(p["close"], 1e-10))

    return {
        "dataset": dataset,
        "timeframe": tf,
        "chart_type": chart_type,
        "scale": scale,
        "source": source,
        "is_live": is_live,
        "bars": len(chart_data),
        "chart_data": chart_data,
        "prices": [
            {
                "date": p["date"].isoformat() if hasattr(p["date"], "isoformat") else str(p["date"]),
                "open": p["open"], "high": p["high"], "low": p["low"],
                "close": p["close"], "volume": p.get("volume", 0),
            } for p in prices
        ],
        "indicators": indicator_data,
        "drawings": drawing_results,
    }



@app.get("/api/direction")
def api_direction(dataset: str = "btc_live", tf: str = "1d",
                  fee: float = 10.0, days: int = 120):
    fee = max(0.0, min(10000.0, fee))
    days = max(1, min(365, days))
    """Live consensus direction across all strategies.

    Runs every strategy on the latest bar of the chosen dataset /
    timeframe and combines their signals into one bullet direction
    (BUY / SELL / HOLD) with a confidence score, the current price,
    today's panchang, and the per-strategy breakdown for the live
    session. Intended for daily / intraday direction on live or margin
    positions - experimental, not financial advice.
    """
    if tf not in TIMEFRAMES:
        return JSONResponse({"error": f"Unknown timeframe {tf!r}"}, status_code=400)
    # Keep within Binance's 1000-kline cap while leaving enough history
    # for the indicator strategies (MAs use ~60 bars).
    cap = {"1d": 365, "4h": 180, "1h": 42, "30m": 30, "15m": 20, "5m": 10}
    eff_days = min(days, cap.get(tf, 120))
    prices, source, is_live = _live_prices(dataset, tf, eff_days)
    if not prices:
        return JSONResponse({"error": "no price data available"}, status_code=503)

    strategies = default_strategies()
    result = live_direction(prices, strategies=strategies, fee_bps=fee)
    result["dataset"] = dataset
    result["timeframe"] = tf
    result["range"] = {"start": prices[0]["date"].date().isoformat(),
                       "end": prices[-1]["date"].date().isoformat()}
    result["bars"] = len(prices)
    result["source"] = source
    result["is_live"] = is_live
    result["last_price"] = prices[-1]["close"]
    # Muhurta timing windows for the latest date (Mumbai).
    try:
        mt = muhurta_timings(prices[-1]["date"])
        result["muhurta"] = mt.to_dict()
    except Exception:
        result["muhurta"] = None
    # Cross-check with the live panchang API (may be unreachable offline).
    live_pc = fetch_panchang(city="mumbai")
    result["live_panchang"] = panchang_summary(live_pc) if live_pc else None
    return result




@app.get("/api/cache")
def api_cache_list():
    """List all cached backtest data entries."""
    return {"entries": list_cache(), "count": len(list_cache())}


@app.get("/api/cache/info")
def api_cache_info(dataset: str, tf: str, start: str = None, end: str = None):
    """Return metadata for a specific cache entry."""
    return cache_info(dataset, tf, start.split("T")[0] if start else None,
                      end.split("T")[0] if end else None)


@app.post("/api/cache/clear")
def api_cache_clear():
    """Clear all cached backtest data."""
    count = clear_cache()
    return {"cleared": count}
@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(HTML_PAGE)


HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AstroTrade - Financial Astrology Strategy Lab</title>
<style>
  :root {
    --bg: #0d1117; --panel: #161b22; --panel2: #1c2128; --line: #2d333b;
    --fg: #e6edf3; --mut: #8b949e; --green: #3fb950; --red: #f85149;
    --blue: #58a6ff; --amber: #d29922; --purple: #bc8cff; --radius: 10px;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body {
    font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--fg); min-height: 100vh;
  }
  /* Header */
  header {
    padding: 16px 28px; border-bottom: 1px solid var(--line);
    display: flex; align-items: center; gap: 16px; flex-wrap: wrap;
    background: var(--panel);
  }
  header h1 { margin: 0; font-size: 19px; font-weight: 700; }
  header .sub { color: var(--mut); font-size: 13px; }
  .disclaimer {
    background: #221c0b; border-bottom: 1px solid #3a2f10;
    color: #d29922; padding: 7px 28px; font-size: 12.5px;
  }
  /* Layout container */
  .container { max-width: 1280px; margin: 0 auto; padding: 20px 28px 60px; }

  /* Tabs */
  .tabs {
    display: flex; gap: 0; margin-bottom: 20px;
    border-bottom: 2px solid var(--line);
  }
  .tab {
    padding: 11px 32px; cursor: pointer; font-size: 14px; font-weight: 600;
    color: var(--mut); border-bottom: 2px solid transparent;
    transition: color .15s, border-color .15s; margin-bottom: -2px;
  }
  .tab:hover { color: var(--fg); }
  .tab.active { color: var(--blue); border-bottom-color: var(--blue); }

  /* Panels */
  .panel {
    background: var(--panel); border: 1px solid var(--line);
    border-radius: var(--radius); padding: 18px; margin-bottom: 16px;
  }
  .panel h2 {
    margin: 0 0 14px; font-size: 14px; color: var(--mut);
    text-transform: uppercase; letter-spacing: .05em; font-weight: 600;
  }
  .panel h2 .muted { text-transform: none; letter-spacing: 0; font-weight: 400; }

  /* Controls */
  .controls {
    display: flex; gap: 12px; flex-wrap: wrap; align-items: center;
  }
  label.ctl {
    color: var(--mut); display: flex; align-items: center; gap: 6px;
    font-size: 13px; white-space: nowrap;
  }
  select, input[type=number], input[type=text], input[type=date] {
    background: var(--bg); color: var(--fg); border: 1px solid var(--line);
    border-radius: 6px; padding: 6px 10px; font-size: 13px;
    outline: none; transition: border-color .15s;
  }
  select:focus, input:focus { border-color: var(--blue); }
  button {
    background: var(--blue); border: none; color: #0d1117;
    font-weight: 600; padding: 8px 22px; border-radius: 6px;
    cursor: pointer; font-size: 14px; transition: opacity .15s;
  }
  button:hover { opacity: .85; }
  button:disabled { opacity: .4; cursor: wait; }

  /* Grid layouts */
  .grid2 { display: grid; grid-template-columns: 1fr 320px; gap: 16px; }
  .grid2-wide { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  @media (max-width: 900px) {
    .grid2, .grid2-wide { grid-template-columns: 1fr; }
  }

  /* Canvas — use CSS to set display size, JS sets internal resolution */
  canvas { width: 100%; display: block; border-radius: 6px; }
  #chart { height: 380px; }
  #liveChart { height: 380px; }

  /* Tables */
  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px 12px; text-align: right; border-bottom: 1px solid var(--line); }
  th { color: var(--mut); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .03em; }
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) { text-align: left; }
  tr.row { cursor: pointer; transition: background .12s; }
  tr.row:hover { background: var(--panel2); }
  tr.sel { background: #1c2433; }

  /* Colors */
  .pos { color: var(--green); } .neg { color: var(--red); }
  .muted { color: var(--mut); } .err { color: var(--red); }

  /* Pills */
  .pill { display: inline-block; padding: 2px 9px; border-radius: 99px; font-size: 11.5px; font-weight: 600; }
  .pill.bull { background: #12361d; color: var(--green); }
  .pill.bear { background: #3a1417; color: var(--red); }
  .pill.neu { background: var(--panel2); color: var(--mut); }
  .pill-sm { display: inline-block; padding: 1px 7px; border-radius: 99px; font-size: 11px; font-weight: 600; }
  .pill-sm.buy { background: #12361d; color: var(--green); }
  .pill-sm.sell { background: #3a1417; color: var(--red); }
  .pill-sm.hold { background: var(--panel2); color: var(--mut); }

  /* Legend */
  .legend {
    display: flex; gap: 16px; flex-wrap: wrap; margin-top: 10px;
    font-size: 12px; color: var(--mut);
  }
  .legend span::before {
    content: ""; display: inline-block; width: 10px; height: 10px;
    border-radius: 2px; margin-right: 5px; vertical-align: -1px;
  }
  .lg-buy::before { background: var(--green); }
  .lg-sell::before { background: var(--red); }
  .lg-new::before { background: var(--blue); }
  .lg-full::before { background: var(--purple); }
  .lg-sl::before { background: var(--orange, #d29922); }
  #livePosition { font-size: 12.5px; }
  #livePosition .pos-card {
    display: inline-block; padding: 6px 12px; margin-right: 8px;
    background: var(--panel2); border-radius: 6px; border: 1px solid var(--line);
  }
  #livePosition .pos-card b { color: var(--fg); }
  .lg-retro::before { background: rgba(248,81,73,.35); }
  .lg-eq::before { background: var(--amber); }

  /* Calendar */
  .cal { max-height: 380px; overflow-y: auto; }
  .cal::-webkit-scrollbar { width: 6px; }
  .cal::-webkit-scrollbar-thumb { background: var(--line); border-radius: 3px; }
  .cal .ev { padding: 8px 4px; border-bottom: 1px solid var(--line); font-size: 13px; }
  .cal .d { color: var(--mut); font-size: 12px; }

  /* Signals list */
  #sigList { max-height: 300px; overflow-y: auto; font-size: 12.5px; }
  #sigList::-webkit-scrollbar { width: 6px; }
  #sigList::-webkit-scrollbar-thumb { background: var(--line); border-radius: 3px; }
  #sigList .s { padding: 6px 4px; border-bottom: 1px solid var(--line); }

  /* Trades expansion */
  tr.trades-row td { padding: 0; border-bottom: 1px solid var(--line); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; white-space: nowrap; }
  .badge-strategy { background: #1f6feb22; color: #58a6ff; border: 1px solid #1f6feb55; }
  .badge-sl { background: #f8514922; color: #ff7b72; border: 1px solid #f8514955; }
  .badge-eod { background: #d2992222; color: #e3b341; border: 1px solid #d2992255; }
  .trades-wrap { padding: 12px 16px 16px 16px; background: var(--panel2); }
  .trades-wrap .trades-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
  .trades-wrap .trades-head h3 { margin: 0; font-size: 13px; font-weight: 600; color: var(--fg); }
  .trades-wrap .trades-head .count { font-size: 12px; color: var(--mut); }
  .trades-wrap .trades-stats { display: flex; gap: 16px; flex-wrap: wrap; }
  .trades-wrap .trades-stats .stat { font-size: 12px; color: var(--mut); }
  .trades-wrap .trades-stats .stat b { color: var(--fg); font-weight: 600; }
  .trades-wrap .trades-stats .stat.pnl-pos b { color: var(--green); }
  .trades-wrap .trades-stats .stat.pnl-neg b { color: var(--red); }
  .trades-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  .trades-table th { color: var(--mut); font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: .03em; padding: 6px 8px; text-align: right; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .trades-table th:first-child, .trades-table td:first-child { text-align: center; width: 30px; }
  .trades-table th:nth-child(2), .trades-table td:nth-child(2),
  .trades-table th:nth-child(3), .trades-table td:nth-child(3),
  .trades-table th:last-child, .trades-table td:last-child { text-align: left; }
  .trades-table td { padding: 6px 8px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .trades-table tr:hover td { background: var(--panel); }
  .trades-table .pnl-pos { color: var(--green); }
  .trades-table .pnl-neg { color: var(--red); }
  .trades-empty { padding: 12px; color: var(--mut); font-size: 13px; }

  /* Direction hero */
  .dir-hero {
    display: flex; align-items: center; gap: 24px; flex-wrap: wrap;
  }
  .dir-bullet {
    font-size: 40px; font-weight: 800; padding: 14px 32px;
    border-radius: 12px; min-width: 130px; text-align: center;
    letter-spacing: .04em;
  }
  .dir-buy { background: #12361d; color: var(--green); border: 1px solid #1f5130; }
  .dir-sell { background: #3a1417; color: var(--red); border: 1px solid #5a1f24; }
  .dir-hold { background: var(--panel2); color: var(--mut); border: 1px solid var(--line); }
  .dir-meta { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 200px; }
  .dir-meta .big { font-size: 19px; font-weight: 700; }
  .dir-stats { display: flex; gap: 20px; flex-wrap: wrap; }
  .dir-stat { text-align: center; }
  .dir-stat .n { font-size: 22px; font-weight: 700; }
  .dir-stat .l { font-size: 11px; color: var(--mut); text-transform: uppercase; letter-spacing: .04em; }

  /* Source badge */
  .src-badge {
    display: inline-block; padding: 2px 9px; border-radius: 10px;
    font-size: 11px; font-weight: 600;
  }
  .src-badge.live { background: #0a3d2e; color: #00e676; }
  .src-badge.synthetic { background: #4a3a1a; color: #ffb74d; }

  /* Panchang grid */
  .pc-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px 18px; margin-top: 14px;
  }
  .pc-grid .k { font-size: 11.5px; color: var(--mut); }
  .pc-grid .v { font-weight: 600; }

  /* Crypto search */
  .crypto-search { position: relative; }
  .coin-item {
    padding: 8px 12px; cursor: pointer; font-size: 13px;
    border-bottom: 1px solid var(--line);
  }
  .coin-item:hover { background: var(--panel2); }

  /* Status */
  #status { font-size: 13px; }

  /* Responsive */
  @media (max-width: 600px) {
    .container { padding: 12px 16px 40px; }
    header { padding: 12px 16px; }
    .dir-hero { flex-direction: column; align-items: flex-start; }
    .dir-stats { width: 100%; justify-content: space-between; }
  }
</style>
</head>
<body>
<header>
  <h1>AstroTrade</h1>
  <span class="sub">Financial-astrology strategy lab for crypto markets</span>
</header>
<div class="disclaimer">⚠️ Educational/experimental only. Financial astrology is not a verified trading method. Not financial advice.</div>

<div class="container">
<div class="tabs">
  <div class="tab active" id="tabBacktest">📊 Backtest</div>
  <div class="tab" id="tabCharts">📈 Charts</div>
  <div class="tab" id="tabLive">⚡ Live Feed</div>
</div>

<main>
  <!-- ===================== BACKTEST VIEW ===================== -->
  <div id="view-backtest">
    <div class="panel">
      <h2>Controls</h2>
      <div class="controls">
        <label class="ctl">Mode
          <select id="mode">
            <option value="live">Live (current data)</option>
            <option value="historical">Historical (date range)</option>
          </select>
        </label>
        <label class="ctl">Dataset
          <select id="dataset"></select>
        </label>
        <label class="ctl">Timeframe
          <select id="tf">
            <option value="5m">5-minute</option>
            <option value="15m">15-minute</option>
            <option value="30m">30-minute</option>
            <option value="1h">Hourly</option>
            <option value="4h">4-hour</option>
            <option value="1d" selected>Daily</option>
          </select>
        </label>
        <label class="ctl">Start Date
          <input id="startDate" type="date"></label>
        <label class="ctl">End Date
          <input id="endDate" type="date"></label>
        <label class="ctl">Fee (bps) <input id="fee" type="number" value="10" min="0" max="200"></label>
        <button id="run">Run backtest</button>
        <span id="status" class="muted"></span>
      </div>
      <div class="controls" style="margin-top:14px">
        <label class="ctl">Main chart
          <select id="view">
            <option value="price">Price + combined signals</option>
            <option value="equity">Equity curves</option>
          </select>
        </label>
        <label class="ctl"><input type="checkbox" id="showRetro" checked> Mercury retrograde bands</label>
        <label class="ctl"><input type="checkbox" id="showPhases" checked> Moon phase markers</label>
      </div>
    </div>

    <div class="grid2">
      <div class="panel">
        <h2>Chart</h2>
        <canvas id="chart"></canvas>
        <div class="legend">
          <span class="lg-buy">BUY</span><span class="lg-sell">SELL</span>
          <span class="lg-new">New Moon</span><span class="lg-full">Full Moon</span>
          <span class="lg-retro">Mercury retrograde</span><span class="lg-eq">Equity</span>
        </div>
      </div>
      <div class="panel">
        <h2>Astro calendar</h2>
        <div class="cal" id="calendar"></div>
      </div>
    </div>

    <div class="panel">
      <h2>Strategy performance <span class="muted">(click a row to expand &amp; see trades)</span></h2>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Strategy</th><th>Description</th><th>Return %</th><th>CAGR %</th>
            <th>Max DD %</th><th>Sharpe</th><th>Trades</th><th>Win %</th>
          </tr></thead>
          <tbody id="stratRows"></tbody>
        </table>
      </div>
    </div>

    <div class="panel" id="tradesPanel" style="display:none">
      <h2 id="tradesTitle">Trades</h2>
      <div id="tradesBody" class="muted">Click a strategy row above to see its trades.</div>
    </div>

    <div class="panel">
      <h2 id="sigTitle">Signals</h2>
      <div id="sigList" class="muted">Run a backtest, then click a strategy row.</div>
    </div>
  </div><!-- /view-backtest -->

  <!-- ===================== LIVE FEED VIEW ===================== -->
  <div id="view-live" style="display:none">
    <div class="panel" id="dirPanel">
      <h2>Live Direction <span class="muted">· consensus of all strategies on the latest bar</span></h2>
      <div class="controls" style="justify-content:space-between;flex-wrap:wrap;gap:12px">
        <div class="controls" style="flex-wrap:wrap;gap:8px">
          <div class="crypto-search">
            <input type="text" id="coinSearch" placeholder="Search crypto..." autocomplete="off"
                   style="width:200px;padding:6px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);font-size:13px">
            <div id="coinDropdown" style="position:absolute;top:100%;left:0;width:220px;max-height:280px;overflow-y:auto;
                 background:var(--panel);border:1px solid var(--line);border-radius:6px;z-index:100;display:none;
                 box-shadow:0 4px 12px rgba(0,0,0,.3)"></div>
          </div>
          <label class="ctl">TF
            <select id="dirTf">
              <option value="5m">5-minute</option>
              <option value="15m">15-minute</option>
              <option value="30m">30-minute</option>
              <option value="1h">Hourly</option>
              <option value="4h">4-hour</option>
              <option value="1d" selected>Daily</option>
            </select>
          </label>
          <button id="dirRefresh">Refresh direction</button>
        </div>
      </div>
      <div id="dirBody" style="margin-top:16px" class="muted">Loading live direction…</div>
    </div>

    <div class="panel">
      <h2>Live session <span class="muted">· real-time price with BUY/SELL/SL markers</span></h2>
      <div class="controls" style="justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div class="controls" style="flex-wrap:wrap;gap:8px">
          <button id="liveStart" style="background:var(--green)">▶ Start live</button>
          <button id="liveStop" style="background:var(--red);display:none">■ Stop</button>
          <label class="ctl" style="display:flex;align-items:center;gap:6px">
            <input id="liveAuto" type="checkbox" checked style="width:auto"> Auto-refresh
          </label>
          <label class="ctl" style="display:flex;align-items:center;gap:6px">
            Interval
            <select id="liveInterval" style="width:auto;padding:4px 8px">
              <option value="5000">5s</option>
              <option value="10000" selected>10s</option>
              <option value="15000">15s</option>
              <option value="30000">30s</option>
            </select>
          </label>
        </div>
        <div id="liveStatus" class="muted" style="font-size:12px"></div>
      </div>
      <canvas id="liveChart" style="height:380px"></canvas>
      <div class="legend">
        <span class="lg-buy">BUY</span><span class="lg-sell">SELL</span>
        <span class="lg-sl">Stop-Loss</span><span class="lg-new">price</span>
        <span id="liveCounts" class="muted"></span>
      </div>
      <div id="livePosition" style="margin-top:10px"></div>
    </div>

    <div class="grid2-wide">
      <div class="panel">
        <h2>Live strategy signals <span class="muted">· current action of each strategy</span></h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Strategy</th><th>Action</th><th>Conf.</th><th>Reason</th>
            </tr></thead>
            <tbody id="liveSignals"></tbody>
          </table>
        </div>
      </div>
      <div class="panel">
        <h2>Today's Panchang <span class="muted">· live from Nitya Panchangam</span></h2>
        <div id="panchang" class="muted">Click the Live Feed tab to load panchang.</div>
      </div>
    </div>
  </div><!-- /view-live -->

  <!-- ===================== CHARTS VIEW ===================== -->
  <div id="view-charts" style="display:none">
    <div class="panel">
      <h2>Chart controls <span class="muted">· Sierra Chart / ExoCharts charting options</span></h2>
      <div class="controls" style="flex-wrap:wrap;gap:10px">
        <label class="ctl">Dataset
          <select id="chartDataset"></select>
        </label>
        <label class="ctl">Timeframe
          <select id="chartTf">
            <option value="5m">5-minute</option>
            <option value="15m">15-minute</option>
            <option value="30m">30-minute</option>
            <option value="1h">Hourly</option>
            <option value="4h">4-hour</option>
            <option value="1d" selected>Daily</option>
          </select>
        </label>
        <label class="ctl">Chart Type
          <select id="chartType">
            <option value="candlestick" selected>Candlestick</option>
            <option value="ohlc_bar">OHLC Bar</option>
            <option value="line">Line on Close</option>
            <option value="mountain">Mountain</option>
            <option value="heikin_ashi">Heikin-Ashi</option>
            <option value="point_and_figure">Point &amp; Figure</option>
            <option value="kagi">Kagi</option>
            <option value="renko">Renko</option>
            <option value="three_line_break">Three Line Break</option>
            <option value="price_volume">Price Volume Bars</option>
            <option value="candle_price_volume">Candle Price Volume</option>
          </select>
        </label>
        <label class="ctl">Scale
          <select id="chartScale">
            <option value="linear" selected>Linear</option>
            <option value="log">Logarithmic</option>
          </select>
        </label>
        <label class="ctl">Bars
          <select id="chartBars">
            <option value="90">90 bars</option>
            <option value="180" selected>180 bars</option>
            <option value="365">365 bars</option>
          </select>
        </label>
        <button id="chartLoad">Load chart</button>
        <span id="chartStatus" class="muted" style="font-size:12px"></span>
      </div>
    </div>

    <div class="panel">
      <h2>Indicators <span class="muted">· Sierra Chart + ExoCharts</span></h2>
      <div class="controls" style="flex-wrap:wrap;gap:8px" id="indicatorToggles"></div>
    </div>

    <div class="panel">
      <h2>Drawing Tools <span class="muted">· click tool, then click chart to place points</span></h2>
      <div class="controls" style="flex-wrap:wrap;gap:6px" id="drawingToolbar"></div>
      <div id="drawingHint" class="muted" style="font-size:12px;margin-top:8px">
        Select a drawing tool, then click on the chart to place points.
      </div>
    </div>

    <div class="grid2">
      <div class="panel">
        <h2>Chart</h2>
        <canvas id="chartCanvas" style="height:480px"></canvas>
        <div class="legend" id="chartLegend"></div>
        <div id="crosshairInfo" class="muted" style="font-size:12px;margin-top:8px;min-height:20px"></div>
      </div>
      <div class="panel">
        <h2>Volume Profile / TPO <span class="muted">· Sierra Chart / ExoCharts</span></h2>
        <canvas id="profileCanvas" style="height:480px"></canvas>
      </div>
    </div>

    <div class="panel">
      <h2>Drawings <span class="muted">· computed drawing tool results</span></h2>
      <div id="drawingsList" class="muted" style="font-size:12px">No drawings computed.</div>
    </div>
  </div><!-- /view-charts -->
</main>
</div><!-- /container -->

<script>

let DATA = null;          // last backtest result
let selected = "combined";

const $ = id => document.getElementById(id);

function switchTab(which) {
  const tabs = { backtest: "tabBacktest", live: "tabLive", charts: "tabCharts" };
  const views = { backtest: "view-backtest", live: "view-live", charts: "view-charts" };
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  $(tabs[which]).classList.add("active");
  Object.values(views).forEach(v => $(v).style.display = "none");
  $(views[which]).style.display = "";
  if (which === "live") {
    if (!_liveLoaded) {
      _liveLoaded = true;
      loadDirection();
      loadPanchang();
    }
    setupCanvas($("liveChart"));
    if (_liveSessionData) drawLiveChart(_liveSessionData);
  }
  if (which === "charts") {
    if (!_chartsLoaded) {
      _chartsLoaded = true;
      initCharts();
    }
    setupCanvas($("chartCanvas"));
    setupCanvas($("profileCanvas"));
    if (CHART_DATA) { drawChart(); drawProfile(); }
  }
}

let _chartsLoaded = false;

let _liveLoaded = false;

function setupCanvas(cv) {
  const dpr = window.devicePixelRatio || 1;
  const rect = cv.getBoundingClientRect();
  cv.width = rect.width * dpr;
  cv.height = rect.height * dpr;
  cv.getContext("2d").scale(dpr, dpr);
}

window.addEventListener("resize", () => {
  if (DATA) { setupCanvas($("chart")); draw(); }
  setupCanvas($("liveChart"));
});

async function init() {
  const r = await fetch("/api/datasets");
  const d = await r.json();
  const sel = $("dataset");
  d.datasets.forEach(x => {
    const o = document.createElement("option");
    o.value = x.id; o.textContent = x.name;
    sel.appendChild(o);
  });
  sel.addEventListener("change", () => run());
  $("run").addEventListener("click", run);
  $("view").addEventListener("change", draw);
  $("showRetro").addEventListener("change", draw);
  $("showPhases").addEventListener("change", draw);
  $("mode").addEventListener("change", toggleMode);
  $("tabBacktest").addEventListener("click", () => switchTab("backtest"));
  $("tabLive").addEventListener("click", () => switchTab("live"));
  $("tabCharts").addEventListener("click", () => switchTab("charts"));
  setupCanvas($("chart"));
  toggleMode();
  await run();
  const c = await fetch("/api/calendar?days=60");
  const cal = await c.json();
  $("calendar").innerHTML = cal.events.map(e =>
    `<div class="ev"><span class="d">${esc(e.date)}</span> ${esc(e.detail)}</div>`).join("") ||
    `<div class="muted">No events in the next 60 days.</div>`;
  loadPanchang();
  $("dirTf").addEventListener("change", loadDirection);
  $("dirRefresh").addEventListener("click", loadDirection);
  // Populate crypto search with live coins only.
  let _liveCoins = d.datasets.filter(x => x.id.endsWith("_live"));
  _liveCoinSelected = _liveCoins[0] ? _liveCoins[0].id : "btc_live";
  populateCoinSearch(_liveCoins);
  setupCoinSearch();
  setupCanvas($("liveChart"));
  await loadDirection();
}

let _liveCoinSelected = "btc_live";

function populateCoinSearch(coins) {
  const dd = $("coinDropdown");
  dd.innerHTML = coins.map(c =>
    `<div class="coin-item" data-id="${c.id}">${esc(c.name)}</div>`).join("");
  dd.querySelectorAll(".coin-item").forEach(item =>
    item.addEventListener("click", () => {
      _liveCoinSelected = item.dataset.id;
      $("coinSearch").value = item.textContent;
      $("coinDropdown").style.display = "none";
      loadDirection();
    }));
}

function setupCoinSearch() {
  const input = $("coinSearch");
  const dd = $("coinDropdown");
  input.addEventListener("focus", () => dd.style.display = "");
  input.addEventListener("input", () => {
    const q = input.value.toLowerCase().trim();
    const items = dd.querySelectorAll(".coin-item");
    let visible = 0;
    items.forEach(item => {
      const match = !q || item.textContent.toLowerCase().includes(q);
      item.style.display = match ? "" : "none";
      if (match) visible++;
    });
    dd.style.display = visible > 0 ? "" : "none";
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".crypto-search")) dd.style.display = "none";
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === "Escape") dd.style.display = "none";
  });
}

async function loadPanchang() {
  const el = $("panchang");
  try {
    const r = await fetch("/api/panchang?city=mumbai");
    if (!r.ok) throw new Error("panchang unavailable");
    const d = await r.json();
    const p = d.panchang || {};
    if (!p.date) throw new Error("no panchang data");
    el.innerHTML =
      `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px 18px">` +
      item("Date", p.date) + item("Tithi", esc(p.tithi)) +
      item("Nakshatra", esc(p.nakshatra) + (p.nakshatra_pada ? ` (pada ${p.nakshatra_pada})` : "")) +
      item("Yoga", esc(p.yoga)) + item("Karana", esc(p.karana)) + item("Vara", esc(p.vara)) +
      item("Sunrise", esc(p.sunrise)) + item("Sunset", esc(p.sunset)) +
      item("Rahu Kalam", esc(p.rahu_kalam)) + item("Yamagandam", esc(p.yamagandam)) +
      item("Abhijit Muhurtam", esc(p.abhijit_muhurtam)) +
      item("Sun long.", p.sun_longitude != null ? p.sun_longitude + "°" : "—") +
      item("Moon long.", p.moon_longitude != null ? p.moon_longitude + "°" : "—") +
      `</div>`;
    el.className = "";
  } catch (e) {
    el.textContent = "Panchang service unreachable right now - Vedic signals fall back to the built-in ephemeris.";
    el.className = "muted";
  }
}
function item(label, value) {
  return `<div><div class="muted" style="font-size:11.5px">${esc(label)}</div>` +
         `<div style="font-weight:600">${esc(value) || "—"}</div></div>`;
}

function toggleMode() {
  // Date range inputs are always visible — they apply to every dataset
  // type (synthetic, live, uploaded) in both live and historical modes.
  const startInput = $("startDate");
  const endInput = $("endDate");
  if (!startInput.value) {
    const d = new Date(); d.setDate(d.getDate() - 90);
    startInput.value = d.toISOString().slice(0, 10);
  }
  if (!endInput.value) {
    endInput.value = new Date().toISOString().slice(0, 10);
  }
}

async function run() {
  $("status").textContent = "running backtest…";
  $("run").disabled = true;
  try {
    const mode = $("mode").value;
    const tf = $("tf").value;
    const params = new URLSearchParams({
      dataset: $("dataset").value,
      fee: $("fee").value,
      mode: mode,
      tf: tf,
    });
    // Date range applies to all modes and dataset types.
    const sv = $("startDate").value;
    const ev = $("endDate").value;
    if (sv) params.set("start", sv + "T00:00:00");
    if (ev) params.set("end", ev + "T23:59:59");
    const r = await fetch(`/api/backtest?${params.toString()}`);
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    DATA = d;
    selected = "combined";
    renderTables();
    setupCanvas($("chart"));
    draw();
    $("status").textContent = `done · ${d.range.start} → ${d.range.end}`;
  } catch (e) {
    $("status").textContent = "";
    $("status").className = "err";
    $("status").textContent = e.message;
  } finally { $("run").disabled = false; }
}

function fmtPct(v) {
  if (v === null || v === undefined) return "";
  const n = Number(v);
  return (n > 0 ? "+" : "") + n.toFixed(1) + "%";
}

function renderTables() {
  const rep = DATA.report;
  const rows = [...rep.strategies.map(s => ({s, name: s.name})),
                {s: rep.combined, name: "combined"}];
  $("stratRows").innerHTML = rows.map(({s}) => `
    <tr class="row ${s.name === selected ? "sel" : ""}" data-name="${s.name}">
      <td>${esc(s.label)}</td><td class="muted">${esc(s.description)}</td>
      <td class="${s.metrics.total_return_pct >= 0 ? "pos" : "neg"}">${fmtPct(s.metrics.total_return_pct)}</td>
      <td>${fmtPct(s.metrics.cagr_pct)}</td>
      <td class="neg">${s.metrics.max_drawdown_pct.toFixed(1)}%</td>
      <td>${s.metrics.sharpe}</td>
      <td>${s.metrics.trades}</td>
      <td>${s.metrics.win_rate_pct}%</td>
    </tr>`).join("");
  document.querySelectorAll("#stratRows tr.row").forEach(tr =>
    tr.addEventListener("click", () => { selected = tr.dataset.name; renderTables(); renderSigs(); renderTrades(); draw(); }));
  renderSigs();
}

function renderSigs() {
  const rep = DATA.report;
  const s = (rep.combined && rep.combined.name === selected) ? rep.combined
            : rep.strategies.find(x => x.name === selected);
  if (!s) return;
  $("sigTitle").textContent = "Signals · " + s.label;
  const recent = s.signals.slice(-60).reverse();
  $("sigList").innerHTML = recent.length ? recent.map(sig => `
    <div class="s"><span class="pill ${sig.action === "BUY" ? "bull" : sig.action === "SELL" ? "bear" : "neu"}">${esc(sig.action)}</span>
    <span class="d">${esc(sig.date)}</span> · ${esc(sig.reason)}</div>`).join("")
    : "<div class='muted'>No trade signals.</div>";
}


function exitTypeBadge(type) {
  if (!type || type === 'strategy') return '<span class="badge badge-strategy">Strategy</span>';
  if (type === 'stop_loss') return '<span class="badge badge-sl">Stop-Loss</span>';
  if (type === 'end_of_data') return '<span class="badge badge-eod">End</span>';
  return '<span class="badge">' + esc(type) + '</span>';
}

function renderTrades() {
  const rep = DATA.report;
  const s = (rep.combined && rep.combined.name === selected) ? rep.combined
            : rep.strategies.find(x => x.name === selected);
  const panel = $("tradesPanel"), body = $("tradesBody"), title = $("tradesTitle");
  if (!s) { panel.style.display = "none"; return; }
  panel.style.display = "";
  title.textContent = "Trades · " + s.label;
  const tf = (DATA && DATA.timeframe) || "1d";
  const trades = s.trades || [];
  if (!trades.length) {
    body.innerHTML = "<div class='trades-empty'>No trades for this strategy in the selected period.</div>";
    return;
  }
  const wins = trades.filter(t => (t.return_pct || 0) > 0).length;
  const avgRet = trades.reduce((a, t) => a + (t.return_pct || 0), 0) / trades.length;
  const totalPnl = trades.reduce((a, t) => a + (t.pnl || 0), 0);
  const totalBars = trades.reduce((a, t) => a + (t.bars_held || 0), 0);
  const emdash = '—';
  // Format timestamp in India Standard Time (IST, UTC+5:30)
  const fmtTs = (ts) => {
    if (!ts) return emdash;
    const d = new Date(ts);
    if (isNaN(d)) return esc(ts);
    // IST = UTC + 5:30
    const istOffset = 5 * 60 + 30; // minutes
    const ist = new Date(d.getTime() + (istOffset + d.getTimezoneOffset()) * 60000);
    const yyyy = ist.getFullYear();
    const mm = String(ist.getMonth() + 1).padStart(2, '0');
    const dd = String(ist.getDate()).padStart(2, '0');
    const hh = String(ist.getHours()).padStart(2, '0');
    const mi = String(ist.getMinutes()).padStart(2, '0');
    return yyyy + '-' + mm + '-' + dd + ' ' + hh + ':' + mi + ' IST';
  };
  const fmtPrice = (v) => v != null ? v.toFixed(2) : emdash;
  let rowsHtml = '';
  for (let i = 0; i < trades.length; i++) {
    const t = trades[i];
    const retClass = (t.return_pct || 0) >= 0 ? 'pos' : 'neg';
    const pnlClass = (t.pnl || 0) >= 0 ? 'pnl-pos' : 'pnl-neg';
    const pnlStr = t.pnl != null ? (t.pnl >= 0 ? '+' : '') + t.pnl.toFixed(2) : emdash;
    rowsHtml += '<tr>'
      + '<td>' + (i + 1) + '</td>'
      + '<td>' + esc(t.entry_date || emdash) + '</td>'
      + '<td>' + fmtTs(t.entry_timestamp) + '</td>'
      + '<td>' + esc(t.exit_date || emdash) + '</td>'
      + '<td>' + fmtTs(t.exit_timestamp) + '</td>'
      + '<td>' + esc(t.timeframe || tf) + '</td>'
      + '<td>' + fmtPrice(t.entry_price) + '</td>'
      + '<td>' + fmtPrice(t.exit_price) + '</td>'
      + '<td>' + (t.stop_loss_price != null ? t.stop_loss_price.toFixed(2) : emdash) + '</td>'
      + '<td class="' + retClass + '">' + fmtPct(t.return_pct) + '</td>'
      + '<td class="' + pnlClass + '">' + pnlStr + '</td>'
      + '<td>' + (t.bars_held || 0) + '</td>'
      + '<td>' + (t.entry_confidence ? t.entry_confidence.toFixed(2) : emdash) + '</td>'
      + '<td>' + (t.exit_confidence ? t.exit_confidence.toFixed(2) : emdash) + '</td>'
      + '<td>' + exitTypeBadge(t.exit_type) + '</td>'
      + '<td style="white-space:normal;max-width:240px" class="muted">' + esc(t.reason || emdash) + '</td>'
      + '</tr>';
  }
  const pnlStatClass = totalPnl >= 0 ? 'pnl-pos' : 'pnl-neg';
  body.innerHTML = '<div class="trades-wrap">'
    + '  <div class="trades-head">'
    + '    <h3>' + trades.length + ' trades · ' + esc(tf) + ' timeframe</h3>'
    + '    <div class="trades-stats">'
    + '      <span class="stat"><b>' + wins + '/' + trades.length + '</b> wins</span>'
    + '      <span class="stat"><b>' + avgRet.toFixed(1) + '%</b> avg return</span>'
    + '      <span class="stat ' + pnlStatClass + '"><b>' + (totalPnl >= 0 ? '+' : '') + totalPnl.toFixed(2) + '</b> total P&amp;L</span>'
    + '      <span class="stat"><b>' + totalBars + '</b> bars held</span>'
    + '    </div>'
    + '  </div>'
    + '  <table class="trades-table">'
    + '    <thead><tr>'
    + '      <th>#</th><th>Entry Date</th><th>Entry Time (IST)</th>'
    + '      <th>Exit Date</th><th>Exit Time (IST)</th><th>TF</th>'
    + '      <th>Buy Price</th><th>Sell Price</th><th>SL Price</th><th>Return %</th>'
    + '      <th>P&amp;L</th><th>Bars</th><th>Entry Conf</th>'
    + '      <th>Exit Conf</th><th>Exit</th><th>Reason</th>'
    + '    </tr></thead>'
    + '    <tbody>' + rowsHtml + '</tbody>'
    + '  </table>'
    + '</div>';
}

function draw() {
  const cv = $("chart"), ctx = cv.getContext("2d");
  const rect = cv.getBoundingClientRect();
  const W = rect.width, H = rect.height, PAD = {l: 60, r: 16, t: 14, b: 26};
  ctx.clearRect(0, 0, W, H);
  if (!DATA) return;
  const rep = DATA.report;
  const view = $("view").value;
  const s = rep.combined.name === selected ? rep.combined : rep.strategies.find(x => x.name === selected);
  const series = (s ? s.equity : rep.combined.equity).map(p => p.value);
  const eq0 = rep.strategies[0].equity;
  const prices = eq0.map(p => p.price);
  const dates = eq0.map(p => p.date);
  const n = prices.length;
  if (n === 0) { $("status").textContent = "backtest returned no data"; return; }
  const x = i => PAD.l + (W - PAD.l - PAD.r) * (i / Math.max(n - 1, 1));
  const yv = v => {
    const lo = Math.min(...series), hi = Math.max(...series);
    return H - PAD.b - (H - PAD.t - PAD.b) * ((v - lo) / Math.max(hi - lo, 1e-9));
  };
  const yp = p => {
    const lo = Math.min(...prices), hi = Math.max(...prices);
    return H - PAD.b - (H - PAD.t - PAD.b) * ((p - lo) / Math.max(hi - lo, 1e-9));
  };

  // Grid + axis labels.
  ctx.strokeStyle = "#2d333b"; ctx.fillStyle = "#8b949e"; ctx.font = "11px sans-serif";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 4; g++) {
    const yy = PAD.t + (H - PAD.t - PAD.b) * g / 4;
    ctx.beginPath(); ctx.moveTo(PAD.l, yy); ctx.lineTo(W - PAD.r, yy); ctx.stroke();
  }
  ctx.textAlign = "right";
  const lastVal = view === "equity" ? series[series.length - 1] : prices[n - 1];
  const lastY = view === "equity" ? yv(lastVal) : yp(lastVal);
  ctx.fillText(view === "equity" ? lastVal.toFixed(0) : lastVal.toLocaleString(), PAD.l - 6, lastY + 4);

  // Mercury retrograde bands.
  if ($("showRetro").checked && DATA.overlay.mercury_retro) {
    const bands = groupRetro(DATA.overlay.mercury_retro);
    bands.forEach(([a, b]) => {
      ctx.fillStyle = "rgba(248,81,73,0.08)";
      const x0 = dateIndex(a), x1 = dateIndex(b);
      if (x0 != null && x1 != null) ctx.fillRect(x(x0), PAD.t, x(x1) - x(x0), H - PAD.t - PAD.b);
    });
  }

  // Main line.
  ctx.strokeStyle = "#e6edf3"; ctx.lineWidth = 1.6;
  ctx.beginPath();
  (view === "equity" ? series : prices).forEach((v, i) => {
    const yy = (view === "equity" ? yv(v) : yp(v));
    i ? ctx.lineTo(x(i), yy) : ctx.moveTo(x(i), yy);
  });
  ctx.stroke();

  // Moon phase markers.
  if ($("showPhases").checked) {
    DATA.overlay.moon_phases.forEach(ev => {
      const i = dateIndex(ev.date);
      if (i == null) return;
      ctx.fillStyle = ev.kind === "full" ? "#bc8cff" : "#58a6ff";
      ctx.beginPath(); ctx.arc(x(i), PAD.t + 6, 3, 0, 7); ctx.fill();
    });
  }

  // Signal markers for the selected strategy.
  const sigs = (s ? s.signals : []);
  sigs.forEach(sig => {
    const i = dateIndex(sig.date);
    if (i == null) return;
    const yy = view === "equity" ? yv(series[i]) : yp(prices[i]);
    ctx.fillStyle = sig.action === "BUY" ? "#3fb950" : "#f85149";
    ctx.beginPath();
    if (sig.action === "BUY") {
      ctx.moveTo(x(i), yy - 6); ctx.lineTo(x(i) - 5, yy - 12); ctx.lineTo(x(i) + 5, yy - 12);
    } else {
      ctx.moveTo(x(i), yy + 6); ctx.lineTo(x(i) - 5, yy + 12); ctx.lineTo(x(i) + 5, yy + 12);
    }
    ctx.closePath(); ctx.fill();
  });

  // X axis date labels.
  ctx.textAlign = "center";
  for (let k = 0; k < 5; k++) {
    const i = Math.min(n - 1, Math.round(n * k / 4));
    ctx.fillText(dates[i] ? dates[i].slice(0, 7) : "", x(i), H - 8);
  }
}

function dateIndex(iso) {
  if (!DATA || !iso) return null;
  const eq = DATA.report.strategies[0].equity;
  if (!eq || eq.length === 0) return null;
  const start = eq[0].date;
  const d = new Date(iso);
  const s = new Date(start);
  return Math.round((d - s) / 86400000);
}

function groupRetro(list) {
  // list entries: "date|start" / "date|end" strings
  const out = []; let start = null;
  const items = list.map(s => {
    const [d, kind] = s.split("|");
    return {d, kind};
  }).sort((a, b) => new Date(a.d) - new Date(b.d));
  for (const it of items) {
    if (it.kind === "start") start = it.d;
    else if (start) { out.push([start, it.d]); start = null; }
  }
  return out;
}

async function loadDirection() {
  const body = $("dirBody");
  body.className = "muted";
  body.textContent = "loading live direction…";
  try {
    const tf = $("dirTf").value;
    const ds = _liveCoinSelected;
    const r = await fetch(`/api/direction?dataset=${encodeURIComponent(ds)}&tf=${tf}&fee=${$("fee").value}`);
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    renderDirection(d);
    setupCanvas($("liveChart"));
    drawLiveChart(d);
  } catch (e) {
    body.className = "err";
    body.textContent = "Live direction unavailable: " + e.message;
  }
}

function esc(v) {
  if (v === null || v === undefined) return "";
  return String(v).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
}

function renderDirection(d) {
  const body = $("dirBody");
  body.className = "";
  const dir = d.direction;
  const cls = dir === "BUY" ? "dir-buy" : dir === "SELL" ? "dir-sell" : "dir-hold";
  const emoji = dir === "BUY" ? "🟢" : dir === "SELL" ? "🔴" : "⚪";
  const pc = d.panchang || {};
  const lp = d.live_panchang;
  const pcRows = pc.date ? `
    <div class="pc-grid">
      <div><div class="k">Tithi</div><div class="v">${esc(pc.tithi)||"—"}</div></div>
      <div><div class="k">Nakshatra</div><div class="v">${esc(pc.nakshatra)||"—"}${pc.nakshatra_pada?" (p"+pc.nakshatra_pada+")":""}</div></div>
      <div><div class="k">Yoga</div><div class="v">${esc(pc.yoga)||"—"} ${pc.yoga_auspicious!==undefined?(pc.yoga_auspicious?"✓ auspicious":"✗ inauspicious"):""}</div></div>
      <div><div class="k">Karana</div><div class="v">${esc(pc.karana)||"—"} ${pc.karana_favorable!==undefined?(pc.karana_favorable?"✓ trade-favourable":"✗ not favourable"):""}</div></div>
      <div><div class="k">Vara</div><div class="v">${esc(pc.vara)||"—"}</div></div>
    </div>` : "";
  const mh = d.muhurta;
  const mhRows = mh && mh.rahu_kalam ? `
    <div class="pc-grid" style="margin-top:10px">
      <div><div class="k">Sunrise</div><div class="v">${esc(mh.sunrise)||"—"}</div></div>
      <div><div class="k">Sunset</div><div class="v">${esc(mh.sunset)||"—"}</div></div>
      <div><div class="k">Abhijit ✓</div><div class="v pos">${esc(mh.abhijit?mh.abhijit.start+"–"+mh.abhijit.end:"—")}</div></div>
      <div><div class="k">Rahu Kalam ✗</div><div class="v neg">${esc(mh.rahu_kalam?mh.rahu_kalam.start+"–"+mh.rahu_kalam.end:"—")}</div></div>
      <div><div class="k">Yamaganda ✗</div><div class="v neg">${esc(mh.yamagandam?mh.yamagandam.start+"–"+mh.yamagandam.end:"—")}</div></div>
    </div>` : "";
  const liveNote = lp && lp.yoga ? `<div class="muted" style="margin-top:8px;font-size:12px">Live API cross-check: ${esc(lp.tithi)||"—"} · ${esc(lp.yoga)||"—"} · ${esc(lp.karana)||"—"}</div>` : "";
  body.innerHTML = `
    <div class="dir-hero">
      <div class="dir-bullet ${cls}">${emoji} ${dir}</div>
      <div class="dir-meta">
        <div class="big">${dir} · confidence ${(d.confidence*100).toFixed(0)}%</div>
        <div class="muted">${d.dataset} · ${d.timeframe} · ${d.date} · price ${Number(d.price).toLocaleString(undefined,{maximumFractionDigits:2})}</div>
        <div class="muted" style="margin-top:2px">
          <span class="src-badge ${d.is_live?'live':'synthetic'}">${d.is_live?'● LIVE · '+esc(d.source):'○ SYNTHETIC · offline'}</span>
        </div>
        <div class="muted">vote score ${d.score>0?"+":""}${d.score} (buy ${d.buy_score} / sell ${d.sell_score})</div>
      </div>
      <div class="dir-stats">
        <div class="dir-stat"><div class="n pos">${d.counts.buy}</div><div class="l">Buy</div></div>
        <div class="dir-stat"><div class="n neg">${d.counts.sell}</div><div class="l">Sell</div></div>
        <div class="dir-stat"><div class="n">${d.counts.hold}</div><div class="l">Hold</div></div>
      </div>
    </div>
    ${pcRows}${mhRows}${liveNote}`;
  $("liveSignals").innerHTML = d.signals.map(s => {
    const pc = s.action === "BUY" ? "buy" : s.action === "SELL" ? "sell" : "hold";
    return `<tr>
      <td>${esc(s.label)}${s.intraday?' <span class="muted" style="font-size:11px">⚡</span>':''}</td>
      <td><span class="pill-sm ${pc}">${s.action}</span></td>
      <td>${s.confidence.toFixed(2)}</td>
      <td class="reason">${esc(s.reason)||"—"}</td>
    </tr>`;
  }).join("");
  $("liveCounts").textContent = `${d.counts.buy} buy · ${d.counts.sell} sell · ${d.counts.hold} hold of ${d.strategies_total} strategies`;
}

function drawLiveChart(d) {
  const cv = $("liveChart"), ctx = cv.getContext("2d");
  const W = cv.width / (window.devicePixelRatio || 1), H = cv.height / (window.devicePixelRatio || 1);
  const PAD = {l: 54, r: 16, t: 14, b: 24};
  ctx.clearRect(0, 0, W, H);

  const hist = d.price_history || [];
  if (!hist.length) {
    ctx.fillStyle = "#8b949e"; ctx.font = "13px sans-serif";
    ctx.fillText("No price data. Start the live session.", PAD.l, H / 2);
    return;
  }

  const prices = hist.map(p => p.close);
  const events = d.events || [];
  const pos = d.position;

  // Y range with padding for markers.
  let lo = Math.min(...prices), hi = Math.max(...prices);
  // Include SL price in range if there's an open position.
  if (pos && pos.sl_price) { lo = Math.min(lo, pos.sl_price); hi = Math.max(hi, pos.sl_price); }
  const range = hi - lo;
  if (range < 1e-9) { lo -= 1; hi += 1; }
  const pad = range * 0.08;
  lo -= pad; hi += pad;

  const n = prices.length;
  const x = i => PAD.l + (W - PAD.l - PAD.r) * (i / Math.max(n - 1, 1));
  const yp = p => H - PAD.b - (H - PAD.t - PAD.b) * ((p - lo) / Math.max(hi - lo, 1e-9));

  // Grid lines.
  ctx.strokeStyle = "#2d333b"; ctx.lineWidth = 1;
  ctx.fillStyle = "#8b949e"; ctx.font = "10px sans-serif"; ctx.textAlign = "right";
  for (let g = 0; g <= 4; g++) {
    const yy = PAD.t + (H - PAD.t - PAD.b) * g / 4;
    ctx.beginPath(); ctx.moveTo(PAD.l, yy); ctx.lineTo(W - PAD.r, yy); ctx.stroke();
    const val = hi - (hi - lo) * g / 4;
    ctx.fillText(val.toLocaleString(undefined, {maximumFractionDigits: 2}), PAD.l - 6, yy + 3);
  }

  // Time labels (first, middle, last).
  ctx.textAlign = "center"; ctx.fillStyle = "#8b949e"; ctx.font = "9px sans-serif";
  const labelIdx = [0, Math.floor(n / 2), n - 1];
  labelIdx.forEach(i => {
    if (i >= 0 && i < n) {
      const dt = new Date(hist[i].date);
      const label = dt.toLocaleString(undefined, {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
      ctx.fillText(label, x(i), H - PAD.b + 14);
    }
  });

  // Stop-loss line (dashed orange) for open position.
  if (pos && pos.sl_price) {
    const slY = yp(pos.sl_price);
    ctx.strokeStyle = "#d29922";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(PAD.l, slY); ctx.lineTo(W - PAD.r, slY);
    ctx.stroke();
    ctx.setLineDash([]);
    // SL label.
    ctx.fillStyle = "#d29922"; ctx.font = "10px sans-serif"; ctx.textAlign = "right";
    ctx.fillText("SL " + pos.sl_price.toLocaleString(undefined, {maximumFractionDigits: 2}), W - PAD.r - 4, slY - 4);
  }

  // Price line.
  ctx.strokeStyle = "#58a6ff"; ctx.lineWidth = 1.5;
  ctx.beginPath();
  prices.forEach((p, i) => {
    const xx = x(i), yy = yp(p);
    if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
  });
  ctx.stroke();

  // Draw BUY/SELL marker events on the chart.
  events.forEach(ev => {
    const dt = new Date(ev.date);
    // Find the closest bar index by time.
    const targetMs = dt.getTime();
    let closestIdx = 0, closestDist = Infinity;
    for (let i = 0; i < n; i++) {
      const dm = new Date(hist[i].date).getTime();
      const dist = Math.abs(dm - targetMs);
      if (dist < closestDist) { closestDist = dist; closestIdx = i; }
    }
    // Only draw markers within 5 bars of the event time to avoid clutter.
    if (closestDist > 6 * 86400000) return;

    const xx = x(closestIdx);
    const yy = yp(ev.price);
    const isBuy = ev.type === "BUY";
    ctx.fillStyle = isBuy ? "#3fb950" : "#f85149";
    ctx.strokeStyle = isBuy ? "#3fb950" : "#f85149";
    ctx.lineWidth = 1.5;

    // Draw a triangle marker.
    ctx.beginPath();
    if (isBuy) {
      // Up triangle below the price point.
      ctx.moveTo(xx, yy + 12);
      ctx.lineTo(xx - 6, yy + 24);
      ctx.lineTo(xx + 6, yy + 24);
    } else {
      // Down triangle above the price point.
      ctx.moveTo(xx, yy - 12);
      ctx.lineTo(xx - 6, yy - 24);
      ctx.lineTo(xx + 6, yy - 24);
    }
    ctx.closePath();
    ctx.fill();

    // Small text label with price.
    ctx.fillStyle = isBuy ? "#3fb950" : "#f85149";
    ctx.font = "9px sans-serif"; ctx.textAlign = "center";
    ctx.fillText(ev.price.toLocaleString(undefined, {maximumFractionDigits: 0}), xx, isBuy ? yy + 34 : yy - 30);
  });

  // Current price dot at the right edge.
  const lastPrice = prices[n - 1];
  const lastY = yp(lastPrice);
  ctx.fillStyle = "#58a6ff";
  ctx.beginPath(); ctx.arc(W - PAD.r, lastY, 4, 0, 7); ctx.fill();

  // Title.
  ctx.textAlign = "left";
  ctx.fillStyle = "#8b949e"; ctx.font = "10px sans-serif";
  const srcLabel = d.is_live ? "● LIVE · " + (d.source || "") : "○ " + (d.source || "synthetic");
  ctx.fillText(srcLabel + " · " + d.timeframe + " · " + new Date(d.date).toLocaleString(), PAD.l, H - 6);

  ctx.textAlign = "left";
}

// ---------------------------------------------------------------------------
// Live session polling (real-time price chart with BUY/SELL/SL markers)
// ---------------------------------------------------------------------------
let _liveTimer = null;
let _liveSessionData = null;

async function fetchLiveSession() {
  const tf = $("dirTf").value;
  const ds = _liveCoinSelected;
  const r = await fetch(`/api/live/session?dataset=${encodeURIComponent(ds)}&tf=${tf}&fee=${$("fee").value}`);
  const d = await r.json();
  if (d.error) throw new Error(d.error);
  _liveSessionData = d;
  setupCanvas($("liveChart"));
  drawLiveChart(d);
  renderLivePosition(d);
  $("liveCounts").textContent = `${d.signal_counts.buy} buy · ${d.signal_counts.sell} sell · ${d.signal_counts.hold} hold`;
  $("liveStatus").textContent = `price ${Number(d.price).toLocaleString(undefined, {maximumFractionDigits: 2})} · ${d.is_live ? "LIVE" : "cached"} · ${new Date(d.date).toLocaleTimeString()}`;
}

function renderLivePosition(d) {
  const el = $("livePosition");
  const pos = d.position;
  if (!pos) {
    el.innerHTML = `<span class="muted">No open position · waiting for BUY signal (vote score ${d.buy_score})</span>`;
    return;
  }
  const ret = ((pos.entry_price ? 0 : 0));
  const slDist = ((pos.sl_price / pos.entry_price) - 1) * 100;
  el.innerHTML = `
    <span class="pos-card">
      <b>OPEN</b> · entry ${Number(pos.entry_price).toLocaleString(undefined, {maximumFractionDigits: 2})}
      · SL ${Number(pos.sl_price).toLocaleString(undefined, {maximumFractionDigits: 2})} (${slDist.toFixed(1)}%)
      · conf ${pos.entry_confidence.toFixed(2)}
    </span>`;
}

function startLive() {
  if (_liveTimer) return;
  $("liveStart").style.display = "none";
  $("liveStop").style.display = "";
  fetchLiveSession().catch(e => {
    $("liveStatus").textContent = "Error: " + e.message;
  });
  const interval = parseInt($("liveInterval").value);
  _liveTimer = setInterval(() => {
    if ($("liveAuto").checked) {
      fetchLiveSession().catch(() => {});
    }
  }, interval);
}

function stopLive() {
  if (_liveTimer) {
    clearInterval(_liveTimer);
    _liveTimer = null;
  }
  $("liveStart").style.display = "";
  $("liveStop").style.display = "none";
  $("liveStatus").textContent = "Stopped";
}

// Wire up live controls.
document.addEventListener("DOMContentLoaded", () => {
  $("liveStart").addEventListener("click", startLive);
  $("liveStop").addEventListener("click", stopLive);
  $("liveInterval").addEventListener("change", () => {
    if (_liveTimer) {
      stopLive();
      startLive();
    }
  });
});

// ===========================================================================
// Charts tab — Sierra Chart / ExoCharts charting engine
// ===========================================================================
let CHART_DATA = null;
let CHART_TOOLS = null;
let CHART_INDICATORS = null;
let activeDrawingTool = null;
let drawingPoints = [];
let drawingColors = ["#58a6ff", "#3fb950", "#f85149", "#bc8cff", "#d29922", "#ff7b72"];
let drawingColorIdx = 0;

const INDICATOR_DEFS = [
  {id:"vwap", name:"VWAP", color:"#58a6ff"},
  {id:"vwap_rolling", name:"Rolling VWAP", color:"#ff7b72"},
  {id:"bollinger_bands", name:"Bollinger Bands", color:"#bc8cff", panel:"indicator"},
  {id:"macd", name:"MACD", color:"#3fb950", panel:"macd"},
  {id:"atr", name:"ATR", color:"#d29922", panel:"indicator"},
  {id:"volume_profile", name:"Volume Profile", color:"#58a6ff", panel:"profile"},
  {id:"tpo_profile", name:"TPO Profile", color:"#bc8cff", panel:"profile"},
  {id:"cvd", name:"CVD", color:"#3fb950", panel:"indicator"},
  {id:"open_interest", name:"Open Interest", color:"#f85149", panel:"indicator"},
  {id:"net_longs_shorts", name:"Net Longs/Shorts", color:"#d29922", panel:"indicator"},
  {id:"footprint", name:"Footprint", color:"#58a6ff", panel:"footprint"},
];

const DRAWING_DEFS = [
  {id:"trend_line", name:"Trend Line", points:2},
  {id:"ray", name:"Ray", points:2},
  {id:"extended_line", name:"Ext. Line", points:2},
  {id:"horizontal_line", name:"Horizontal", points:1},
  {id:"vertical_line", name:"Vertical", points:1},
  {id:"fib_retracement", name:"Fib Retracement", points:2},
  {id:"fib_fan", name:"Fib Fan", points:2},
  {id:"gann_fan", name:"Gann Fan", points:2},
  {id:"pitchfork", name:"Pitchfork", points:3},
  {id:"rectangle", name:"Rectangle", points:2},
  {id:"arrow", name:"Arrow", points:2},
  {id:"text", name:"Text", points:1},
  {id:"linear_regression", name:"Lin Reg Channel", points:0},
  {id:"raff_channel", name:"Raff Channel", points:0},
  {id:"zigzag", name:"Zig-Zag", points:0},
  {id:"gann_grid", name:"Gann Grid", points:1},
  {id:"measure", name:"Measure", points:2},
  {id:"vwap_anchor", name:"Anchor VWAP", points:1},
  {id:"position_marker", name:"Position", points:1},
];

function initCharts() {
  // Populate indicator toggles.
  const indDiv = $("indicatorToggles");
  indDiv.innerHTML = INDICATOR_DEFS.map(ind =>
    `<label class="ctl" style="cursor:pointer">
       <input type="checkbox" data-ind="${ind.id}" ${ind.panel==="profile"?"disabled":""}> ${esc(ind.name)}
     </label>`).join("");
  indDiv.querySelectorAll('input[type=checkbox]').forEach(cb => {
    cb.addEventListener("change", loadChart);
  });

  // Populate drawing toolbar.
  const dtDiv = $("drawingToolbar");
  dtDiv.innerHTML = DRAWING_DEFS.map((t, i) =>
    `<button class="draw-tool" data-tool="${t.id}" data-points="${t.points}"
      style="background:var(--panel2);color:var(--fg);border:1px solid var(--line);
      padding:5px 12px;border-radius:6px;cursor:pointer;font-size:12px">
      ${esc(t.name)}
    </button>`).join("");
  dtDiv.querySelectorAll(".draw-tool").forEach(btn => {
    btn.addEventListener("click", () => {
      if (activeDrawingTool === btn.dataset.tool) {
        activeDrawingTool = null;
        drawingPoints = [];
        updateDrawingHint();
      } else {
        activeDrawingTool = btn.dataset.tool;
        drawingPoints = [];
        updateDrawingHint();
      }
    });
  });

  // Wire up controls.
  $("chartLoad").addEventListener("click", loadChart);
  $("chartTf").addEventListener("change", loadChart);
  $("chartType").addEventListener("change", loadChart);
  $("chartScale").addEventListener("change", loadChart);

  // Copy dataset list to chart dataset selector.
  const dsSel = $("chartDataset");
  const existing = dsSel.options.length;
  if (existing === 0) {
    dsSel.innerHTML = $("dataset").innerHTML;
  }

  // Canvas interactions.
  setupChartCanvas();
  loadChart();
}

function updateDrawingHint() {
  const tool = DRAWING_DEFS.find(t => t.id === activeDrawingTool);
  if (!tool) {
    $("drawingHint").textContent = "Select a drawing tool, then click on the chart to place points.";
    return;
  }
  const n = tool.points;
  if (n === 0) {
    $("drawingHint").textContent = `${tool.name}: click "Load chart" to compute automatically.`;
  } else {
    $("drawingHint").textContent = `${tool.name}: click on the chart to place ${n} point(s) (${drawingPoints.length}/${n}).`;
  }
}

function setupChartCanvas() {
  const cv = $("chartCanvas");
  cv.addEventListener("click", onChartClick);
  cv.addEventListener("mousemove", onChartMove);
  cv.addEventListener("mouseleave", () => {
    $("crosshairInfo").textContent = "";
  });
  const pc = $("profileCanvas");
  // No interactions needed on profile canvas.
}

async function loadChart() {
  $("chartStatus").textContent = "loading…";
  const ds = $("chartDataset").value || "btc";
  const tf = $("chartTf").value;
  const ct = $("chartType").value;
  const sc = $("chartScale").value;
  const bars = $("chartBars").value;

  // Build indicator parameter.
  const checked = [...$("indicatorToggles").querySelectorAll('input[type=checkbox]:checked')];
  const indNames = checked.map(cb => cb.dataset.ind).join(",");

  // Build drawing parameter (auto-compute for tools with 0 points).
  const drawingParts = [];
  const priceData = (CHART_DATA && CHART_DATA.prices) || [];
  if (priceData.length > 0) {
    const highs = priceData.map(p => p.high);
    const lows = priceData.map(p => p.low);
    const maxH = Math.max(...highs);
    const minL = Math.min(...lows);
    for (const t of DRAWING_DEFS) {
      if (t.points === 0 && activeDrawingTool !== t.id) {
        // Auto-compute tools with no manual points.
        if (t.id === "linear_regression") drawingParts.push(`linear_regression:20`);
        else if (t.id === "raff_channel") drawingParts.push(`raff_channel:20`);
        else if (t.id === "zigzag") drawingParts.push(`zigzag:0.05`);
      }
    }
  }
  // Add manual drawing specs.
  for (const dp of drawingPoints) {
    drawingParts.push(dp);
  }
  const drawingParam = drawingParts.join(",");

  try {
    const params = new URLSearchParams({
      dataset: ds, tf: tf, chart_type: ct, scale: sc,
      indicators: indNames, drawings: drawingParam,
    });
    const r = await fetch(`/api/chart?${params.toString()}`);
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    CHART_DATA = d;
    setupCanvas($("chartCanvas"));
    setupCanvas($("profileCanvas"));
    drawChart();
    drawProfile();
    renderDrawingsList();
    $("chartStatus").textContent = `${d.bars} bars · ${ct} · ${sc} scale`;
  } catch (e) {
    $("chartStatus").textContent = "Error: " + e.message;
    $("chartStatus").className = "err";
  }
}

function onChartClick(e) {
  if (!activeDrawingTool || !CHART_DATA) return;
  const cv = $("chartCanvas");
  const rect = cv.getBoundingClientRect();
  const x = e.clientX - rect.left;
  const y = e.clientY - rect.top;

  const tool = DRAWING_DEFS.find(t => t.id === activeDrawingTool);
  if (!tool) return;

  // Convert click position to bar index and price.
  const PAD = {l: 60, r: 16, t: 14, b: 26};
  const W = rect.width, H = rect.height;
  const n = CHART_DATA.prices.length;
  if (n === 0) return;

  const barW = (W - PAD.l - PAD.r) / n;
  const barIdx = Math.floor((x - PAD.l) / barW);
  if (barIdx < 0 || barIdx >= n) return;

  // Calculate price from y position.
  const prices = CHART_DATA.prices;
  const allPrices = prices.flatMap(p => [p.high, p.low]);
  let lo = Math.min(...allPrices);
  let hi = Math.max(...allPrices);
  const range = hi - lo;
  if (range < 1e-9) { lo -= 1; hi += 1; }
  const pad = range * 0.05;
  lo -= pad; hi += pad;
  const price = hi - (hi - lo) * (y - PAD.t) / (H - PAD.t - PAD.b);

  drawingPoints.push({
    tool: activeDrawingTool,
    high: prices[Math.min(barIdx, prices.length-1)].high,
    low: prices[Math.min(barIdx, prices.length-1)].low,
    x: barIdx,
    y: price,
  });

  updateDrawingHint();

  // If we have enough points, recompute the drawing.
  if (drawingPoints.length >= tool.points) {
    loadChart();
  } else {
    drawChart();
  }
}

function onChartMove(e) {
  if (!CHART_DATA) return;
  const cv = $("chartCanvas");
  const rect = cv.getBoundingClientRect();
  const x = e.clientX - rect.left;
  const y = e.clientY - rect.top;
  const PAD = {l: 60, r: 16, t: 14, b: 26};
  const W = rect.width, H = rect.height;
  const n = CHART_DATA.prices.length;
  if (n === 0) return;

  const barW = (W - PAD.l - PAD.r) / n;
  const barIdx = Math.floor((x - PAD.l) / barW);
  if (barIdx < 0 || barIdx >= n) { $("crosshairInfo").textContent = ""; return; }

  const p = CHART_DATA.prices[barIdx];
  $("crosshairInfo").innerHTML = `Bar ${barIdx}: O ${p.open.toLocaleString(undefined,{maximumFractionDigits:2})} `
    + `H ${p.high.toLocaleString(undefined,{maximumFractionDigits:2})} `
    + `L ${p.low.toLocaleString(undefined,{maximumFractionDigits:2})} `
    + `C ${p.close.toLocaleString(undefined,{maximumFractionDigits:2})} `
    + `Vol ${p.volume.toLocaleString(undefined,{maximumFractionDigits:0})}`;
}

function drawChart() {
  const cv = $("chartCanvas");
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.width / dpr;
  const H = cv.height / dpr;
  ctx.clearRect(0, 0, W, H);
  ctx.save();
  ctx.scale(dpr, dpr);
  const W2 = W / dpr;
  const H2 = H / dpr;

  if (!CHART_DATA || !CHART_DATA.prices.length) {
    ctx.fillStyle = "#8b949e";
    ctx.font = "14px sans-serif";
    ctx.fillText("Click 'Load chart' to fetch data", W2 / 2, H2 / 2);
    ctx.restore();
    return;
  }

  const prices = CHART_DATA.prices;
  const chartData = CHART_DATA.chart_data;
  const ct = CHART_DATA.chart_type;
  const PAD = {l: 60, r: 16, t: 14, b: 26};
  const n = prices.length;
  const plotW = W2 - PAD.l - PAD.r;
  const plotH = H2 - PAD.t - PAD.b;

  // Y range
  let lo = Math.min(...prices.map(p => p.low));
  let hi = Math.max(...prices.map(p => p.high));
  const range = hi - lo;
  if (range < 1e-9) { lo -= 1; hi += 1; }
  const pad = range * 0.05;
  lo -= pad; hi += pad;

  const x = i => PAD.l + plotW * (i / Math.max(n - 1, 1));
  const yp = p => H2 - PAD.b - plotH * ((p - lo) / Math.max(hi - lo, 1e-9));

  // Grid
  ctx.strokeStyle = "#2d333b";
  ctx.fillStyle = "#8b949e";
  ctx.font = "10px sans-serif";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 5; g++) {
    const yy = PAD.t + plotH * g / 5;
    ctx.beginPath();
    ctx.moveTo(PAD.l, yy); ctx.lineTo(W2 - PAD.r, yy);
    ctx.stroke();
    const val = hi - (hi - lo) * g / 5;
    ctx.textAlign = "right";
    ctx.fillText(val.toLocaleString(undefined, {maximumFractionDigits: 0}), PAD.l - 6, yy + 3);
  }
  // X labels
  ctx.textAlign = "center";
  for (let k = 0; k <= 5; k++) {
    const i = Math.min(n - 1, Math.round(n * k / 5));
    const dt = new Date(prices[i].date);
    ctx.fillText(dt.toLocaleDateString(undefined, {month:"short", day:"numeric"}), x(i), H2 - PAD.b + 14);
  }

  // Draw chart type
  const barW = plotW / n;
  if (ct === "candlestick" || ct === "candle_price_volume") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const bullish = p.close >= p.open;
      ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
      ctx.fillStyle = bullish ? "#3fb950" : "#f85149";
      const xx = x(i);
      // Wick
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(xx, yp(p.high));
      ctx.lineTo(xx, yp(p.low));
      ctx.stroke();
      // Body
      const bodyTop = yp(Math.max(p.open, p.close));
      const bodyBot = yp(Math.min(p.open, p.close));
      const bodyW = Math.max(barW * 0.6, 1);
      ctx.fillRect(xx - bodyW / 2, bodyTop, bodyW, Math.max(bodyBot - bodyTop, 1));
      // Volume sub-bar for candle_price_volume
      if (ct === "candle_price_volume" && p.volume) {
        const volMax = Math.max(...prices.map(p => p.volume || 0));
        const volH = (p.volume / volMax) * plotH * 0.15;
        ctx.fillStyle = bullish ? "#3fb95055" : "#f8514955";
        ctx.fillRect(xx - bodyW / 2, H2 - PAD.b - volH, bodyW, volH);
      }
    }
  } else if (ct === "ohlc_bar" || ct === "price_volume") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const bullish = p.close >= p.open;
      ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
      ctx.fillStyle = bullish ? "#3fb950" : "#f85149";
      const xx = x(i);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(xx, yp(p.high));
      ctx.lineTo(xx, yp(p.low));
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(xx - barW * 0.4, yp(p.open));
      ctx.lineTo(xx + barW * 0.4, yp(p.open));
      ctx.moveTo(xx - barW * 0.4, yp(p.close));
      ctx.lineTo(xx + barW * 0.4, yp(p.close));
      ctx.stroke();
      if (ct === "price_volume" && p.volume) {
        const volMax = Math.max(...prices.map(p => p.volume || 0));
        const volH = (p.volume / volMax) * plotH * 0.15;
        ctx.fillStyle = bullish ? "#3fb95055" : "#f8514955";
        ctx.fillRect(xx - barW * 0.4, H2 - PAD.b - volH, barW * 0.8, volH);
      }
    }
  } else if (ct === "line" || ct === "mountain") {
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const xx = x(i), yy = yp(chartData[i].value || chartData[i].close);
      if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
    }
    ctx.stroke();
    if (ct === "mountain") {
      ctx.lineTo(x(n - 1), H2 - PAD.b);
      ctx.lineTo(x(0), H2 - PAD.b);
      ctx.closePath();
      ctx.fillStyle = "#58a6ff22";
      ctx.fill();
    }
  } else if (ct === "heikin_ashi") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const bullish = p.close >= p.open;
      ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
      ctx.fillStyle = bullish ? "#3fb950" : "#f85149";
      const xx = x(i);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(xx, yp(p.high));
      ctx.lineTo(xx, yp(p.low));
      ctx.stroke();
      const bodyTop = yp(Math.max(p.open, p.close));
      const bodyBot = yp(Math.min(p.open, p.close));
      const bodyW = Math.max(barW * 0.6, 1);
      ctx.fillRect(xx - bodyW / 2, bodyTop, bodyW, Math.max(bodyBot - bodyTop, 1));
    }
  } else if (ct === "point_and_figure") {
    // Render as X/O columns
    ctx.font = "9px sans-serif";
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const xx = x(i);
      ctx.fillStyle = "#3fb950";
      for (const up of p.ups || []) {
        ctx.fillText("X", xx - 4, yp(up) + 3);
      }
      ctx.fillStyle = "#f85149";
      for (const dn of p.downs || []) {
        ctx.fillText("O", xx - 4, yp(dn) + 3);
      }
    }
  } else if (ct === "kagi") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const bullish = p.direction > 0;
      ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x(i), yp(p.low));
      ctx.lineTo(x(i), yp(p.high));
      ctx.stroke();
    }
  } else if (ct === "renko") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const bullish = p.direction === "up";
      ctx.fillStyle = bullish ? "#3fb95088" : "#f8514988";
      ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
      ctx.lineWidth = 1;
      const xx = x(i);
      const bodyTop = yp(p.close);
      const bodyBot = yp(p.open);
      ctx.fillRect(xx - barW * 0.6, bodyTop, barW * 1.2, Math.max(bodyBot - bodyTop, 1));
      ctx.strokeRect(xx - barW * 0.6, bodyTop, barW * 1.2, Math.max(bodyBot - bodyTop, 1));
    }
  } else if (ct === "three_line_break") {
    for (let i = 0; i < n; i++) {
      const p = chartData[i];
      const lines = p.lines || [];
      for (const line of lines) {
        const bullish = line.direction === "up";
        ctx.strokeStyle = bullish ? "#3fb950" : "#f85149";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(x(i), yp(line.low));
        ctx.lineTo(x(i), yp(line.high));
        ctx.stroke();
      }
    }
  }

  // Draw VWAP and indicators on the chart
  if (CHART_DATA.indicators) {
    for (const [name, data] of Object.entries(CHART_DATA.indicators)) {
      if (name === "volume_profile" || name === "tpo_profile" || name === "footprint") continue;
      if (!data || !data.length) continue;
      const def = INDICATOR_DEFS.find(d => d.id === name);
      if (!def || def.panel === "profile" || def.panel === "footprint" || def.panel === "macd") continue;

      ctx.strokeStyle = def.color || "#58a6ff";
      ctx.lineWidth = 1.2;
      if (name === "vwap" || name === "vwap_rolling") {
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        let started = false;
        for (let i = 0; i < data.length; i++) {
          if (data[i].vwap == null) continue;
          const xx = x(i), yy = yp(data[i].vwap);
          if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
        }
        ctx.stroke();
        ctx.setLineDash([]);
      } else if (name === "bollinger_bands") {
        ctx.setLineDash([3, 3]);
        for (const key of ["upper", "lower", "mid"]) {
          ctx.strokeStyle = key === "mid" ? "#bc8cff88" : def.color;
          ctx.beginPath();
          let started = false;
          for (let i = 0; i < data.length; i++) {
            const v = data[i][key];
            if (v == null) continue;
            const xx = x(i), yy = yp(v);
            if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
          }
          ctx.stroke();
        }
        ctx.setLineDash([]);
      } else if (name === "cvd") {
        ctx.strokeStyle = def.color;
        ctx.beginPath();
        for (let i = 0; i < data.length; i++) {
          if (data[i].cvd == null) continue;
          // Scale CVD to price axis roughly
          const v = data[i].cvd;
          const lo_cvd = Math.min(...data.map(d => d.cvd || 0));
          const hi_cvd = Math.max(...data.map(d => d.cvd || 0));
          const scaled = lo + (hi - lo) * ((v - lo_cvd) / Math.max(hi_cvd - lo_cvd, 1));
          const xx = x(i), yy = yp(scaled);
          if (i === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
        }
        ctx.stroke();
      }
    }
  }

  // Draw manual drawings
  if (CHART_DATA.drawings) {
    for (const dr of CHART_DATA.drawings) {
      if (dr.error) continue;
      const color = drawingColors[drawingColorIdx % drawingColors.length];
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      if (dr.tool === "fib_retracement") {
        ctx.setLineDash([4, 3]);
        for (const lvl of dr.data) {
          const yy = yp(lvl.price);
          ctx.beginPath();
          ctx.moveTo(PAD.l, yy); ctx.lineTo(W2 - PAD.r, yy);
          ctx.stroke();
          ctx.fillStyle = color;
          ctx.font = "9px sans-serif"; ctx.textAlign = "left";
          ctx.fillText(lvl.ratio.toFixed(3), PAD.l + 2, yy - 2);
        }
        ctx.setLineDash([]);
      } else if (dr.tool === "gann_fan" || dr.tool === "fib_fan") {
        ctx.setLineDash([3, 3]);
        for (const line of dr.data) {
          ctx.beginPath();
          ctx.moveTo(PAD.l, yp(line.intercept));
          ctx.lineTo(W2 - PAD.r, yp(line.intercept + line.slope * (W2 - PAD.l - PAD.r)));
          ctx.stroke();
        }
        ctx.setLineDash([]);
      } else if (dr.tool === "zigzag") {
        ctx.strokeStyle = "#d29922";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        let started = false;
        for (const pt of dr.data) {
          const xx = x(pt.index), yy = yp(pt.price);
          if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
        }
        ctx.stroke();
        for (const pt of dr.data) {
          ctx.fillStyle = pt.type === "peak" ? "#f85149" : "#3fb950";
          ctx.beginPath(); ctx.arc(x(pt.index), yp(pt.price), 3, 0, 7); ctx.fill();
        }
      } else if (dr.tool === "linear_regression" || dr.tool === "raff_channel") {
        ctx.setLineDash([3, 3]);
        const midColor = dr.tool === "linear_regression" ? "#58a6ff" : "#bc8cff";
        for (const key of ["upper", "mid", "lower"]) {
          ctx.strokeStyle = key === "mid" ? midColor : "#58a6ff55";
          ctx.lineWidth = key === "mid" ? 1.5 : 1;
          ctx.beginPath();
          let started = false;
          for (let i = 0; i < dr.data.length; i++) {
            const v = dr.data[i][key];
            if (v == null) continue;
            const xx = x(i), yy = yp(v);
            if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
          }
          ctx.stroke();
        }
        ctx.setLineDash([]);
      }
    }
  }

  // Draw in-progress manual drawing points
  if (activeDrawingTool && drawingPoints.length > 0) {
    ctx.fillStyle = "#d29922";
    for (const dp of drawingPoints) {
      ctx.beginPath();
      ctx.arc(x(dp.x), yp(dp.y), 4, 0, 7);
      ctx.fill();
    }
  }

  // Legend
  const legendItems = [];
  legendItems.push(`<span class="lg-new">${esc(CHART_DATA.chart_type)}</span>`);
  if (CHART_DATA.indicators) {
    for (const name of Object.keys(CHART_DATA.indicators)) {
      const def = INDICATOR_DEFS.find(d => d.id === name);
      if (def && def.panel !== "profile" && def.panel !== "footprint" && def.panel !== "macd") {
        legendItems.push(`<span style="color:${def.color}">${esc(def.name)}</span>`);
      }
    }
  }
  $("chartLegend").innerHTML = legendItems.join("");

  ctx.restore();
}

function drawProfile() {
  const cv = $("profileCanvas");
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.width / dpr;
  const H = cv.height / dpr;
  ctx.clearRect(0, 0, W, H);
  ctx.save();
  ctx.scale(dpr, dpr);
  const W2 = W / dpr;
  const H2 = H / dpr;
  const PAD = {l: 50, r: 16, t: 14, b: 26};

  if (!CHART_DATA || !CHART_DATA.indicators) {
    ctx.fillStyle = "#8b949e";
    ctx.font = "13px sans-serif";
    ctx.fillText("Enable Volume Profile or TPO Profile in indicators", W2 / 2, H2 / 2);
    ctx.restore();
    return;
  }

  // Check for volume profile or TPO
  const vp = CHART_DATA.indicators["volume_profile"];
  const tpo = CHART_DATA.indicators["tpo_profile"];

  if (vp && vp.bins) {
    drawVolumeProfile(ctx, W2, H2, PAD, vp, "Volume");
  } else if (tpo && tpo.bins) {
    drawVolumeProfile(ctx, W2, H2, PAD, tpo, "TPO");
  } else {
    ctx.fillStyle = "#8b949e";
    ctx.font = "13px sans-serif";
    ctx.fillText("Enable Volume Profile or TPO Profile in indicators", W2 / 2, H2 / 2);
  }
  ctx.restore();
}

function drawVolumeProfile(ctx, W, H, PAD, profile, label) {
  const bins = profile.bins;
  const values = bins.map(b => b.volume != null ? b.volume : b.tpo);
  const maxVal = Math.max(...values);
  const prices = bins.map(b => b.price);
  const lo = Math.min(...prices);
  const hi = Math.max(...prices);
  const range = hi - lo;
  if (range < 1e-9) return;

  const plotW = W - PAD.l - PAD.r;
  const plotH = H - PAD.t - PAD.b;

  // Y axis = price, X axis = volume
  ctx.strokeStyle = "#2d333b";
  ctx.fillStyle = "#8b949e";
  ctx.font = "10px sans-serif";
  ctx.lineWidth = 1;

  // Price grid
  for (let g = 0; g <= 5; g++) {
    const yy = PAD.t + plotH * g / 5;
    ctx.beginPath();
    ctx.moveTo(PAD.l, yy); ctx.lineTo(W - PAD.r, yy);
    ctx.stroke();
    const val = hi - (hi - lo) * g / 5;
    ctx.textAlign = "right";
    ctx.fillText(val.toLocaleString(undefined, {maximumFractionDigits: 0}), PAD.l - 6, yy + 3);
  }

  // Draw bars
  const barH = plotH / bins.length;
  for (let i = 0; i < bins.length; i++) {
    const v = values[i];
    const barW = (v / maxVal) * plotW;
    const yy = PAD.t + i * barH;
    ctx.fillStyle = `rgba(88,166,255,${0.3 + 0.7 * (v / maxVal)})`;
    ctx.fillRect(PAD.l, yy, barW, Math.max(barH - 0.5, 0.5));
  }

  // POC line
  if (profile.poc) {
    const pocY = PAD.t + plotH * (1 - (profile.poc - lo) / range);
    ctx.strokeStyle = "#d29922";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(PAD.l, pocY); ctx.lineTo(W - PAD.r, pocY);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#d29922";
    ctx.font = "9px sans-serif"; ctx.textAlign = "left";
    ctx.fillText("POC " + profile.poc.toLocaleString(undefined, {maximumFractionDigits: 0}), PAD.l + 4, pocY - 4);
  }

  // Value area
  if (profile.value_area && profile.value_area.high) {
    const vaLo = profile.value_area.low;
    const vaHi = profile.value_area.high;
    const vaY1 = PAD.t + plotH * (1 - (vaHi - lo) / range);
    const vaY2 = PAD.t + plotH * (1 - (vaLo - lo) / range);
    ctx.fillStyle = "rgba(63,185,80,0.1)";
    ctx.fillRect(PAD.l, vaY1, plotW, vaY2 - vaY1);
    ctx.strokeStyle = "#3fb95055";
    ctx.strokeRect(PAD.l, vaY1, plotW, vaY2 - vaY1);
  }

  // Labels
  ctx.fillStyle = "#8b949e";
  ctx.textAlign = "center";
  ctx.fillText(label + " Profile", W / 2, H - 8);
  ctx.textAlign = "left";
  ctx.fillText("Vol →", PAD.l, H - 8);
}

function renderDrawingsList() {
  if (!CHART_DATA || !CHART_DATA.drawings) {
    $("drawingsList").textContent = "No drawings computed.";
    return;
  }
  if (!CHART_DATA.drawings.length) {
    $("drawingsList").textContent = "No drawings computed. Select drawing tools above.";
    return;
  }
  $("drawingsList").innerHTML = CHART_DATA.drawings.map(dr => {
    if (dr.error) return `<div class="muted" style="color:var(--red)">${esc(dr.tool)}: ${esc(dr.error)}</div>`;
    let info = `<div><b style="color:var(--blue)">${esc(dr.tool)}</b>`;
    if (dr.tool === "fib_retracement") {
      info += ` · levels: ${dr.data.map(d => d.ratio.toFixed(3)).join(", ")}`;
    } else if (dr.tool === "gann_fan" || dr.tool === "fib_fan") {
      info += ` · ${dr.data.length} lines`;
    } else if (dr.tool === "zigzag") {
      info += ` · ${dr.data.length} turning points`;
    } else if (dr.tool === "linear_regression" || dr.tool === "raff_channel") {
      info += ` · ${dr.data.length} bars`;
    }
    info += `</div>`;
    return info;
  }).join("");
}

init();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("ASTRO_PORT", "8100"))
    uvicorn.run(app, host="0.0.0.0", port=port)

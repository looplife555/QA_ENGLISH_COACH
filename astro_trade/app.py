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
import re
import tempfile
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
from .orderflow import (OrderFlowError, MAX_CSV_BYTES, parse_csv, build_snapshot,
                        fetch_binance_snapshot, validate_binance_symbol,
                        fetch_coinbase_snapshot, validate_coinbase_product)
from . import workspaces
from . import markettrace
from . import us_macro
from . import gex_flow
from .free_market_data import MarketDataError, fetch_alpha_daily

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
    raw_name = os.path.basename((file.filename or "upload.csv").replace("\\", "/"))
    name = re.sub(r"_{2,}", "_", re.sub(r"[^A-Za-z0-9_-]", "_", Path(raw_name).stem)).strip("_")
    if (not name or not re.search(r"[A-Za-z0-9]", name)
            or name in DATASETS or name in LIVE_COINS):
        await file.close()
        return JSONResponse({"error": "Invalid or reserved dataset name"}, status_code=400)
    content = await file.read(MAX_CSV_BYTES + 1)
    await file.close()
    if len(content) > MAX_CSV_BYTES:
        return JSONResponse({"error": "CSV exceeds 10 MB"}, status_code=400)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=UPLOAD_DIR, suffix=".tmp", delete=False) as fh:
            temp_path = Path(fh.name)
            fh.write(content)
        rows = load_csv(str(temp_path))
        temp_path.replace(UPLOAD_DIR / f"{name}.csv")
    except (ValueError, UnicodeError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    _uploads[name] = rows
    _live_sessions.pop(f"{name}:1d", None)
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
    if mode not in ("live", "historical"):
        return JSONResponse({"error": "Unknown backtest mode"}, status_code=400)
    if dataset not in DATASETS and dataset not in LIVE_COINS and dataset not in _uploads:
        return JSONResponse({"error": f"Unknown dataset {dataset!r}"}, status_code=400)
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

    if start_dt and end_dt and start_dt > end_dt:
        return JSONResponse({"error": "Start date must not be after end date"}, status_code=400)

    # Cache key for this dataset + timeframe + date range.
    cache_start = start.split("T")[0] if start else None
    cache_end = end.split("T")[0] if end else None

    # Check the local cache first — if data was fetched before for this
    # exact dataset + timeframe + date range, load it instead of
    # re-fetching from the API.
    # Live and uploaded sources may change, and legacy entries may contain
    # synthetic fallbacks or prior uploads. Never reuse those as fresh data.
    cached_prices = None  # avoid stale or date-granularity cache collisions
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
                prices = fetch_historical_series(dataset, tf, start_dt, end_dt, allow_synthetic=False)
            elif dataset in DATASETS:
                cfg = DATASETS[dataset]
                prices = synthetic_series_tf(tf, start=cfg["start"],
                                             days=cfg.get("days", 1460),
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
                    prices = synthetic_series_tf(tf, start=cfg["start"],
                                                 days=cfg.get("days", 1460),
                                                 start_price=cfg["start_price"],
                                                 vol_annual=cfg["vol"], seed=cfg["seed"])
                else:
                    prices = fetch_live_series(dataset, tf=tf, days=365, allow_synthetic=False)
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


    if not prices or len(prices) < 2:
        return JSONResponse({"error": "Not enough price data for the requested range or the data provider is unavailable"}, status_code=503)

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
        "cache": {"cached": False},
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

    # Fetch initial history (last 365 bars at the timeframe) through the
    # single resolver so every dataset type is labelled consistently.
    prices, source, is_live = _live_prices(dataset, tf, 365)
    if not prices:
        raise ValueError("Unknown dataset")

    if not prices:
        raise ValueError("No market history available for this session")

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

    Only live market datasets are accepted. Each poll appends the latest
    real tick to the rolling price history, runs every strategy on the
    latest bar, and manages a live position with stop-loss. If the live
    price cannot be fetched the request fails instead of fabricating a tick. The response includes:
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

    if dataset not in LIVE_COINS:
        return JSONResponse({"error": "Live sessions require a live market dataset"}, status_code=400)
    try:
        sess = _get_live_session(dataset, tf, fee_bps)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503 if dataset in LIVE_COINS else 400)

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
        else:
            sess["is_live"] = False
            return JSONResponse({"error": "Live price unavailable; session not advanced"}, status_code=503)

    if tick_price is None:
        return JSONResponse({"error": "Live sessions require a live market dataset; historical and synthetic datasets cannot advance"}, status_code=400)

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
        live = fetch_live_series(dataset, tf=tf, days=days, allow_synthetic=False)
        source = "market data (provider unspecified)"
        if not live:
            # No feed reachable (e.g. sandboxed/offline): deterministic
            # synthetic fallback, explicitly labelled so it can never be
            # mistaken for real market data.
            return (synthetic_series_tf(tf, start=start, days=days,
                                        start_price=coin["default_price"],
                                        vol_annual=0.70, seed=11),
                    "synthetic (offline fallback)", False)
        # Append a quote-only snapshot as a flat OHLC bar with zero volume.
        # It is not an exchange candle and must not invent traded volume.
        lp = fetch_live_price(dataset)
        if lp:
            price, src_name = lp
            last_dt = live[-1]["date"]
            # Preserve chronological ordering without fabricating a future bar.
            now = datetime.now(timezone.utc)
            if last_dt.tzinfo is None:
                now = now.replace(tzinfo=None)
            live_dt = max(now, last_dt)
            live.append({"date": live_dt, "open": price, "high": price, "low": price,
                         "close": price, "volume": 0.0, "vwap": price})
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
    return [], "unknown dataset", False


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

@app.get("/api/market/alpha-daily")
def api_alpha_daily(symbol: str = "IBM"):
    """Free-tier daily equity bars only; never a tick or order-book source."""
    try:
        symbol, bars = fetch_alpha_daily(symbol)
    except MarketDataError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    return {"source": "Alpha Vantage TIME_SERIES_DAILY (compact)", "symbol": symbol,
            "bars": bars, "captured_at": datetime.now(timezone.utc).isoformat(),
            "notice": "Daily unadjusted OHLCV; up to 100 bars. May be delayed or incomplete. No ticks, order book or real-time futures."}


# ---------------------------------------------------------------------------
# MarketTrace agent-feed — read-only MCP source (markettrace.ai)
# ---------------------------------------------------------------------------
def _markettrace_response(tool: str, symbol: str, data) -> dict:
    return {"source": markettrace.SOURCE_LABEL, "endpoint": markettrace.mcp_url(),
            "docs": markettrace.DOCS_URL, "tool": tool, "symbol": symbol,
            "data": data,
            "notice": ("MarketTrace data shown with attribution; coverage and age "
                       "fields come from the source. Informational only, not "
                       "financial advice.")}


def _markettrace_call(tool: str, arguments: dict, symbol: str):
    try:
        data = markettrace.call_tool(tool, arguments)
    except markettrace.MarketTraceError as exc:
        return JSONResponse({"error": str(exc), "reason": exc.reason,
                             "configured": markettrace.is_configured()},
                            status_code=exc.status_code)
    return _markettrace_response(tool, symbol, data)


def _markettrace_symbol(symbol: str):
    try:
        return markettrace.normalize_symbol(symbol), None
    except ValueError as exc:
        return None, JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/api/markettrace/status")
def api_markettrace_status():
    """Connection status for the MarketTrace MCP feed (never the bearer)."""
    return markettrace.status()


@app.get("/api/markettrace/market-state")
def api_markettrace_market_state(symbol: str = "BTC"):
    """One normalized cross-venue snapshot (get_market_state)."""
    sym, err = _markettrace_symbol(symbol)
    if err:
        return err
    return _markettrace_call("get_market_state", {"symbol": sym}, sym)


@app.get("/api/markettrace/funding")
def api_markettrace_funding(symbol: str = "BTC"):
    """Current funding ranked against its own history (get_funding_percentile)."""
    sym, err = _markettrace_symbol(symbol)
    if err:
        return err
    return _markettrace_call("get_funding_percentile", {"symbol": sym}, sym)


@app.get("/api/markettrace/liquidations")
def api_markettrace_liquidations(symbol: str = "BTC", window_s: int = 3600):
    """Executed liquidations for a window (get_liquidations_recent).

    Binance, Bybit and OKX only; USD values are estimates per the source.
    """
    sym, err = _markettrace_symbol(symbol)
    if err:
        return err
    if not 60 <= window_s <= 86400:
        return JSONResponse({"error": "window_s must be between 60 and 86400"},
                            status_code=400)
    return _markettrace_call("get_liquidations_recent",
                             {"symbol": sym, "window_s": window_s}, sym)


@app.get("/api/markettrace/volume-profile")
def api_markettrace_volume_profile(symbol: str = "BTC", days: int = 7):
    """POC / value area per UTC day (get_volume_profile); 1-30 days."""
    sym, err = _markettrace_symbol(symbol)
    if err:
        return err
    if not 1 <= days <= 30:
        return JSONResponse({"error": "days must be between 1 and 30"},
                            status_code=400)
    return _markettrace_call("get_volume_profile",
                             {"symbol": sym, "days": days}, sym)


@app.get("/api/macro/status")
def api_macro_status():
    """Refresh schedule + actuals (tolerating partial failures) and report sources."""
    return us_macro.status()


@app.get("/api/macro/calendar")
def api_macro_calendar(days_back: int = 7):
    """Mapped US macro events from the live schedule, merged with local history."""
    if not 0 <= days_back <= 30:
        return JSONResponse({"error": "days_back must be between 0 and 30"},
                            status_code=400)
    try:
        return us_macro.calendar(days_back=days_back)
    except us_macro.MacroError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)


@app.get("/api/macro/signal")
def api_macro_signal(date: str = ""):
    """BUY/SELL/NEUTRAL surprise aggregate for a report date (latest by default)."""
    if date:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            return JSONResponse({"error": "date must be YYYY-MM-DD"}, status_code=400)
        signal = us_macro.day_signal(date)
    else:
        signal = us_macro.latest_signal()
    if signal is None:
        return JSONResponse({"error": "no released macro events yet",
                             "history_count": len(us_macro.load_history())},
                            status_code=404)
    return signal


@app.get("/api/macro/heatmap")
def api_macro_heatmap(days: int = 30):
    """Indicator x report-date matrix of direction-adjusted surprise scores."""
    if not 7 <= days <= 120:
        return JSONResponse({"error": "days must be between 7 and 120"},
                            status_code=400)
    return us_macro.heatmap(days=days)


@app.get("/api/gex/status")
def api_gex_status():
    """Provider state for the GEX / whale panel (honest, no secrets)."""
    return gex_flow.status()


@app.get("/api/gex")
def api_gex(symbol: str = "BTC", mode: str = "0dte"):
    """Gamma exposure ladder: mode = 0dte | synthetic | static."""
    try:
        return gex_flow.gex(symbol, mode)
    except gex_flow.GexError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)


@app.get("/api/gex/whales")
def api_gex_whales(currency: str = "BTC", limit: int = 50):
    """Deribit option trades at or above the whale notional threshold."""
    try:
        return gex_flow.whales(currency, limit)
    except gex_flow.GexError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)


@app.get("/api/gex/flow")
def api_gex_flow(symbol: str = "BTC", mode: str = "0dte",
                 band_pct: float = 0.15):
    """Binance trade flow inside a band around each GEX key level."""
    try:
        return gex_flow.flow_around(symbol, mode, band_pct)
    except gex_flow.GexError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)


@app.get("/api/workspaces")
def api_workspaces():
    return {"workspaces": workspaces.list_saved()}


@app.get("/api/workspaces/{workspace_id}")
def api_workspace_get(workspace_id: str):
    try:
        item = workspaces.get(workspace_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except (OSError, TypeError):
        return JSONResponse({"error": "Could not read workspace"}, status_code=500)
    if item is None:
        return JSONResponse({"error": "Workspace not found"}, status_code=404)
    return item


@app.put("/api/workspaces/{workspace_id}")
def api_workspace_put(workspace_id: str, data: dict):
    try:
        return workspaces.save(workspace_id, data)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"error": "Could not save workspace"}, status_code=500)


@app.delete("/api/workspaces/{workspace_id}")
def api_workspace_delete(workspace_id: str):
    try:
        deleted = workspaces.delete(workspace_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"error": "Could not delete workspace"}, status_code=500)
    return {"deleted": deleted}


@app.get("/api/orderflow/binance")
def api_orderflow_binance(symbol: str = "BTCUSDT", price_step: str = "100",
                          interval: int = 60, min_size: str = "0",
                          max_size: str = "", side: str = "all", start: str = "", end: str = "",
                          imbalance_ratio: str = "3", stack_length: int = 3, marker_size: str = "10",
                          session_hour: int = 0, tpo_minutes: int = 30,
                          bar_type: str = "time", bar_threshold: str = "100"):
    """Recent public aggregate trades and a separate spot order-book snapshot."""
    try:
        symbol = validate_binance_symbol(symbol)
        build_snapshot([], price_step, interval, min_size, max_size, side, start, end,
                       imbalance_ratio, stack_length, marker_size, session_hour, tpo_minutes, bar_type, bar_threshold)
    except OrderFlowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    try:
        symbol, trades, book = fetch_binance_snapshot(symbol)
        result = build_snapshot(trades, price_step, interval, min_size, max_size, side, start, end,
                                imbalance_ratio, stack_length, marker_size, session_hour, tpo_minutes, bar_type, bar_threshold)
    except OrderFlowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    result.update({"source": "Binance Spot public aggregate trades (last 1000)",
                   "symbol": symbol, "book": book,
                   "captured_at": datetime.now(timezone.utc).isoformat(),
                   "notice": "REST snapshots, not streaming; trade and book times are not synchronized."})
    return result


@app.get("/api/orderflow/coinbase")
def api_orderflow_coinbase(symbol: str = "BTC-USD", price_step: str = "100",
                           interval: int = 60, min_size: str = "0",
                           max_size: str = "", side: str = "all", start: str = "", end: str = "",
                           imbalance_ratio: str = "3", stack_length: int = 3, marker_size: str = "10",
                           session_hour: int = 0, tpo_minutes: int = 30,
                          bar_type: str = "time", bar_threshold: str = "100"):
    """Recent public Coinbase Exchange trades and a separate L2 book snapshot."""
    try:
        symbol = validate_coinbase_product(symbol)
        build_snapshot([], price_step, interval, min_size, max_size, side, start, end,
                       imbalance_ratio, stack_length, marker_size, session_hour, tpo_minutes, bar_type, bar_threshold)
    except OrderFlowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    try:
        symbol, trades, book = fetch_coinbase_snapshot(symbol)
        result = build_snapshot(trades, price_step, interval, min_size, max_size, side, start, end,
                                imbalance_ratio, stack_length, marker_size, session_hour, tpo_minutes, bar_type, bar_threshold)
    except OrderFlowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    result.update({"source": "Coinbase Exchange Spot public trades (up to 1000)",
                   "symbol": symbol, "book": book,
                   "captured_at": datetime.now(timezone.utc).isoformat(),
                   "notice": "REST snapshots, not streaming; trade and book times are not synchronized."})
    return result


@app.post("/api/orderflow/csv")
async def api_orderflow_csv(file: UploadFile = File(...), price_step: str = "100",
                            interval: int = 60, min_size: str = "0",
                            max_size: str = "", side: str = "all", start: str = "", end: str = "",
                            imbalance_ratio: str = "3", stack_length: int = 3, marker_size: str = "10",
                            session_hour: int = 0, tpo_minutes: int = 30,
                            bar_type: str = "time", bar_threshold: str = "100"):
    """Analyze user-supplied aggressor-side trade records, without persisting them."""
    try:
        data = await file.read(MAX_CSV_BYTES + 1)
        trades = parse_csv(data)
        result = build_snapshot(trades, price_step, interval, min_size, max_size, side, start, end,
                                imbalance_ratio, stack_length, marker_size, session_hour, tpo_minutes, bar_type, bar_threshold)
    except OrderFlowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        await file.close()
    result.update({"source": "User-supplied CSV trades", "book": None,
                   "captured_at": datetime.now(timezone.utc).isoformat(),
                   "notice": "Historical upload; trade sides and timestamps are supplied by the user."})
    return result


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
              drawings: str = "", bars: int = 180):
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

    if not 1 <= bars <= 365:
        return JSONResponse({"error": "bars must be between 1 and 365"}, status_code=400)
    prices = prices[-bars:]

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
        "indicator_notes": {
            "volume_profile": "Approximation: candle volume assigned to each close, not trade-level volume.",
            "tpo_profile": "Approximation: close-only counts, not a full TPO profile.",
            "cvd": "Estimated from candle price direction; not actual buy/sell delta.",
            "footprint": "Synthetic distribution from candles; not trade-level footprint.",
            "open_interest": "Simulated from price and volume; not exchange open interest.",
            "net_longs_shorts": "Simulated from price and volume; not trader positions."
        },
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
  .mc-heat { border-collapse: collapse; font-size: 12px; }
  .mc-heat th { color: var(--mut); font-weight: 600; font-size: 11px; padding: 4px 6px; text-align: left; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .mc-heat td { min-width: 32px; height: 26px; border: 1px solid var(--line); text-align: center; font-size: 11px; cursor: default; }
  .mc-signal { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; }
  .mc-verdict { display: inline-block; padding: 4px 14px; border-radius: 12px; font-weight: 700; font-size: 14px; letter-spacing: .04em; }
  .mc-verdict-buy { background: #0a3d2e; color: #00e676; border: 1px solid #00e67655; }
  .mc-verdict-sell { background: #4a1515; color: #ff7b72; border: 1px solid #ff7b7255; }
  .mc-verdict-neutral { background: #303030; color: #999; border: 1px solid #555; }
  .mc-bar { width: 160px; height: 8px; background: var(--panel2); border: 1px solid var(--line); border-radius: 6px; overflow: hidden; }
  .mc-regime, .mc-composite, .mc-gates, .mc-plan, .mc-plan-gates { font-size: 12px; margin-top: 6px; }
  .mc-bundles { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
  .mc-skip { color: #e3a008; }
  .mc-bar span { display: block; height: 100%; background: #58a6ff; }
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
<div class="panel" id="workspacePanel">
  <h2>Workspaces <span class="muted">· save a layout or open it in a separate window</span></h2>
  <div class="controls" style="flex-wrap:wrap;gap:8px">
    <label class="ctl">Name <input id="wsName" maxlength="80" value="Main"></label>
    <label class="ctl">Group label <input id="wsGroup" maxlength="80" placeholder="Optional"></label>
    <label class="ctl"><input id="wsLink" type="checkbox"> Link venue, symbol &amp; interval within group</label>
    <button id="wsShare">Share to group</button>
    <button id="wsSave">Save this workspace</button>
    <button id="wsNew">Open copy in new window</button>
    <label class="ctl">Saved workspaces <select id="wsSaved"></select></label>
    <button id="wsOpen">Open saved in new window</button>
    <button id="wsDelete">Delete saved</button>
    <button id="wsLeft" title="Move active tab left">← Tab</button>
    <button id="wsRight" title="Move active tab right">Tab →</button>
  </div>
  <p id="wsStatus" class="muted" role="status">Drag tabs to reorder; save to keep the layout. Linking shares venue, symbol and interval, not loaded data; reload after a change.</p>
</div>
<div class="tabs" id="workspaceTabs">
  <div class="tab active" id="tabBacktest">📊 Backtest</div>
  <div class="tab" id="tabCharts">📈 Charts</div>
  <div class="tab" id="tabOrderflow">Order Flow</div>
  <div class="tab" id="tabLive">⚡ Live Feed</div>
  <div class="tab" id="tabMarketTrace">MarketTrace</div>
  <div class="tab" id="tabMacro">US Macro</div>
  <div class="tab" id="tabGex">Ω GEX</div>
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
      <h2>Free daily equity data <span class="muted">· Alpha Vantage, not a dxFeed tick/depth feed</span></h2>
      <p class="muted">Unadjusted daily bars only, up to 100. Not real-time; no futures tick history, DOM or order flow. The provider's public demo key is limited to IBM; configure ALPHAVANTAGE_API_KEY locally for your own free key. Provider limits and terms apply.</p>
      <div class="controls" style="flex-wrap:wrap;gap:10px"><label class="ctl">Equity symbol <input id="equitySymbol" value="IBM" maxlength="20"></label><button id="equityLoad">Load daily equity data</button><span id="equityStatus" class="muted" role="status">Not loaded.</span></div>
      <canvas id="equityChart" style="height:220px"></canvas>
      <div id="equityTable" class="table-wrap muted">Daily bars will appear here.</div>
    </div>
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
      <h2>Indicators <span class="muted">· experimental candle-based indicators</span></h2>
      <p class="muted">The legacy footprint, CVD, open interest and long/short values here are simulated estimates from candles, not exchange data. Volume profile uses candle closes; TPO is a close-only approximation. For trade-based data, use the Order Flow tab.</p>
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

  <div id="view-orderflow" style="display:none">
    <div class="panel">
      <h2>Order Flow <span class="muted">· real trade records, not candle estimates</span></h2>
      <p class="muted">Binance or Coinbase Spot: up to 1,000 recent trades plus a separate order-book snapshot. Binance trades are aggregated; Coinbase trades are venue-specific. Manual refresh only; trade and book snapshots are not synchronized or continuous. CSV imports need aggressor-side trade records. No synthetic fallback.</p>
      <div class="controls" style="flex-wrap:wrap;gap:10px">
        <label class="ctl">Venue <select id="ofSource"><option value="binance">Binance Spot</option><option value="coinbase">Coinbase Exchange Spot</option></select></label>
        <label class="ctl">Symbol <input id="ofSymbol" value="BTCUSDT" maxlength="41"></label>
        <label class="ctl">Price bucket size <input id="ofStep" type="number" value="100" min="0.000000000001" step="any"></label>
        <label class="ctl">Bar type <select id="ofBarType"><option value="time">Time</option><option value="volume">Volume</option><option value="range">Range</option></select></label>
        <label class="ctl">Threshold (base volume / price range) <input id="ofThreshold" type="number" min="0.000000000001" value="100" step="any"></label>
        <label class="ctl">Time interval <select id="ofInterval"><option value="60">1 minute</option><option value="180">3 minutes</option><option value="300">5 minutes</option><option value="900">15 minutes</option><option value="1800">30 minutes</option><option value="3600">1 hour</option><option value="7200">2 hours</option><option value="14400">4 hours</option></select></label>
        <label class="ctl">Min trade size <input id="ofMin" type="number" value="0" min="0" step="any"></label>
        <label class="ctl">Max size (optional) <input id="ofMax" type="number" min="0" step="any"></label>
        <label class="ctl">Aggressor <select id="ofSide"><option value="all">All</option><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
        <label class="ctl">From UTC (optional) <input id="ofStart" placeholder="2024-01-01T00:00:00Z"></label>
        <label class="ctl">Until UTC (exclusive) <input id="ofEnd" placeholder="2024-01-02T00:00:00Z"></label>
        <label class="ctl">Diagonal imbalance ratio <input id="ofRatio" type="number" value="3" min="1" max="1000" step="any"></label>
        <label class="ctl">Stack length <input id="ofStack" type="number" value="3" min="2" max="20" step="1"></label>
        <label class="ctl">Large trade ≥ size <input id="ofMarker" type="number" value="10" min="0.000000000001" step="any"></label>
        <label class="ctl">Session start hour UTC <input id="ofSessionHour" type="number" value="0" min="0" max="23" step="1"></label>
        <label class="ctl">TPO period <select id="ofTpoMinutes"><option value="15">15 min</option><option value="30" selected>30 min</option><option value="60">60 min</option></select></label>
        <button id="ofLoad">Load venue snapshot</button>
      </div>
      <div class="controls" style="margin-top:12px;flex-wrap:wrap;gap:10px">
        <label class="ctl">Trade CSV <input id="ofFile" type="file" accept=".csv,text/csv"></label>
        <button id="ofUpload">Analyze CSV</button>
        <span class="muted">Headers: timestamp,price,quantity,side; UTC milliseconds or ISO timestamp with timezone. Side is buy/sell aggressor.</span>
      </div>
      <p id="ofStatus" class="muted" role="status">Choose a source to begin.</p>
      <p id="ofSummary" class="muted"></p>
    </div>
    <div class="panel">
      <h2>Footprint chart <span class="muted">· recent selected trades only; click a column for bar details</span></h2>
      <div class="controls" style="gap:8px;flex-wrap:wrap">
        <label class="ctl">Show <select id="fpMode"><option value="bidask">Bid × Ask</option><option value="delta">Delta</option><option value="volume">Volume</option><option value="trades">Trades / records</option><option value="average">Average record size</option></select></label>
        <label class="ctl">Units <select id="fpUnit"><option value="base">Base coin</option><option value="quote">Quote notional</option></select></label>
        <label class="ctl">Bars on screen <select id="fpBars"><option value="5">5</option><option value="10" selected>10</option><option value="20">20</option><option value="30">30</option></select></label>
        <label class="ctl"><input type="checkbox" id="fpPoc" checked> POC</label>
        <label class="ctl"><input type="checkbox" id="fpImbalance" checked> Imbalances</label>
        <label class="ctl"><input type="checkbox" id="fpVolumePane" checked> Volume pane</label>
        <label class="ctl"><input type="checkbox" id="fpDeltaPane" checked> Delta pane</label>
        <label class="ctl"><input type="checkbox" id="fpCvdPane" checked> Visible CVD pane</label>
        <button id="fpPrevious">← Older</button><button id="fpNext">Newer →</button><button id="fpReset">Latest bars</button>
      </div>
      <p class="muted">Numbers are based only on the loaded sample, not full exchange history. Quote notional uses each trade's price in its quote currency (USD and USDT are not interchangeable). Binance counts aggregate records, not individual fills.</p>
      <p id="fpStatus" class="muted">Load a venue snapshot or CSV to view a footprint.</p>
      <div id="fpGrid" class="table-wrap" style="max-height:530px;overflow:auto"></div>
      <div id="fpPanes" class="table-wrap"></div><div id="fpDetails" class="muted"></div>
      <p class="muted">Not available: futures/OI/liquidations, multi-exchange aggregates, proprietary signals, live streaming, screenshot annotations and exact CoinGlass parity.</p>
    </div>
    <div class="grid2">
      <div class="panel"><h2>DOM <span class="muted">· selected venue depth snapshot, not streaming</span></h2><div id="ofBook" class="table-wrap muted">No order-book data.</div></div>
      <div class="panel"><h2>Trade volume profile <span class="muted">· selected trades; price bucket lower edge</span></h2><div id="ofProfile" class="table-wrap muted">No trades loaded.</div></div>
    </div>
    <div class="panel"><h2>Session TPO and volume profiles <span class="muted">· 24-hour UTC sessions; high-to-low range filled per observed period</span></h2><div id="ofSessions" class="table-wrap muted">No trades loaded.</div><div id="ofSessionLevels" class="table-wrap muted"></div></div>
    <div class="panel"><h2>Observed-price bar profile <span class="muted">· counts selected bars containing an observed trade in each bucket; not conventional high-to-low TPO</span></h2><div id="ofTpo" class="table-wrap muted">No trades loaded.</div></div>
    <div class="panel"><h2>Footprint <span class="muted">· buy/sell aggressor quantity by interval and price bucket</span></h2><div id="ofFootprint" class="table-wrap muted">No trades loaded.</div></div>
    <div class="panel"><h2>Trade size, delta bars and VWAP <span class="muted">· per interval, based only on selected trade records</span></h2><div id="ofStudies" class="table-wrap muted">No trades loaded.</div></div>
    <div class="panel"><h2>Large-trade markers <span class="muted">· threshold applies to each input trade or Binance aggregate trade</span></h2><div id="ofMarkers" class="table-wrap muted">No trades loaded.</div></div>
    <div class="panel"><h2>Recent filtered trades <span class="muted">· up to 100, newest first</span></h2><div id="ofTape" class="table-wrap muted">No trades loaded.</div></div>
  </div>
  <!-- ===================== MARKETTRACE VIEW ===================== -->
  <div id="view-markettrace" style="display:none">
    <div class="panel">
      <h2>MarketTrace <span class="muted">· read-only MCP feed from markettrace.ai · every result shown with its source</span></h2>
      <div class="controls">
        <label class="ctl">Asset
          <select id="mtSymbol">
            <option>BTC</option><option>ETH</option><option>SOL</option><option>BNB</option>
            <option>XRP</option><option>DOGE</option><option>HYPE</option><option>ZEC</option><option>ENA</option>
          </select>
        </label>
        <button id="mtState">Market state</button>
        <button id="mtFunding">Funding percentile</button>
        <button id="mtLiq">Liquidations 1h</button>
        <button id="mtProfile">Volume profile</button>
        <button id="mtStatusRefresh">Refresh status</button>
        <span id="mtStatus" class="muted">Checking MarketTrace…</span>
      </div>
      <p class="muted">Data comes from MarketTrace's free read-only MCP endpoint (ai.markettrace/agent-feed). Per-account rate limits apply; this app spaces calls and caches them for 30 s. No sign-in token is stored in the app or in workspaces. Coverage and age fields are the source's own. Informational only, not financial advice. Full feature catalog: MARKETTRACE.md.</p>
    </div>
    <div class="panel"><h2>Market state <span class="muted">· get_market_state · one normalized snapshot across Binance, Bybit, OKX and Hyperliquid</span></h2><div id="mtStateOut" class="table-wrap muted">Choose an asset and press “Market state”.</div></div>
    <div class="panel"><h2>Funding percentile <span class="muted">· get_funding_percentile · rank against up to 730 days of its own history</span></h2><div id="mtFundingOut" class="table-wrap muted">Not loaded.</div></div>
    <div class="panel"><h2>Executed liquidations <span class="muted">· get_liquidations_recent · window up to 24 h · Binance, Bybit, OKX only · USD values are source estimates</span></h2><div id="mtLiqOut" class="table-wrap muted">Not loaded.</div></div>
    <div class="panel"><h2>Volume profile <span class="muted">· get_volume_profile · POC and 70% value area per UTC day from the four-venue tape</span></h2><div id="mtProfileOut" class="table-wrap muted">Not loaded.</div></div>
  </div><!-- /view-markettrace -->
  <div id="view-macro" style="display:none">
    <div class="panel">
      <h2>US Macro <span class="muted">· report-date surprise heatmap over the US economic calendar · informational, not advice</span></h2>
      <div class="controls">
        <label class="ctl">Heatmap range
          <select id="mcRange">
            <option value="14">14 days</option>
            <option value="30" selected>30 days</option>
            <option value="60">60 days</option>
            <option value="90">90 days</option>
          </select>
        </label>
        <button id="mcRefresh">Refresh</button>
        <span id="mcStatus" class="muted">Loading US macro calendar…</span>
      </div>
      <p class="muted">Schedule and consensus: Forex Factory weekly JSON export. Released actuals: BLS public API (keyless) plus FRED when FRED_API_KEY is set; indicators with no free actuals source stay pending and never score. The signal aggregates actual-vs-forecast surprises per report date for risk assets — it is a surprise reading, not financial advice. Coverage and limits: US_MACRO.md.</p>
    </div>
    <div class="panel"><h2>Latest report-date signal</h2><div id="mcSignalOut" class="muted">Not loaded.</div></div>
    <div class="panel"><h2>Surprise heatmap <span class="muted">· green = bullish surprise, red = bearish surprise, direction-adjusted · hover a cell for actual vs forecast</span></h2><div id="mcHeatOut" class="table-wrap muted">Not loaded.</div></div>
    <div class="panel"><h2>Upcoming &amp; recent releases</h2><div id="mcCalOut" class="table-wrap muted">Not loaded.</div></div>
  </div><!-- /view-macro -->

  <!-- ===================== GEX VIEW ===================== -->
  <div id="view-gex" style="display:none">
    <div class="panel">
      <h2>GEX <span class="muted">· gamma exposure real time · free Deribit chain + Binance order flow · informational, not advice</span></h2>
      <div class="controls">
        <label class="ctl">Symbol
          <select id="gexSym"><option>BTC</option><option>ETH</option><option>SOL</option></select>
        </label>
        <label class="ctl">Mode
          <select id="gexMode">
            <option value="0dte">0DTE · today's expiries (OI)</option>
            <option value="synthetic">Synthetic · volume-weighted</option>
            <option value="static">Static · day snapshot, all expiries</option>
          </select>
        </label>
        <label class="ctl">Flow band
          <select id="gexBand">
            <option value="0.10">±0.10%</option>
            <option value="0.15" selected>±0.15%</option>
            <option value="0.25">±0.25%</option>
          </select>
        </label>
        <button id="gexRefresh">Refresh</button>
        <span id="gexStatus" class="muted">Loading GEX…</span>
      </div>
      <p class="muted">Modes: <b>0DTE</b> = OI-weighted gamma of expiries within 24h · <b>Synthetic</b> = gamma weighted by recent trade volume (positioning inferred from flow, not stored OI) · <b>Static</b> = OI-weighted all-expiry gamma frozen at the first fetch of the UTC day. Whale alerts = Deribit option trades ≥ threshold (ASTRO_GEX_WHALE_USD, default $250k), printed as gold diamonds on the Live Feed chart. Sources &amp; formulas: GEX_FLOW.md.</p>
    </div>
    <div class="grid2-wide">
      <div class="panel">
        <h2>GEX ladder <span class="muted">· $ per 1% spot move by strike</span></h2>
        <canvas id="gexChart" style="height:360px"></canvas>
        <div id="gexStats" class="legend muted"></div>
      </div>
      <div class="panel">
        <h2>Key levels &amp; order flow <span class="muted">· Binance trades inside the band around each level</span></h2>
        <div id="gexFlowOut" class="table-wrap muted">Not loaded.</div>
      </div>
    </div>
    <div class="panel">
      <h2>Options whale alerts <span class="muted">· real-time Deribit prints above threshold · shown on the Live Feed chart</span></h2>
      <div id="gexWhaleOut" class="table-wrap muted">No whale trades yet.</div>
    </div>
  </div><!-- /view-gex -->
</main>
</div><!-- /container -->

<script>

let DATA = null;          // last backtest result
let selected = "combined";

const $ = id => document.getElementById(id);

function switchTab(which) {
  const tabs = { backtest: "tabBacktest", live: "tabLive", charts: "tabCharts", orderflow: "tabOrderflow", markettrace: "tabMarketTrace", macro: "tabMacro", gex: "tabGex" };
  const views = { backtest: "view-backtest", live: "view-live", charts: "view-charts", orderflow: "view-orderflow", markettrace: "view-markettrace", macro: "view-macro", gex: "view-gex" };
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  $(tabs[which]).classList.add("active");
  Object.values(views).forEach(v => $(v).style.display = "none");
  $(views[which]).style.display = "";
  if (which === "backtest" && workspaceReady) ensureBacktestLoaded();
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
    if (EQUITY_DATA) drawEquityChart();
  }
  if (which === "markettrace") initMarketTrace();
  if (which === "macro") initMacro();
  if (which === "gex") initGex();
  stopWhalePollingIfIdle();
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
  if (window._GEX && $("view-gex").style.display !== "none") {
    setupCanvas($("gexChart"));
    drawGexLadder(window._GEX);
  }
  if (EQUITY_DATA && $('view-charts').style.display !== 'none') drawEquityChart();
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
  $("tabOrderflow").addEventListener("click", () => switchTab("orderflow"));
  $("tabMarketTrace").addEventListener("click", () => switchTab("markettrace"));
  $("tabMacro").addEventListener("click", () => switchTab("macro"));
  $("tabGex").addEventListener("click", () => switchTab("gex"));
  $("ofLoad").addEventListener("click", () => loadOrderflow(false));
  $("ofUpload").addEventListener("click", () => loadOrderflow(true));
  initFootprint();
  $("equityLoad").addEventListener("click", loadEquity);
  $('equitySymbol').addEventListener('change', () => {
    equityRequest++; EQUITY_DATA = null;
    $('equityStatus').textContent = 'Symbol changed; reload daily data.';
    $('equityTable').textContent = 'No daily bars loaded.';
    setupCanvas($('equityChart'));
  });
  setupCanvas($("chart"));
  toggleMode();
  $("dirTf").addEventListener("change", loadDirection);
  $("dirRefresh").addEventListener("click", loadDirection);
  let _liveCoins = d.datasets.filter(x => x.id.endsWith("_live"));
  _liveCoinSelected = _liveCoins[0] ? _liveCoins[0].id : "btc_live";
  populateCoinSearch(_liveCoins);
  setupCoinSearch();
  setupCanvas($("liveChart"));
  await initWorkspace();
  if (currentWorkspaceTab() === 'backtest') await ensureBacktestLoaded();
}

async function ensureBacktestLoaded() {
  if (initialBacktestStarted) return;
  initialBacktestStarted = true;
  setupCanvas($("chart"));
  await run();
  try {
    const c = await fetch("/api/calendar?days=60");
    const cal = await c.json();
    $("calendar").innerHTML = cal.events.map(e =>
      `<div class="ev"><span class="d">${esc(e.date)}</span> ${esc(e.detail)}</div>`).join("") ||
      `<div class="muted">No events in the next 60 days.</div>`;
  } catch (e) { $("calendar").textContent = 'Calendar unavailable.'; }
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

  // Options whale alerts (Deribit prints) as gold diamonds on the chart.
  (typeof WHALE_ALERTS !== "undefined" ? WHALE_ALERTS : []).forEach(w => {
    const targetMs = new Date(w.ts).getTime();
    let closestIdx = 0, closestDist = Infinity;
    for (let i = 0; i < n; i++) {
      const dist = Math.abs(new Date(hist[i].date).getTime() - targetMs);
      if (dist < closestDist) { closestDist = dist; closestIdx = i; }
    }
    if (closestDist > 6 * 86400000) return;
    const xx = x(closestIdx), yy = yp(w.spot);
    const size = Math.min(10, 6 + Math.log10(Math.max(w.notional_usd, 1e5) / 1e5) * 2.4);
    ctx.save();
    ctx.translate(xx, yy);
    ctx.rotate(Math.PI / 4);
    ctx.fillStyle = "#e3b341";
    ctx.strokeStyle = "#6b4f12";
    ctx.lineWidth = 1;
    ctx.fillRect(-size / 2, -size / 2, size, size);
    ctx.strokeRect(-size / 2, -size / 2, size, size);
    ctx.restore();
    const usd = w.notional_usd >= 1e6
      ? "$" + (w.notional_usd / 1e6).toFixed(1) + "M"
      : "$" + Math.round(w.notional_usd / 1e3) + "K";
    ctx.fillStyle = "#e3b341";
    ctx.font = "9px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(usd, xx, yy - size - 5);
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
  startWhalePolling();
  void pollWhales();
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
  {id:"cvd", name:"CVD (estimate)", color:"#3fb950", panel:"indicator"},
  {id:"open_interest", name:"Open Interest (simulated)", color:"#f85149", panel:"indicator"},
  {id:"net_longs_shorts", name:"Net Longs/Shorts (simulated)", color:"#d29922", panel:"indicator"},
  {id:"footprint", name:"Footprint (estimate)", color:"#58a6ff", panel:"footprint"},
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
      ${t.points > 0 && t.id !== "fib_retracement" ? "disabled title='Not implemented'" : ""}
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
  $("chartBars").addEventListener("change", loadChart);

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
  if (activeDrawingTool === "fib_retracement" && drawingPoints.length >= 2) {
    const ys = drawingPoints.map(p => p.y);
    drawingParts.push(`fib_retracement:${Math.max(...ys)}:${Math.min(...ys)}`);
  }
  const drawingParam = drawingParts.join(",");

  try {
    const params = new URLSearchParams({
      dataset: ds, tf: tf, chart_type: ct, scale: sc,
      indicators: indNames, drawings: drawingParam, bars: bars,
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
    $("chartStatus").textContent = `${d.bars} bars · ${ct} · ${sc} scale · ${d.source}` + (["renko", "kagi", "point_and_figure", "three_line_break"].includes(ct) ? " · candle overlays and drawing interactions unavailable for transformed bars" : "");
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
  if (!tool || !tool.points) return;

  // Convert click position to bar index and price.
  const PAD = {l: 60, r: 16, t: 14, b: 26};
  const W = rect.width, H = rect.height;
  if (CHART_DATA.chart_data.length !== CHART_DATA.prices.length || ["renko", "kagi", "point_and_figure", "three_line_break"].includes(CHART_DATA.chart_type)) return;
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
  const fraction = (y - PAD.t) / (H - PAD.t - PAD.b);
  const price = CHART_DATA.scale === "log" && lo > 0
    ? Math.exp(Math.log(hi) - (Math.log(hi) - Math.log(lo)) * fraction)
    : hi - (hi - lo) * fraction;

  if (drawingPoints.length >= tool.points) drawingPoints = [];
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
  if (CHART_DATA.chart_data.length !== CHART_DATA.prices.length || ["renko", "kagi", "point_and_figure", "three_line_break"].includes(CHART_DATA.chart_type)) return;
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
  const W2 = W;
  const H2 = H;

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
  const n = chartData.length;
  if (!n) { ctx.fillStyle = "#8b949e"; ctx.fillText("No transformed bars for this range", W2 / 2, H2 / 2); ctx.restore(); return; }
  const transformed = ["renko", "kagi", "point_and_figure", "three_line_break"].includes(ct);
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
  const logScale = CHART_DATA.scale === "log" && lo > 0;
  const yval = p => logScale ? Math.log(Math.max(p, 1e-10)) : p;
  const yp = p => H2 - PAD.b - plotH * ((yval(p) - yval(lo)) / Math.max(yval(hi) - yval(lo), 1e-9));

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
    const val = logScale ? Math.exp(Math.log(hi) - (Math.log(hi) - Math.log(lo)) * g / 5) : hi - (hi - lo) * g / 5;
    ctx.textAlign = "right";
    ctx.fillText(val.toLocaleString(undefined, {maximumFractionDigits: 0}), PAD.l - 6, yy + 3);
  }
  // X labels
  ctx.textAlign = "center";
  for (let k = 0; k <= 5; k++) {
    const i = Math.min(n - 1, Math.round(n * k / 5));
    const dt = new Date(chartData[i].date);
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
      const bodyTop = yp(Math.max(p.close, p.open));
      const bodyBot = yp(Math.min(p.close, p.open));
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
  if (CHART_DATA.indicators && !transformed) {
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
  if (CHART_DATA.drawings && !transformed) {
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
  const W2 = W;
  const H2 = H;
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

// Trade-based order-flow snapshot. Nothing is inferred from OHLC candles.
function orderflowTable(headers, rows) {
  if (!rows.length) return '<p class="muted">No matching data.</p>';
  return `<table><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>` +
    rows.map(row => `<tr>${row.map(cell => `<td>${esc(String(cell))}</td>`).join('')}</tr>`).join('') + '</tbody></table>';
}
function ofNum(n) { return Number(n).toLocaleString(undefined, {maximumFractionDigits:8}); }
function ofTime(ms) { return new Date(ms).toISOString().replace('T', ' ').replace('Z', ' UTC'); }
function renderOrderflow(d) {
  $('ofSummary').textContent = `${d.source}${d.symbol ? ' · ' + d.symbol : ''} · captured ${d.captured_at} · ${d.trade_count}/${d.input_count} records after filters · volume ${ofNum(d.volume)} · delta ${ofNum(d.delta)} · VWAP ${d.vwap === null ? '—' : ofNum(d.vwap)}. ${d.notice}`;
  if (d.book) {
    const rows = [];
    for (const [price, qty] of d.book.asks.slice(0, 20).reverse()) rows.push(['Ask', ofNum(price), ofNum(qty)]);
    for (const [price, qty] of d.book.bids.slice(0, 20)) rows.push(['Bid', ofNum(price), ofNum(qty)]);
    $('ofBook').innerHTML = orderflowTable(['Side', 'Price', 'Size'], rows) + `<p class="muted">Top 20 levels each side · book update ID ${esc(String(d.book.last_update_id))} · ${d.book.auction_mode ? 'AUCTION: quotes may be indicative and crossed · ' : ''}filters do not apply to the order book.</p>`;
  } else $('ofBook').textContent = 'No book in CSV trade data.';
  const profile = d.profile.slice().sort((a, b) => b.volume - a.volume).slice(0, 100).sort((a,b) => b.price-a.price);
  const composite = d.composite_volume;
  const compositeText = !composite.available ? composite.reason : composite.poc === null ? 'No selected trade volume.' : `Composite POC ${ofNum(composite.poc)} · 70% value area ${ofNum(composite.value_area_low)} to ${ofNum(composite.value_area_high_exclusive)} (high exclusive).`;
  $('ofProfile').innerHTML = `<p class="muted">${esc(compositeText)} Based on all selected trades, not an automatically defined exchange session.</p>` + orderflowTable(['Bucket ≥', 'Buy', 'Sell', 'Total', 'Delta'], profile.map(x => [ofNum(x.price), ofNum(x.buy), ofNum(x.sell), ofNum(x.volume), ofNum(x.delta)])) + '<p class="muted">Top 100 buckets by volume, sorted by price; POC and value area use all selected buckets.</p>';
  const sessions = d.session_profiles;
  $('ofSessions').innerHTML = orderflowTable(['Session start UTC','Observed periods','TPO POC','TPO VA low / high exclusive','Volume POC','Volume VA low / high exclusive'], sessions.sessions.map(s => s.available ? [ofTime(s.start), `${s.observed_periods}/${s.expected_periods}`, ofNum(s.tpo.poc), `${ofNum(s.tpo.value_area_low)} / ${ofNum(s.tpo.value_area_high_exclusive)}`, ofNum(s.volume.poc), `${ofNum(s.volume.value_area_low)} / ${ofNum(s.volume.value_area_high_exclusive)}`] : [ofTime(s.start), s.observed_periods, 'Unavailable', s.reason, '—', '—'])) + `<p class="muted">${esc(sessions.note)} Only the latest 30 sessions are shown; ${sessions.omitted_older_sessions} older sessions omitted. The source may be incomplete even if all periods contain trades.</p>`;
  const latest = sessions.sessions.find(s => s.available);
  if (latest) {
    const levels = latest.levels.slice().sort((a,b) => b.tpo-a.tpo).slice(0,100).sort((a,b) => b.price-a.price);
    $('ofSessionLevels').innerHTML = `<p class="muted">Latest available session ${esc(ofTime(latest.start))} · top 100 buckets by TPO count (all levels used for POC/value area)</p>` + orderflowTable(['Bucket ≥','TPO periods','Actual trade volume'], levels.map(x => [ofNum(x.price),x.tpo,ofNum(x.volume)]));
  } else $('ofSessionLevels').textContent = '';
  const tpo = d.tpo_observed.slice().sort((a,b) => b.periods-a.periods).slice(0,100).sort((a,b) => b.price-a.price);
  $('ofTpo').innerHTML = orderflowTable(['Bucket ≥', 'Bars with trades'], tpo.map(x => [ofNum(x.price), x.periods])) + '<p class="muted">Top 100 buckets by bar count. Only observed trades count; gaps and prices not traded in this sample are not filled.</p>';
  const rows = [];
  for (const bar of d.bars.slice(-8).reverse()) {
    const levels = bar.levels.slice().sort((a,b) => b.volume-a.volume).slice(0,30).sort((a,b) => b.price-a.price);
    for (const x of levels) {
      const flags = [x.buy_stacked ? 'BUY stack' : x.buy_imbalance ? 'BUY' : '', x.sell_stacked ? 'SELL stack' : x.sell_imbalance ? 'SELL' : ''].filter(Boolean).join(', ') || '—';
      rows.push([ofTime(bar.start), ofNum(x.price), ofNum(x.buy), ofNum(x.sell), ofNum(x.delta), ofNum(bar.cvd), flags]);
    }
  }
  $('ofFootprint').innerHTML = orderflowTable(['Interval UTC', 'Bucket ≥', 'Buy', 'Sell', 'Delta', 'CVD at interval end', 'Diagonal imbalance'], rows) + `<p class="muted">Last 8 intervals, top 30 buckets by volume per interval. Buy at this level / sell one level below; sell here / buy one level above. Denominator zero or missing → undefined, not flagged. Ratio ≥ ${ofNum(d.imbalance_ratio)}; stack ≥ ${d.stack_length} adjacent flagged buckets. Full results are in the API.</p>`;
  const bands = d.vwap_bands;
  const bandText = bands ? `Selected-trade VWAP ${ofNum(d.vwap)} · ±1σ ${ofNum(bands.lower_1)}–${ofNum(bands.upper_1)} · ±2σ ${ofNum(bands.lower_2)}–${ofNum(bands.upper_2)}.` : 'No VWAP for empty selection.';
  $('ofStudies').innerHTML = `<p class="muted">${esc(bandText)} Quantity-weighted population standard deviation; not a session VWAP.</p>` + orderflowTable(['Interval UTC', 'Count', 'Avg size', 'Max size', 'Interval VWAP', 'Delta O/H/L/C'], d.bars.slice(-50).reverse().map(b => [ofTime(b.start), b.trade_size.count, ofNum(b.trade_size.average), ofNum(b.trade_size.max), ofNum(b.vwap), [b.delta_bar.open,b.delta_bar.high,b.delta_bar.low,b.delta_bar.close].map(ofNum).join(' / ')]));
  $('ofMarkers').innerHTML = orderflowTable(['Time UTC', 'Price', 'Quantity', 'Aggressor'], d.markers.map(x => [ofTime(x.timestamp), ofNum(x.price), ofNum(x.quantity), x.side])) + `<p class="muted">${d.marker_count} selected trades ≥ ${ofNum(d.marker_size)}; displaying the latest 100. These are size flags, not trading signals.</p>`;
  $('ofTape').innerHTML = orderflowTable(['Time UTC', 'Price', 'Quantity', 'Aggressor'], d.tape.map(x => [ofTime(x.timestamp), ofNum(x.price), ofNum(x.quantity), x.side]));
}
let orderflowRequest = 0;
async function loadOrderflow(upload) {
  const requestId = ++orderflowRequest;
  $('ofStatus').textContent = 'Loading…';
  $('ofSummary').textContent = '';
  clearFootprint();
  for (const id of ['ofBook','ofProfile','ofSessions','ofSessionLevels','ofTpo','ofFootprint','ofStudies','ofMarkers','ofTape']) $(id).textContent = 'No data loaded.';
  const params = new URLSearchParams({price_step:$('ofStep').value, interval:$('ofInterval').value, min_size:$('ofMin').value, max_size:$('ofMax').value, side:$('ofSide').value, start:$('ofStart').value, end:$('ofEnd').value, imbalance_ratio:$('ofRatio').value, stack_length:$('ofStack').value, marker_size:$('ofMarker').value, session_hour:$('ofSessionHour').value, tpo_minutes:$('ofTpoMinutes').value, bar_type:$('ofBarType').value, bar_threshold:$('ofThreshold').value});
  try {
    let url, options;
    if (upload) {
      const file = $('ofFile').files[0];
      if (!file) throw new Error('Choose a CSV file first.');
      const form = new FormData(); form.append('file', file);
      url = `/api/orderflow/csv?${params}`; options = {method:'POST', body:form};
    } else {
      params.set('symbol', $('ofSymbol').value);
      const venue = $('ofSource').value;
      if (!['binance','coinbase'].includes(venue)) throw new Error('Unknown venue.');
      url = `/api/orderflow/${venue}?${params}`; options = {};
    }
    const r = await fetch(url, options);
    const data = await r.json();
    if (requestId !== orderflowRequest) return;
    if (!r.ok) throw new Error(data.error || 'Request failed');
    renderOrderflow(data);
    footprintData = data; fpEnd = data.bars.length; fpSelected = null; renderFootprint();
    $('ofStatus').textContent = 'Snapshot loaded. Refresh manually to update.';
  } catch (err) { if (requestId === orderflowRequest) $('ofStatus').textContent = `Could not load: ${err.message}`; }
}

// Footprint columns contain observed price buckets from loaded trades only.
let footprintData = null, fpEnd = 0, fpSelected = null;
function clearFootprint() {
  footprintData = null; fpEnd = 0; fpSelected = null;
  $('fpGrid').textContent = ''; $('fpPanes').textContent = ''; $('fpDetails').textContent = '';
  $('fpStatus').textContent = 'Load a venue snapshot or CSV to view a footprint.';
}
function initFootprint() {
  for (const id of ['fpMode','fpUnit','fpBars','fpPoc','fpImbalance','fpVolumePane','fpDeltaPane','fpCvdPane']) $(id).addEventListener('change', renderFootprint);
  $('fpPrevious').addEventListener('click', () => { if (!footprintData) return; fpEnd = Math.max(1, fpEnd - Number($('fpBars').value)); renderFootprint(); });
  $('fpNext').addEventListener('click', () => { if (!footprintData) return; fpEnd = Math.min(footprintData.bars.length, fpEnd + Number($('fpBars').value)); renderFootprint(); });
  $('fpReset').addEventListener('click', () => { if (!footprintData) return; fpEnd = footprintData.bars.length; fpSelected = null; renderFootprint(); });
  $('fpGrid').addEventListener('click', e => {
    const button = e.target.closest('[data-fp-index]');
    if (button && footprintData) { fpSelected = Number(button.dataset.fpIndex); renderFootprintDetails(); }
  });
}
function fpValues(level) {
  const quote = $('fpUnit').value === 'quote';
  const buy = quote ? level.buy_quote : level.buy, sell = quote ? level.sell_quote : level.sell;
  const mode = $('fpMode').value;
  if (mode === 'bidask') return `${ofNum(sell)} × ${ofNum(buy)}`;
  if (mode === 'delta') return ofNum(buy - sell);
  if (mode === 'volume') return ofNum(buy + sell);
  if (mode === 'trades') return ofNum(level.count);
  return ofNum((buy + sell) / level.count);
}
function renderFootprint() {
  const d = footprintData;
  if (!d || !d.bars.length) { if (d) $('fpStatus').textContent = 'No matching trades.'; return; }
  const count = Number($('fpBars').value);
  fpEnd = Math.max(1, Math.min(fpEnd, d.bars.length));
  const begin = Math.max(0, fpEnd - count), visible = d.bars.slice(begin, fpEnd);
  // Bound DOM size, while retaining actual observed price buckets (no invented gaps).
  const totals = new Map();
  visible.forEach(b => b.levels.forEach(l => totals.set(l.price, (totals.get(l.price) || 0) + l.volume)));
  const prices = [...totals].sort((a,b) => b[1]-a[1]).slice(0,200).map(([p]) => p).sort((a,b) => b-a);
  const lookup = visible.map(b => new Map(b.levels.map(l => [l.price,l])));
  const maxVolumes = visible.map(b => b.levels.reduce((max, level) => Math.max(max, level.volume), 0));
  const maxDisplayed = visible.map(b => b.levels.reduce((max, level) => Math.max(max, $('fpUnit').value === 'quote' ? level.buy_quote + level.sell_quote : level.volume), 0));
  $('fpStatus').textContent = `Showing bars ${begin+1}–${fpEnd} of ${d.bars.length}; ${prices.length}/${totals.size} observed price buckets shown. ${d.bar_type === 'time' ? 'Time bars are sample-only; last bar may be partial.' : 'Volume/range bars start at the first loaded record, can overshoot and the last may be partial.'}`;
  let html = `<table><thead><tr><th>Price bucket ≥</th>${visible.map((b,i) => `<th><button data-fp-index="${begin+i}" style="white-space:nowrap">${esc(ofTime(b.start))}</button><br><span class="muted">O ${ofNum(b.open)} C ${ofNum(b.close)}${b.complete === false ? ' · partial' : ''}</span></th>`).join('')}</tr></thead><tbody>`;
  for (const price of prices) {
    html += `<tr><th>${esc(ofNum(price))}</th>`;
    for (let i=0; i<visible.length; i++) {
      const l = lookup[i].get(price), b = visible[i];
      if (!l) { html += '<td></td>'; continue; }
      const strength = Math.min(0.8, 0.12 + 0.68 * l.volume / (maxVolumes[i] || 1));
      const color = l.buy > l.sell * 1.1 ? `rgba(46,160,67,${strength})` : l.sell > l.buy * 1.1 ? `rgba(248,81,73,${strength})` : `rgba(110,118,129,${strength})`;
      const displayedVolume = $('fpUnit').value === 'quote' ? l.buy_quote + l.sell_quote : l.volume;
      const width = Math.max(1, Math.min(100, Math.round(100 * displayedVolume / (maxDisplayed[i] || 1))));
      const background = $('fpMode').value === 'volume' ? `linear-gradient(90deg,${color} ${width}%, transparent ${width}%)` : color;
      const mark = $('fpImbalance').checked && (l.buy_stacked || l.sell_stacked) ? ' ▣' : $('fpImbalance').checked && (l.buy_imbalance || l.sell_imbalance) ? ' ◆' : '';
      const poc = $('fpPoc').checked && b.bar_profile && b.bar_profile.available && b.bar_profile.poc === price;
      html += `<td style="white-space:nowrap;text-align:center;background:${background};${poc ? 'outline:2px solid #d29922;' : ''}" title="${esc(`Price ${ofNum(price)}; sells ${ofNum(l.sell)}; buys ${ofNum(l.buy)}; ${l.count} records`)}">${esc(fpValues(l) + mark)}</td>`;
    }
    html += '</tr>';
  }
  $('fpGrid').innerHTML = html + '</tbody></table>';
  let cvd = 0;
  const paneRows = visible.map(b => { cvd += b.delta; const row = [ofTime(b.start)];
    if ($('fpVolumePane').checked) row.push(ofNum(b.volume));
    if ($('fpDeltaPane').checked) row.push(ofNum(b.delta));
    if ($('fpCvdPane').checked) row.push(ofNum(cvd));
    return row; });
  const headers = ['Bar UTC'];
  if ($('fpVolumePane').checked) headers.push('Volume (base)');
  if ($('fpDeltaPane').checked) headers.push('Delta (base)');
  if ($('fpCvdPane').checked) headers.push('Visible CVD (base)');
  $('fpPanes').innerHTML = orderflowTable(headers,paneRows);
  renderFootprintDetails();
}
function renderFootprintDetails() {
  const b = footprintData && footprintData.bars[fpSelected];
  if (!b) { $('fpDetails').textContent = 'Click a bar header to inspect its details.'; return; }
  const p = b.bar_profile;
  const profile = p && p.available && p.poc !== null ? `POC ${ofNum(p.poc)}; 70% value area ${ofNum(p.value_area_low)}–${ofNum(p.value_area_high_exclusive)} (high exclusive)` : 'POC/value area unavailable';
  $('fpDetails').textContent = `${ofTime(b.start)} · O ${ofNum(b.open)} H ${ofNum(b.high)} L ${ofNum(b.low)} C ${ofNum(b.close)} · volume ${ofNum(b.volume)} · delta ${ofNum(b.delta)} · ${b.trade_size.count} records · ${profile}`;
}

// ===========================================================================
// MarketTrace tab — read-only MCP feed (markettrace.ai), with attribution
// ===========================================================================
let _mtStarted = false;

function mtFlatten(value, prefix, rows, depth) {
  if (rows.length > 200) return;
  if (value === null || value === undefined) { rows.push([prefix || "—", "null"]); return; }
  if (typeof value !== "object") { rows.push([prefix || "value", String(value)]); return; }
  if (Array.isArray(value)) {
    if (!value.length) { rows.push([prefix, "[]"]); return; }
    value.slice(0, 8).forEach((v, i) => mtFlatten(v, `${prefix}[${i}]`, rows, depth + 1));
    if (value.length > 8) rows.push([prefix, `${value.length} items (first 8 shown)`]);
    return;
  }
  const entries = Object.entries(value);
  if (!entries.length) { rows.push([prefix, "{}"]); return; }
  if (depth >= 4) { rows.push([prefix, JSON.stringify(value).slice(0, 200)]); return; }
  for (const [k, v] of entries) mtFlatten(v, prefix ? `${prefix}.${k}` : k, rows, depth + 1);
}

async function mtStatus() {
  const el = $("mtStatus");
  try {
    const r = await fetch("/api/markettrace/status");
    const d = await r.json();
    el.textContent = d.configured
      ? `configured · ${d.endpoint}`
      : `not configured — set MARKETTRACE_BEARER (see ${d.docs})`;
  } catch (e) {
    el.textContent = "status unavailable: " + e.message;
  }
}

async function mtLoad(kind) {
  const sym = encodeURIComponent($("mtSymbol").value);
  const cfg = {
    state: { url: `/api/markettrace/market-state?symbol=${sym}`, out: "mtStateOut" },
    funding: { url: `/api/markettrace/funding?symbol=${sym}`, out: "mtFundingOut" },
    liq: { url: `/api/markettrace/liquidations?symbol=${sym}&window_s=3600`, out: "mtLiqOut" },
    profile: { url: `/api/markettrace/volume-profile?symbol=${sym}&days=7`, out: "mtProfileOut" },
  }[kind];
  const out = $(cfg.out);
  out.className = "table-wrap muted";
  out.textContent = "Loading from MarketTrace…";
  try {
    const r = await fetch(cfg.url);
    const d = await r.json();
    if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
    const rows = [];
    mtFlatten(d.data, "", rows, 0);
    out.innerHTML = `<p class="muted">Source: ${esc(d.source)} · tool ${esc(d.tool)} · ${esc(d.symbol)} · endpoint ${esc(d.endpoint)}</p>`
      + orderflowTable(["Field", "Value"], rows)
      + `<p class="muted">${esc(d.notice)}</p>`;
  } catch (e) {
    out.className = "";
    out.innerHTML = `<span class="err">${esc(e.message)}</span>`;
  }
}

function initMarketTrace() {
  if (_mtStarted) return;
  _mtStarted = true;
  $("mtState").addEventListener("click", () => mtLoad("state"));
  $("mtFunding").addEventListener("click", () => mtLoad("funding"));
  $("mtLiq").addEventListener("click", () => mtLoad("liq"));
  $("mtProfile").addEventListener("click", () => mtLoad("profile"));
  $("mtStatusRefresh").addEventListener("click", mtStatus);
  mtStatus();
}

// US macro calendar: report-date surprise heatmap and signal.
let _macroStarted = false;
let _macroLoading = false;

function mcColor(score) {
  if (score === null || score === undefined) return "transparent";
  const alpha = Math.min(0.85, 0.12 + Math.abs(score) * 0.75);
  return score >= 0
    ? `rgba(0, 230, 118, ${alpha.toFixed(2)})`
    : `rgba(248, 81, 73, ${alpha.toFixed(2)})`;
}

function mcNum(value, digits) {
  if (value === null || value === undefined) return "\u2014";
  if (Math.abs(value) >= 1000) return Math.round(value).toLocaleString();
  return Number(value).toFixed(digits === undefined ? 2 : digits);
}

async function mcRefreshAll() {
  if (_macroLoading) return;
  _macroLoading = true;
  const statusEl = $("mcStatus");
  statusEl.textContent = "Refreshing calendar and actuals\u2026";
  try {
    const calR = await fetch("/api/macro/calendar?days_back=7");
    const cal = await calR.json();
    if (!calR.ok || cal.error) throw new Error(cal.error || `HTTP ${calR.status}`);
    const sources = cal.sources || {};
    const bits = [];
    if (sources.ff && sources.ff.fetched) bits.push("schedule ok");
    else if (sources.ff && sources.ff.error) bits.push("schedule: " + sources.ff.error);
    if (sources.bls && sources.bls.fetched) bits.push("BLS actuals ok");
    else if (sources.bls && sources.bls.error) bits.push("BLS: " + sources.bls.error);
    if (sources.fred) {
      if (!sources.fred.configured) bits.push("FRED_API_KEY not set");
      else if (sources.fred.fetched) bits.push("FRED actuals ok");
      else bits.push("FRED: " + (sources.fred.error || "no data"));
    }
    if (sources.te) {
      if (!sources.te.configured) bits.push("TE key not set");
      else if (sources.te.fetched) bits.push("TE calendar ok"
        + (sources.te.backfill ? ` · backfill ${sources.te.backfill}` : ""));
      else bits.push("TE: " + (sources.te.error || "no data"));
    }
    if (sources.narwhal) {
      if (!sources.narwhal.configured) bits.push("NARWHAL key not set");
      else if (sources.narwhal.fetched) bits.push("Narwhal ok"
        + (sources.narwhal.backfill ? ` · backfill ${sources.narwhal.backfill}` : ""));
      else bits.push("Narwhal: " + (sources.narwhal.error || "no data"));
    }
    if (cal.errors && cal.errors.ff) bits.push("schedule: " + cal.errors.ff);
    statusEl.textContent = bits.join(" \u00b7 ") + ` \u00b7 ${cal.history_count} events in history`;
    mcRenderCalendar(cal);
    const heatR = await fetch("/api/macro/heatmap?days=" + encodeURIComponent($("mcRange").value));
    const heat = await heatR.json();
    if (heatR.ok && !heat.error) mcRenderHeat(heat);
    else $("mcHeatOut").innerHTML = `<span class="err">${esc(heat.error || "heatmap unavailable")}</span>`;
    try {
      const sigR = await fetch("/api/macro/signal");
      const sig = await sigR.json();
      if (sigR.ok && !sig.error) mcRenderSignal(sig);
      else $("mcSignalOut").innerHTML = `<span class="muted">${esc(sig.error || "no released events yet")}</span>`;
    } catch (e) {
      $("mcSignalOut").innerHTML = `<span class="err">${esc(e.message)}</span>`;
    }
  } catch (e) {
    statusEl.innerHTML = `<span class="err">${esc(e.message)}</span>`;
  } finally {
    _macroLoading = false;
  }
}

function mcRenderSignal(sig) {
  const cls = sig.verdict === "BUY" ? "mc-verdict-buy"
    : sig.verdict === "SELL" ? "mc-verdict-sell" : "mc-verdict-neutral";
  const rows = (sig.contributors || []).slice(0, 8).map(c => {
    const zPart = (c.z === null || c.z === undefined) ? ""
      : ` z ${c.z >= 0 ? "+" : ""}${mcNum(c.z, 2)}` + (c.fired ? " \u25b2" : "");
    const sizeText = (c.size === null || c.size === undefined) ? "\u2014"
      : mcNum(c.size) + (zPart ? `<span class="muted">${zPart}</span>` : "");
    return `<tr><td style="text-align:left">${esc(c.label)}</td><td>${esc(c.impact)}</td>` +
    `<td>${mcNum(c.actual)}</td><td>${mcNum(c.forecast)}</td><td>${mcNum(c.surprise)}</td>` +
    `<td class="${c.contribution >= 0 ? "pnl-pos" : "pnl-neg"}">${c.contribution >= 0 ? "+" : ""}${mcNum(c.contribution, 3)}</td>` +
    `<td>${sizeText}</td>` +
    `<td>${esc(c.verdict)}</td></tr>`;
  }).join("");
  $("mcSignalOut").innerHTML =
    `<div class="mc-signal">` +
    `<span class="mc-verdict ${cls}">${esc(sig.verdict)}</span>` +
    `<span>Report date <b>${esc(sig.date)}</b></span>` +
    `<span>Surprise score <b>${sig.score >= 0 ? "+" : ""}${mcNum(sig.score, 3)}</b></span>` +
    `<span>Confidence <b>${sig.confidence}%</b></span>` +
    `<span class="muted">${sig.released} released indicators scored</span>` +
    `<span class="mc-bar"><span style="width:${sig.confidence}%"></span></span></div>` +
    mcChipsBlock(sig) +
    `<table class="trades-table"><thead><tr><th>Indicator</th><th>Impact</th><th>Actual</th>` +
    `<th>Forecast</th><th>Previous</th><th>Contribution</th><th>Size (z)</th><th>Signal</th></tr></thead>` +
    `<tbody>${rows}</tbody></table>` +
    `<p class="muted">Contribution = weight \u00d7 impact \u00d7 direction \u00d7 quality (rolling z of the surprise when history allows, fixed scale before), summed over the report date. Informational only, not advice.</p>`;
}

function mcChipsBlock(sig) {
  let html = "";
  const rg = sig.regime;
  if (rg) {
    let regimeText;
    if (rg.state === "unavailable") {
      regimeText = "Regime: unavailable" + (rg.error ? ` (${rg.error})` : "");
    } else if (rg.source === "cpi_level") {
      regimeText = `Regime: ${rg.state} \u00b7 CPI ${mcNum(rg.cpi_yoy, 1)}% fallback`
        + (rg.cpi_date ? ` (${rg.cpi_date})` : "");
    } else {
      const corr = (rg.corr >= 0 ? "+" : "") + mcNum(rg.corr);
      regimeText = `Regime: ${rg.state} \u00b7 corr ${corr} \u00b7 ${rg.dataset}`
        + (rg.dataset_kind === "synthetic" ? " (synthetic)" : "")
        + (rg.state === "neutral" ? " \u00b7 half size" : "");
    }
    html += `<div class="mc-regime muted">${esc(regimeText)}</div>`;
  }
  const cp = sig.composite;
  if (cp) {
    const compText = (cp.score === null || cp.score === undefined)
      ? `Composite ${cp.half_life_days}d: \u2014`
      : `Composite ${cp.half_life_days}d: ${cp.score >= 0 ? "+" : ""}${mcNum(cp.score)} (${esc(cp.verdict)} bias)`;
    html += `<div class="mc-composite muted">${compText}</div>`;
  }
  if (sig.bundles && sig.bundles.length) {
    html += `<div class="mc-bundles">` + sig.bundles.map(b => {
      const names = (b.members || []).map(esc).join(" + ");
      const total = (b.contribution >= 0 ? "+" : "") + mcNum(b.contribution);
      const cls = b.verdict === "BUY" ? "mc-verdict-buy"
        : b.verdict === "SELL" ? "mc-verdict-sell" : "mc-verdict-neutral";
      return `<span class="mc-verdict ${cls}" style="font-size:11px">${names} \u00d7${b.count} ${total}</span>`;
    }).join("") + `</div>`;
  }
  const g = sig.gates;
  if (g) {
    const gateText = g.tradable
      ? `Gates: tradable \u00b7 conflict ${mcNum(g.conflict)} \u00b7 weight ${mcNum(g.cluster_weight)}`
      : `Gates: SKIP \u2014 ${g.reasons.join("; ")} \u00b7 conflict ${mcNum(g.conflict)} \u00b7 weight ${mcNum(g.cluster_weight)}`;
    html += `<div class="mc-gates${g.tradable ? "" : " mc-skip"}">${esc(gateText)}</div>`;
  }
  const pl = sig.plan;
  if (pl) {
    const side = pl.side > 0 ? "LONG" : "SHORT";
    let line = `Plan: ${side} ${pl.label} \u00b7 confirm ${pl.confirm.state}`
      + (pl.confirm.reaction !== null && pl.confirm.reaction !== undefined
        ? ` (${(pl.confirm.reaction * 100).toFixed(2)}%)` : "")
      + ` \u00b7 trend ${pl.trend.state}`
      + (pl.trend.ema200 !== null && pl.trend.ema200 !== undefined
        ? ` EMA ${mcNum(pl.trend.ema200)}` : "");
    if (pl.stop && pl.stop.distance) {
      line += ` \u00b7 stop \u00b1${Math.round(pl.stop.distance)}`;
      if (pl.sizing && pl.sizing.suggested_lev !== null
          && pl.sizing.suggested_lev !== undefined) {
        line += ` \u00b7 lev\u2264${pl.sizing.suggested_lev}`;
      }
    }
    html += `<div class="mc-plan muted">${esc(line)}</div>`;
    html += pl.tradable
      ? `<div class="mc-plan-gates muted">Plan: ready (informational)</div>`
      : `<div class="mc-plan-gates mc-skip">Plan SKIP: ${esc(pl.gates.join("; "))}</div>`;
  }
  return html;
}

function mcRenderHeat(heat) {
  const dates = heat.dates || [];
  const inds = heat.indicators || [];
  if (!dates.length || !inds.length) {
    $("mcHeatOut").innerHTML = `<span class="muted">No released actuals in this window yet — cells appear as reports come out.</span>`;
    return;
  }
  const byKey = {};
  (heat.cells || []).forEach(c => { byKey[c.indicator + "|" + c.date] = c; });
  const head = `<tr><th style="text-align:left">Indicator</th>` +
    dates.map(d => `<th title="${esc(d)}">${esc(d.slice(5))}</th>`).join("") + `</tr>`;
  const body = inds.map(ind => {
    const tds = dates.map(d => {
      const cell = byKey[ind.id + "|" + d];
      if (!cell) return `<td title="${esc(ind.label + " \u00b7 " + d + " \u2014 no released actual")}"></td>`;
      const tip = `${ind.label} \u00b7 ${d}\n${cell.title || ""}\nactual ${mcNum(cell.actual)} \u00b7 forecast ${mcNum(cell.forecast)} \u00b7 surprise ${mcNum(cell.surprise)}\n${cell.verdict}`;
      const text = cell.score === null || cell.score === undefined ? ""
        : (cell.score >= 0 ? "+" : "") + cell.score.toFixed(2);
      return `<td style="background:${mcColor(cell.score)}" title="${esc(tip)}">${text}</td>`;
    }).join("");
    return `<tr><th title="${esc(ind.category)}">${esc(ind.label)}</th>${tds}</tr>`;
  }).join("");
  $("mcHeatOut").innerHTML = `<div style="overflow-x:auto"><table class="mc-heat">${head}${body}</table></div>` +
    `<p class="muted">${dates.length} report dates \u00b7 direction-adjusted surprise score in [-1, 1] \u00b7 the heatmap builds from releases stored locally (US_MACRO.md).</p>`;
}

function mcRenderCalendar(cal) {
  const events = cal.events || [];
  const upcoming = events.filter(e => !e.released);
  const recent = events.filter(e => e.released).slice().reverse();
  const row = e => {
    const time = (e.release_iso || "").replace("T", " ").slice(0, 16);
    const actual = (e.actual === null || e.actual === undefined)
      ? (e.released ? "pending" : "\u2014") : mcNum(e.actual);
    const cls = e.verdict === "BUY" ? "pnl-pos" : e.verdict === "SELL" ? "pnl-neg" : "";
    const surprise = (e.surprise === null || e.surprise === undefined) ? "\u2014"
      : (e.surprise >= 0 ? "+" : "") + mcNum(e.surprise);
    const revMark = e.revised ? ` <span title="revised: prior ${esc(String(e.previous_revised_from))} kept in history versions">\u21bb</span>` : "";
    return `<tr><td style="text-align:left">${esc(time)}</td>` +
      `<td style="text-align:left">${esc(e.label)}</td><td>${esc(e.impact)}</td>` +
      `<td>${esc(actual)}</td><td>${mcNum(e.forecast)}</td><td>${mcNum(e.previous)}</td>` +
      `<td>${surprise}</td><td class="${cls}">${esc(e.verdict)}${revMark}</td>` +
      `<td>${esc(e.actual_source || (e.mapped === false ? "schedule only" : "\u2014"))}</td></tr>`;
  };
  const table = rows => `<table class="trades-table"><thead><tr><th>Release</th><th>Indicator</th><th>Impact</th>` +
    `<th>Actual</th><th>Forecast</th><th>Previous</th><th>Surprise</th><th>Signal</th><th>Actual source</th></tr></thead><tbody>` +
    rows.map(row).join("") + `</tbody></table>`;
  const others = (cal.other_us_events || []).length;
  $("mcCalOut").innerHTML =
    `<h3 style="margin:4px 0">Released (window)</h3>` +
    (recent.length ? table(recent) : `<p class="muted">No released mapped events in the window.</p>`) +
    `<h3 style="margin:14px 0 4px">Upcoming</h3>` +
    (upcoming.length ? table(upcoming) : `<p class="muted">No upcoming mapped events in the window.</p>`) +
    (others ? `<p class="muted">${others} other US events on the schedule (outside the strategy list) are omitted.</p>` : "");
}

function initMacro() {
  if (_macroStarted) return;
  _macroStarted = true;
  $("mcRefresh").addEventListener("click", mcRefreshAll);
  $("mcRange").addEventListener("change", () => {
    fetch("/api/macro/heatmap?days=" + encodeURIComponent($("mcRange").value))
      .then(r => r.json())
      .then(heat => { if (heat && !heat.error) mcRenderHeat(heat); })
      .catch(e => { $("mcHeatOut").innerHTML = `<span class="err">${esc(e.message)}</span>`; });
  });
  mcRefreshAll();
}

// ---------------- GEX · order flow around key levels · whale alerts --------
let _gexStarted = false;
let _gexTimer = null;
let _whaleTimer = null;
let _gexLoading = false;
const WHALE_ALERTS = [];

function initGex() {
  if (_gexStarted) return;
  _gexStarted = true;
  $("gexRefresh").addEventListener("click", gexRefreshAll);
  for (const id of ["gexSym", "gexMode", "gexBand"]) {
    $(id).addEventListener("change", gexRefreshAll);
  }
  gexRefreshAll();
}

function gexStartTimers() {
  if (!_gexTimer) _gexTimer = setInterval(() => {
    if ($("view-gex").style.display !== "none") gexRefreshAll();
  }, 30000);
}

function fmtGexUsd(v) {
  const n = Number(v) || 0;
  const sign = n < 0 ? "-" : "";
  const a = Math.abs(n);
  if (a >= 1e9) return sign + "$" + (a / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return sign + "$" + (a / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return sign + "$" + (a / 1e3).toFixed(1) + "K";
  return sign + "$" + a.toFixed(0);
}

async function gexRefreshAll() {
  if (_gexLoading) return;
  _gexLoading = true;
  const statusEl = $("gexStatus");
  statusEl.textContent = "Refreshing GEX\u2026";
  try {
    const stR = await fetch("/api/gex/status");
    const st = await stR.json();
    const sym = $("gexSym").value;
    const mode = $("gexMode").value;
    const gR = await fetch(`/api/gex?symbol=${encodeURIComponent(sym)}&mode=${encodeURIComponent(mode)}`);
    const g = await gR.json();
    if (!gR.ok || g.error) throw new Error(g.error || `HTTP ${gR.status}`);
    renderGex(g);
    const flowR = await fetch(`/api/gex/flow?symbol=${encodeURIComponent(sym)}&mode=${encodeURIComponent(mode)}&band_pct=${encodeURIComponent($("gexBand").value)}`);
    const flow = await flowR.json();
    if (flowR.ok && !flow.error) renderGexFlow(flow);
    else $("gexFlowOut").innerHTML = `<span class="err">${esc(flow.error || "flow unavailable")}</span>`;
    const bits = [`source ${g.source}`, `${g.instruments} instruments`,
                  `${g.expiries.length} expiries`];
    if (st && st.mock) bits.push("MOCK (ASTRO_GEX_MOCK)");
    statusEl.textContent = bits.join(" \u00b7 ") + ` \u00b7 ${g.as_of}`;
    startWhalePolling();
    await pollWhales();
  } catch (e) {
    statusEl.innerHTML = `<span class="err">${esc(e.message)}</span>`;
  } finally {
    _gexLoading = false;
    gexStartTimers();
  }
}

function renderGex(g) {
  window._GEX = g;
  const bits = [
    `spot ${Number(g.spot).toLocaleString(undefined, {maximumFractionDigits: 2})}`,
    `net GEX ${fmtGexUsd(g.net_gex)}/1%`,
    `flip ${g.flip != null ? Number(g.flip).toLocaleString() : "\u2014"}`,
    `call wall ${Number(g.call_wall).toLocaleString()}`,
    `put wall ${Number(g.put_wall).toLocaleString()}`,
  ];
  if (g.mode === "static" && g.frozen_at) bits.push(`frozen ${g.frozen_at}`);
  $("gexStats").textContent = bits.join(" \u00b7 ");
  setupCanvas($("gexChart"));
  drawGexLadder(g);
}

function drawGexLadder(g) {
  const cv = $("gexChart"), ctx = cv.getContext("2d");
  const W = cv.width / (window.devicePixelRatio || 1), H = cv.height / (window.devicePixelRatio || 1);
  const PAD = {l: 74, r: 92, t: 10, b: 18};
  ctx.clearRect(0, 0, W, H);
  const levels = (g.levels || []).slice().sort((a, b) => b.strike - a.strike);
  if (!levels.length) {
    ctx.fillStyle = "#8b949e"; ctx.font = "13px sans-serif"; ctx.textAlign = "left";
    ctx.fillText("No strikes for this mode.", PAD.l, H / 2);
    return;
  }
  const maxAbs = Math.max(...levels.map(l => Math.abs(l.gex)), 1);
  const n = levels.length;
  const rowH = (H - PAD.t - PAD.b) / n;
  const cx = PAD.l + (W - PAD.l - PAD.r) / 2;
  const half = (W - PAD.l - PAD.r) / 2 - 6;
  const barH = Math.max(3, Math.min(rowH * 0.66, 14));
  ctx.strokeStyle = "#484f58"; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(cx, PAD.t); ctx.lineTo(cx, H - PAD.b); ctx.stroke();
  levels.forEach((l, i) => {
    const y = PAD.t + rowH * i + rowH / 2;
    const len = Math.abs(l.gex) / maxAbs * half;
    ctx.fillStyle = l.gex >= 0 ? "#3fb950" : "#f85149";
    ctx.fillRect(l.gex >= 0 ? cx : cx - len, y - barH / 2, len, barH);
    ctx.fillStyle = "#8b949e"; ctx.font = "10px sans-serif"; ctx.textAlign = "right";
    ctx.fillText(Number(l.strike).toLocaleString(), PAD.l - 6, y + 3);
    if (l.kind === "call_wall" || l.kind === "put_wall" || l.kind === "flip") {
      ctx.fillStyle = "#e3b341"; ctx.textAlign = "left";
      ctx.fillText(l.kind.replace("_", " ").toUpperCase(), W - PAD.r + 6, y + 3);
    }
    ctx.fillStyle = "#6e7681"; ctx.textAlign = "left";
    ctx.fillText(fmtGexUsd(l.gex),
                 cx + (l.gex >= 0 ? len + 4 : -len - 48), y + 3);
  });
  const strikes = levels.map(l => l.strike);
  const yFor = price => {
    if (price >= strikes[0]) return PAD.t + rowH / 2;
    if (price <= strikes[strikes.length - 1]) return H - PAD.b - rowH / 2;
    for (let i = 0; i < strikes.length - 1; i++) {
      if (price <= strikes[i] && price >= strikes[i + 1]) {
        const gap = (strikes[i] - strikes[i + 1]) || 1;
        const frac = (strikes[i] - price) / gap;
        return PAD.t + rowH * i + rowH / 2 + frac * rowH;
      }
    }
    return null;
  };
  const spotY = yFor(g.spot);
  if (spotY != null) {
    ctx.strokeStyle = "#58a6ff"; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(PAD.l, spotY); ctx.lineTo(W - PAD.r, spotY); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#58a6ff"; ctx.font = "10px sans-serif"; ctx.textAlign = "left";
    ctx.fillText(`spot ${Number(g.spot).toLocaleString()}`, W - PAD.r + 6, spotY + 3);
  }
  ctx.fillStyle = "#8b949e"; ctx.font = "9px sans-serif"; ctx.textAlign = "left";
  ctx.fillText("GEX per 1% spot move by strike (Deribit chain)", PAD.l, H - 4);
}

function renderGexFlow(flow) {
  const levels = flow.levels || [];
  if (!levels.length) {
    $("gexFlowOut").innerHTML = '<span class="muted">No key levels.</span>';
    return;
  }
  const maxDelta = Math.max(...levels.map(l => Math.abs(l.delta_qty)), 1e-9);
  const kindBadge = k =>
    k === "call_wall" ? '<span style="color:#3fb950">CALL WALL</span>'
    : k === "put_wall" ? '<span style="color:#f85149">PUT WALL</span>'
    : k === "flip" ? '<span style="color:#e3b341">FLIP</span>'
    : '<span class="muted">key</span>';
  const rows = levels.map(l => {
    const w = Math.abs(l.delta_qty) / maxDelta * 46;
    const positive = l.delta_qty >= 0;
    const bar = `<span style="display:inline-block;vertical-align:middle;width:${Math.max(2, w).toFixed(1)}%;height:10px;background:${positive ? "#3fb950" : "#f85149"}"></span>`;
    const imb = l.imbalance === "inf" ? "\u221e"
      : (l.imbalance == null ? "\u2014" : Number(l.imbalance).toFixed(2));
    return `<tr><td>${kindBadge(l.kind)}</td>
      <td>${Number(l.strike).toLocaleString()}</td>
      <td>${fmtGexUsd(l.gex)}</td>
      <td>${fmtGexUsd(l.buy_notional)}</td>
      <td>${fmtGexUsd(l.sell_notional)}</td>
      <td>${bar} ${fmtGexUsd(l.delta_qty * l.strike)}</td>
      <td>${imb}</td><td>${l.count}</td></tr>`;
  }).join("");
  $("gexFlowOut").innerHTML = `<table><thead><tr><th>Level</th><th>Strike</th><th>GEX/1%</th><th>Buy</th><th>Sell</th><th>Delta</th><th>Imb</th><th>Trades</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="muted">Window: ${flow.window.trades} aggTrades \u00b7 band \u00b1${flow.band_pct}% \u00b7 source ${flow.source} \u00b7 ${flow.as_of}</p>`;
}

function renderWhales() {
  const el = $("gexWhaleOut");
  if (!WHALE_ALERTS.length) {
    el.innerHTML = '<span class="muted">No whale trades yet \u2014 polling Deribit\u2026</span>';
    return;
  }
  const rows = WHALE_ALERTS.slice(0, 30).map(w => {
    const when = new Date(w.ts).toLocaleTimeString();
    const side = w.side === "buy"
      ? '<span style="color:#3fb950">BUY</span>'
      : '<span style="color:#f85149">SELL</span>';
    return `<tr><td>${esc(when)}</td><td>${side}</td><td>${fmtGexUsd(w.notional_usd)}</td>
      <td>${fmtGexUsd(w.premium_usd)}</td>
      <td>${Number(w.strike).toLocaleString()} ${w.right === "call" ? "C" : "P"} \u00b7 ${esc(w.expiry)}</td>
      <td>${w.iv != null ? (w.iv * 100).toFixed(1) + "%" : "\u2014"}</td>
      <td>${Number(w.spot).toLocaleString()}</td></tr>`;
  }).join("");
  el.innerHTML = `<table><thead><tr><th>Time</th><th>Side</th><th>Notional</th><th>Premium</th><th>Contract</th><th>IV</th><th>Spot</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="muted">${WHALE_ALERTS.length} whale print(s) \u2265 threshold \u00b7 gold diamonds appear on the Live Feed chart.</p>`;
}

async function pollWhales() {
  try {
    const sym = $("gexSym") ? $("gexSym").value : "BTC";
    const r = await fetch(`/api/gex/whales?currency=${encodeURIComponent(sym)}&limit=50`);
    const d = await r.json();
    if (!r.ok || d.error) return;
    let added = 0;
    for (const w of d.whales || []) {
      if (!WHALE_ALERTS.some(x => x.id === w.id)) { WHALE_ALERTS.push(w); added++; }
    }
    WHALE_ALERTS.sort((a, b) => b.ts_ms - a.ts_ms);
    if (WHALE_ALERTS.length > 100) WHALE_ALERTS.length = 100;
    if ($("view-gex").style.display !== "none") renderWhales();
    if (added && _liveSessionData) drawLiveChart(_liveSessionData);
  } catch (e) { /* whale polling is best-effort */ }
}

function startWhalePolling() {
  if (!_whaleTimer) _whaleTimer = setInterval(pollWhales, 5000);
}

function stopWhalePollingIfIdle() {
  const gexOpen = $("view-gex").style.display !== "none";
  const liveOn = $("view-live").style.display !== "none" && !!_liveSessionData;
  if (!gexOpen && !liveOn && _whaleTimer) {
    clearInterval(_whaleTimer);
    _whaleTimer = null;
  }
}

// Saved workspace layouts. Snapshots / CSV files are intentionally not saved.
const WS_TABS = {backtest:'tabBacktest', charts:'tabCharts', orderflow:'tabOrderflow', live:'tabLive', markettrace:'tabMarketTrace', macro:'tabMacro', gex:'tabGex'};
const WS_CONTROLS = ['ofSource','ofSymbol','ofStep','ofInterval','ofMin','ofMax','ofSide','ofStart','ofEnd','ofRatio','ofStack','ofMarker','ofSessionHour','ofTpoMinutes','ofBarType','ofThreshold','fpMode','fpUnit','fpBars','fpPoc','fpImbalance','fpVolumePane','fpDeltaPane','fpCvdPane','wsLink','mtSymbol','mcRange','gexSym','gexMode','gexBand'];
const wsHashId = new URLSearchParams(location.hash.slice(1)).get('workspace');
let workspaceId = /^[a-z0-9-]{1,64}$/.test(wsHashId || '') ? wsHashId : 'main';
let workspaceReady = false;
let initialBacktestStarted = false;
function currentWorkspaceTab() {
  const active = document.querySelector('#workspaceTabs .tab.active');
  return Object.keys(WS_TABS).find(k => WS_TABS[k] === active?.id) || 'backtest';
}
function captureWorkspace() {
  return {name:$('wsName').value.trim(), group:$('wsGroup').value.trim(), tab:currentWorkspaceTab(),
    tab_order:[...$('workspaceTabs').children].map(el => Object.keys(WS_TABS).find(k => WS_TABS[k] === el.id)),
    controls:Object.fromEntries(WS_CONTROLS.map(id => [id,$(id).type === 'checkbox' ? String($(id).checked) : $(id).value]))};
}
async function workspaceRequest(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Workspace request failed');
  return data;
}
async function refreshWorkspaceList() {
  const result = await workspaceRequest('/api/workspaces');
  const select = $('wsSaved'), previous = select.value;
  select.replaceChildren();
  for (const item of result.workspaces) {
    const option = document.createElement('option');
    option.value = item.id;
    option.textContent = (item.group ? item.group + ' · ' : '') + item.name;
    select.appendChild(option);
  }
  if (previous && [...select.options].some(o => o.value === previous)) select.value = previous;
  else if ([...select.options].some(o => o.value === workspaceId)) select.value = workspaceId;
}
async function saveWorkspace(id, state) {
  await workspaceRequest(`/api/workspaces/${encodeURIComponent(id)}`, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(state)});
}
function applyWorkspace(state) {
  $('wsName').value = state.name; $('wsGroup').value = state.group;
  for (const id of WS_CONTROLS) if (Object.hasOwn(state.controls, id)) {
    if ($(id).type === 'checkbox') $(id).checked = state.controls[id] === 'true';
    else $(id).value = state.controls[id];
  }
  $('ofInterval').disabled = $('ofBarType').value !== 'time';
  for (const tab of state.tab_order) if (WS_TABS[tab]) $('workspaceTabs').appendChild($(WS_TABS[tab]));
  switchTab(state.tab);
}
function workspaceNewId() {
  return 'ws-' + (globalThis.crypto && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + '-' + Math.random().toString(36).slice(2));
}
function desktopBridge() { return window.pywebview && window.pywebview.api && window.pywebview.api.open_workspace; }
async function openWorkspaceWindow(id, popup) {
  if (desktopBridge()) {
    if (popup) popup.close();
    await window.pywebview.api.open_workspace(id);
  } else if (popup) popup.location.replace(`${location.origin}/#workspace=${encodeURIComponent(id)}`);
  else if (!window.open(`/#workspace=${encodeURIComponent(id)}`, '_blank', 'width=1200,height=850')) throw new Error('Window blocked; allow pop-ups for AstroTrade.');
}
// Opt-in same-origin link. Only venue, symbol and interval are shared;
// snapshots and files never travel through the channel.
const groupSender = workspaceNewId();
let groupChannel = null;
function validVenueSymbol(venue, symbol) {
  return venue === 'binance' ? /^[A-Z0-9]{3,25}$/.test(symbol) :
    venue === 'coinbase' ? /^[A-Z0-9]{2,20}-[A-Z0-9]{2,20}$/.test(symbol) : false;
}
function clearOrderflowForChangedSettings(message) {
  orderflowRequest++;
  clearFootprint();
  $('ofSummary').textContent = '';
  for (const id of ['ofBook','ofProfile','ofSessions','ofSessionLevels','ofTpo','ofFootprint','ofStudies','ofMarkers','ofTape']) $(id).textContent = 'No data loaded.';
  $('ofStatus').textContent = message;
}
function receiveGroupSettings(msg) {
  if (!msg || msg.version !== 1 || msg.sender === groupSender || !$('wsLink').checked) return;
  if (!msg.group || msg.group !== $('wsGroup').value.trim()) return;
  if (typeof msg.symbol !== 'string' || !['60','180','300','900','1800','3600','7200','14400'].includes(msg.interval)) return;
  const symbol = msg.symbol.toUpperCase();
  if (!validVenueSymbol(msg.venue, symbol)) return;
  if ($('ofSource').value === msg.venue && $('ofSymbol').value === symbol && $('ofInterval').value === msg.interval) return;
  $('ofSource').value = msg.venue; $('ofSymbol').value = symbol; $('ofInterval').value = msg.interval;
  // Do not leave an old snapshot displayed under new settings.
  clearOrderflowForChangedSettings('Linked venue, symbol or interval changed. Reload the snapshot.');
  $('wsStatus').textContent = 'Group settings received. Reload the snapshot to update data.';
}
function publishGroupSettings(showError = false) {
  if (!$('wsLink').checked || !$('wsGroup').value.trim()) {
    if (showError) $('wsStatus').textContent = 'Enter a group and enable linking first.';
    return;
  }
  const venue = $('ofSource').value, symbol = $('ofSymbol').value.trim().toUpperCase(), interval = $('ofInterval').value;
  if (!validVenueSymbol(venue, symbol) || !['60','180','300','900','1800','3600','7200','14400'].includes(interval)) {
    if (showError) $('wsStatus').textContent = 'Enter a valid venue, symbol and interval before sharing.';
    return;
  }
  const message = {version:1, sender:groupSender, group:$('wsGroup').value.trim(), venue, symbol, interval, nonce:Math.random()};
  try {
    if (groupChannel) groupChannel.postMessage(message);
    else localStorage.setItem('astrotrade-group-event', JSON.stringify(message));
    if (showError) $('wsStatus').textContent = 'Settings shared with linked windows in this group.';
  } catch(e) { $('wsStatus').textContent = 'Could not share settings between windows.'; }
}
async function initWorkspace() {
  try {
    if (typeof BroadcastChannel !== 'undefined') {
      groupChannel = new BroadcastChannel('astrotrade-workspace-groups-v1');
      groupChannel.onmessage = e => receiveGroupSettings(e.data);
    }
  } catch (_) { groupChannel = null; }
  if (!groupChannel) window.addEventListener('storage', e => { if (e.key === 'astrotrade-group-event' && e.newValue) { try { receiveGroupSettings(JSON.parse(e.newValue)); } catch (_) {} } });
  $('wsShare').addEventListener('click', () => publishGroupSettings(true));
  $('ofSource').addEventListener('change', () => {
    if ($('ofSource').value === 'coinbase' && $('ofSymbol').value === 'BTCUSDT') $('ofSymbol').value = 'BTC-USD';
    else if ($('ofSource').value === 'binance' && $('ofSymbol').value === 'BTC-USD') $('ofSymbol').value = 'BTCUSDT';
    clearOrderflowForChangedSettings('Venue changed. Reload the snapshot.');
    publishGroupSettings();
  });
  for (const id of ['ofSymbol','ofInterval']) $(id).addEventListener('change', () => {
    clearOrderflowForChangedSettings('Settings changed. Reload the snapshot.');
    publishGroupSettings();
  });
  for (const id of ['ofStep','ofMin','ofMax','ofSide','ofStart','ofEnd','ofRatio','ofStack','ofMarker','ofSessionHour','ofTpoMinutes','ofBarType','ofThreshold']) $(id).addEventListener('change', () => {
    $('ofInterval').disabled = $('ofBarType').value !== 'time';
    clearOrderflowForChangedSettings('Filters changed. Reload the snapshot.');
  });
  for (const tab of document.querySelectorAll('#workspaceTabs .tab')) {
    tab.draggable = true;
    tab.addEventListener('dragstart', e => e.dataTransfer.setData('text/plain', tab.id));
    tab.addEventListener('dragover', e => e.preventDefault());
    tab.addEventListener('drop', e => {
      e.preventDefault(); const dragged = $(e.dataTransfer.getData('text/plain'));
      if (dragged && dragged.parentNode === $('workspaceTabs') && dragged !== tab) {
        $('workspaceTabs').insertBefore(dragged, e.clientX < tab.getBoundingClientRect().left + tab.offsetWidth / 2 ? tab : tab.nextSibling);
      }
    });
  }
  $('wsLeft').onclick = () => { const t = $(WS_TABS[currentWorkspaceTab()]); if (t.previousElementSibling) t.parentNode.insertBefore(t,t.previousElementSibling); };
  $('wsRight').onclick = () => { const t = $(WS_TABS[currentWorkspaceTab()]); if (t.nextElementSibling) t.parentNode.insertBefore(t.nextElementSibling,t); };
  $('wsSave').onclick = async () => { try { await saveWorkspace(workspaceId, captureWorkspace()); await refreshWorkspaceList(); $('wsStatus').textContent = 'Workspace saved. Snapshots and CSV files are not saved.'; } catch(e) { $('wsStatus').textContent = e.message; } };
  $('wsNew').onclick = async () => {
    const bridge = desktopBridge(), popup = bridge ? null : window.open('about:blank', '_blank', 'width=1200,height=850');
    if (!bridge && !popup) { $('wsStatus').textContent = 'Window blocked; allow pop-ups for AstroTrade.'; return; }
    try { const id = workspaceNewId(); const state = captureWorkspace(); state.name = state.name + ' copy'; if (state.name.length > 80) state.name = state.name.slice(0,80); await saveWorkspace(id,state); await openWorkspaceWindow(id,popup); await refreshWorkspaceList(); $('wsStatus').textContent = 'Opened a copy. Drag the new window to another monitor if desired.'; }
    catch(e) { if (popup) popup.close(); $('wsStatus').textContent = e.message; }
  };
  $('wsOpen').onclick = async () => { try { if (!$('wsSaved').value) throw new Error('Choose a saved workspace.'); await openWorkspaceWindow($('wsSaved').value); } catch(e) { $('wsStatus').textContent = e.message; } };
  $('wsDelete').onclick = async () => { try { const id = $('wsSaved').value; if (!id) throw new Error('Choose a saved workspace.'); if (id === workspaceId) throw new Error('Cannot delete the workspace open in this window.'); if (!confirm('Delete the selected saved workspace?')) return; await workspaceRequest(`/api/workspaces/${encodeURIComponent(id)}`, {method:'DELETE'}); await refreshWorkspaceList(); $('wsStatus').textContent = 'Saved workspace deleted.'; } catch(e) { $('wsStatus').textContent = e.message; } };
  try {
    const response = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`);
    if (response.ok) applyWorkspace(await response.json());
    else if (response.status !== 404) throw new Error('Could not load saved workspace.');
    else if (workspaceId !== 'main') $('wsStatus').textContent = 'Saved workspace not found; showing defaults.';
    await refreshWorkspaceList();
  } catch(e) { $('wsStatus').textContent = e.message; }
  workspaceReady = true;
}

// Alpha Vantage daily research data is intentionally separate from order flow.
let EQUITY_DATA = null;
let equityRequest = 0;
function drawEquityChart() {
  const canvas = $('equityChart');
  setupCanvas(canvas);
  const ctx = canvas.getContext('2d'), rect = canvas.getBoundingClientRect(), W = rect.width, H = rect.height;
  if (!EQUITY_DATA || !EQUITY_DATA.bars.length || W < 80 || H < 60) return;
  const bars = EQUITY_DATA.bars, values = bars.map(b => b.close);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi === lo) { lo -= 1; hi += 1; }
  const x = i => 55 + (W - 70) * i / Math.max(1, bars.length - 1);
  const y = v => 12 + (H - 36) * (hi - v) / (hi - lo);
  ctx.strokeStyle = '#58a6ff'; ctx.lineWidth = 2; ctx.beginPath();
  values.forEach((v,i) => i === 0 ? ctx.moveTo(x(i),y(v)) : ctx.lineTo(x(i),y(v))); ctx.stroke();
  ctx.fillStyle = '#8b949e'; ctx.font = '11px sans-serif';
  ctx.fillText(ofNum(hi), 2, 16); ctx.fillText(ofNum(lo), 2, H - 24);
  ctx.fillText(bars[0].date, 55, H - 4);
  ctx.textAlign = 'right'; ctx.fillText(bars[bars.length-1].date, W - 10, H - 4); ctx.textAlign = 'left';
}
async function loadEquity() {
  const requestId = ++equityRequest;
  EQUITY_DATA = null; setupCanvas($('equityChart'));
  $('equityStatus').textContent = 'Loading daily bars…'; $('equityTable').textContent = 'No daily bars loaded.';
  try {
    const params = new URLSearchParams({symbol:$('equitySymbol').value});
    const response = await fetch(`/api/market/alpha-daily?${params}`);
    const data = await response.json();
    if (requestId !== equityRequest) return;
    if (!response.ok) throw new Error(data.error || 'Daily data request failed.');
    EQUITY_DATA = data;
    $('equityStatus').textContent = `${data.source} · ${data.symbol} · ${data.bars.length} bars · ${data.notice}`;
    $('equityTable').innerHTML = orderflowTable(['Date','Open','High','Low','Close','Volume'], data.bars.slice().reverse().map(b => [b.date,ofNum(b.open),ofNum(b.high),ofNum(b.low),ofNum(b.close),ofNum(b.volume)]));
    drawEquityChart();
  } catch(e) { if (requestId === equityRequest) $('equityStatus').textContent = `Could not load: ${e.message}`; }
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

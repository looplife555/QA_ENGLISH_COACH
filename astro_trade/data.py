"""Price data for AstroTrade.

Two sources:
- load_csv(): real OHLCV-style data from a user-supplied CSV file
  (columns: date, close - header optional).
- synthetic_series(): deterministic, seeded price series so the whole
  lab runs offline without a crypto exchange API.
"""
from __future__ import annotations

import csv
import math
import random
from datetime import datetime, timedelta

# Ready-made demo datasets (all synthetic, seeded for reproducibility).
DATASETS: dict[str, dict] = {
    "btc": {
        "name": "BTC (synthetic, 4y)",
        "start": datetime(2022, 11, 28),
        "days": 1460,
        "start_price": 16000,
        "vol": 0.55,
        "seed": 7,
    },
    "eth": {
        "name": "ETH (synthetic, 4y)",
        "start": datetime(2022, 11, 28),
        "days": 1460,
        "start_price": 1100,
        "vol": 0.70,
        "seed": 21,
    },
}


def synthetic_series(
    start: datetime = datetime(2022, 11, 28),
    days: int = 1460,
    start_price: float = 16000.0,
    vol: float = 0.55,
    seed: int = 7,
) -> list[dict]:
    """Geometric-Brownian-motion price path with slow regime cycles,
    so it resembles a volatile crypto asset (deterministic via seed)."""
    rng = random.Random(seed)
    # Slow trend cycles (bull / bear / sideways regimes) + noise.
    cycle_freq = 0.0021
    points: list[dict] = []
    price = start_price
    for i in range(days):
        trend = 0.00035 * math.sin(i * 0.011) + 0.0002 * math.cos(i * cycle_freq * 20)
        shock = rng.gauss(0.0, vol / math.sqrt(365.0))
        price *= math.exp(trend + shock)
        points.append({"date": start + timedelta(days=i), "close": round(price, 2)})
    return points


# Supported bar timeframes for multi-timeframe backtests.
# Hours lists are used for synthetic_series_tf to know bar positions.
TIMEFRAMES = {
    "5m":  {"label": "5-minute",  "minutes": list(range(0, 1440, 5))},
    "15m": {"label": "15-minute", "minutes": list(range(0, 1440, 15))},
    "30m": {"label": "30-minute", "minutes": list(range(0, 1440, 30))},
    "1h":  {"label": "Hourly",    "hours": list(range(24))},
    "4h":  {"label": "4-hour",    "hours": [0, 4, 8, 12, 16, 20]},
    "1d":  {"label": "Daily",     "hours": [0]},
}


def synthetic_series_tf(
    timeframe: str = "1d",
    start: datetime = datetime(2025, 11, 28),
    days: int = 365,
    start_price: float = 90_000.0,
    vol_annual: float = 0.55,
    seed: int = 11,
) -> list[dict]:
    """Seeded synthetic BTC/USD price series at any supported timeframe.

    Higher timeframes use the same day-level regime cycles as the daily
    generator, with per-bar volatility scaled by the bar length and a mild
    intraday volatility pattern (busier trading hours). Deterministic via
    seed, so backtests are reproducible.
    """
    if timeframe not in TIMEFRAMES:
        raise KeyError(f"Unknown timeframe {timeframe!r}. Available: {list(TIMEFRAMES)}")
    cfg = TIMEFRAMES[timeframe]
    # Build a flat list of bar offsets in minutes from midnight.
    if "minutes" in cfg:
        bar_offsets_min = cfg["minutes"]
    else:
        bar_offsets_min = [h * 60 for h in cfg["hours"]]
    bars_per_day = len(bar_offsets_min)
    bars_per_year = bars_per_day * 365
    per_bar_vol = vol_annual / math.sqrt(bars_per_year)
    rng = random.Random(seed)

    price = start_price
    points: list[dict] = []
    for i in range(days):
        # Day-level regime drift (same cycle structure as the daily series).
        day_drift = 0.00035 * math.sin(i * 0.011) + 0.0002 * math.cos(i * 0.0021 * 20)
        day0 = start + timedelta(days=i)
        for m in bar_offsets_min:
            # Mild intraday volatility pattern, peaking mid-afternoon UTC.
            vol_mult = 1.0 + 0.3 * math.sin(2.0 * math.pi * (m / 60.0 - 8) / 24.0)
            shock = rng.gauss(0.0, per_bar_vol * vol_mult)
            price *= math.exp(day_drift / bars_per_day + shock)
            points.append({"date": day0 + timedelta(minutes=m), "close": round(price, 2)})
    return points


def load_csv(path: str) -> list[dict]:
    """Load a CSV with date,close columns. Raises ValueError on bad input."""
    rows: list[dict] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError("CSV is empty")
        fields = [f.strip().lower() for f in reader.fieldnames]
        if "date" not in fields or "close" not in fields:
            raise ValueError("CSV must contain 'date' and 'close' columns")
        di, ci = fields.index("date"), fields.index("close")
        for row in reader:
            raw_date, raw_close = row[reader.fieldnames[di]], row[reader.fieldnames[ci]]
            try:
                d = datetime.fromisoformat(raw_date.strip())
                price = float(raw_close.strip())
            except (ValueError, AttributeError) as exc:
                raise ValueError(f"Bad row: {raw_date!r}, {raw_close!r}") from exc
            rows.append({"date": d, "close": price})
    rows.sort(key=lambda r: r["date"])
    if not rows:
        raise ValueError("CSV contained no data rows")
    return rows


def get_dataset(key: str) -> list[dict]:
    """Resolve a named dataset into price points.

    Supports the demo datasets plus live Binance sources (btc_live,
    eth_live) - see astro_trade.live. Live fetches degrade to the
    seeded synthetic series if the network is unavailable.
    """
    if key in DATASETS:
        cfg = DATASETS[key]
        return synthetic_series(cfg["start"], cfg["days"], cfg["start_price"], cfg["vol"], cfg["seed"])
    # Live Binance sources (imported lazily to avoid a circular import).
    if key in ("btc_live", "eth_live"):
        from .live import fetch_live_series
        symbol = "BTCUSDT" if key == "btc_live" else "ETHUSDT"
        return fetch_live_series(symbol=symbol, tf="1d", days=365)
    raise KeyError(f"Unknown dataset {key!r}. Available: {list(DATASETS)} + ['btc_live', 'eth_live']")

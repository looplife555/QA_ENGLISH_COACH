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
from datetime import datetime, timedelta, timezone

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
    so it resembles a volatile crypto asset (deterministic via seed).

    Each bar includes OHLCV fields plus a VWAP (volume-weighted average
    price) computed from typical price = (H+L+C)/3 and synthetic volume.
    """
    rng = random.Random(seed)
    cycle_freq = 0.0021
    points: list[dict] = []
    price = start_price
    for i in range(days):
        trend = 0.00035 * math.sin(i * 0.011) + 0.0002 * math.cos(i * cycle_freq * 20)
        shock = rng.gauss(0.0, vol / math.sqrt(365.0))
        price *= math.exp(trend + shock)
        close = round(price, 2)
        # Synthetic OHLC: intraday range proportional to volatility.
        intraday_range = close * (vol / math.sqrt(365.0)) * rng.uniform(0.5, 1.5)
        high = round(close + intraday_range * rng.uniform(0.3, 0.7), 2)
        low = round(close - intraday_range * rng.uniform(0.3, 0.7), 2)
        open_price = round(close - intraday_range * rng.uniform(-0.5, 0.5), 2)
        # Synthetic volume: log-normal, higher on big moves.
        vol_scale = 1.0 + abs(shock) * 50.0
        volume = round(max(1.0, rng.lognormvariate(12.0, 0.5)) * vol_scale, 2)
        typical = (high + low + close) / 3.0
        vwap = typical  # for a single bar, VWAP ≈ typical price
        points.append({
            "date": start + timedelta(days=i),
            "open": round(open_price, 2),
            "high": round(high, 2),
            "low": round(low, 2),
            "close": close,
            "volume": volume,
            "vwap": round(vwap, 2),
        })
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
        day_drift = 0.00035 * math.sin(i * 0.011) + 0.0002 * math.cos(i * 0.0021 * 20)
        day0 = start + timedelta(days=i)
        for m in bar_offsets_min:
            vol_mult = 1.0 + 0.3 * math.sin(2.0 * math.pi * (m / 60.0 - 8) / 24.0)
            shock = rng.gauss(0.0, per_bar_vol * vol_mult)
            price *= math.exp(day_drift / bars_per_day + shock)
            close = round(price, 2)
            # Synthetic OHLC for each bar.
            intraday_range = close * per_bar_vol * vol_mult * rng.uniform(0.3, 1.0)
            high = round(close + intraday_range * rng.uniform(0.2, 0.5), 2)
            low = round(close - intraday_range * rng.uniform(0.2, 0.5), 2)
            open_price = round(close - intraday_range * rng.uniform(-0.4, 0.4), 2)
            volume = round(max(1.0, rng.lognormvariate(10.0, 0.6)), 2)
            typical = (high + low + close) / 3.0
            vwap = typical
            points.append({
                "date": day0 + timedelta(minutes=m),
                "open": round(open_price, 2),
                "high": round(high, 2),
                "low": round(low, 2),
                "close": close,
                "volume": volume,
                "vwap": round(vwap, 2),
            })
    return points


def load_csv(path: str) -> list[dict]:
    """Load a CSV with date,close columns. Raises ValueError on bad input.

    Supports optional OHLC and volume columns (high, low, open, volume).
    When volume is present, VWAP is computed from typical price; when
    not, VWAP falls back to close.
    """
    rows: list[dict] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError("CSV is empty")
        fields = [f.strip().lower() for f in reader.fieldnames]
        if "date" not in fields or "close" not in fields:
            raise ValueError("CSV must contain 'date' and 'close' columns")
        di = fields.index("date")
        ci = fields.index("close")
        hi = fields.index("high") if "high" in fields else None
        li = fields.index("low") if "low" in fields else None
        oi = fields.index("open") if "open" in fields else None
        vi = fields.index("volume") if "volume" in fields else None
        for row in reader:
            raw_date = row[reader.fieldnames[di]]
            raw_close = row[reader.fieldnames[ci]]
            try:
                d = datetime.fromisoformat(raw_date.strip())
                close = float(raw_close.strip())
            except (ValueError, AttributeError) as exc:
                raise ValueError(f"Bad row: {raw_date!r}, {raw_close!r}") from exc
            try:
                high = float(row[reader.fieldnames[hi]].strip()) if hi is not None else close
                low = float(row[reader.fieldnames[li]].strip()) if li is not None else close
                open_price = float(row[reader.fieldnames[oi]].strip()) if oi is not None else close
                volume = float(row[reader.fieldnames[vi]].strip()) if vi is not None else 0.0
            except (ValueError, AttributeError, KeyError) as exc:
                raise ValueError("Invalid OHLCV values") from exc
            if not all(math.isfinite(v) for v in (open_price, high, low, close, volume)) or min(open_price, high, low, close) <= 0 or volume < 0:
                raise ValueError("Prices must be finite and positive and volume non-negative")
            if low > min(open_price, close) or high < max(open_price, close) or low > high:
                raise ValueError("OHLC values are inconsistent")
            d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
            typical = (high + low + close) / 3.0
            vwap = typical
            rows.append({
                "date": d,
                "open": round(open_price, 2),
                "high": round(high, 2),
                "low": round(low, 2),
                "close": round(close, 2),
                "volume": round(volume, 2),
                "vwap": round(vwap, 2),
            })
    rows.sort(key=lambda r: r["date"])
    if not rows:
        raise ValueError("CSV contained no data rows")
    return rows


def get_dataset(key: str) -> list[dict]:
    """Resolve a named dataset into price points.

    Supports the demo datasets plus live Binance sources (btc_live,
    eth_live) - see astro_trade.live. Returns an empty list when live feeds fail.
    """
    if key in DATASETS:
        cfg = DATASETS[key]
        return synthetic_series(cfg["start"], cfg["days"], cfg["start_price"], cfg["vol"], cfg["seed"])
    # Live Binance sources (imported lazily to avoid a circular import).
    if key in ("btc_live", "eth_live"):
        from .live import fetch_live_series
        return fetch_live_series(key, tf="1d", days=365, allow_synthetic=False)
    raise KeyError(f"Unknown dataset {key!r}. Available: {list(DATASETS)} + ['btc_live', 'eth_live']")

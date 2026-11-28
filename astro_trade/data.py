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
    """Resolve a named demo dataset into price points."""
    if key not in DATASETS:
        raise KeyError(f"Unknown dataset {key!r}. Available: {list(DATASETS)}")
    cfg = DATASETS[key]
    return synthetic_series(cfg["start"], cfg["days"], cfg["start_price"], cfg["vol"], cfg["seed"])

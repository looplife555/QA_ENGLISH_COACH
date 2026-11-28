"""Live data sources for AstroTrade - no API keys, no files.

Two free, public, no-key sources:

- **Binance public market data** (`data-api.binance.vision`) for real
  BTC/USDT OHLCV klines at 1d / 4h / 1h intervals. Requires no account
  or API key for market data endpoints.

- **Nitya Panchangam** (`nityapanchangam.com`) for the daily Hindu
  Panchang - tithi, nakshatra, yoga, karana, sunrise/sunset, muhurta
  (rahu kalam, yamagandam, etc.) and the Sun/Moon longitudes for any
  date and city. Free, no signup, CC-BY (attribution required).

Both use only the standard library (urllib). Every fetch degrades
gracefully: if the network is unavailable or the API errors, the price
fetcher falls back to the seeded synthetic series and the panchang
fetcher returns None, so the app never hard-fails.

Note: this sandbox's outbound network is restricted to GitHub/PyPI, so
live fetching is exercised via the API format samples; on a normal
machine the requests go straight through.
"""
from __future__ import annotations

import json
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

from .data import TIMEFRAMES, synthetic_series_tf

# Free public endpoints (no API key required).
BINANCE_BASE = "https://data-api.binance.vision"
PANCHANG_BASE = "https://nityapanchangam.com/api/panchangam.php"

# Maps AstroTrade timeframe keys to Binance kline intervals.
BINANCE_INTERVALS = {"1d": "1d", "4h": "4h", "1h": "1h"}


def _get_json(url: str, timeout: float = 10.0):
    """GET a URL and parse JSON. Returns None on any network/parse error."""
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "AstroTrade/1.0 (+educational)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        return None


def fetch_binance_klines(symbol: str = "BTCUSDT", tf: str = "1d",
                        days: int = 365) -> list[dict] | None:
    """Fetch real OHLCV klines from Binance public market data.

    Returns a list of {"date": datetime, "close": float} points sorted
    ascending, or None if the fetch fails (caller should fall back).
    """
    if tf not in BINANCE_INTERVALS:
        return None
    interval = BINANCE_INTERVALS[tf]
    limit = min(days * len(TIMEFRAMES[tf]["hours"]), 1000)  # Binance caps at 1000
    if limit < 2:
        limit = 2
    url = f"{BINANCE_BASE}/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, list):
        return None

    points: list[dict] = []
    for k in raw:
        # [openTime, open, high, low, close, volume, closeTime, ...]
        open_ms, close = k[0], k[4]
        try:
            date = datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)
            price = float(close)
        except (ValueError, IndexError, TypeError):
            continue
        if price > 0:
            points.append({"date": date, "close": price})
    points.sort(key=lambda p: p["date"])
    return points or None


def fetch_live_series(symbol: str = "BTCUSDT", tf: str = "1d",
                      days: int = 365, seed: int = 11) -> list[dict]:
    """Fetch real BTC/USDT prices, falling back to synthetic on failure.

    Returns the live price points when the Binance fetch succeeds, or
    the seeded synthetic series when it does not, so backtests always
    have data.
    """
    live = fetch_binance_klines(symbol=symbol, tf=tf, days=days)
    if live is None:
        return synthetic_series_tf(tf, days=days, seed=seed)
    return live


def fetch_panchang(date: datetime | str | None = None,
                   city: str = "mumbai") -> dict | None:
    """Fetch the daily Panchang from Nitya Panchangam (free, no key).

    Returns the raw JSON dict with tithi, nakshatra, yoga, karana, sun,
    muhurta, sun_longitude, moon_longitude, or None on failure.

    `date` may be a datetime, an ISO date string, or None (today).
    `city` is a predefined city slug (mumbai, delhi, hyderabad, ...).
    """
    if date is None:
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    elif isinstance(date, str):
        date_str = date
    elif isinstance(date, datetime):
        date_str = date.astimezone(timezone.utc).strftime("%Y-%m-%d")
    else:
        return None
    url = f"{PANCHANG_BASE}?date={date_str}&city={city}"
    data = _get_json(url)
    if not isinstance(data, dict):
        return None
    return data


def panchang_summary(data: dict) -> dict:
    """Flatten a Nitya Panchangam response into a compact summary dict
    for display / strategy annotations."""
    if not data:
        return {}
    return {
        "date": data.get("date"),
        "city": data.get("city"),
        "tithi": (data.get("tithi") or {}).get("name"),
        "nakshatra": (data.get("nakshatra") or {}).get("name"),
        "nakshatra_pada": (data.get("nakshatra") or {}).get("pada"),
        "yoga": (data.get("yoga") or {}).get("name"),
        "karana": (data.get("karana") or {}).get("name"),
        "vara": (data.get("vara") or {}).get("name"),
        "sunrise": (data.get("sun") or {}).get("sunrise"),
        "sunset": (data.get("sun") or {}).get("sunset"),
        "rahu_kalam": (data.get("muhurta") or {}).get("rahu_kalam"),
        "yamagandam": (data.get("muhurta") or {}).get("yamagandam"),
        "abhijit_muhurtam": (data.get("muhurta") or {}).get("abhijit_muhurtam"),
        "sun_longitude": data.get("sun_longitude"),
        "moon_longitude": data.get("moon_longitude"),
        "ayanamsa": data.get("ayanamsa_value"),
        "source": "Nitya Panchangam (CC-BY)",
    }


def live_dataset_choices() -> list[dict]:
    """Dataset choices that fetch live data from Binance (with the
    synthetic fallback). Used by the dashboard's dataset selector."""
    return [
        {"id": "btc_live", "name": "BTC/USDT live (Binance, no key)"},
        {"id": "eth_live", "name": "ETH/USDT live (Binance, no key)"},
    ]

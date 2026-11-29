"""Live data sources for AstroTrade - no API keys, no files.

Multiple free, public, no-key sources for real market data:

- **Binance public market data** (`data-api.binance.vision`) - real
  OHLCV klines for BTC, ETH, SOL, BNB, XRP, ADA, DOGE and more at
  1d / 4h / 1h intervals. No account or API key for market data.

- **CoinGecko** (`api.coingecko.com`) - free market chart data for 300+
  coins. No key required for basic endpoints (rate-limited to ~30/min
  unauthenticated). Used as a fallback when Binance is unreachable.

- **OKX public market data** (`www.okx.com/api/v5`) - real OHLCV klines
  for major pairs. No key required for public market data endpoints.
  Third fallback source.

- **Nitya Panchangam** (`nityapanchangam.com`) for the daily Hindu
  Panchang - tithi, nakshatra, yoga, karana, sunrise/sunset, muhurta
  (rahu kalam, yamagandam, etc.) and the Sun/Moon longitudes for any
  date and city. Free, no signup, CC-BY (attribution required).

All price fetchers try the sources in order (Binance → CoinGecko →
OKX → synthetic) and degrade gracefully: if every network source is
unavailable, the seeded synthetic series is returned so the app never
hard-fails.

Note: some sandboxes restrict outbound network access. On a normal
machine with internet access the live fetches go straight through.
"""
from __future__ import annotations

import json
import math
import random
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

from .data import TIMEFRAMES, synthetic_series_tf

# ---------------------------------------------------------------------------
# Endpoints (free, public, no API key)
# ---------------------------------------------------------------------------
BINANCE_BASE = "https://data-api.binance.vision"
COINGECKO_BASE = "https://api.coingecko.com/api/v3"
OKX_BASE = "https://www.okx.com/api/v5"
PANCHANG_BASE = "https://nityapanchangam.com/api/panchangam.php"

# Maps AstroTrade timeframe keys to Binance kline intervals.
BINANCE_INTERVALS = {"1d": "1d", "4h": "4h", "1h": "1h"}

# Maps AstroTrade timeframe keys to OKX bar parameters.
OKX_BARS = {"1d": "1D", "4h": "4H", "1h": "1H"}

# Maps AstroTrade timeframe keys to CoinGecko days parameter.
COINGECKO_DAYS = {"1d": 1, "4h": 7, "1h": 30}

# ---------------------------------------------------------------------------
# Live coin registry
# ---------------------------------------------------------------------------
# Each entry: dataset_id -> {symbol, name, coingecko_id, default_price}
# symbol is the Binance/OKX trading pair (e.g. "BTCUSDT", "BTC-USDT").
# coingecko_id is the CoinGecko coin slug (e.g. "bitcoin").
LIVE_COINS: dict[str, dict] = {
    "btc_live": {
        "symbol": "BTCUSDT", "okx_symbol": "BTC-USDT", "name": "BTC/USDT",
        "coingecko_id": "bitcoin", "default_price": 90_000.0,
    },
    "eth_live": {
        "symbol": "ETHUSDT", "okx_symbol": "ETH-USDT", "name": "ETH/USDT",
        "coingecko_id": "ethereum", "default_price": 3_000.0,
    },
    "sol_live": {
        "symbol": "SOLUSDT", "okx_symbol": "SOL-USDT", "name": "SOL/USDT",
        "coingecko_id": "solana", "default_price": 180.0,
    },
    "bnb_live": {
        "symbol": "BNBUSDT", "okx_symbol": "BNB-USDT", "name": "BNB/USDT",
        "coingecko_id": "binancecoin", "default_price": 600.0,
    },
    "xrp_live": {
        "symbol": "XRPUSDT", "okx_symbol": "XRP-USDT", "name": "XRP/USDT",
        "coingecko_id": "ripple", "default_price": 0.60,
    },
    "ada_live": {
        "symbol": "ADAUSDT", "okx_symbol": "ADA-USDT", "name": "ADA/USDT",
        "coingecko_id": "cardano", "default_price": 0.50,
    },
    "doge_live": {
        "symbol": "DOGEUSDT", "okx_symbol": "DOGE-USDT", "name": "DOGE/USDT",
        "coingecko_id": "dogecoin", "default_price": 0.15,
    },
    "avax_live": {
        "symbol": "AVAXUSDT", "okx_symbol": "AVAX-USDT", "name": "AVAX/USDT",
        "coingecko_id": "avalanche-2", "default_price": 35.0,
    },
    "dot_live": {
        "symbol": "DOTUSDT", "okx_symbol": "DOT-USDT", "name": "DOT/USDT",
        "coingecko_id": "polkadot", "default_price": 7.0,
    },
    "link_live": {
        "symbol": "LINKUSDT", "okx_symbol": "LINK-USDT", "name": "LINK/USDT",
        "coingecko_id": "chainlink", "default_price": 14.0,
    },
    "matic_live": {
        "symbol": "MATICUSDT", "okx_symbol": "MATIC-USDT", "name": "MATIC/USDT",
        "coingecko_id": "matic-network", "default_price": 0.70,
    },
    "ltc_live": {
        "symbol": "LTCUSDT", "okx_symbol": "LTC-USDT", "name": "LTC/USDT",
        "coingecko_id": "litecoin", "default_price": 80.0,
    },
}


# ---------------------------------------------------------------------------
# HTTP helper
# ---------------------------------------------------------------------------
def _get_json(url: str, timeout: float = 10.0):
    """GET a URL and parse JSON. Returns None on any network/parse error."""
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "AstroTrade/1.0 (+educational)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError,
            TimeoutError):
        return None


def _get_text(url: str, timeout: float = 10.0):
    """GET a URL and return raw text. Returns None on any network error."""
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "AstroTrade/1.0 (+educational)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except (urllib.error.URLError, OSError, TimeoutError):
        return None


# ---------------------------------------------------------------------------
# Source 1: Binance
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# Source 2: CoinGecko
# ---------------------------------------------------------------------------
def fetch_coingecko_klines(coin_id: str = "bitcoin", tf: str = "1d",
                           days: int = 365) -> list[dict] | None:
    """Fetch price history from CoinGecko's free market-chart endpoint.

    CoinGecko returns [timestamp_ms, price] pairs. For 1d we use the
    daily endpoint (days=1 gives ~1 year of hourly-ish data when
    adapted). For 4h and 1h we use the granular endpoint with days
    mapping. Returns sorted points or None on failure.
    """
    if coin_id not in _COINGECKO_CACHE:
        return None
    if tf == "1d":
        cg_days = min(max(days, 30), 365)
        url = (f"{COINGECKO_BASE}/coins/{coin_id}/market_chart"
               f"?vs_currency=usd&days={cg_days}")
    else:
        # CoinGecko granular endpoint: /coins/{id}/market_chart/range
        # with from/to timestamps in seconds.
        cg_days = COINGECKO_DAYS.get(tf, 30)
        to_s = int(datetime.now(timezone.utc).timestamp())
        from_s = to_s - cg_days * 86400
        url = (f"{COINGECKO_BASE}/coins/{coin_id}/market_chart/range"
               f"?vs_currency=usd&from={from_s}&to={to_s}")

    raw = _get_json(url)
    if not raw or not isinstance(raw, dict):
        return None
    prices = raw.get("prices")
    if not prices or not isinstance(prices, list):
        return None

    points: list[dict] = []
    for entry in prices:
        ts_ms, price = entry[0], entry[1]
        try:
            date = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            price = float(price)
        except (ValueError, IndexError, TypeError):
            continue
        if price > 0:
            points.append({"date": date, "close": price})
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Source 3: OKX
# ---------------------------------------------------------------------------
def fetch_okx_klines(okx_symbol: str = "BTC-USDT", tf: str = "1d",
                     days: int = 365) -> list[dict] | None:
    """Fetch real OHLCV klines from OKX public market data.

    OKX returns {"code":"0","data":[{ts,o,h,l,c,vol,...}]} where ts is
    in milliseconds. Returns sorted points or None on failure.
    """
    if tf not in OKX_BARS:
        return None
    bar = OKX_BARS[tf]
    limit = min(days * len(TIMEFRAMES[tf]["hours"]), 300)  # OKX caps at 300
    if limit < 2:
        limit = 2
    url = (f"{OKX_BASE}/market/history-kline"
           f"?instId={okx_symbol}&bar={bar}&limit={limit}")
    raw = _get_json(url)
    if not raw or not isinstance(raw, dict):
        return None
    if raw.get("code") != "0":
        return None
    data = raw.get("data")
    if not data or not isinstance(data, list):
        return None

    points: list[dict] = []
    for k in data:
        ts, close = k[0], k[4]
        try:
            date = datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc)
            price = float(close)
        except (ValueError, IndexError, TypeError):
            continue
        if price > 0:
            points.append({"date": date, "close": price})
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Combined fetcher with fallback chain
# ---------------------------------------------------------------------------
def fetch_live_series(dataset_id: str, tf: str = "1d",
                      days: int = 365, seed: int = 11) -> list[dict]:
    """Fetch real prices for a live dataset, with multi-source fallback.

    Tries Binance → CoinGecko → OKX → synthetic in order. Returns the
    first successful result, or the seeded synthetic series if all
    network sources fail, so backtests always have data.
    """
    coin = LIVE_COINS.get(dataset_id)
    if coin is None:
        return synthetic_series_tf(tf, days=days, seed=seed)

    # 1. Binance
    live = fetch_binance_klines(symbol=coin["symbol"], tf=tf, days=days)
    if live:
        return live

    # 2. CoinGecko
    live = fetch_coingecko_klines(coin_id=coin["coingecko_id"], tf=tf, days=days)
    if live:
        return live

    # 3. OKX
    live = fetch_okx_klines(okx_symbol=coin["okx_symbol"], tf=tf, days=days)
    if live:
        return live

    # 4. Synthetic fallback
    return synthetic_series_tf(
        tf, days=days, start_price=coin["default_price"],
        vol_annual=0.70, seed=seed)


# ---------------------------------------------------------------------------
# Panchang (unchanged)
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# Dataset choices for the dashboard
# ---------------------------------------------------------------------------
def live_dataset_choices() -> list[dict]:
    """Dataset choices that fetch live data from multiple sources.

    Lists all registered live coins. Each entry's id is the dataset_id
    used in API calls; the name shows the trading pair and notes the
    source.
    """
    return [
        {"id": key, "name": f"{coin['name']} live (Binance/CG/OKX, no key)"}
        for key, coin in LIVE_COINS.items()
    ]


# ---------------------------------------------------------------------------
# Module-level cache for CoinGecko valid coin IDs (populated on first use)
# ---------------------------------------------------------------------------
_COINGECKO_CACHE: set[str] = set()


def _ensure_coingecko_cache() -> None:
    """Pre-populate the CoinGecko cache with all known coin IDs."""
    if _COINGECKO_CACHE:
        return
    for coin in LIVE_COINS.values():
        _COINGECKO_CACHE.add(coin["coingecko_id"])

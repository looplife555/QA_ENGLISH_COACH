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

- **Kraken** (`api.kraken.com/0/public/OHLC`) - real OHLCV klines for
  BTC, ETH, SOL and more. No key required for public market data.

- **Coinbase Exchange** (`api.exchange.coinbase.com/candles`) - real
  OHLCV candles for major USD pairs. No key required for public data.

- **CoinLore** (`api.coinlore.net/api/historical`) - historical price
  data for thousands of coins. Free, no signup.

- **Coinpaprika** (`api.coinpaprika.com/v1`) - OHLCV historical data
  for 25,000+ coins. Free, no key for basic endpoints.

- **Bybit V5** (`api.bybit.com/v5/market/kline`) - real OHLCV klines
  for spot pairs. No key required for public market data.

- **Nitya Panchangam** (`nityapanchangam.com`) for the daily Hindu
  Panchang - tithi, nakshatra, yoga, karana, sunrise/sunset, muhurta
  (rahu kalam, yamagandam, etc.) and the Sun/Moon longitudes for any
  date and city. Free, no signup, CC-BY (attribution required).

All price fetchers try the sources in order
(Binance → CoinGecko → OKX → Kraken → Coinbase → CoinLore →
Coinpaprika → Bybit → synthetic) and degrade gracefully: if every network source is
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



def _kline_to_bar(date: datetime, o: float, h: float, l: float,
                  c: float, v: float) -> dict:
    """Convert raw OHLCV to a bar dict with VWAP computed from typical price."""
    if v <= 0:
        v = 1.0
    typical = (h + l + c) / 3.0
    return {
        "date": date,
        "open": round(o, 2),
        "high": round(h, 2),
        "low": round(l, 2),
        "close": round(c, 2),
        "volume": round(v, 2),
        "vwap": round(typical, 2),
    }


# ---------------------------------------------------------------------------
# Endpoints (free, public, no API key)
# ---------------------------------------------------------------------------
BINANCE_BASE = "https://data-api.binance.vision"
COINGECKO_BASE = "https://api.coingecko.com/api/v3"
OKX_BASE = "https://www.okx.com/api/v5"
PANCHANG_BASE = "https://nityapanchangam.com/api/panchangam.php"

# Maps AstroTrade timeframe keys to Binance kline intervals.
BINANCE_INTERVALS = {"5m": "5m", "15m": "15m", "30m": "30m", "1h": "1h", "4h": "4h", "1d": "1d"}

# Maps AstroTrade timeframe keys to OKX bar parameters.
OKX_BARS = {"5m": "5", "15m": "15", "30m": "30", "1h": "1H", "4h": "4H", "1d": "1D"}

# Maps AstroTrade timeframe keys to CoinGecko days parameter.
COINGECKO_DAYS = {"1d": 1, "4h": 7, "1h": 30}

# Kraken public market data.
KRAKEN_BASE = "https://api.kraken.com/0/public/OHLC"

# Coinbase Exchange public candles.
COINBASE_BASE = "https://api.exchange.coinbase.com/candles"

# CoinLore historical prices.
COINLORE_BASE = "https://api.coinlore.net/api/historical"

# Coinpaprika historical OHLCV.
COINPAPRIKA_BASE = "https://api.coinpaprika.com/v1"

# Maps AstroTrade timeframe keys to Kraken OHLC interval (minutes).
KRAKEN_INTERVALS = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}

# Maps AstroTrade timeframe keys to Coinbase candle granularity (seconds).
COINBASE_GRANULARITY = {"5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}

def _bars_per_day(tf: str) -> int:
    """Return the number of bars per day for a timeframe."""
    cfg = TIMEFRAMES[tf]
    if "minutes" in cfg:
        return len(cfg["minutes"])
    return len(cfg["hours"])



# Bybit public market data.
BYBIT_BASE = "https://api.bybit.com/v5/market/kline"
BYBIT_V5_BASE = "https://api.bybit.com"
COINBASE_SPOT_BASE = "https://api.exchange.coinbase.com/spot"
KRAKEN_TICKER_BASE = "https://api.kraken.com/0/public/Ticker"

# Additional sources for better global reach (incl. India).
BINANCE_COM_BASE = "https://api.binance.com"
WAZIRX_BASE = "https://api.wazirx.com/api/v2"
BITFINEX_BASE = "https://api.bitfinex.com/v2"
MEXC_BASE = "https://api.mexc.com/api/v3"
KUCOIN_BASE = "https://api.kucoin.com/api/v1"
GATEIO_BASE = "https://api.gateio.ws/api/v4"
CRYPTOCOMPARE_BASE = "https://min-api.cryptocompare.com/data"

# Maps AstroTrade timeframe keys to Bybit kline intervals.
BYBIT_INTERVALS = {"5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "D"}

# ---------------------------------------------------------------------------
# Live coin registry
# ---------------------------------------------------------------------------
# Each entry: dataset_id -> {symbol, name, coingecko_id, default_price}
# symbol is the Binance/OKX trading pair (e.g. "BTCUSDT", "BTC-USDT").
# coingecko_id is the CoinGecko coin slug (e.g. "bitcoin").
LIVE_COINS: dict[str, dict] = {
    "btc_live": {
        "symbol": "BTCUSDT", "okx_symbol": "BTC-USDT", "name": "BTC/USDT",
        "coingecko_id": "bitcoin", "kraken": "XBTUSD", "coinbase": "BTC-USD",
        "coinlore": "1", "coinpaprika": "btc-bitcoin", "bybit": "BTCUSDT", "default_price": 90_000.0,
    },
    "eth_live": {
        "symbol": "ETHUSDT", "okx_symbol": "ETH-USDT", "name": "ETH/USDT",
        "coingecko_id": "ethereum", "kraken": "ETHUSD", "coinbase": "ETH-USD",
        "coinlore": "2", "coinpaprika": "eth-ethereum", "bybit": "ETHUSDT", "default_price": 3_000.0,
    },
    "sol_live": {
        "symbol": "SOLUSDT", "okx_symbol": "SOL-USDT", "name": "SOL/USDT",
        "coingecko_id": "solana", "kraken": "SOLUSD", "coinbase": "SOL-USD",
        "coinlore": "332", "coinpaprika": "sol-solana", "bybit": "SOLUSDT", "default_price": 180.0,
    },
    "bnb_live": {
        "symbol": "BNBUSDT", "okx_symbol": "BNB-USDT", "name": "BNB/USDT",
        "coingecko_id": "binancecoin", "kraken": "BNBUSD", "coinbase": "BNB-USD",
        "coinlore": "900", "coinpaprika": "bnb-binance-coin", "bybit": "BNBUSDT", "default_price": 600.0,
    },
    "xrp_live": {
        "symbol": "XRPUSDT", "okx_symbol": "XRP-USDT", "name": "XRP/USDT",
        "coingecko_id": "ripple", "kraken": "XRPUSD", "coinbase": "XRP-USD",
        "coinlore": "4", "coinpaprika": "xrp-xrp", "bybit": "XRPUSDT", "default_price": 0.60,
    },
    "ada_live": {
        "symbol": "ADAUSDT", "okx_symbol": "ADA-USDT", "name": "ADA/USDT",
        "coingecko_id": "cardano", "kraken": "ADAUSD", "coinbase": "ADA-USD",
        "coinlore": "80", "coinpaprika": "ada-cardano", "bybit": "ADAUSDT", "default_price": 0.50,
    },
    "doge_live": {
        "symbol": "DOGEUSDT", "okx_symbol": "DOGE-USDT", "name": "DOGE/USDT",
        "coingecko_id": "dogecoin", "kraken": "DOGEUSD", "coinbase": "DOGE-USD",
        "coinlore": "6", "coinpaprika": "doge-dogecoin", "bybit": "DOGEUSDT", "default_price": 0.15,
    },
    "avax_live": {
        "symbol": "AVAXUSDT", "okx_symbol": "AVAX-USDT", "name": "AVAX/USDT",
        "coingecko_id": "avalanche-2", "kraken": "AVAXUSD", "coinbase": "AVAX-USD",
        "coinlore": "3306", "coinpaprika": "avax-avalanche-2", "bybit": "AVAXUSDT", "default_price": 35.0,
    },
    "dot_live": {
        "symbol": "DOTUSDT", "okx_symbol": "DOT-USDT", "name": "DOT/USDT",
        "coingecko_id": "polkadot", "kraken": "DOTUSD", "coinbase": "DOT-USD",
        "coinlore": "243", "coinpaprika": "dot-polkadot", "bybit": "DOTUSDT", "default_price": 7.0,
    },
    "link_live": {
        "symbol": "LINKUSDT", "okx_symbol": "LINK-USDT", "name": "LINK/USDT",
        "coingecko_id": "chainlink", "kraken": "LINKUSD", "coinbase": "LINK-USD",
        "coinlore": "770", "coinpaprika": "link-chainlink", "bybit": "LINKUSDT", "default_price": 14.0,
    },
    "matic_live": {
        "symbol": "MATICUSDT", "okx_symbol": "MATIC-USDT", "name": "MATIC/USDT",
        "coingecko_id": "matic-network", "kraken": "MATICUSD", "coinbase": "MATIC-USD",
        "coinlore": "3313", "coinpaprika": "matic-polygon", "bybit": "MATICUSDT", "default_price": 0.70,
    },
    "ltc_live": {
        "symbol": "LTCUSDT", "okx_symbol": "LTC-USDT", "name": "LTC/USDT",
        "coingecko_id": "litecoin", "kraken": "LTCUSD", "coinbase": "LTC-USD",
        "coinlore": "5", "coinpaprika": "ltc-litecoin", "bybit": "LTCUSDT", "default_price": 80.0,
    },
    "shib_live": {
        "symbol": "SHIBUSDT", "okx_symbol": "SHIB-USDT", "name": "SHIB/USDT",
        "coingecko_id": "shiba-inu", "kraken": "SHIBUSD", "coinbase": "SHIB-USD",
        "coinlore": "4479", "coinpaprika": "shiba-inu", "bybit": "SHIBUSDT", "default_price": 0.000025,
    },
    "uni_live": {
        "symbol": "UNIUSDT", "okx_symbol": "UNI-USDT", "name": "UNI/USDT",
        "coingecko_id": "uniswap", "kraken": "UNIUSD", "coinbase": "UNI-USD",
        "coinlore": "10258", "coinpaprika": "uniswap", "bybit": "UNIUSDT", "default_price": 9.0,
    },
    "atom_live": {
        "symbol": "ATOMUSDT", "okx_symbol": "ATOM-USDT", "name": "ATOM/USDT",
        "coingecko_id": "cosmos", "kraken": "ATOMUSD", "coinbase": "ATOM-USD",
        "coinlore": "4795", "coinpaprika": "cosmos", "bybit": "ATOMUSDT", "default_price": 8.0,
    },
    "algo_live": {
        "symbol": "ALGOUSDT", "okx_symbol": "ALGO-USDT", "name": "ALGO/USDT",
        "coingecko_id": "algorand", "kraken": "ALGOUSD", "coinbase": "ALGO-USD",
        "coinlore": "11619", "coinpaprika": "algorand", "bybit": "ALGOUSDT", "default_price": 0.18,
    },
    "xlm_live": {
        "symbol": "XLMUSDT", "okx_symbol": "XLM-USDT", "name": "XLM/USDT",
        "coingecko_id": "stellar", "kraken": "XLMUSD", "coinbase": "XLM-USD",
        "coinlore": "1125", "coinpaprika": "stellar", "bybit": "XLMUSDT", "default_price": 0.10,
    },
    "icp_live": {
        "symbol": "ICPUSDT", "okx_symbol": "ICP-USDT", "name": "ICP/USDT",
        "coingecko_id": "internet-computer", "kraken": "ICPUSD", "coinbase": "ICP-USD",
        "coinlore": "5726", "coinpaprika": "internet-computer", "bybit": "ICPUSDT", "default_price": 10.0,
    },
    "ftm_live": {
        "symbol": "FTMUSDT", "okx_symbol": "FTM-USDT", "name": "FTM/USDT",
        "coingecko_id": "fantom", "kraken": "FTMUSD", "coinbase": "FTM-USD",
        "coinlore": "3381", "coinpaprika": "fantom", "bybit": "FTMUSDT", "default_price": 0.70,
    },
    "arb_live": {
        "symbol": "ARBUSDT", "okx_symbol": "ARB-USDT", "name": "ARB/USDT",
        "coingecko_id": "arbitrum", "kraken": "ARBUSD", "coinbase": "ARB-USD",
        "coinlore": "16507", "coinpaprika": "arbitrum", "bybit": "ARBUSDT", "default_price": 1.10,
    },
    "op_live": {
        "symbol": "OPUSDT", "okx_symbol": "OP-USDT", "name": "OP/USDT",
        "coingecko_id": "optimism", "kraken": "OPUSD", "coinbase": "OP-USD",
        "coinlore": "16508", "coinpaprika": "optimism", "bybit": "OPUSDT", "default_price": 1.80,
    },
    "pepe_live": {
        "symbol": "PEPEUSDT", "okx_symbol": "PEPE-USDT", "name": "PEPE/USDT",
        "coingecko_id": "pepe", "kraken": "PEPEUSD", "coinbase": "PEPE-USD",
        "coinlore": "24700", "coinpaprika": "pepe", "bybit": "PEPEUSDT", "default_price": 0.000001,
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
    limit = min(days * _bars_per_day(tf), 1000)  # Binance caps at 1000
    if limit < 2:
        limit = 2
    url = f"{BINANCE_BASE}/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, list):
        return None

    points: list[dict] = []
    for k in raw:
        # [openTime, open, high, low, close, volume, closeTime, ...]
        open_ms, o, h, l, c, v = k[0], k[1], k[2], k[3], k[4], k[5]
        try:
            date = datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)
            o, h, l, c, v = float(o), float(h), float(l), float(c), float(v)
        except (ValueError, IndexError, TypeError):
            continue
        if c > 0:
            points.append(_kline_to_bar(date, o, h, l, c, v))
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
            # CoinGecko returns price only — use close as VWAP fallback.
            points.append(_kline_to_bar(date, price, price, price, price, 1.0))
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
    limit = min(days * _bars_per_day(tf), 300)  # OKX caps at 300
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
        # OKX: [ts, o, h, l, c, vol, ...]
        ts, o, h, l, c, v = k[0], k[1], k[2], k[3], k[4], k[5]
        try:
            date = datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc)
            o, h, l, c, v = float(o), float(h), float(l), float(c), float(v)
        except (ValueError, IndexError, TypeError):
            continue
        if c > 0:
            points.append(_kline_to_bar(date, o, h, l, c, v))
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Source 4: Kraken
# ---------------------------------------------------------------------------
def fetch_kraken_klines(pair: str = "XBTUSD", tf: str = "1d",
                        days: int = 365) -> list[dict] | None:
    """Fetch real OHLCV klines from Kraken public market data.

    Kraken OHLC endpoint returns {"error":[], "result": {pair: [[ts,o,h,l,c,...], ...]}}
    where ts is in seconds. The last element is the most recent partial bar.
    Returns sorted points or None on failure.
    """
    if tf not in KRAKEN_INTERVALS:
        return None
    interval = KRAKEN_INTERVALS[tf]
    # Kraken returns up to 720 bars per request.
    limit = min(days * _bars_per_day(tf), 720)
    if limit < 2:
        limit = 2
    url = f"{KRAKEN_BASE}?pair={pair}&interval={interval}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, dict):
        return None
    errors = raw.get("error")
    if errors:
        return None
    result = raw.get("result")
    if not result or not isinstance(result, dict):
        return None
    # result keys are the pair name; take the first value.
    data = next(iter(result.values()), None)
    if not data or not isinstance(data, list):
        return None

    points: list[dict] = []
    for k in data:
        # Kraken: [ts, o, h, l, c, vwap, volume, count]
        try:
            ts = float(k[0])
            o, h, l, c = float(k[1]), float(k[2]), float(k[3]), float(k[4])
            vol = float(k[6]) if len(k) > 6 else 1.0
            date = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (ValueError, IndexError, TypeError):
            continue
        if c > 0:
            points.append(_kline_to_bar(date, o, h, l, c, vol))
    points.sort(key=lambda p: p["date"])
    # Drop the last (incomplete) bar if it's very recent.
    if points and (datetime.now(timezone.utc) - points[-1]["date"]).total_seconds() < interval:
        points.pop()
    return points or None


# ---------------------------------------------------------------------------
# Source 5: Coinbase
# ---------------------------------------------------------------------------
def fetch_coinbase_klines(product: str = "BTC-USD", tf: str = "1d",
                          days: int = 365) -> list[dict] | None:
    """Fetch real OHLCV candles from Coinbase Exchange public API.

    Coinbase returns [[time, low, high, open, close, volume], ...] where
    time is in seconds, newest first, max 300 candles.
    Returns sorted ascending points or None on failure.
    """
    if tf not in COINBASE_GRANULARITY:
        return None
    granularity = COINBASE_GRANULARITY[tf]
    limit = min(days * _bars_per_day(tf), 300)
    if limit < 2:
        limit = 2
    url = f"{COINBASE_BASE}/{product}/{granularity}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, list):
        return None

    points: list[dict] = []
    for k in raw:
        # Coinbase: [time, low, high, open, close, volume]
        try:
            ts = float(k[0])
            low, high, open_p, close, vol = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
            date = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (ValueError, IndexError, TypeError):
            continue
        if close > 0:
            points.append(_kline_to_bar(date, open_p, high, low, close, vol))
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Source 6: CoinLore
# ---------------------------------------------------------------------------
def fetch_coinlore_klines(coin_id: str = "1", tf: str = "1d",
                          days: int = 365) -> list[dict] | None:
    """Fetch historical prices from CoinLore's free API.

    CoinLore historical endpoint: /api/historical?id=X&start=UNIX_TS&limit=N
    Returns {"status":"success","data":[{"date":"YYYY-MM-DD","price":"X"},...]}.
    Only supports daily granularity. For 4h/1h we return None (caller
    falls back to another source).
    """
    if tf != "1d":
        return None
    limit = min(days, 365)
    if limit < 2:
        limit = 2
    end_s = int(datetime.now(timezone.utc).timestamp())
    start_s = end_s - limit * 86400
    url = f"{COINLORE_BASE}?id={coin_id}&start={start_s}&limit={limit}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, dict):
        return None
    if raw.get("status") != "success":
        return None
    data = raw.get("data")
    if not data or not isinstance(data, list):
        return None

    points: list[dict] = []
    for entry in data:
        date_str = entry.get("date")
        price_str = entry.get("price")
        try:
            date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            price = float(price_str)
        except (ValueError, TypeError, AttributeError):
            continue
        if price > 0:
            points.append(_kline_to_bar(date, price, price, price, price, 1.0))
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Source 7: Coinpaprika
# ---------------------------------------------------------------------------
def fetch_coinpaprika_klines(coin_id: str = "btc-bitcoin", tf: str = "1d",
                             days: int = 365) -> list[dict] | None:
    """Fetch historical OHLCV from Coinpaprika's free API.

    Endpoint: /v1/coins/{id}/ohlcv/historical?interval=1d&limit=N
    Returns [{"timestamp":"...","price":X,"volume":Y,...}, ...].
    Only supports daily granularity. For 4h/1h we return None.
    """
    if tf != "1d":
        return None
    limit = min(days, 365)
    if limit < 2:
        limit = 2
    url = f"{COINPAPRIKA_BASE}/coins/{coin_id}/ohlcv/historical?interval=1d&limit={limit}"
    raw = _get_json(url)
    if not raw or not isinstance(raw, list):
        return None

    points: list[dict] = []
    for entry in raw:
        ts = entry.get("timestamp")
        price = entry.get("price")
        try:
            date = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            price = float(price)
        except (ValueError, TypeError, AttributeError):
            continue
        if price > 0:
            vol = float(entry.get("volume", 1.0) or 1.0)
            points.append(_kline_to_bar(date, price, price, price, price, vol))
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Source 8: Bybit
# ---------------------------------------------------------------------------
def fetch_bybit_klines(symbol: str = "BTCUSDT", tf: str = "1d",
                       days: int = 365) -> list[dict] | None:
    """Fetch real OHLCV klines from Bybit V5 public market data.

    Bybit returns {"retCode":0,"result":{"list":[[start,open,high,low,close,volume,turnover],...]}}
    where start is in milliseconds and the list is newest-first.
    Returns sorted ascending points or None on failure.
    """
    if tf not in BYBIT_INTERVALS:
        return None
    interval = BYBIT_INTERVALS[tf]
    limit = min(days * _bars_per_day(tf), 1000)  # Bybit caps at 1000
    if limit < 2:
        limit = 2
    url = (f"{BYBIT_BASE}?category=spot&symbol={symbol}"
           f"&interval={interval}&limit={limit}")
    raw = _get_json(url)
    if not raw or not isinstance(raw, dict):
        return None
    if raw.get("retCode") != 0:
        return None
    result = raw.get("result")
    if not result or not isinstance(result, dict):
        return None
    data = result.get("list")
    if not data or not isinstance(data, list):
        return None

    points: list[dict] = []
    for k in data:
        # Bybit: [start, o, h, l, c, vol, turnover]
        start_ms, o, h, l, c, v = k[0], k[1], k[2], k[3], k[4], k[5]
        try:
            date = datetime.fromtimestamp(int(start_ms) / 1000, tz=timezone.utc)
            o, h, l, c, v = float(o), float(h), float(l), float(c), float(v)
        except (ValueError, IndexError, TypeError):
            continue
        if c > 0:
            points.append(_kline_to_bar(date, o, h, l, c, v))
    points.sort(key=lambda p: p["date"])
    return points or None


# ---------------------------------------------------------------------------
# Historical data fetch with date range + pagination
# ---------------------------------------------------------------------------
def fetch_historical_binance(symbol: str, tf: str, start: datetime,
                             end: datetime) -> list[dict] | None:
    """Fetch historical Binance klines for a date range with pagination.

    Binance returns up to 1000 candles per request. This function pages
    through the range using the `startTime` parameter. Returns sorted
    points or None on failure.
    """
    if tf not in BINANCE_INTERVALS:
        return None
    interval = BINANCE_INTERVALS[tf]
    # Bar size in minutes for the interval.
    bar_minutes = {"5m": 5, "15m": 15, "30m": 30, "1h": 60,
                   "4h": 240, "1d": 1440}[tf]
    limit = 1000
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    all_points: list[dict] = []

    while start_ms <= end_ms:
        url = (f"{BINANCE_BASE}/api/v3/klines?symbol={symbol}"
               f"&interval={interval}&startTime={start_ms}"
               f"&limit={limit}")
        raw = _get_json(url)
        if not raw or not isinstance(raw, list) or not raw:
            break
        last_ms = 0
        for k in raw:
            open_ms, o, h, l, c, v = k[0], k[1], k[2], k[3], k[4], k[5]
            if open_ms > end_ms:
                break
            try:
                date = datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)
                o, h, l, c, v = float(o), float(h), float(l), float(c), float(v)
            except (ValueError, IndexError, TypeError):
                continue
            if c > 0:
                all_points.append(_kline_to_bar(date, o, h, l, c, v))
            last_ms = max(last_ms, open_ms)
        if len(raw) < limit:
            break
        # Advance to next batch (add one bar interval).
        start_ms = last_ms + bar_minutes * 60 * 1000

    all_points.sort(key=lambda p: p["date"])
    return all_points or None


def fetch_historical_bybit(symbol: str, tf: str, start: datetime,
                           end: datetime) -> list[dict] | None:
    """Fetch historical Bybit klines for a date range with pagination."""
    if tf not in BYBIT_INTERVALS:
        return None
    interval = BYBIT_INTERVALS[tf]
    bar_minutes = {"5m": 5, "15m": 15, "30m": 30, "1h": 60,
                   "4h": 240, "1d": 1440}[tf]
    limit = 1000
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    all_points: list[dict] = []

    while start_ms <= end_ms:
        url = (f"{BYBIT_BASE}?category=spot&symbol={symbol}"
               f"&interval={interval}&start={start_ms}&limit={limit}")
        raw = _get_json(url)
        if not raw or not isinstance(raw, dict):
            break
        if raw.get("retCode") != 0:
            break
        result = raw.get("result")
        if not result or not isinstance(result, dict):
            break
        data = result.get("list")
        if not data or not isinstance(data, list) or not data:
            break
        last_ms = 0
        for k in data:
            k_start_ms = int(k[0])
            if k_start_ms > end_ms:
                continue
            try:
                date = datetime.fromtimestamp(k_start_ms / 1000, tz=timezone.utc)
                o, h, l, c, v = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
            except (ValueError, IndexError, TypeError):
                continue
            if c > 0:
                all_points.append(_kline_to_bar(date, o, h, l, c, v))
            last_ms = max(last_ms, k_start_ms)
        if len(data) < limit:
            break
        start_ms = last_ms + bar_minutes * 60 * 1000

    all_points.sort(key=lambda p: p["date"])
    return all_points or None


def fetch_historical_series(dataset_id: str, tf: str, start: datetime,
                            end: datetime, *, allow_synthetic: bool = True) -> list[dict]:
    """Fetch historical data for a date range with multi-source fallback.

    Tries Binance → Bybit → OKX → synthetic. Returns sorted points.
    """
    coin = LIVE_COINS.get(dataset_id)
    if coin is None:
        return synthetic_series_tf(tf, days=30, seed=11) if allow_synthetic else []

    # 1. Binance (primary, best pagination)
    live = fetch_historical_binance(coin["symbol"], tf, start, end)
    if live:
        return live

    # 2. Bybit
    live = fetch_historical_bybit(coin["bybit"], tf, start, end)
    if live:
        return live

    # 3. OKX (limited to last 300 bars, may not cover full range)
    live = fetch_okx_klines(coin["okx_symbol"], tf, days=365)
    if live:
        # Filter to the requested range.
        filtered = [p for p in live if start <= p["date"] <= end]
        if filtered:
            return filtered

    # 4. Synthetic fallback only when explicitly allowed.
    if not allow_synthetic:
        return []
    span_days = max((end - start).days, 7)
    return synthetic_series_tf(
        tf, start=start, days=span_days,
        start_price=coin["default_price"], vol_annual=0.70, seed=11)


# ---------------------------------------------------------------------------
# Combined fetcher with fallback chain
# ---------------------------------------------------------------------------
def fetch_live_series(dataset_id: str, tf: str = "1d",
                      days: int = 365, seed: int = 11, *, allow_synthetic: bool = True) -> list[dict]:
    """Fetch real prices for a live dataset, with multi-source fallback.

    Tries Binance → CoinGecko → OKX → synthetic in order. Returns the
    first successful result, or the seeded synthetic series if all
    network sources fail, so backtests always have data.
    """
    coin = LIVE_COINS.get(dataset_id)
    if coin is None:
        return synthetic_series_tf(tf, days=days, seed=seed) if allow_synthetic else []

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

    # 4. Kraken
    live = fetch_kraken_klines(pair=coin["kraken"], tf=tf, days=days)
    if live:
        return live

    # 5. Coinbase
    live = fetch_coinbase_klines(product=coin["coinbase"], tf=tf, days=days)
    if live:
        return live

    # 6. CoinLore
    live = fetch_coinlore_klines(coin_id=coin["coinlore"], tf=tf, days=days)
    if live:
        return live

    # 7. Coinpaprika
    live = fetch_coinpaprika_klines(coin_id=coin["coinpaprika"], tf=tf, days=days)
    if live:
        return live

    # 8. Bybit
    live = fetch_bybit_klines(symbol=coin["bybit"], tf=tf, days=days)
    if live:
        return live

    # 9. Synthetic fallback only when explicitly allowed.
    if not allow_synthetic:
        return []
    return synthetic_series_tf(
        tf, days=days, start_price=coin["default_price"],
        vol_annual=0.70, seed=seed)


# ---------------------------------------------------------------------------
# Live ticker price (real-time, not closed candle)
# ---------------------------------------------------------------------------
def fetch_live_price(dataset_id: str) -> tuple[float, str] | None:
    """Fetch the *current* ticker price for a live dataset.

    Unlike the kline fetchers (which return closed candles only), this
    hits the lightweight ticker endpoints that return the real-time
    last-traded price. Tries Binance -> CoinGecko -> OKX -> Bybit ->
    Coinbase -> Kraken. Returns (price, source_name) or None.
    """
    coin = LIVE_COINS.get(dataset_id)
    if coin is None:
        return None

    # 1. Binance ticker (fastest, no key needed)
    try:
        url = f"{BINANCE_BASE}/api/v3/ticker/price?symbol={coin['symbol']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get("price")
            if p:
                return float(p), "Binance"
    except (ValueError, TypeError):
        pass

    # 2. CoinGecko simple price
    try:
        url = (f"{COINGECKO_BASE}/simple/price?ids={coin['coingecko_id']}"
               f"&vs_currencies=usd")
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get(coin['coingecko_id'], {}).get("usd")
            if p:
                return float(p), "CoinGecko"
    except (ValueError, TypeError):
        pass

    # 3. OKX ticker
    try:
        url = (f"{OKX_BASE}/market/ticker?instId="
               f"{coin['okx_symbol']}-USDT")
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            data = raw.get("data", [{}])
            p = data[0].get("last")
            if p:
                return float(p), "OKX"
    except (ValueError, IndexError, TypeError):
        pass

    # 4. Bybit ticker
    try:
        url = (f"{BYBIT_V5_BASE}/v5/market/tickers?category=spot"
               f"&symbol={coin['bybit']}")
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            data = raw.get("result", {}).get("list", [])
            if data:
                p = data[0].get("lastPrice")
                if p:
                    return float(p), "Bybit"
    except (ValueError, IndexError, TypeError):
        pass

    # 5. Coinbase spot price
    try:
        url = f"{COINBASE_SPOT_BASE}/{coin['coinbase']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get("data", {}).get("amount")
            if p:
                return float(p), "Coinbase"
    except (ValueError, TypeError):
        pass

    # 6. Kraken ticker
    try:
        url = f"{KRAKEN_TICKER_BASE}?pair={coin['kraken']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict) and "result" in raw:
            data = raw["result"]
            if data:
                key = list(data.keys())[0]
                p = data[key].get("c", [None, None])[0]
                if p:
                    return float(p), "Kraken"
    except (ValueError, IndexError, TypeError):
        pass

    # 7. Binance.com (fallback to main API, not just data mirror)
    try:
        url = f"{BINANCE_COM_BASE}/api/v3/ticker/price?symbol={coin['symbol']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get("price")
            if p:
                return float(p), "Binance.com"
    except (ValueError, TypeError):
        pass

    # 8. WazirX (India-friendly exchange)
    try:
        wrx_symbol = coin["symbol"].replace("USDT", "USD")  # BTCUSDT -> BTCUSD
        url = f"{WAZIRX_BASE}/market-tickers?symbol={wrx_symbol}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            data = raw.get("data", {}).get(wrx_symbol, {})
            p = data.get("last_traded_price")
            if p:
                return float(p), "WazirX"
    except (ValueError, TypeError):
        pass

    # 9. Bitfinex
    try:
        bfx_pair = coin["symbol"].replace("USDT", "USD")  # BTCUSDT -> BTCUSD
        url = f"{BITFINEX_BASE}/ticker/t{bfx_pair}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, list) and len(raw) > 6:
            p = raw[6]  # LAST_PRICE is index 6
            if p:
                return float(p), "Bitfinex"
    except (ValueError, TypeError, IndexError):
        pass

    # 10. MEXC
    try:
        url = f"{MEXC_BASE}/ticker/price?symbol={coin['symbol']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get("data", {}).get("price")
            if p:
                return float(p), "MEXC"
    except (ValueError, TypeError):
        pass

    # 11. KuCoin
    try:
        url = f"{KUCOIN_BASE}/market/orderbook/level1?symbol={coin['symbol']}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            p = raw.get("data", {}).get("price")
            if p:
                return float(p), "KuCoin"
    except (ValueError, TypeError):
        pass

    # 12. Gate.io
    try:
        quote = coin["symbol"].replace("USDT", "USDT")  # keep as-is
        url = f"{GATEIO_BASE}/spot/tickers?currency_pair={quote}"
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            data = raw.get("data", [{}])
            p = data[0].get("last")
            if p:
                return float(p), "Gate.io"
    except (ValueError, IndexError, TypeError):
        pass

    # 13. CryptoCompare
    try:
        url = (f"{CRYPTOCOMPARE_BASE}/pricemulti?fsyms={coin['symbol'][:-4]}"
               f"&tsyms=USD")
        raw = _get_json(url, timeout=8.0)
        if isinstance(raw, dict):
            cc = raw.get("Response", {}).get("Data")
            if isinstance(cc, dict):
                for _, v in cc.items():
                    p = v.get("USD")
                    if p:
                        return float(p), "CryptoCompare"
    except (ValueError, TypeError):
        pass

    return None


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
        {"id": key, "name": f"{coin['name']} live (8 sources, no key)"}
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

"""Local data cache for backtest price data.

Once price data is fetched from any source (live API, synthetic, or
uploaded CSV), it is stored on disk as a cached JSON file. On subsequent
backtest runs for the same dataset + timeframe + date range, the cached
data is loaded from disk instead of re-fetching from the API.

Cache key:  {dataset}:{timeframe}:{start_date}:{end_date}

Each cache entry stores:
- meta: dataset, timeframe, source, start/end dates, bar count, fetched_at
- bars: list of full OHLCV+VWAP bars:
  {"date": ISO string, "open", "high", "low", "close", "volume", "vwap"}

Cache files are stored in astro_trade/.cache/ (gitignored).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

CACHE_DIR = Path(os.environ.get("ASTRO_CACHE_DIR", Path(__file__).parent / ".cache"))

CACHE_SUFFIX = ".json"

# Fields stored per bar (all values are JSON-serializable).
_BAR_FIELDS = ("open", "high", "low", "close", "volume", "vwap")


def _cache_key(dataset: str, tf: str, start: str | None,
               end: str | None) -> str:
    """Build a cache-key string from dataset, timeframe, and date range."""
    start_str = start.split("T")[0] if start else "none"
    end_str = end.split("T")[0] if end else "none"
    return f"{dataset}:{tf}:{start_str}:{end_str}"


def _cache_path(key: str) -> Path:
    """Return the file path for a cache key."""
    safe = key.replace(":", "_").replace("/", "_").replace(" ", "_")
    return CACHE_DIR / f"{safe}{CACHE_SUFFIX}"


def _serialize_bar(p: dict) -> dict:
    """Serialize a price bar dict to JSON-compatible format."""
    dt = p["date"]
    if isinstance(dt, datetime):
        iso = dt.isoformat()
    else:
        iso = str(dt)
    bar = {"date": iso}
    for field in _BAR_FIELDS:
        if field in p:
            bar[field] = round(float(p[field]), 8)
        elif field == "close":
            bar[field] = round(float(p.get("close", 0.0)), 8)
    return bar


def _deserialize_bar(b: dict) -> dict:
    """Deserialize a cached bar dict back to a price-bar dict."""
    d = datetime.fromisoformat(b["date"])
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    bar = {"date": d, "close": float(b["close"])}
    for field in _BAR_FIELDS:
        if field in b:
            bar[field] = float(b[field])
    # Ensure all expected fields exist (fall back to close).
    for field in _BAR_FIELDS:
        if field not in bar:
            bar[field] = float(b.get("close", 0.0))
    return bar


def get_cached(dataset: str, tf: str, start: str | None,
               end: str | None) -> list[dict] | None:
    """Retrieve cached price data if it exists for the given key.

    Returns the list of full bar dicts (with OHLCV+VWAP), or None
    if no cache exists.
    """
    path = _cache_path(_cache_key(dataset, tf, start, end))
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        bars = data.get("bars", [])
        result = [_deserialize_bar(b) for b in bars]
        result.sort(key=lambda p: p["date"])
        return result
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        return None


def store_cached(dataset: str, tf: str, start: str | None,
                 end: str | None, prices: list[dict],
                 source: str = "unknown") -> str:
    """Store price data to the local cache.

    Returns the cache file path.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = _cache_key(dataset, tf, start, end)
    path = _cache_path(key)

    bars = [_serialize_bar(p) for p in prices]

    payload = {
        "meta": {
            "dataset": dataset,
            "timeframe": tf,
            "start": start or "none",
            "end": end or "none",
            "source": source,
            "bar_count": len(bars),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        },
        "bars": bars,
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    return str(path)


def is_cached(dataset: str, tf: str, start: str | None,
              end: str | None) -> bool:
    """Check if cached data exists for the given key."""
    return _cache_path(_cache_key(dataset, tf, start, end)).exists()


def cache_info(dataset: str, tf: str, start: str | None,
               end: str | None) -> dict:
    """Return metadata about a cache entry, or a 'miss' dict."""
    path = _cache_path(_cache_key(dataset, tf, start, end))
    if not path.exists():
        return {"cached": False}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        meta = data.get("meta", {})
        meta["cached"] = True
        meta["cache_file"] = str(path)
        return meta
    except (json.JSONDecodeError, KeyError, ValueError):
        return {"cached": False, "error": "corrupt cache file"}


def list_cache() -> list[dict]:
    """List all cached entries with their metadata."""
    if not CACHE_DIR.exists():
        return []
    entries = []
    for path in sorted(CACHE_DIR.glob(f"*{CACHE_SUFFIX}")):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            meta = data.get("meta", {})
            meta["cache_file"] = str(path)
            meta["cached"] = True
            entries.append(meta)
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    return entries


def clear_cache() -> int:
    """Remove all cached files. Returns the number of files deleted."""
    if not CACHE_DIR.exists():
        return 0
    count = 0
    for path in CACHE_DIR.glob(f"*{CACHE_SUFFIX}"):
        try:
            path.unlink()
            count += 1
        except OSError:
            pass
    return count

"""MarketTrace agent-feed client — read-only MCP over Streamable HTTP.

MarketTrace (https://markettrace.ai) runs a free, read-only MCP server for
crypto perpetual futures data at https://api.markettrace.ai/mcp (registry
name ``ai.markettrace/agent-feed``). This module is a minimal,
zero-dependency JSON-RPC client for it, using the same request mechanics
as MarketTrace's MIT-licensed front-door bridge
(https://github.com/MarketTrace/markettrace-agent-feed).

Access rules implemented here (see https://markettrace.ai/terms and
https://markettrace.ai/agents):

- Sign-in is OAuth via an email magic link — no API keys. The resulting
  bearer is read from the ``MARKETTRACE_BEARER`` environment variable at
  call time and is never hardcoded, logged or echoed back.
- Per-account rate limits: normal tools allow a burst of 60 then one call
  every 2 s (~30/min); heavier tools a burst of 20 then one every 6 s
  (~10/min). This client spaces calls client-side and caches responses for
  30 s so dashboard polling cannot hammer the endpoint.
- Attribution is required: MarketTrace data must be presented as
  MarketTrace data, and bulk redistribution needs written consent. Every
  API response from this app therefore carries an explicit source label.
- Nothing is ever fabricated: when the bearer is missing, sign-in fails,
  the endpoint is unreachable or the tool reports an error, a
  ``MarketTraceError`` is raised and the API layer returns an honest
  error status instead of synthetic numbers.
"""
from __future__ import annotations

import itertools
import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_MCP_URL = "https://api.markettrace.ai/mcp"
DOCS_URL = "https://markettrace.ai/agents"
REGISTRY_NAME = "ai.markettrace/agent-feed"
SOURCE_LABEL = "MarketTrace MCP (ai.markettrace/agent-feed)"

#: Asset universe of the feed (names like BTCUSDT are accepted and stripped).
SYMBOLS = ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "HYPE", "ZEC", "ENA")

#: The five tools MarketTrace documents as sharing a tighter rate budget.
HEAVY_TOOLS = frozenset({
    "get_ohlcv", "get_state_history", "get_big_trades",
    "get_stacked_imbalances", "get_liquidations_history",
})

NORMAL_MIN_INTERVAL = 2.0   # seconds between normal tool calls
HEAVY_MIN_INTERVAL = 6.0    # seconds between heavy tool calls
CACHE_TTL = 30.0            # seconds; live blocks refresh about every 30 s
TIMEOUT = 30.0              # seconds per HTTP request

# Module state: pacing clock, response cache and JSON-RPC id counter.
_last_call = 0.0
_cache: dict[str, tuple[float, object]] = {}
_rpc_ids = itertools.count(1)


class MarketTraceError(Exception):
    """A MarketTrace call failed. Carries an app-facing HTTP status and a
    machine-readable reason: not_configured | auth | rate_limited |
    unreachable | upstream | bad_response."""

    def __init__(self, message: str, reason: str = "upstream",
                 status_code: int = 503):
        super().__init__(message)
        self.reason = reason
        self.status_code = status_code


def mcp_url() -> str:
    return os.environ.get("MARKETTRACE_MCP_URL", "").strip() or DEFAULT_MCP_URL


def is_configured() -> bool:
    return bool(os.environ.get("MARKETTRACE_BEARER", "").strip())


def status() -> dict:
    """Connection status for the dashboard — never exposes the bearer."""
    return {
        "configured": is_configured(),
        "endpoint": mcp_url(),
        "docs": DOCS_URL,
        "source": SOURCE_LABEL,
        "registry": REGISTRY_NAME,
        "symbols": list(SYMBOLS),
        "rate_limits": (
            "Free tier: ~30 tool calls/min after a burst of 60 (2 s spacing); "
            "heavier tools ~10/min after a burst of 20 (6 s spacing). "
            "This client spaces calls itself and caches responses for 30 s."
        ),
        "notice": (
            "Read-only MarketTrace data, shown with attribution; not financial "
            "advice. Set MARKETTRACE_BEARER from the OAuth sign-in described "
            f"in {DOCS_URL} to enable it."
        ),
    }


def normalize_symbol(symbol: str) -> str:
    """Accept BTC, BTCUSDT, btc-usdt style names; return the feed's symbol."""
    s = str(symbol or "").strip().upper()
    for suffix in ("USDT", "USDC", "USD", "PERP"):
        if s.endswith(suffix) and len(s) > len(suffix):
            s = s[: -len(suffix)]
            break
    if s not in SYMBOLS:
        raise ValueError(
            f"Unknown symbol {symbol!r}. Available: {', '.join(SYMBOLS)}")
    return s


def _pace(name: str) -> None:
    """Sleep just enough to respect the documented per-tool spacing."""
    global _last_call
    interval = HEAVY_MIN_INTERVAL if name in HEAVY_TOOLS else NORMAL_MIN_INTERVAL
    now = time.monotonic()
    wait = _last_call + interval - now
    if wait > 0:
        time.sleep(wait)
    _last_call = time.monotonic()


def _post(payload: dict, bearer: str) -> tuple[str, str]:
    """POST a JSON-RPC payload; return (body, content_type)."""
    req = urllib.request.Request(
        mcp_url(),
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {bearer}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read().decode("utf-8", "replace")
        ctype = resp.headers.get("Content-Type", "") or ""
    return body, ctype


def _parse_rpc(body: str, content_type: str) -> object:
    """Parse a JSON or single-frame SSE JSON-RPC response into tool data."""
    if content_type.startswith("text/event-stream"):
        frames = [line[len("data: "):] for line in body.splitlines()
                  if line.startswith("data: ")]
        if not frames:
            raise MarketTraceError(
                "MarketTrace returned an empty event stream",
                "bad_response")
        body = frames[-1]
    try:
        message = json.loads(body)
    except ValueError as exc:
        raise MarketTraceError(
            "MarketTrace returned a response that is not JSON",
            "bad_response") from exc
    if message.get("error"):
        err = message["error"]
        text = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        reason = "rate_limited" if "rate limit" in text.lower() else "upstream"
        raise MarketTraceError(f"MarketTrace error: {text}", reason)
    result = message.get("result") or {}
    if result.get("isError"):
        text = "".join(
            part.get("text", "") for part in result.get("content", [])
            if isinstance(part, dict))
        reason = "rate_limited" if "rate limit" in text.lower() else "upstream"
        raise MarketTraceError(text or "MarketTrace tool reported an error",
                               reason)
    parts = [part.get("text", "") for part in result.get("content", [])
             if isinstance(part, dict) and part.get("type") == "text"]
    if not parts:
        raise MarketTraceError("MarketTrace returned no content",
                               "bad_response")
    joined = "\n".join(parts)
    try:
        return json.loads(joined)
    except ValueError:
        # Some tools answer with prose (e.g. `help`); keep it as text.
        return {"text": joined}


def call_tool(name: str, arguments: dict | None = None) -> object:
    """Call a MarketTrace MCP tool and return its parsed data.

    Raises MarketTraceError with reason ``not_configured`` when no bearer
    is present — callers must surface that honestly, never substitute data.
    """
    bearer = os.environ.get("MARKETTRACE_BEARER", "").strip()
    if not bearer:
        raise MarketTraceError(
            "MarketTrace is not configured: complete the OAuth sign-in "
            f"described at {DOCS_URL} and export the resulting token as the "
            "MARKETTRACE_BEARER environment variable, then restart the app.",
            "not_configured")
    args = dict(arguments or {})
    key = json.dumps([name, args], sort_keys=True)
    cached = _cache.get(key)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]

    _pace(name)
    payload = {"jsonrpc": "2.0", "id": next(_rpc_ids),
               "method": "tools/call",
               "params": {"name": name, "arguments": args}}
    try:
        body, ctype = _post(payload, bearer)
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise MarketTraceError(
                "MarketTrace sign-in was rejected (HTTP 401). Refresh the "
                f"MARKETTRACE_BEARER token per {DOCS_URL}.",
                "auth") from exc
        if exc.code == 429:
            retry = ""
            headers = getattr(exc, "headers", None)
            if headers is not None:
                after = headers.get("Retry-After")
                if after:
                    retry = f" Retry after {after} s."
            raise MarketTraceError(
                "MarketTrace rate limit reached (HTTP 429)." + retry,
                "rate_limited") from exc
        raise MarketTraceError(
            f"MarketTrace endpoint error (HTTP {exc.code}).", "upstream") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MarketTraceError(
            f"MarketTrace endpoint unreachable: {exc}", "unreachable") from exc

    data = _parse_rpc(body, ctype)
    _cache[key] = (time.monotonic() + CACHE_TTL, data)
    return data


def reset_state() -> None:
    """Drop cache and pacing state (used by tests)."""
    global _last_call
    _last_call = 0.0
    _cache.clear()

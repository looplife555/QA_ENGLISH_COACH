"""Tests for the MarketTrace MCP client and its dashboard endpoints.

Network calls are mocked: the sandbox cannot reach api.markettrace.ai, so
these tests verify protocol handling, error mapping, rate-limit pacing,
caching, symbol validation, attribution wrappers and workspace migration —
never live data.
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from astro_trade import markettrace
from astro_trade.app import (
    api_markettrace_funding,
    api_markettrace_liquidations,
    api_markettrace_market_state,
    api_markettrace_status,
    api_markettrace_volume_profile,
)
from astro_trade.workspaces import validate_workspace

MCP_URL = "https://api.markettrace.ai/mcp"


class FakeResponse:
    """Minimal urllib response double (context manager like urlopen)."""

    def __init__(self, body, content_type="application/json", headers=None):
        self._body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = {"Content-Type": content_type}
        if headers:
            self.headers.update(headers)
        self.status = 200

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def rpc_ok(text: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": 1,
                       "result": {"content": [{"type": "text", "text": text}]}})


class MarketTraceClientTests(unittest.TestCase):
    def setUp(self):
        markettrace.reset_state()
        self._env = patch.dict(os.environ, {"MARKETTRACE_BEARER": "test-token"})
        self._env.start()
        self._intervals = (markettrace.NORMAL_MIN_INTERVAL,
                           markettrace.HEAVY_MIN_INTERVAL)
        # No real sleeping in tests; pacing is asserted separately.
        markettrace.NORMAL_MIN_INTERVAL = 0.0
        markettrace.HEAVY_MIN_INTERVAL = 0.0

    def tearDown(self):
        markettrace.reset_state()
        (markettrace.NORMAL_MIN_INTERVAL,
         markettrace.HEAVY_MIN_INTERVAL) = self._intervals
        self._env.stop()

    # ---------------------------------------------------------------- status
    def test_status_never_exposes_bearer(self):
        st = markettrace.status()
        self.assertTrue(st["configured"])
        self.assertEqual(st["endpoint"], MCP_URL)
        self.assertIn("MARKETTRACE_BEARER", st["notice"])
        self.assertNotIn("test-token", json.dumps(st))

    def test_status_unconfigured(self):
        with patch.dict(os.environ, {"MARKETTRACE_BEARER": ""}):
            st = markettrace.status()
        self.assertFalse(st["configured"])
        self.assertIn("markettrace.ai/agents", st["docs"])

    # -------------------------------------------------------------- symbols
    def test_normalize_symbol(self):
        cases = {"BTC": "BTC", "btc": "BTC", "BTCUSDT": "BTC",
                 "btcusdt": "BTC", "ETH": "ETH", "SOLUSDT": "SOL",
                 "DOGEUSDC": "DOGE"}
        for raw, expected in cases.items():
            self.assertEqual(markettrace.normalize_symbol(raw), expected, raw)
        for bad in ("LTC", "", "USDT", "BTC-USD"):
            with self.assertRaises(ValueError):
                markettrace.normalize_symbol(bad)

    # ------------------------------------------------------------ call paths
    def test_not_configured_raises_without_fabricating(self):
        with patch.dict(os.environ, {"MARKETTRACE_BEARER": ""}):
            with self.assertRaises(markettrace.MarketTraceError) as ctx:
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(ctx.exception.reason, "not_configured")
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertIn("MARKETTRACE_BEARER", str(ctx.exception))

    def test_json_response_parsed_and_bearer_sent(self):
        body = rpc_ok('{"funding": {"percentile": 80, "rate_bps": 1.5}}')
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(body)) as fake:
            data = markettrace.call_tool("get_funding_percentile",
                                         {"symbol": "BTC"})
        self.assertEqual(data["funding"]["percentile"], 80)
        req = fake.call_args[0][0]
        self.assertEqual(req.full_url, MCP_URL)
        self.assertEqual(req.get_header("Authorization"), "Bearer test-token")
        sent = json.loads(req.data.decode("utf-8"))
        self.assertEqual(sent["method"], "tools/call")
        self.assertEqual(sent["params"]["name"], "get_funding_percentile")
        self.assertEqual(sent["params"]["arguments"], {"symbol": "BTC"})

    def test_sse_response_parsed(self):
        payload = rpc_ok('{"oi": {"usd": 123}}')
        sse = f"event: message\ndata: {payload}\n\n"
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(
                              sse, content_type="text/event-stream")):
            data = markettrace.call_tool("get_market_state", {"symbol": "ETH"})
        self.assertEqual(data["oi"]["usd"], 123)

    def test_prose_tool_result_kept_as_text(self):
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(rpc_ok("Tool guide text"))):
            data = markettrace.call_tool("help", {})
        self.assertEqual(data, {"text": "Tool guide text"})

    def test_http_401_maps_to_auth_error(self):
        err = HTTPError(MCP_URL, 401, "Unauthorized", {}, None)
        with patch.object(markettrace.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(markettrace.MarketTraceError) as ctx:
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(ctx.exception.reason, "auth")
        self.assertIn("sign-in", str(ctx.exception).lower())

    def test_http_429_maps_to_rate_limit_with_retry(self):
        err = HTTPError(MCP_URL, 429, "Too Many Requests",
                        {"Retry-After": "7"}, None)
        with patch.object(markettrace.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(markettrace.MarketTraceError) as ctx:
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(ctx.exception.reason, "rate_limited")
        self.assertIn("7", str(ctx.exception))

    def test_unreachable_endpoint_maps_to_unreachable(self):
        import urllib.error
        err = urllib.error.URLError("connection refused")
        with patch.object(markettrace.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(markettrace.MarketTraceError) as ctx:
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(ctx.exception.reason, "unreachable")

    def test_tool_is_error_result_surfaces_text(self):
        body = json.dumps({
            "jsonrpc": "2.0", "id": 1,
            "result": {"content": [{"type": "text",
                                    "text": "Rate limit (call): retry after 2 s"}],
                       "isError": True}})
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(body)):
            with self.assertRaises(markettrace.MarketTraceError) as ctx:
                markettrace.call_tool("get_ohlcv", {"symbol": "BTC"})
        self.assertEqual(ctx.exception.reason, "rate_limited")
        self.assertIn("retry after 2 s", str(ctx.exception))

    def test_cache_prevents_repeat_calls(self):
        body = rpc_ok('{"ok": true}')
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(body)) as fake:
            first = markettrace.call_tool("get_market_state", {"symbol": "BTC"})
            second = markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(first, second)
        self.assertEqual(fake.call_count, 1)
        # A different argument is a different cache key.
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(body)) as fake2:
            markettrace.call_tool("get_market_state", {"symbol": "ETH"})
        self.assertEqual(fake2.call_count, 1)

    def test_pacing_sleeps_between_normal_calls(self):
        ttl = markettrace.CACHE_TTL
        markettrace.CACHE_TTL = 0.0
        markettrace.NORMAL_MIN_INTERVAL = 2.0
        body = rpc_ok('{"ok": true}')
        # call1: pace(now), pace(set), store; call2: cache-check, pace(now),
        # pace(set), store.
        ticks = [100.0, 100.0, 100.0, 100.0, 101.0, 101.0, 101.0]
        try:
            with patch.object(markettrace.time, "monotonic",
                              side_effect=list(ticks)), \
                 patch.object(markettrace.time, "sleep") as sleep, \
                 patch.object(markettrace.urllib.request, "urlopen",
                              return_value=FakeResponse(body)) as fake:
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
                markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        finally:
            markettrace.CACHE_TTL = ttl
        self.assertEqual(fake.call_count, 2)
        sleep.assert_called_once_with(1.0)

    def test_reset_state_clears_cache(self):
        body = rpc_ok('{"ok": true}')
        with patch.object(markettrace.urllib.request, "urlopen",
                          return_value=FakeResponse(body)) as fake:
            markettrace.call_tool("get_market_state", {"symbol": "BTC"})
            markettrace.reset_state()
            markettrace.call_tool("get_market_state", {"symbol": "BTC"})
        self.assertEqual(fake.call_count, 2)


class MarketTraceEndpointTests(unittest.TestCase):
    def setUp(self):
        markettrace.reset_state()
        self._env = patch.dict(os.environ, {"MARKETTRACE_BEARER": "test-token"})
        self._env.start()

    def tearDown(self):
        markettrace.reset_state()
        self._env.stop()

    def test_status_endpoint(self):
        st = api_markettrace_status()
        self.assertTrue(st["configured"])
        self.assertEqual(st["registry"], "ai.markettrace/agent-feed")
        self.assertNotIn("test-token", json.dumps(st))

    def test_not_configured_returns_honest_503(self):
        with patch.dict(os.environ, {"MARKETTRACE_BEARER": ""}):
            resp = api_markettrace_market_state(symbol="BTC")
        self.assertEqual(resp.status_code, 503)
        body = json.loads(resp.body)
        self.assertEqual(body["reason"], "not_configured")
        self.assertFalse(body["configured"])
        self.assertNotIn("data", body)

    def test_unknown_symbol_returns_400(self):
        for fn in (api_markettrace_market_state, api_markettrace_funding):
            self.assertEqual(fn(symbol="LTC").status_code, 400)
        self.assertEqual(api_markettrace_liquidations(symbol="LTC").status_code, 400)
        self.assertEqual(api_markettrace_volume_profile(symbol="LTC").status_code, 400)

    def test_window_and_days_validation(self):
        self.assertEqual(
            api_markettrace_liquidations(symbol="BTC", window_s=0).status_code, 400)
        self.assertEqual(
            api_markettrace_liquidations(symbol="BTC", window_s=200000).status_code, 400)
        self.assertEqual(
            api_markettrace_volume_profile(symbol="BTC", days=0).status_code, 400)
        self.assertEqual(
            api_markettrace_volume_profile(symbol="BTC", days=31).status_code, 400)

    def test_market_state_wrapper_attributes_source(self):
        sample = {"price": {"last": 51000}, "age_seconds": 12}
        with patch.object(markettrace, "call_tool", return_value=sample) as fake:
            body = api_markettrace_market_state(symbol="BTCUSDT")
        fake.assert_called_once_with("get_market_state", {"symbol": "BTC"})
        self.assertEqual(body["symbol"], "BTC")
        self.assertEqual(body["tool"], "get_market_state")
        self.assertEqual(body["data"], sample)
        self.assertIn("MarketTrace", body["source"])
        self.assertEqual(body["endpoint"], MCP_URL)
        self.assertIn("not financial advice", body["notice"])

    def test_funding_liquidations_profile_tool_names(self):
        with patch.object(markettrace, "call_tool", return_value={}) as fake:
            api_markettrace_funding(symbol="ETH")
            api_markettrace_liquidations(symbol="ETH", window_s=3600)
            api_markettrace_volume_profile(symbol="ETH", days=7)
        self.assertEqual(fake.call_args_list[0][0][0], "get_funding_percentile")
        self.assertEqual(fake.call_args_list[1][0][0], "get_liquidations_recent")
        self.assertEqual(fake.call_args_list[1][0][1],
                         {"symbol": "ETH", "window_s": 3600})
        self.assertEqual(fake.call_args_list[2][0][0], "get_volume_profile")
        self.assertEqual(fake.call_args_list[2][0][1], {"symbol": "ETH", "days": 7})

    def test_upstream_error_becomes_error_response(self):
        err = markettrace.MarketTraceError("MarketTrace rate limit reached (HTTP 429).",
                                           "rate_limited")
        with patch.object(markettrace, "call_tool", side_effect=err):
            resp = api_markettrace_funding(symbol="BTC")
        self.assertEqual(resp.status_code, 503)
        body = json.loads(resp.body)
        self.assertEqual(body["reason"], "rate_limited")
        self.assertIn("429", body["error"])


class MarketTraceWorkspaceAndUiTests(unittest.TestCase):
    def test_workspace_accepts_markettrace_tab(self):
        value = {"name": "MT", "group": "G", "tab": "markettrace",
                 "tab_order": ["markettrace", "backtest", "charts",
                               "orderflow", "live"],
                 "controls": {"mtSymbol": "BTC"}}
        self.assertEqual(validate_workspace(value)["tab"], "markettrace")

    def test_dashboard_contains_markettrace_tab_and_endpoints(self):
        src = Path("astro_trade/app.py").read_text(encoding="utf-8")
        for needle in ("view-markettrace", "tabMarketTrace",
                       "/api/markettrace/status", "/api/markettrace/market-state",
                       "/api/markettrace/funding", "/api/markettrace/liquidations",
                       "/api/markettrace/volume-profile",
                       "markettrace:'tabMarketTrace'"):
            self.assertIn(needle, src)


if __name__ == "__main__":
    unittest.main()

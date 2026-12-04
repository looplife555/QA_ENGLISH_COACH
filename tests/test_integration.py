"""Integration regression tests for the full-project audit fixes.

Covers: data-source provenance (no silent synthetic labelling), CSV
validation, chart API bar limits and drawing specs, backtest input
validation and empty-range handling, live-session dataset policy,
upload sanitization, indicator/profile boundary math, and Renko brick
geometry. Network fetchers are mocked so the suite is deterministic.
"""
from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile
from fastapi.responses import JSONResponse

from astro_trade import app as app_mod
from astro_trade.charting import compute_atr, compute_volume_profile, to_renko, transform_chart
from astro_trade.data import get_dataset, load_csv
from astro_trade.indicators import ema
from astro_trade.live import fetch_historical_series, fetch_live_series

LIVE_FEEDERS = [
    "fetch_binance_klines", "fetch_coingecko_klines", "fetch_okx_klines",
    "fetch_kraken_klines", "fetch_coinbase_klines", "fetch_coinlore_klines",
    "fetch_coinpaprika_klines", "fetch_bybit_klines",
]


def _status(result):
    if isinstance(result, JSONResponse):
        return result.status_code
    return 200


def _json(result):
    if isinstance(result, JSONResponse):
        return json.loads(result.body)
    return result


def _write_csv(tmp: Path, text: str) -> Path:
    path = tmp / "in.csv"
    path.write_text(text, encoding="utf-8")
    return path


class CsvValidationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_valid_ohlc_csv_loads(self):
        path = _write_csv(
            self.tmp,
            "date,open,high,low,close,volume\n"
            "2024-01-01,10,12,9,11,100\n"
            "2024-01-02,11,13,10,12,150\n",
        )
        rows = load_csv(str(path))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["date"].tzinfo is not None for r in rows))

    def test_rejects_inconsistent_ohlc(self):
        path = _write_csv(
            self.tmp,
            "date,open,high,low,close\n2024-01-01,10,12,9,13\n",
        )  # close above high
        with self.assertRaises(ValueError):
            load_csv(str(path))

    def test_rejects_nonfinite_prices(self):
        path = _write_csv(self.tmp, "date,close\n2024-01-01,nan\n")
        with self.assertRaises(ValueError):
            load_csv(str(path))

    def test_rejects_nonpositive_prices(self):
        path = _write_csv(self.tmp, "date,close\n2024-01-01,0\n")
        with self.assertRaises(ValueError):
            load_csv(str(path))

    def test_rejects_negative_volume(self):
        path = _write_csv(
            self.tmp, "date,close,volume\n2024-01-01,10,-5\n"
        )
        with self.assertRaises(ValueError):
            load_csv(str(path))

    def test_mixed_timezones_normalized_and_sorted(self):
        path = _write_csv(
            self.tmp,
            "date,close\n"
            "2024-01-02T00:00:00+00:00,2\n"
            "2024-01-01T00:00:00,1\n"
            "2024-01-01T20:00:00-05:00,1.5\n",
        )
        rows = load_csv(str(path))
        dates = [r["date"] for r in rows]
        # Naive midnight stays on 01-01; +00:00 is 01-02T00:00; 20:00-05:00
        # normalizes to 01-02T01:00 UTC.
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(dates[0].isoformat(), "2024-01-01T00:00:00+00:00")
        self.assertEqual(dates[1].isoformat(), "2024-01-02T00:00:00+00:00")
        self.assertEqual(dates[2].isoformat(), "2024-01-02T01:00:00+00:00")


class FeedProvenanceTests(unittest.TestCase):
    def test_get_dataset_unknown_raises(self):
        with self.assertRaises(KeyError):
            get_dataset("nope")

    def test_get_dataset_live_returns_empty_when_feed_down(self):
        with patch("astro_trade.live.fetch_live_series", return_value=[]):
            self.assertEqual(get_dataset("btc_live"), [])

    def test_fetch_live_series_no_synthetic_when_disabled(self):
        with ExitStack() as stack:
            for name in LIVE_FEEDERS:
                stack.enter_context(patch(f"astro_trade.live.{name}", return_value=[]))
            self.assertEqual(fetch_live_series("btc_live", allow_synthetic=False), [])
            # Backward-compatible default still falls back to synthetic.
            fallback = fetch_live_series("btc_live")
            self.assertGreater(len(fallback), 0)

    def test_fetch_live_series_unknown_dataset(self):
        self.assertEqual(fetch_live_series("not_a_coin", allow_synthetic=False), [])

    def test_fetch_historical_series_no_synthetic_when_disabled(self):
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        end = datetime(2024, 2, 1, tzinfo=timezone.utc)
        with ExitStack() as stack:
            for name in ("fetch_historical_binance", "fetch_historical_bybit",
                         "fetch_okx_klines"):
                stack.enter_context(patch(f"astro_trade.live.{name}", return_value=[]))
            self.assertEqual(
                fetch_historical_series("btc_live", "1d", start, end,
                                        allow_synthetic=False),
                [])


class IndicatorMathTests(unittest.TestCase):
    def test_ema_seeds_from_series_start(self):
        # SMA seed over the first period values, then forward smoothing.
        # k = 2/(3+1) = 0.5; seed = (1+2+3)/3 = 2; next = 4*0.5 + 2*0.5 = 3.
        self.assertAlmostEqual(ema([1.0, 2.0, 3.0, 4.0], 3), 3.0)

    def test_ema_rejects_bad_period(self):
        with self.assertRaises(ValueError):
            ema([1.0, 2.0], 0)

    def test_atr_uses_high_low_not_close_only(self):
        # Flat closes but wide bars: true range must come from high/low.
        bars = [{"high": 110.0, "low": 90.0, "close": 100.0} for _ in range(5)]
        values = compute_atr(bars, period=2)
        self.assertGreater(values[-1], 15.0)

    def test_atr_warmup_is_zero(self):
        bars = [{"high": 101.0, "low": 99.0, "close": 100.0} for _ in range(5)]
        values = compute_atr(bars, period=3)
        self.assertEqual(values[0], 0.0)
        self.assertEqual(values[1], 0.0)

    def test_volume_profile_includes_close_at_top_boundary(self):
        # close == total_high previously fell out of the last bin (idx == n).
        bars = [
            {"high": 10.0, "low": 10.0, "close": 10.0, "volume": 1.0},
            {"high": 20.0, "low": 10.0, "close": 20.0, "volume": 1.0},
        ]
        profile = compute_volume_profile(bars, num_bins=50)
        self.assertAlmostEqual(profile["total_volume"], 2.0)


class ChartApiTests(unittest.TestCase):
    def test_bars_param_truncates_series(self):
        result = app_mod.api_chart(dataset="btc", tf="1d", bars=40)
        self.assertEqual(_status(result), 200)
        body = _json(result)
        self.assertEqual(len(body["prices"]), 40)
        self.assertEqual(body["bars"], 40)

    def test_bars_param_rejects_out_of_range(self):
        for bad in (0, 366, -5):
            result = app_mod.api_chart(dataset="btc", tf="1d", bars=bad)
            self.assertEqual(_status(result), 400)

    def test_fib_retracement_drawing_spec_renders(self):
        result = app_mod.api_chart(dataset="btc", tf="1d",
                                   drawings="fib_retracement:110:90")
        self.assertEqual(_status(result), 200)
        drawings = _json(result)["drawings"]
        self.assertEqual(len(drawings), 1)
        self.assertNotIn("error", drawings[0])
        prices = [lvl["price"] for lvl in drawings[0]["data"]]
        self.assertAlmostEqual(max(prices), 110.0)
        self.assertAlmostEqual(min(prices), 90.0)

    def test_unknown_dataset_is_503_not_synthetic(self):
        result = app_mod.api_chart(dataset="mystery_coin", tf="1d")
        self.assertEqual(_status(result), 503)

    def test_renko_down_bricks_have_open_above_close(self):
        closes = [100.0, 99.0, 97.0, 95.0, 93.0, 91.0, 89.0, 87.0]
        prices = [{"date": datetime(2024, 1, 1) + timedelta(days=i),
                   "open": c, "high": c + 0.5, "low": c - 0.5, "close": c,
                   "volume": 1.0} for i, c in enumerate(closes)]
        bricks = to_renko(prices, brick_size=1.0)
        down = [b for b in bricks if b["direction"] == "down"]
        self.assertTrue(down)
        for b in down:
            self.assertGreater(b["open"], b["close"])
        # Transform length is not the source-bar length; the UI must not
        # assume equality.
        transformed = transform_chart(prices, "renko")
        self.assertTrue(any(b["direction"] == "up" or b["direction"] == "down"
                            for b in transformed))

    def test_chart_source_disclosed_for_offline_fallback(self):
        with patch.object(app_mod, "fetch_live_series", return_value=[]):
            result = app_mod.api_chart(dataset="btc_live", tf="1d")
        self.assertEqual(_status(result), 200)
        body = _json(result)
        self.assertFalse(body["is_live"])
        self.assertIn("synthetic", body["source"])


class BacktestApiTests(unittest.TestCase):
    def test_invalid_mode_rejected(self):
        result = app_mod.api_backtest(dataset="btc", mode="turbo")
        self.assertEqual(_status(result), 400)

    def test_unknown_dataset_rejected(self):
        result = app_mod.api_backtest(dataset="mystery")
        self.assertEqual(_status(result), 400)

    def test_start_after_end_rejected(self):
        result = app_mod.api_backtest(dataset="btc", start="2024-06-01",
                                      end="2024-01-01")
        self.assertEqual(_status(result), 400)

    def test_empty_range_returns_503_not_crash(self):
        result = app_mod.api_backtest(dataset="btc", start="2030-01-01",
                                      end="2030-02-01")
        self.assertEqual(_status(result), 503)

    def test_live_dataset_feed_down_returns_503(self):
        with patch.object(app_mod, "fetch_live_series", return_value=[]):
            result = app_mod.api_backtest(dataset="btc_live", mode="live")
        self.assertEqual(_status(result), 503)

    def test_historical_live_feed_down_returns_503(self):
        with patch.object(app_mod, "fetch_historical_series", return_value=[]):
            result = app_mod.api_backtest(dataset="btc_live", mode="historical",
                                          start="2024-01-01", end="2024-03-01")
        self.assertEqual(_status(result), 503)

    def test_synthetic_backtest_still_runs(self):
        result = app_mod.api_backtest(dataset="btc", mode="historical",
                                      start="2024-01-01", end="2024-06-01")
        self.assertEqual(_status(result), 200)
        body = _json(result)
        self.assertIn("report", body)
        self.assertGreaterEqual(
            (datetime.fromisoformat(body["range"]["end"])
             - datetime.fromisoformat(body["range"]["start"])).days, 100)


class LiveSessionTests(unittest.TestCase):
    def tearDown(self):
        app_mod._live_sessions.clear()

    def test_synthetic_dataset_rejected(self):
        result = app_mod.api_live_session(dataset="btc", tf="1h")
        self.assertEqual(_status(result), 400)

    def test_unknown_dataset_rejected(self):
        result = app_mod.api_live_session(dataset="mystery", tf="1h")
        self.assertEqual(_status(result), 400)

    def test_live_dataset_without_tick_fails_503(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(app_mod, "fetch_live_series",
                                             return_value=[]))
            stack.enter_context(patch.object(app_mod, "fetch_live_price",
                                             return_value=None))
            result = app_mod.api_live_session(dataset="btc_live", tf="1h")
        self.assertEqual(_status(result), 503)


class DirectionApiTests(unittest.TestCase):
    def test_offline_fallback_is_labelled_not_live(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(app_mod, "fetch_live_series",
                                             return_value=[]))
            stack.enter_context(patch.object(app_mod, "fetch_panchang",
                                             return_value=None))
            result = app_mod.api_direction(dataset="btc_live", tf="1d", days=30)
        self.assertEqual(_status(result), 200)
        body = _json(result)
        self.assertFalse(body["is_live"])
        self.assertIn("synthetic", body["source"])
        self.assertGreater(body["bars"], 0)


class UploadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_dir = app_mod.UPLOAD_DIR
        app_mod.UPLOAD_DIR = Path(self._tmp.name)
        app_mod._uploads.clear()

    def tearDown(self):
        app_mod.UPLOAD_DIR = self._old_dir
        app_mod._uploads.clear()
        self._tmp.cleanup()

    @staticmethod
    def _upload(content: bytes, filename: str):
        uf = UploadFile(file=io.BytesIO(content), filename=filename)
        return asyncio.run(app_mod.api_upload(uf))

    def test_reserved_names_rejected(self):
        for name in ("btc.csv", "eth_live.csv", "---.csv"):
            resp = self._upload(b"date,close\n2024-01-01,1\n", name)
            self.assertEqual(_status(resp), 400, name)

    def test_invalid_content_rejected_and_no_file_left(self):
        resp = self._upload(b"not,a,valid,table\n1,2,3,4\n", "bad.csv")
        self.assertEqual(_status(resp), 400)
        self.assertEqual(list(app_mod.UPLOAD_DIR.iterdir()), [])

    def test_valid_upload_sanitized_name(self):
        csv = b"date,close\n2024-01-01,10\n2024-01-02,11\n"
        resp = self._upload(csv, "My Data (1).csv")
        body = _json(resp)
        self.assertTrue(body["ok"])
        self.assertEqual(body["dataset"], "My_Data_1")
        self.assertEqual(body["rows"], 2)
        self.assertTrue((app_mod.UPLOAD_DIR / "My_Data_1.csv").exists())
        self.assertIn("My_Data_1", app_mod._uploads)

    def test_oversized_upload_rejected(self):
        huge = b"x" * (app_mod.MAX_CSV_BYTES + 1)
        resp = self._upload(huge, "huge.csv")
        self.assertEqual(_status(resp), 400)
        self.assertEqual(list(app_mod.UPLOAD_DIR.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

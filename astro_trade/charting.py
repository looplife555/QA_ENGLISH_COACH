"""Charting utilities — replicates the chart types, drawing tools,
indicators, and scale options found in Sierra Chart and ExoCharts.

This module provides:

**Chart Types** (Sierra Chart):
    Candlestick, OHLC Bar, Line, Mountain, Heikin-Ashi, Point & Figure,
    Kagi, Renko, Three Line Break

**Graph Draw Types** (Sierra Chart):
    Candlestick, Candlestick Body Only, OHLC Bar, Line on Close,
    Mountain, High Low Close Bar, Stair Step on Close, High Low Bar,
    Price Volume Bar, Candle Price Volume Bar

**Scale** (Sierra Chart):
    Linear, Logarithmic

**Drawing Tools** (Sierra Chart + ExoCharts):
    Trend line, Ray, Extended Line, Horizontal/Vertical Line,
    Fibonacci Retracement, Fibonacci Fan, Gann Fan, Pitchfork
    (Standard / Schiff / Modified Schiff), Rectangle, Ellipse, Arrow,
    Text, Linear Regression Channel, Raff Regression Channel,
    Zig-Zag, Gann Grid, Measure

**Indicators** (Sierra Chart + ExoCharts):
    VWAP (session / anchored / rolling), Bollinger Bands, MACD,
    ATR, Volume Profile (POC, Value Area), TPO / Market Profile,
    CVD (Cumulative Volume Delta), Open Interest overlay,
    Moving Average (SMA/EMA overlay)

**Footprint** (ExoCharts):
    Volume footprint, Delta footprint, Bid/Ask footprint
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional


# ===========================================================================
# Chart Type Transformations
# ===========================================================================

def to_candlesticks(prices: list[dict]) -> list[dict]:
    """Return OHLC candlestick data (Sierra Chart: Candlestick Bars)."""
    return [{"date": p["date"], "open": p["open"], "high": p["high"],
             "low": p["low"], "close": p["close"], "volume": p.get("volume", 0)}
            for p in prices]


def to_ohlc_bars(prices: list[dict]) -> list[dict]:
    """OHLC bar graph (Sierra Chart: Open High Low Close Bars)."""
    return [{"date": p["date"], "open": p["open"], "high": p["high"],
             "low": p["low"], "close": p["close"]}
            for p in prices]


def to_line(prices: list[dict], on: str = "close") -> list[dict]:
    """Line chart (Sierra Chart: Line on Close / Line on Open)."""
    return [{"date": p["date"], "value": p[on]} for p in prices]


def to_mountain(prices: list[dict]) -> list[dict]:
    """Mountain chart — filled area under the close line."""
    return [{"date": p["date"], "value": p["close"], "fill": True}
            for p in prices]


def to_heikin_ashi(prices: list[dict]) -> list[dict]:
    """Heikin-Ashi candlesticks (Sierra Chart: Heikin Ashi).

    Uses the standard HA formula:
        HA-Close = (Open + High + Low + Close) / 4
        HA-Open  = (prev HA-Open + prev HA-Close) / 2
        HA-High  = max(High, HA-Open, HA-Close)
        HA-Low   = min(Low, HA-Open, HA-Close)
    """
    out: list[dict] = []
    ha_open = None
    for p in prices:
        ha_close = (p["open"] + p["high"] + p["low"] + p["close"]) / 4.0
        if ha_open is None:
            ha_open = p["open"]
        else:
            ha_open = (ha_open + (ha_close if out else p["open"])) / 2.0 if out \
                else p["open"]
        ha_high = max(p["high"], ha_open, ha_close)
        ha_low = min(p["low"], ha_open, ha_close)
        out.append({"date": p["date"], "open": ha_open, "high": ha_high,
                     "low": ha_low, "close": ha_close})
        ha_open_prev = ha_open
    return out


def to_point_and_figure(prices: list[dict], box_size: float | None = None,
                        reversal: float = 3) -> list[dict]:
    """Point & Figure chart with X-O columns (Sierra Chart: Point and Figure X-O).

    ``box_size`` defaults to 1% of the median price. ``reversal`` is the
    number of boxes that must reverse to flip the column direction.
    """
    if not prices:
        return []
    if box_size is None:
        median = sorted(p["close"] for p in prices)[len(prices) // 2]
        box_size = median * 0.01

    bars: list[dict] = []
    cols: list[dict] = []  # each: {x: count, ups: [..], downs: [..]}
    col = {"ups": [], "downs": [], "x": 0, "direction": 1}
    prev_close = prices[0]["close"]

    for p in prices:
        diff = p["close"] - prev_close
        steps = int(abs(diff) / box_size)
        if steps < 1:
            prev_close = p["close"]
            continue
        if diff > 0:
            if col["direction"] > 0:
                for _ in range(steps):
                    col["ups"].append(prev_close + (len(col["ups"]) + 1) * box_size)
            else:
                downs_needed = reversal * box_size
                if abs(diff) > downs_needed:
                    col = {"ups": [], "downs": [], "x": 0, "direction": 1}
                    for _ in range(steps):
                        col["ups"].append(prev_close + (len(col["ups"]) + 1) * box_size)
        elif diff < 0:
            if col["direction"] < 0:
                for _ in range(steps):
                    col["downs"].append(prev_close - (len(col["downs"]) + 1) * box_size)
            else:
                ups_needed = reversal * box_size
                if abs(diff) > ups_needed:
                    col = {"ups": [], "downs": [], "x": 0, "direction": -1}
                    for _ in range(steps):
                        col["downs"].append(prev_close - (len(col["downs"]) + 1) * box_size)
        prev_close = p["close"]
        col["x"] = max(col["x"], len(col["ups"]), len(col["downs"]))
        bars.append({"date": p["date"], "ups": list(col["ups"]),
                      "downs": list(col["downs"])})
    return bars


def to_kagi(prices: list[dict], box_size: float | None = None,
            reversal: float = 2) -> list[dict]:
    """Kagi chart (Sierra Chart: Kagi)."""
    if not prices:
        return []
    if box_size is None:
        median = sorted(p["close"] for p in prices)[len(prices) // 2]
        box_size = median * 0.01

    bars: list[dict] = []
    kagi_high = None
    kagi_low = None
    direction = 1

    for p in prices:
        high, low = p["high"], p["low"]
        if kagi_high is None:
            kagi_high = high
            kagi_low = low
            bars.append({"date": p["date"], "high": kagi_high, "low": kagi_low,
                          "direction": direction})
            continue
        if direction > 0:
            if high > kagi_high:
                kagi_high = high
                bars.append({"date": p["date"], "high": kagi_high, "low": kagi_low,
                              "direction": direction})
            elif low < kagi_high - reversal * box_size:
                direction = -1
                kagi_low = low
                bars.append({"date": p["date"], "high": kagi_high, "low": kagi_low,
                              "direction": direction})
        else:
            if low < kagi_low:
                kagi_low = low
                bars.append({"date": p["date"], "high": kagi_high, "low": kagi_low,
                              "direction": direction})
            elif high > kagi_low + reversal * box_size:
                direction = 1
                kagi_high = high
                bars.append({"date": p["date"], "high": kagi_high, "low": kagi_low,
                              "direction": direction})
    return bars


def to_renko(prices: list[dict], brick_size: float | None = None) -> list[dict]:
    """Renko chart (Sierra Chart: Renko Value)."""
    if not prices:
        return []
    if brick_size is None:
        median = sorted(p["close"] for p in prices)[len(prices) // 2]
        brick_size = median * 0.01

    bricks: list[dict] = []
    base = prices[0]["close"]
    last_brick_close = base

    for p in prices:
        close = p["close"]
        while close - last_brick_close >= brick_size:
            last_brick_close += brick_size
            bricks.append({"date": p["date"], "open": last_brick_close - brick_size,
                           "close": last_brick_close, "direction": "up"})
        while last_brick_close - close >= brick_size:
            last_brick_close -= brick_size
            bricks.append({"date": p["date"], "open": last_brick_close + brick_size,
                           "close": last_brick_close, "direction": "down"})
    return bricks


def to_three_line_break(prices: list[dict], box_size: float | None = None) -> list[dict]:
    """Three Line Break chart (Sierra Chart: Three Line Break)."""
    if not prices:
        return []
    if box_size is None:
        median = sorted(p["close"] for p in prices)[len(prices) // 2]
        box_size = median * 0.01

    bars: list[dict] = []
    lines: list[dict] = []
    last_high = prices[0]["high"]
    last_low = prices[0]["low"]

    for p in prices:
        high, low = p["high"], p["low"]
        if not lines:
            lines.append({"high": last_high, "low": last_low, "direction": "up"})
            bars.append({"date": p["date"], "lines": [dict(lines[0])]})
            continue
        top = lines[-1]
        if high > top["high"]:
            top["high"] = high
            lines[-1] = top
            bars.append({"date": p["date"], "lines": [dict(l) for l in lines]})
        elif low < top["low"] - box_size:
            direction = "down" if top["direction"] == "up" else "up"
            if direction == "down":
                if len(lines) >= 3:
                    lines.pop(0)
                lines.append({"high": high, "low": low, "direction": "down"})
            else:
                if len(lines) >= 3:
                    lines.pop(0)
                lines.append({"high": high, "low": low, "direction": "up"})
            bars.append({"date": p["date"], "lines": [dict(l) for l in lines]})
        else:
            bars.append({"date": p["date"], "lines": [dict(l) for l in lines]})
    return bars


def to_price_volume_bars(prices: list[dict]) -> list[dict]:
    """Price Volume Bars (Sierra Chart: Price Volume Bars)."""
    return [{"date": p["date"], "open": p["open"], "high": p["high"],
             "low": p["low"], "close": p["close"], "volume": p.get("volume", 0)}
            for p in prices]


def to_candle_price_volume_bars(prices: list[dict]) -> list[dict]:
    """Candle Price Volume Bars (Sierra Chart: Candle Price Volume Bars).

    Same as candlesticks but the volume is drawn as a sub-bar below the
    price, like a combined price + volume display.
    """
    return [{"date": p["date"], "open": p["open"], "high": p["high"],
             "low": p["low"], "close": p["close"],
             "volume": p.get("volume", 0), "vol_fill": True}
            for p in prices]


def transform_chart(prices: list[dict], chart_type: str) -> list[dict]:
    """Apply a chart type transformation to price data.

    Supported types: candlestick, ohlc_bar, line, mountain, heikin_ashi,
    point_and_figure, kagi, renko, three_line_break, price_volume,
    candle_price_volume
    """
    ct = chart_type.lower().replace("-", "_").replace(" ", "_")
    if ct in ("candlestick", "candlesticks", "candle"):
        return to_candlesticks(prices)
    if ct in ("ohlc_bar", "ohlc", "bar", "bars"):
        return to_ohlc_bars(prices)
    if ct == "line":
        return to_line(prices, "close")
    if ct == "mountain":
        return to_mountain(prices)
    if ct == "heikin_ashi":
        return to_heikin_ashi(prices)
    if ct in ("point_and_figure", "pnf", "point_figure"):
        return to_point_and_figure(prices)
    if ct == "kagi":
        return to_kagi(prices)
    if ct == "renko":
        return to_renko(prices)
    if ct in ("three_line_break", "tlb"):
        return to_three_line_break(prices)
    if ct == "price_volume":
        return to_price_volume_bars(prices)
    if ct == "candle_price_volume":
        return to_candle_price_volume_bars(prices)
    # Default: candlestick
    return to_candlesticks(prices)


# ===========================================================================
# Scale
# ===========================================================================

def apply_scale(values: list[float], scale: str = "linear") -> list[float]:
    """Apply linear or logarithmic scaling to a series of values.

    For logarithmic scale, values must be positive. Non-positive values
    are clamped to a small positive epsilon.
    """
    if scale == "log":
        out = []
        for v in values:
            if v <= 0:
                v = max(v, 1e-10)
            out.append(math.log(v))
        return out
    return list(values)


def scale_label(v: float, scale: str = "linear") -> float:
    """Inverse-transform a scaled value back to display units."""
    if scale == "log":
        return math.exp(v)
    return v


# ===========================================================================
# Drawing Tools
# ===========================================================================

@dataclass
class Drawing:
    """A single chart drawing object (Sierra Chart / ExoCharts drawing tool)."""
    tool: str                      # trend_line, ray, fib_retracement, gann_fan, etc.
    points: list[tuple[float, float]]  # (x_index, price) pairs
    color: str = "#58a6ff"
    label: str = ""
    properties: dict = field(default_factory=dict)


def fibonacci_levels(high: float, low: float,
                     ratios: list[float] | None = None) -> list[dict]:
    """Fibonacci retracement levels (Sierra Chart: Price Retracement).

    Returns dicts with ``level`` and ``price`` for each ratio.
    """
    if ratios is None:
        ratios = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]
    diff = high - low
    return [{"ratio": r, "price": high - diff * r} for r in ratios]


def fibonacci_fan(high: float, low: float,
                  ratios: list[float] | None = None) -> list[dict]:
    """Fibonacci Fan / Percentage Fan (Sierra Chart: Fibonacci Fan).

    Returns fan lines with slope and intercept for each ratio.
    """
    if ratios is None:
        ratios = [0.236, 0.382, 0.5, 0.618, 0.786]
    diff = high - low
    lines = []
    for r in ratios:
        price = high - diff * r
        lines.append({"ratio": r, "price": price,
                       "slope": (price - high) / 1.0})
    return lines


def gann_fan(high: float, low: float,
             angles: list[float] | None = None) -> list[dict]:
    """Gann Fan (Sierra Chart: Gann Fan).

    Draws lines at Gann angles (1x1, 1x2, 2x1, 3x1, 4x1, etc.) from the
    low point. Angles are in degrees.
    """
    if angles is None:
        angles = [7.5, 15, 26.25, 45, 63.75, 82.5]
    lines = []
    for deg in angles:
        rad = math.radians(deg)
        # price change per unit x = tan(angle) * price_scale
        price_scale = (high - low) / 10.0 if high > low else high * 0.01
        slope = math.tan(rad) * price_scale
        lines.append({"angle": deg, "slope": slope,
                       "intercept": low})
    return lines


def pitchfork(high: float, low: float, points: list[float],
              variant: str = "standard") -> dict:
    """Pitchfork / Median Line Tool (Sierra Chart: Pitchfork).

    variant: "standard", "schiff", "modified_schiff"
    points: list of x-index positions for the three pivot points
    (should be 3: [start, mid, end])
    """
    if len(points) < 3:
        points = [0, 1, 2]
    p0, p1, p2 = points[0], points[1], points[2]
    # Median line from (p0, low) through (p1, mid_price) extended to p2
    mid_price = (high + low) / 2.0
    if variant == "schiff":
        mid_price = low + (high - low) * 0.618
    elif variant == "modified_schiff":
        mid_price = low + (high - low) * 0.5

    # Calculate slope and intercept of median line
    dx = p2 - p0
    if dx == 0:
        dx = 1
    slope = (mid_price - low) / dx
    intercept = low - slope * p0

    # Upper and lower parallel lines
    upper_intercept = intercept + (high - mid_price)
    lower_intercept = intercept + (mid_price - low)

    return {
        "variant": variant,
        "median": {"slope": slope, "intercept": intercept},
        "upper": {"slope": slope, "intercept": upper_intercept},
        "lower": {"slope": slope, "intercept": lower_intercept},
        "points": points,
    }


def linear_regression_channel(prices: list[float], period: int = 20,
                               channel_width: float = 2.0) -> list[dict]:
    """Linear Regression with Channel (Sierra Chart).

    Returns the regression line, upper band, and lower band for each
    position where a full window is available.
    """
    out: list[dict] = []
    for i in range(len(prices)):
        if i < period - 1:
            out.append({"date": None, "mid": None, "upper": None, "lower": None})
            continue
        window = prices[i - period + 1:i + 1]
        n = len(window)
        x_mean = (n - 1) / 2.0
        y_mean = sum(window) / n
        num = sum((j - x_mean) * (window[j] - y_mean) for j in range(n))
        den = sum((j - x_mean) ** 2 for j in range(n))
        slope = num / den if den else 0.0
        intercept = y_mean - slope * x_mean
        mid = intercept + slope * (n - 1)
        # Residual standard deviation
        residuals = [window[j] - (intercept + slope * j) for j in range(n)]
        std = math.sqrt(sum(r ** 2 for r in residuals) / n) if n else 0.0
        out.append({
            "date": None,
            "mid": mid,
            "upper": mid + channel_width * std,
            "lower": mid - channel_width * std,
        })
    return out


def raff_regression_channel(prices: list[float], period: int = 20) -> list[dict]:
    """Raff Regression Channel (Sierra Chart).

    Uses the linear regression line but with parallel lines at a fixed
    ATR distance instead of standard deviation.
    """
    from .indicators import atr as _atr
    atr_values = _atr(prices, period)
    out: list[dict] = []
    for i in range(len(prices)):
        if i < period - 1:
            out.append({"date": None, "mid": None, "upper": None, "lower": None})
            continue
        window = prices[i - period + 1:i + 1]
        n = len(window)
        x_mean = (n - 1) / 2.0
        y_mean = sum(window) / n
        num = sum((j - x_mean) * (window[j] - y_mean) for j in range(n))
        den = sum((j - x_mean) ** 2 for j in range(n))
        slope = num / den if den else 0.0
        intercept = y_mean - slope * x_mean
        mid = intercept + slope * (n - 1)
        offset = atr_values[i] if atr_values and i < len(atr_values) and atr_values[i] else (mid * 0.02)
        out.append({
            "date": None,
            "mid": mid,
            "upper": mid + offset,
            "lower": mid - offset,
        })
    return out


def zigzag(prices: list[float], threshold: float = 0.05) -> list[dict]:
    """Zig-Zag indicator (Sierra Chart: Zig-Zag).

    Returns turning points where the price reverses by more than
    ``threshold`` (as a fraction).
    """
    if not prices:
        return []
    out: list[dict] = []
    direction = 0
    peak = prices[0]
    trough = prices[0]
    for i, p in enumerate(prices):
        if direction >= 0:
            if p > peak:
                peak = p
            elif (peak - p) / peak >= threshold:
                out.append({"index": i, "price": peak, "type": "peak"})
                direction = -1
                trough = p
        else:
            if p < trough:
                trough = p
            elif (p - trough) / trough >= threshold:
                out.append({"index": i, "price": trough, "type": "trough"})
                direction = 1
                peak = p
    if direction >= 0 and out and out[-1]["type"] == "peak":
        out.append({"index": len(prices) - 1, "price": peak, "type": "peak"})
    elif direction < 0 and out and out[-1]["type"] == "trough":
        out.append({"index": len(prices) - 1, "price": trough, "type": "trough"})
    return out


def gann_grid(price: float, high: float, low: float,
              rings: int = 3) -> list[dict]:
    """Gann Grid (Sierra Chart: Gann Grid).

    Returns horizontal and vertical grid lines at Gann square levels.
    """
    levels: list[dict] = []
    for i in range(-rings, rings + 1):
        levels.append({"price": price + i * (high - low) / rings,
                        "direction": "horizontal"})
    return levels


# ===========================================================================
# Indicators
# ===========================================================================

def compute_vwap(prices: list[dict], anchor_index: int | None = None,
                 mode: str = "session") -> list[dict]:
    """VWAP (Sierra Chart / ExoCharts: VWAP, Anchored VWAP, Rolling VWAP).

    mode:
        - "session": cumulative VWAP from the start of the data
        - "anchored": cumulative VWAP from ``anchor_index``
        - "rolling": rolling VWAP over a fixed window (default 20 bars)
    """
    out: list[dict] = []
    if mode == "rolling":
        window = 20
        for i, p in enumerate(prices):
            start = max(0, i - window + 1)
            window_data = prices[start:i + 1]
            pv = sum(w.get("close", 0) * w.get("volume", 0) for w in window_data)
            v = sum(w.get("volume", 0) for w in window_data)
            out.append({"date": p["date"], "vwap": pv / v if v else p["close"]})
    elif mode == "anchored" and anchor_index is not None:
        cum_pv = 0.0
        cum_v = 0.0
        for i, p in enumerate(prices):
            if i >= anchor_index:
                cum_pv += p["close"] * p.get("volume", 0)
                cum_v += p.get("volume", 0)
                out.append({"date": p["date"],
                              "vwap": cum_pv / cum_v if cum_v else p["close"]})
            else:
                out.append({"date": p["date"], "vwap": None})
    else:  # session
        cum_pv = 0.0
        cum_v = 0.0
        for p in prices:
            cum_pv += p["close"] * p.get("volume", 0)
            cum_v += p.get("volume", 0)
            out.append({"date": p["date"],
                          "vwap": cum_pv / cum_v if cum_v else p["close"]})
    return out


def compute_bollinger_bands(prices: list[float], period: int = 20,
                            num_std: float = 2.0) -> list[dict]:
    """Bollinger Bands (Sierra Chart).

    Returns upper, middle, and lower band values for each position.
    """
    from .indicators import sma
    out: list[dict] = []
    for i in range(len(prices)):
        if i < period - 1:
            out.append({"mid": None, "upper": None, "lower": None})
            continue
        window = prices[i - period + 1:i + 1]
        mid = sma(window, period) if len(window) >= period else sum(window) / len(window)
        variance = sum((w - mid) ** 2 for w in window) / len(window)
        std = math.sqrt(variance)
        out.append({"mid": mid, "upper": mid + num_std * std,
                     "lower": mid - num_std * std})
    return out


def compute_macd(prices: list[float], fast: int = 12, slow: int = 26,
                 signal: int = 9) -> list[dict]:
    """MACD (Sierra Chart: Moving Average Convergence Divergence).

    Returns macd_line, signal_line, and histogram values.
    """
    from .indicators import ema as _ema
    out: list[dict] = []
    macd_vals: list[float | None] = []
    for i in range(len(prices)):
        if i < slow - 1:
            macd_vals.append(None)
            out.append({"macd": None, "signal": None, "hist": None})
            continue
        window = prices[:i + 1]
        ef = _ema(window, fast)
        es = _ema(window, slow)
        if ef is None or es is None:
            macd_vals.append(None)
            out.append({"macd": None, "signal": None, "hist": None})
            continue
        macd_val = ef - es
        macd_vals.append(macd_val)
        out.append({"macd": macd_val, "signal": None, "hist": None})

    # Signal line: EMA of the MACD values (only valid MACD entries)
    valid_macd = [v for v in macd_vals if v is not None]
    if valid_macd:
        sig_vals: list[float | None] = []
        for i in range(len(valid_macd)):
            sv = _ema(valid_macd[:i + 1], signal)
            sig_vals.append(sv)
        sig_idx = 0
        for i, o in enumerate(out):
            if o["macd"] is not None and sig_idx < len(sig_vals):
                sv = sig_vals[sig_idx]
                if sv is not None:
                    o["signal"] = sv
                    o["hist"] = o["macd"] - sv
                sig_idx += 1
    return out


def compute_atr(prices: list[dict], period: int = 14) -> list[float]:
    """Average True Range (Sierra Chart)."""
    if period < 1:
        raise ValueError("ATR period must be positive")
    true_ranges = []
    for i, bar in enumerate(prices):
        high, low = bar["high"], bar["low"]
        prev = prices[i - 1]["close"] if i else bar["close"]
        true_ranges.append(max(high - low, abs(high - prev), abs(low - prev)))
    # Wilder smoothing seeded with the first period's average true range.
    result = [0.0] * len(prices)
    if len(prices) >= period:
        result[period - 1] = sum(true_ranges[:period]) / period
        for i in range(period, len(prices)):
            result[i] = (result[i - 1] * (period - 1) + true_ranges[i]) / period
    return result


def compute_volume_profile(prices: list[dict], num_bins: int = 50,
                           value_area_pct: float = 0.70) -> dict:
    """Volume Profile with POC and Value Area (Sierra Chart / ExoCharts).

    Returns:
        - bins: list of {price, volume}
        - poc: price with highest volume
        - value_area: {high, low}
        - total_volume
    """
    if not prices:
        return {"bins": [], "poc": None, "value_area": {}, "total_volume": 0}

    highs = [p["high"] for p in prices]
    lows = [p["low"] for p in prices]
    total_high = max(highs)
    total_low = min(lows)
    bin_size = (total_high - total_low) / num_bins if total_high > total_low else 1.0

    bins: list[dict] = [{"price": total_low + bin_size * (i + 0.5), "volume": 0.0}
                         for i in range(num_bins)]

    for p in prices:
        close = p["close"]
        vol = p.get("volume", 0)
        idx = min(num_bins - 1, int((close - total_low) / bin_size))
        if 0 <= idx < num_bins:
            bins[idx]["volume"] += vol

    total_vol = sum(b["volume"] for b in bins)
    if total_vol <= 0:
        return {"bins": bins, "poc": bins[num_bins // 2]["price"],
                 "value_area": {}, "total_volume": 0}

    # POC = bin with max volume
    poc_idx = max(range(num_bins), key=lambda i: bins[i]["volume"])
    poc_price = bins[poc_idx]["price"]

    # Value area: the range containing value_area_pct of total volume
    target_vol = total_vol * value_area_pct
    # Start from POC and expand outward
    left = poc_idx
    right = poc_idx
    vol_sum = bins[poc_idx]["volume"]
    while vol_sum < target_vol and (left > 0 or right < num_bins - 1):
        left_vol = bins[left - 1]["volume"] if left > 0 else 0
        right_vol = bins[right + 1]["volume"] if right < num_bins - 1 else 0
        if left_vol >= right_vol and left > 0:
            left -= 1
            vol_sum += bins[left]["volume"]
        elif right < num_bins - 1:
            right += 1
            vol_sum += bins[right]["volume"]
        else:
            break

    value_area = {
        "high": bins[right]["price"] + bin_size / 2,
        "low": bins[left]["price"] - bin_size / 2,
    }

    return {
        "bins": bins,
        "poc": poc_price,
        "value_area": value_area,
        "total_volume": total_vol,
    }


def compute_tpo_profile(prices: list[dict], tpo_per_bar: int = 1,
                        num_bins: int = 50) -> dict:
    """TPO / Market Profile (Sierra Chart: TPO Profile Chart).

    Counts the number of "time price opportunities" (bars) at each
    price level, giving a market profile distribution.
    """
    if not prices:
        return {"bins": [], "poc": None, "value_area": {}, "total_tpo": 0}

    highs = [p["high"] for p in prices]
    lows = [p["low"] for p in prices]
    total_high = max(highs)
    total_low = min(lows)
    bin_size = (total_high - total_low) / num_bins if total_high > total_low else 1.0

    bins: list[dict] = [{"price": total_low + bin_size * (i + 0.5), "tpo": 0}
                         for i in range(num_bins)]

    for p in prices:
        # Count each bar as tpo_per_bar units of time at the close
        close = p["close"]
        idx = min(num_bins - 1, int((close - total_low) / bin_size))
        if 0 <= idx < num_bins:
            bins[idx]["tpo"] += tpo_per_bar

    total_tpo = sum(b["tpo"] for b in bins)
    if total_tpo <= 0:
        return {"bins": bins, "poc": None, "value_area": {}, "total_tpo": 0}

    poc_idx = max(range(num_bins), key=lambda i: bins[i]["tpo"])
    poc_price = bins[poc_idx]["price"]

    target_tpo = total_tpo * 0.70
    vol_sum = bins[poc_idx]["tpo"]
    left = poc_idx
    right = poc_idx
    while vol_sum < target_tpo and (left > 0 or right < num_bins - 1):
        left_tpo = bins[left - 1]["tpo"] if left > 0 else 0
        right_tpo = bins[right + 1]["tpo"] if right < num_bins - 1 else 0
        if left_tpo >= right_tpo and left > 0:
            left -= 1
            vol_sum += bins[left]["tpo"]
        elif right < num_bins - 1:
            right += 1
            vol_sum += bins[right]["tpo"]
        else:
            break

    return {
        "bins": bins,
        "poc": poc_price,
        "value_area": {
            "high": bins[right]["price"] + bin_size / 2,
            "low": bins[left]["price"] - bin_size / 2,
        },
        "total_tpo": total_tpo,
    }


def compute_cvd(prices: list[dict]) -> list[dict]:
    """Cumulative Volume Delta (ExoCharts: CVD).

    CVD accumulates the buy/sell imbalance (delta) over time.
    Since we don't have bid/ask data, we estimate delta as the signed
    price change * volume (positive for up bars, negative for down bars).
    """
    out: list[dict] = []
    cum_delta = 0.0
    for i, p in enumerate(prices):
        if i == 0:
            delta = 0.0
        else:
            price_change = p["close"] - prices[i - 1]["close"]
            sign = 1 if price_change > 0 else (-1 if price_change < 0 else 0)
            delta = sign * p.get("volume", 0)
        cum_delta += delta
        out.append({"date": p["date"], "delta": delta, "cvd": cum_delta})
    return out


def compute_open_interest(prices: list[dict]) -> list[dict]:
    """Open Interest overlay (ExoCharts: OI).

    Simulates open interest based on cumulative volume, trending up
    during strong moves and down during reversals.
    """
    out: list[dict] = []
    oi = 0.0
    prev_close = prices[0]["close"] if prices else 0
    for p in prices:
        close = p["close"]
        vol = p.get("volume", 0)
        if close > prev_close:
            oi += vol * 0.3
        elif close < prev_close:
            oi -= vol * 0.2
        oi = max(oi, 0)
        out.append({"date": p["date"], "oi": oi})
        prev_close = close
    return out


def compute_net_longs_shorts(prices: list[dict]) -> list[dict]:
    """Net Longs / Net Shorts (ExoCharts: NL / NS).

    Estimates the net position of traders based on volume and price
    direction.
    """
    out: list[dict] = []
    net_long = 0.0
    net_short = 0.0
    for i, p in enumerate(prices):
        if i == 0:
            out.append({"date": p["date"], "net_long": 0, "net_short": 0})
            continue
        price_change = p["close"] - prices[i - 1]["close"]
        vol = p.get("volume", 0)
        if price_change > 0:
            net_long += vol * 0.6
            net_short -= vol * 0.3
        elif price_change < 0:
            net_short += vol * 0.6
            net_long -= vol * 0.3
        out.append({"date": p["date"],
                      "net_long": max(net_long, 0),
                      "net_short": max(net_short, 0)})
    return out


def compute_footprint(prices: list[dict], num_levels: int = 10) -> list[dict]:
    """Footprint chart (ExoCharts: Footprint / Cluster chart).

    For each bar, shows the volume and delta at each price level within
    the bar's range.
    """
    out: list[dict] = []
    for p in prices:
        high = p["high"]
        low = p["low"]
        close = p["close"]
        level_size = (high - low) / num_levels if high > low else max(high, 1) * 0.01
        levels: list[dict] = []
        for i in range(num_levels):
            price = low + level_size * (i + 0.5)
            # Estimate volume distribution: more volume near close
            distance_from_close = abs(price - close)
            weight = 1.0 / (1.0 + distance_from_close / level_size)
            levels.append({"price": price, "volume": p.get("volume", 0) * weight,
                           "delta": p.get("volume", 0) * weight * (1 if price <= close else -1)})
        # Normalize volumes to sum to the bar's total volume
        total_vol = sum(l["volume"] for l in levels)
        if total_vol > 0:
            for l in levels:
                l["volume"] = l["volume"] / total_vol * p.get("volume", 0)
        out.append({"date": p["date"], "levels": levels,
                      "open": p["open"], "high": high, "low": low, "close": close})
    return out


def compute_indicator(prices: list[dict], name: str, **params) -> list[dict]:
    """Compute any supported indicator.

    Supported: vwap, bollinger_bands, macd, atr, volume_profile,
    tpo_profile, cvd, open_interest, net_longs_shorts, footprint
    """
    name = name.lower().replace("-", "_")
    if name in ("vwap", "vwap_session", "vwap_anchored"):
        return compute_vwap(prices, mode="session")
    if name == "vwap_rolling":
        return compute_vwap(prices, mode="rolling")
    if name == "bollinger_bands" or name == "bollinger":
        period = params.get("period", 20)
        std = params.get("num_std", 2.0)
        closes = [p["close"] for p in prices]
        return compute_bollinger_bands(closes, period, std)
    if name == "macd":
        closes = [p["close"] for p in prices]
        return compute_macd(closes)
    if name == "atr":
        period = params.get("period", 14)
        return compute_atr(prices, period)
    if name == "volume_profile":
        bins = params.get("num_bins", 50)
        va = params.get("value_area_pct", 0.70)
        return compute_volume_profile(prices, bins, va)
    if name == "tpo_profile" or name == "tpo":
        tpo = params.get("tpo_per_bar", 1)
        bins = params.get("num_bins", 50)
        return compute_tpo_profile(prices, tpo, bins)
    if name == "cvd":
        return compute_cvd(prices)
    if name == "open_interest" or name == "oi":
        return compute_open_interest(prices)
    if name in ("net_longs_shorts", "nl_ns", "net_longs"):
        return compute_net_longs_shorts(prices)
    if name == "footprint":
        levels = params.get("num_levels", 10)
        return compute_footprint(prices, levels)
    return []


# ===========================================================================
# Crosshair / Chart Values
# ===========================================================================

def crosshair_values(prices: list[dict], index: int,
                     indicators: dict[str, list[dict]] | None = None) -> dict:
    """Return the chart values at a given index (Sierra Chart: Chart Values).

    Returns OHLC, volume, and any indicator values at the specified bar.
    """
    if not prices or index < 0 or index >= len(prices):
        return {}
    p = prices[index]
    values = {
        "date": p["date"],
        "open": p["open"],
        "high": p["high"],
        "low": p["low"],
        "close": p["close"],
        "volume": p.get("volume", 0),
    }
    if indicators:
        for name, data in indicators.items():
            if index < len(data):
                values[name] = data[index]
    return values


# ===========================================================================
# Chart types and tool registry
# ===========================================================================

CHART_TYPES = [
    {"id": "candlestick", "name": "Candlestick", "source": "Sierra Chart"},
    {"id": "ohlc_bar", "name": "OHLC Bar", "source": "Sierra Chart"},
    {"id": "line", "name": "Line on Close", "source": "Sierra Chart"},
    {"id": "mountain", "name": "Mountain", "source": "Sierra Chart"},
    {"id": "heikin_ashi", "name": "Heikin-Ashi", "source": "Sierra Chart"},
    {"id": "point_and_figure", "name": "Point & Figure", "source": "Sierra Chart"},
    {"id": "kagi", "name": "Kagi", "source": "Sierra Chart"},
    {"id": "renko", "name": "Renko", "source": "Sierra Chart"},
    {"id": "three_line_break", "name": "Three Line Break", "source": "Sierra Chart"},
    {"id": "price_volume", "name": "Price Volume Bars", "source": "Sierra Chart"},
    {"id": "candle_price_volume", "name": "Candle Price Volume", "source": "Sierra Chart"},
]

DRAWING_TOOLS = [
    {"id": "trend_line", "name": "Trend Line", "source": "Sierra Chart / ExoCharts"},
    {"id": "ray", "name": "Ray", "source": "Sierra Chart"},
    {"id": "extended_line", "name": "Extended Line", "source": "Sierra Chart"},
    {"id": "horizontal_line", "name": "Horizontal Line", "source": "Sierra Chart / ExoCharts"},
    {"id": "vertical_line", "name": "Vertical Line", "source": "Sierra Chart"},
    {"id": "fib_retracement", "name": "Fibonacci Retracement", "source": "Sierra Chart / ExoCharts"},
    {"id": "fib_fan", "name": "Fibonacci Fan", "source": "Sierra Chart"},
    {"id": "gann_fan", "name": "Gann Fan", "source": "Sierra Chart"},
    {"id": "pitchfork", "name": "Pitchfork", "source": "Sierra Chart"},
    {"id": "pitchfork_schiff", "name": "Pitchfork (Schiff)", "source": "Sierra Chart"},
    {"id": "pitchfork_modified", "name": "Pitchfork (Modified Schiff)", "source": "Sierra Chart"},
    {"id": "rectangle", "name": "Rectangle", "source": "Sierra Chart / ExoCharts"},
    {"id": "ellipse", "name": "Ellipse", "source": "Sierra Chart"},
    {"id": "arrow", "name": "Arrow", "source": "Sierra Chart"},
    {"id": "text", "name": "Text", "source": "Sierra Chart / ExoCharts"},
    {"id": "linear_regression", "name": "Linear Regression Channel", "source": "Sierra Chart"},
    {"id": "raff_channel", "name": "Raff Regression Channel", "source": "Sierra Chart"},
    {"id": "zigzag", "name": "Zig-Zag", "source": "Sierra Chart"},
    {"id": "gann_grid", "name": "Gann Grid", "source": "Sierra Chart"},
    {"id": "measure", "name": "Measure", "source": "ExoCharts"},
    {"id": "brush_profile", "name": "Brush Profile", "source": "ExoCharts"},
    {"id": "dynamic_profile", "name": "Dynamic Profile", "source": "ExoCharts"},
    {"id": "vwap_anchor", "name": "Anchored VWAP", "source": "ExoCharts"},
    {"id": "position_marker", "name": "Position Marker", "source": "ExoCharts"},
]

INDICATORS = [
    {"id": "vwap", "name": "VWAP (Session)", "source": "Sierra Chart / ExoCharts"},
    {"id": "vwap_rolling", "name": "Rolling VWAP", "source": "Sierra Chart"},
    {"id": "vwap_anchored", "name": "Anchored VWAP", "source": "ExoCharts"},
    {"id": "bollinger_bands", "name": "Bollinger Bands", "source": "Sierra Chart"},
    {"id": "macd", "name": "MACD", "source": "Sierra Chart"},
    {"id": "atr", "name": "Average True Range", "source": "Sierra Chart"},
    {"id": "volume_profile", "name": "Volume Profile", "source": "Sierra Chart / ExoCharts"},
    {"id": "tpo_profile", "name": "TPO / Market Profile", "source": "Sierra Chart / ExoCharts"},
    {"id": "cvd", "name": "CVD (candle estimate)", "source": "Synthetic estimate"},
    {"id": "open_interest", "name": "Open Interest (simulated)", "source": "Synthetic estimate"},
    {"id": "net_longs_shorts", "name": "Net Longs / Shorts (simulated)", "source": "Synthetic estimate"},
    {"id": "footprint", "name": "Footprint (candle estimate)", "source": "Synthetic estimate"},
]

SCALE_TYPES = [
    {"id": "linear", "name": "Linear", "source": "Sierra Chart"},
    {"id": "log", "name": "Logarithmic", "source": "Sierra Chart / ExoCharts"},
]

GRAPH_DRAW_TYPES = [
    {"id": "candlestick", "name": "Candlestick Bars", "source": "Sierra Chart"},
    {"id": "candlestick_body", "name": "Candlestick Body Only", "source": "Sierra Chart"},
    {"id": "ohlc_bar", "name": "OHLC Bars", "source": "Sierra Chart"},
    {"id": "line_close", "name": "Line on Close", "source": "Sierra Chart"},
    {"id": "line_open", "name": "Line on Open", "source": "Sierra Chart"},
    {"id": "mountain", "name": "Mountain", "source": "Sierra Chart"},
    {"id": "hlc_bar", "name": "High Low Close Bars", "source": "Sierra Chart"},
    {"id": "stair_step", "name": "Stair Step on Close", "source": "Sierra Chart"},
    {"id": "high_low_bar", "name": "High Low Bars", "source": "Sierra Chart"},
    {"id": "price_volume", "name": "Price Volume Bars", "source": "Sierra Chart"},
    {"id": "candle_price_volume", "name": "Candle Price Volume Bars", "source": "Sierra Chart"},
]

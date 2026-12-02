"""Traditional technical-analysis indicators for AstroTrade.

Pure functions over close-price lists so they can back any strategy
(day-driven or intraday) without external dependencies.
"""
from __future__ import annotations


def sma(values: list[float], period: int) -> float | None:
    """Simple moving average over the last `period` values."""
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def ema(values: list[float], period: int) -> float | None:
    """Exponential moving average over the last `period` values.

    Seeds with the SMA of the first `period` values in the window, then
    applies the smoothing forward (oldest to newest) so the latest value
    carries the full smoothing weight k.
    """
    if len(values) < period:
        return None
    k = 2.0 / (period + 1.0)
    window = values[-period:]
    seed = sum(window) / period
    for v in window[1:]:
        seed = v * k + seed * (1.0 - k)
    return seed


def rsi(values: list[float], period: int = 14) -> float | None:
    """Wilder's RSI over the last `period + 1` values (0-100)."""
    if len(values) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    window = values[-(period + 1):]
    for prev, cur in zip(window, window[1:]):
        ch = cur - prev
        gains += max(ch, 0.0)
        losses += max(-ch, 0.0)
    if losses == 0:
        return 100.0
    rs = gains / losses
    return 100.0 - 100.0 / (1.0 + rs)


def swing_high_low(values: list[float], lookback: int = 60) -> tuple[float, float]:
    """Highest and lowest close over the last `lookback` values."""
    window = values[-lookback:]
    return max(window), min(window)


def vwap(bars: list[dict], lookback: int = 20) -> float | None:
    """Volume-weighted average price over the last `lookback` bars.

    Each bar dict should have 'high', 'low', 'close', and 'volume'
    keys. Typical price = (high + low + close) / 3. VWAP is the
    volume-weighted average of typical prices.

    Falls back to a simple average of close prices if volume data
    is unavailable (volume <= 0 or missing keys).
    """
    window = bars[-lookback:] if len(bars) >= lookback else bars
    if not window:
        return None
    num = 0.0
    den = 0.0
    for bar in window:
        h = bar.get("high", bar.get("close", 0.0))
        l = bar.get("low", bar.get("close", 0.0))
        c = bar.get("close", 0.0)
        v = bar.get("volume", 0.0)
        typical = (h + l + c) / 3.0
        if v > 0:
            num += typical * v
            den += v
        else:
            num += typical
            den += 1.0
    if den == 0:
        return None
    return num / den


# Fibonacci retracement/extension ratios.
FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.618)


def atr(values: list[float], period: int = 14) -> list[float]:
    """Average True Range.

    ATR measures price volatility using the True Range, which is the
    maximum of: current high-low, |current high - prev close|,
    |current low - prev close|.
    """
    tr_list: list[float] = []
    for i in range(len(values)):
        if i == 0:
            tr = values[i] if values[i] else 0.0
        else:
            tr = max(
                values[i] - values[i - 1],
                abs(values[i] - values[i - 1]),
            )
        tr_list.append(tr)
    out: list[float] = []
    for i in range(len(values)):
        if i < period - 1:
            out.append(0.0)
            continue
        window = tr_list[i - period + 1:i + 1]
        out.append(sum(window) / len(window))
    return out


def fib_levels(swing_high: float, swing_low: float) -> dict[float, float]:
    """Map Fibonacci ratios to price levels between a swing high and low.

    0% = swing high, 100% = swing low; ratios above 1 are extensions
    beyond the swing high.
    """
    span = swing_high - swing_low
    return {r: swing_high - r * span for r in FIB_RATIOS}

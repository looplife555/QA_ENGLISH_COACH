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


# Fibonacci retracement/extension ratios.
FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.618)


def fib_levels(swing_high: float, swing_low: float) -> dict[float, float]:
    """Map Fibonacci ratios to price levels between a swing high and low.

    0% = swing high, 100% = swing low; ratios above 1 are extensions
    beyond the swing high.
    """
    span = swing_high - swing_low
    return {r: swing_high - r * span for r in FIB_RATIOS}

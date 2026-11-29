"""W.D. Gann technical analysis methods.

Implements the classic Gann tools that are NOT astrology-based:

1. **Square of Nine** — a spiral grid of numbers. Converts any price
   level to an angular position on the spiral. Key angles (0°, 45°,
   90°, 135°, 180°, 225°, 270°, 315°, 360°) project support/resistance
   levels by adding/subtracting angle fractions to the square root of
   the reference price, then squaring the result.

2. **Gann Angles (Fan)** — nine lines drawn from a significant pivot
   at defined price-to-time ratios (1×1, 2×1, 4×1, 8×1, 16×1 and their
   inverses 1×2, 1×4, 1×8, 1×16). The 1×1 angle (45° on an equal-scale
   chart) is the most important — it represents perfect price-time
   balance. Price above 1×1 = strength, below = weakness.

3. **Time Cycles** — Gann's observation that significant market
   turning points repeat at regular intervals. Time projections are
   derived from the intervals between major highs/lows, and from
   Square-of-Nine angular time relationships.

4. **Hexagon** — a hexagonal grid that maps price to time in 60°
   segments, used for longer-term projections.

References:
- Gann, W.D. "How to Make Money in Stocks" / "45 Years in Wall Street"
- LiteFinance "Gann Theories & Methods"
- TradingSim "Gann Square of 9 Calculator Guide"
- Stockmaniacs "Gann Square of 9"
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

# Gann's key angles in degrees and their square-root adjustments.
# Each angle represents a fraction of a full 360° rotation.
# 360° = +2.0 (full cycle), so each 90° = +0.5, each 45° = +0.25.
GANN_ANGLES = {
    0:    0.00,   # base
    45:   0.25,   # minor reaction
    90:   0.50,   # support/resistance (quarter turn)
    135:  0.75,   # minor
    180:  1.00,   # major reversal (half turn)
    225:  1.25,
    270:  1.50,   # support/resistance
    315:  1.75,
    360:  2.00,   # full cycle
}

# Gann Fan angles (price:time ratios) and their 45°-equivalent angles.
# 1×1 = 45° (equilibrium), 2×1 = 26.25°, 4×1 = 22.5°, etc.
# These are the nine lines of the Gann Fan.
GANN_FAN_RATIOS = [
    (1, 1),   # 1×1 — most important, 45°
    (1, 2),   # 1×2
    (2, 1),   # 2×1
    (1, 4),   # 1×4
    (4, 1),   # 4×1
    (1, 8),   # 1×8
    (8, 1),   # 8×1
    (1, 16),  # 1×16
    (16, 1),  # 16×1
]


# ---------------------------------------------------------------------------
# Square of Nine
# ---------------------------------------------------------------------------

def gann_angle_of(price: float) -> float:
    """Return the angular position (degrees, 0-360) of a price on the
    Square of Nine spiral.

    The angle is derived from the square root: a price P sits at
    angle = (sqrt(P) - sqrt(base)) / base_step * 90°, where the base
    and step define the spiral origin.  With base=1, step=1 (the
    standard Square of Nine), the angle is simply:

        angle = (sqrt(P) - 1) * 90°   (mod 360°)

    This maps any price to its position on the 360° spiral.
    """
    if price <= 0:
        return 0.0
    sqrt_p = math.sqrt(price)
    angle = (sqrt_p - 1.0) * 90.0
    return angle % 360.0


def gann_level(price: float, angle: float, direction: str = "up") -> float:
    """Project a price level from a reference price at a given Gann angle.

    Formula:  level = (sqrt(price) ± angle_adjustment)²

    where angle_adjustment = angle / 180.0  (so 90° → 0.5, 180° → 1.0).

    ``direction='up'`` projects a resistance/target level;
    ``direction='down'`` projects a support level.

    Example: price=100, angle=90°:
        sqrt(100) = 10
        10 + 0.5 = 10.5
        10.5² = 110.25  (resistance)

    Example: price=100, angle=180°, direction='down':
        10 - 1.0 = 9.0
        9.0² = 81.0  (support)
    """
    if price <= 0:
        return 0.0
    sqrt_p = math.sqrt(price)
    adjustment = angle / 180.0
    if direction == "down":
        adjusted = sqrt_p - adjustment
    else:
        adjusted = sqrt_p + adjustment
    return adjusted * adjusted


def gann_levels(price: float, angles: list[float] | None = None,
                direction: str = "up") -> list[float]:
    """Project multiple Gann Square-of-Nine levels from a reference price.

    Returns a list of projected price levels for each angle, sorted
    ascending.
    """
    if angles is None:
        angles = [0, 45, 90, 135, 180, 225, 270, 315, 360]
    return sorted([gann_level(price, a, direction) for a in angles])


def gann_sq9_grid(base_price: float, rings: int = 3,
                  step: float = 1.0) -> list[float]:
    """Generate a Square-of-Nine spiral grid of price levels.

    The grid starts at ``base_price`` and expands outward in rings.
    Each ring adds 8 levels (one per 45°). The levels are the
    Gann Square-of-Nine values: (sqrt(base) ± n*step)² for each
    angular offset.

    Returns a sorted list of unique price levels.
    """
    levels: set[float] = set()
    sqrt_base = math.sqrt(max(base_price, 1.0))
    for ring in range(-rings, rings + 1):
        for angle_idx in range(8):
            offset = ring * 8 + angle_idx  # spiral offset
            val = (sqrt_base + offset * step) ** 2
            if val > 0:
                levels.add(round(val, 4))
    return sorted(levels)


# ---------------------------------------------------------------------------
# Gann Angles (Fan)
# ---------------------------------------------------------------------------

@dataclass
class GannAngle:
    """A single Gann angle line from a pivot."""

    pivot_price: float
    pivot_date: datetime
    ratio_p: int   # price units per time unit
    ratio_t: int   # time units
    # The angle in degrees on an equal-scale chart (45° for 1×1).
    angle_deg: float

    def price_at(self, bar_idx: int) -> float:
        """Return the projected price at a given bar index from the pivot.

        For an angle with ratio (P:T), the price moves P units for every
        T bars.  bar_idx is the number of bars elapsed since the pivot.
        """
        if self.ratio_t == 0:
            return self.pivot_price
        bar_steps = bar_idx / self.ratio_t
        return self.pivot_price + bar_steps * self.ratio_p


def gann_fan(pivot_price: float, pivot_date: datetime,
             price_unit: float, time_unit: float) -> list[GannAngle]:
    """Build the nine-line Gann Fan from a significant pivot.

    ``price_unit`` and ``time_unit`` define the 1×1 angle scaling:
    the 1×1 angle moves ``price_unit`` price units per ``time_unit``
    bars.  Other ratios scale from this.

    The 1×1 angle is the most important — price above it signals
    strength, below signals weakness.
    """
    angles: list[GannAngle] = []
    for ratio_p, ratio_t in GANN_FAN_RATIOS:
        # Angle on an equal-scale chart: 45° for 1×1.
        # For 2×1 (2 price per 1 time), the angle is steeper: arctan(2)
        # But Gann's convention maps 1×1 to 45°, and other ratios to
        # proportionally smaller/larger angles.
        # The angle for (P:T) ratio = arctan(P/T) mapped to 45° scale.
        angle_deg = math.degrees(math.atan(ratio_p / ratio_t)) if ratio_t else 90.0
        angles.append(GannAngle(
            pivot_price=pivot_price,
            pivot_date=pivot_date,
            ratio_p=int(ratio_p * price_unit),
            ratio_t=int(ratio_t * time_unit),
            angle_deg=round(angle_deg, 2),
        ))
    return angles


def find_gann_pivot(history: list[float], lookback: int = 60,
                    position: str = "high") -> tuple[int, float]:
    """Find the most significant swing high or low in the last
    ``lookback`` bars.

    Returns (bar_index, price) of the pivot within the lookback window.
    """
    window = history[-lookback:] if len(history) >= lookback else history
    if not window:
        return 0, 0.0
    if position == "high":
        idx = max(range(len(window)), key=lambda i: window[i])
    else:
        idx = min(range(len(window)), key=lambda i: window[i])
    return idx, window[idx]


# ---------------------------------------------------------------------------
# Time Cycles
# ---------------------------------------------------------------------------

def gann_time_cycles(pivot_dates: list[datetime],
                     min_interval: int = 30) -> list[int]:
    """Identify repeating time cycles from significant turning-point dates.

    Gann observed that major market turns repeat at intervals that are
    multiples of significant periods (30, 60, 90, 120, 180, 360 days,
    etc.). This function finds the most common interval between
    successive turning points and returns candidate future cycle dates.

    ``pivot_dates`` are sorted ascending dates of major highs/lows.
    ``min_interval`` filters out very short intervals.

    Returns a list of cycle lengths (in days) sorted by frequency.
    """
    if len(pivot_dates) < 2:
        return []
    intervals: list[int] = []
    for i in range(1, len(pivot_dates)):
        delta = (pivot_dates[i] - pivot_dates[i - 1]).days
        if delta >= min_interval:
            intervals.append(delta)

    # Count frequency of each interval.
    from collections import Counter
    freq = Counter(intervals)
    # Return the most common intervals, sorted by count descending.
    return [interval for interval, _ in freq.most_common(10)]


def gann_time_projections(pivot_date: datetime,
                          cycle_lengths: list[int],
                          max_projections: int = 5) -> list[datetime]:
    """Project future cycle dates from a pivot date.

    For each cycle length, project the next few dates where a turning
    point may occur.
    """
    projections: list[datetime] = []
    for cycle in cycle_lengths:
        for multiple in range(1, max_projections + 1):
            proj = pivot_date + timedelta(days=cycle * multiple)
            projections.append(proj)
    return sorted(projections)


def gann_angle_time_projection(pivot_date: datetime,
                               pivot_price: float,
                               angle: float = 90.0) -> list[datetime]:
    """Project future turning-point dates using Square-of-Nine angular
    time relationships.

    On the Square of Nine, time and price share the same spiral. A
    90° angular advance in time corresponds to a 90° advance in price.
    This function projects dates at 90°, 180°, 270°, 360° time
    intervals from the pivot, where each 90° = 90 days (Gann's
    standard time unit for daily charts).
    """
    projections: list[datetime] = []
    for angle_deg in [90, 180, 270, 360]:
        days = angle_deg  # 1° = 1 day for daily charts
        proj = pivot_date + timedelta(days=days)
        projections.append(proj)
    return projections


# ---------------------------------------------------------------------------
# Hexagon
# ---------------------------------------------------------------------------

def gann_hexagon_levels(price: float, rings: int = 3) -> list[float]:
    """Generate Gann Hexagon price levels.

    The Hexagon divides the 360° circle into 6 segments (60° each).
    Price levels are generated by stepping through the hexagon grid:
    each ring adds 6 levels at 60° intervals.

    Levels are computed as: (sqrt(price) + n * step)² where n steps
    through the hexagonal spiral.
    """
    levels: set[float] = set()
    sqrt_p = math.sqrt(max(price, 1.0))
    step = 1.0
    for ring in range(-rings, rings + 1):
        for seg in range(6):
            offset = ring * 6 + seg
            val = (sqrt_p + offset * step) ** 2
            if val > 0:
                levels.add(round(val, 4))
    return sorted(levels)


# ---------------------------------------------------------------------------
# Combined Gann analysis
# ---------------------------------------------------------------------------

@dataclass
class GannAnalysis:
    """A complete Gann analysis snapshot for one bar."""

    price: float
    sq9_angle: float
    sq9_levels_up: list[float]
    sq9_levels_down: list[float]
    fan_angles: list[GannAngle]
    above_1x1: bool
    hexagon_levels: list[float]
    time_projections: list[datetime]


def analyze_gann(price: float, pivot_price: float,
                 pivot_date: datetime, pivot_bar_idx: int,
                 current_bar_idx: int,
                 history: list[float]) -> GannAnalysis:
    """Run a complete Gann analysis at the current bar.

    - Computes the Square-of-Nine angle of the current price
    - Projects up/down Square-of-Nine levels
    - Builds the Gann Fan from the pivot
    - Determines if price is above/below the 1×1 angle
    - Generates Hexagon levels
    - Projects time cycles
    """
    sq9_angle = gann_angle_of(price)
    sq9_up = gann_levels(price, direction="up")
    sq9_down = gann_levels(price, direction="down")

    # Gann Fan from the pivot.
    price_unit = abs(pivot_price) / max(1.0, current_bar_idx - pivot_bar_idx)
    time_unit = 1.0
    fan = gann_fan(pivot_price, pivot_date, price_unit, time_unit)

    # Check if price is above the 1×1 angle.
    idx_offset = current_bar_idx - pivot_bar_idx
    one_x_one = fan[0]  # 1×1 is the first in GAN_FAN_RATIOS
    fan_price = one_x_one.price_at(idx_offset)
    above_1x1 = price > fan_price

    hex_levels = gann_hexagon_levels(price, rings=2)
    time_projs = gann_angle_time_projection(pivot_date, pivot_price)

    return GannAnalysis(
        price=price,
        sq9_angle=sq9_angle,
        sq9_levels_up=sq9_up,
        sq9_levels_down=sq9_down,
        fan_angles=fan,
        above_1x1=above_1x1,
        hexagon_levels=hex_levels,
        time_projections=time_projs,
    )

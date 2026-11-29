"""Robust stop-loss module for AstroTrade strategies.

Combines technical stop-loss methods (percentage, ATR, hybrid, trailing)
with Vedic astrological risk gating (eclipses, blocked nakshatras, malefic
transits, retrograde caution, Moon-phase volatility).

The StopLossManager is stateful: it is created when a position is opened,
monitors the position on every bar close, and triggers a force-SELL when:

1. **Technical SL**: the bar close reaches the stop-loss price.
2. **Astrological flatten**: an extreme astrological event (eclipse,
   blocked nakshatra, Mars-Saturn conflict) demands immediate exit.
3. **Trailing stop**: a trailing stop has risen to the current price,
   locking in accumulated profits.

The astrological risk assessment modulates SL tightness:
- **Low risk** (clear skies): SL is 10-20% wider (more room for normal
  fluctuation).
- **Medium risk** (Mercury retro, malefic to Moon): SL is at baseline.
- **High risk** (new/full Moon, blocked nakshatra, Mars-Saturn): SL is
  tightened by 30% to cut losses faster.
- **Extreme risk** (eclipse): position is force-flattened immediately.

Research basis:
- Reddit r/CryptoCurrency, r/Daytrading, r/CryptoMarkets consensus:
  1-2% risk per trade, 5-10% SL for day trades, ATR-based stops to avoid
  wicks, trailing stops to protect profits, "mark invalidation before
  entry", SL below support not at round numbers.
- Vedic financial astrology (KP Tripathi, Ernst Wilhelm, BHRAMHA system):
  Rahu transits demand strict stop-losses; Mars-Saturn conjunctions cause
  panic selling (stop-loss essential); eclipses are extreme volatility
  windows; blocked nakshatras are risk-off; Mercury retrograde demands
  tightened risk management; Moon phases amplify emotion.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .ephemeris import AstroDay


# ---------------------------------------------------------------------------
# Astrological risk assessment
# ---------------------------------------------------------------------------

@dataclass
class AstroRiskAssessment:
    """The astrological risk verdict for a single day/bar."""

    level: str          # "low", "medium", "high", "extreme"
    factor: float       # SL multiplier: <1 tightens, >1 widens
    should_flatten: bool  # True = force-exit immediately
    reason: str         # human-readable explanation


def _atr(closes: list[float], period: int = 14) -> float:
    """Average True Range approximated from close-to-close differences.

    When OHLC data is unavailable, the true range is approximated as
    |close - previous_close|.  This is the standard simplification used
    by most charting platforms when only close data is present.
    """
    if len(closes) < period + 1:
        return 0.0
    trs = []
    for i in range(1, len(closes)):
        trs.append(abs(closes[i] - closes[i - 1]))
    return sum(trs[-period:]) / len(trs[-period:])


def assess_astro_risk(day: "AstroDay") -> AstroRiskAssessment:
    """Assess the astrological risk level for a given day snapshot.

    Works with both full AstroDay snapshots (all 7 planets, used by
    day-driven strategies) and minimal Moon-only snapshots (used by
    intraday strategies — only Sun/Moon longitudes available).

    Scoring system:
    - Eclipse          → extreme (score +10), force flatten
    - Mars-Saturn hard  → +4 (panic selling risk)
    - Blocked nakshatra → +3 (BHRAMHA risk-off)
    - New/Full Moon     → +2 each (volatility)
    - Mercury retro     → +1 (errors in judgment)
    - Malefic to Moon   → +1 each (emotional volatility)
    - Malefic to Jupiter→ +1 each (wealth-planet affliction)

    Thresholds:
    - score >= 5  → high    (factor 0.70)
    - score >= 3  → medium  (factor 0.85)
    - score >= 1  → low     (factor 0.95)
    - score == 0  → clear   (factor 1.10)
    """
    # Eclipse forces immediate flatten — the single most dangerous window.
    if day.is_eclipse:
        return AstroRiskAssessment(
            level="extreme",
            factor=0.50,
            should_flatten=True,
            reason="Eclipse: extreme volatility - force exit",
        )

    score = 0
    reasons: list[str] = []

    # --- Moon-based checks (work with minimal intraday snapshots) ---
    from .ephemeris import aspect_between, nakshatra_of, BLOCKED_NAKSHATRAS

    moon_lon = day.longitudes.get("Moon", 0.0)
    nak, _ = nakshatra_of(moon_lon)
    if nak in BLOCKED_NAKSHATRAS:
        score += 3
        reasons.append(f"blocked nakshatra {nak}")
    if day.is_new_moon:
        score += 2
        reasons.append("new Moon")
    if day.is_full_moon:
        score += 2
        reasons.append("full Moon")

    # --- Full-snapshot checks (day-driven strategies) ---
    # A non-empty retrogrades dict signals a full snapshot with all planets.
    if day.retrogrades:
        # Mercury retrograde: data errors, miscommunication, poor decisions.
        if day.retrogrades.get("Mercury", False):
            score += 1
            reasons.append("Mercury retrograde")

        mars_lon = day.longitudes.get("Mars", 0.0)
        sat_lon = day.longitudes.get("Saturn", 0.0)
        jup_lon = day.longitudes.get("Jupiter", 0.0)

        # Mars-Saturn hard aspect: panic selling, structural breakdown.
        if aspect_between(mars_lon, sat_lon, orb=8) in (
            "conjunction", "square", "opposition"
        ):
            score += 4
            reasons.append("Mars-Saturn conflict")

        # Malefic aspects to Moon: emotional volatility, panic exits.
        for pname in ("Saturn", "Mars"):
            plon = day.longitudes.get(pname, 0.0)
            if aspect_between(moon_lon, plon, orb=6) in ("square", "opposition"):
                score += 1
                reasons.append(f"{pname} hard to Moon")

        # Malefic aspects to Jupiter: wealth-planet affliction.
        for pname in ("Saturn", "Mars"):
            plon = day.longitudes.get(pname, 0.0)
            if aspect_between(jup_lon, plon, orb=6) in ("square", "opposition"):
                score += 1
                reasons.append(f"{pname} hard to Jupiter")

    if score >= 5:
        level, factor = "high", 0.70
    elif score >= 3:
        level, factor = "medium", 0.85
    elif score >= 1:
        level, factor = "low", 0.95
    else:
        level, factor = "clear", 1.10

    reason = (
        "Astrological risk: " + ", ".join(reasons)
        if reasons
        else "Astrological conditions clear"
    )
    return AstroRiskAssessment(level, factor, False, reason)


# ---------------------------------------------------------------------------
# Stop-loss configuration
# ---------------------------------------------------------------------------

@dataclass
class StopLossConfig:
    """Configuration for the stop-loss manager.

    Attributes:
        enabled: Master switch. When False, no stop-loss is applied.
        method: SL calculation method.
            - "percentage": fixed percentage below entry.
            - "atr": ATR-based, adaptive to volatility.
            - "hybrid":  ATR bounded by percentage (best of both).
        sl_pct: Base SL percentage (for "percentage" method, or as the
            ceiling/floor bound for "hybrid").
        atr_period: Period for ATR calculation (default 14).
        atr_multiplier: Multiplier on ATR for SL distance.
        trail_pct: Trailing stop percentage. 0 = disabled. When > 0, the
            SL trails the highest price seen since entry, moving up as
            the price rises to lock in profits.
        astro_flatten: Force-flatten position on extreme astrological
            risk (eclipses).
        astro_tighten: Dynamically tighten SL when astrological risk
            increases while in a position.
    """

    enabled: bool = True
    method: str = "hybrid"
    sl_pct: float = 5.0
    atr_period: int = 14
    atr_multiplier: float = 2.0
    trail_pct: float = 0.0
    astro_flatten: bool = True
    astro_tighten: bool = True


# ---------------------------------------------------------------------------
# Stop-loss manager
# ---------------------------------------------------------------------------

class StopLossManager:
    """Stateful stop-loss monitor for a single open position.

    Lifecycle:
        1. ``on_buy()``  — called when a position is opened. Computes the
           initial SL price from the chosen method and astrological risk.
        2. ``on_bar()``   — called on every bar close while in position.
           Updates the trailing stop, checks astrological risk, and
           returns ``(should_exit, reason)`` if the SL is triggered.
        3. ``on_sell()``  — called when the position is closed (by strategy
           SELL or SL exit). Cleans up state.
    """

    def __init__(self, config: StopLossConfig, label: str = "") -> None:
        self.config = config
        self.label = label
        self.entry_price: float | None = None
        self.sl_price: float | None = None
        self.highest_price: float | None = None
        self.active: bool = False
        self._base_sl_distance: float = 0.0
        self._min_factor: float = 1.0

    # -- entry -----------------------------------------------------------

    def on_buy(self, entry_price: float, snapshot: "AstroDay",
               history: list[float]) -> None:
        """Initialize the SL when a position is entered."""
        if not self.config.enabled:
            return
        self.entry_price = entry_price
        self.highest_price = entry_price
        self._min_factor = 1.0
        self.active = True

        # Compute the base SL distance in price units.
        self._base_sl_distance = self._compute_sl_distance(
            entry_price, history)

        # Apply astrological risk at entry time.
        astro = assess_astro_risk(snapshot)
        self._min_factor = min(self._min_factor, astro.factor)
        self.sl_price = self._compute_sl_price()

    def _compute_sl_distance(self, entry_price: float,
                             history: list[float]) -> float:
        """Compute the base SL distance (in price) from the chosen method."""
        method = self.config.method
        if method == "atr":
            atr = _atr(history, self.config.atr_period)
            if atr > 0:
                return self.config.atr_multiplier * atr
            # Fallback to percentage if ATR is unavailable.
            return entry_price * self.config.sl_pct / 100.0
        if method == "hybrid":
            atr = _atr(history, self.config.atr_period)
            atr_dist = self.config.atr_multiplier * atr if atr > 0 else 0.0
            pct_dist = entry_price * self.config.sl_pct / 100.0
            # Take the tighter of ATR and percentage, but never tighter
            # than 50% of the percentage (gives ATR a floor).
            return max(min(atr_dist, pct_dist), pct_dist * 0.5)
        # Default: percentage
        return entry_price * self.config.sl_pct / 100.0

    def _compute_sl_price(self) -> float:
        """Compute the current SL price, applying astro tightening."""
        if self.entry_price is None:
            return 0.0
        # The SL distance is reduced by the astro factor (higher risk =
        # tighter SL = smaller distance = higher SL price for longs).
        distance = self._base_sl_distance * self._min_factor
        return self.entry_price - distance

    # -- bar monitoring ----------------------------------------------------

    def on_bar(self, bar_close: float, snapshot: "AstroDay",
               history: list[float]) -> tuple[bool, str]:
        """Check the SL on a bar close.

        Returns ``(should_exit, reason)`` — if ``should_exit`` is True,
        the position should be force-closed at ``bar_close`` with the
        given reason.
        """
        if not self.active or self.entry_price is None:
            return False, ""

        astro = assess_astro_risk(snapshot)

        # --- Astrological tightening -----------------------------------
        # If risk has increased since entry, tighten the SL.
        if self.config.astro_tighten and astro.factor < self._min_factor:
            self._min_factor = astro.factor
            self.sl_price = self._compute_sl_price()

        # --- Trailing stop ----------------------------------------------
        if self.highest_price is None or bar_close > self.highest_price:
            self.highest_price = bar_close
            if self.config.trail_pct > 0:
                trail_sl = self.highest_price * (
                    1.0 - self.config.trail_pct / 100.0)
                # Only move the SL up, never down.
                if self.sl_price is not None:
                    self.sl_price = max(self.sl_price, trail_sl)
                else:
                    self.sl_price = trail_sl

        # --- Extreme astrological risk: force flatten --------------------
        if self.config.astro_flatten and astro.should_flatten:
            return True, f"Astrological exit: {astro.reason}"

        # --- Technical SL hit --------------------------------------------
        if self.sl_price is not None and bar_close <= self.sl_price:
            sl_pct = (self.sl_price / self.entry_price - 1.0) * 100.0
            reason = f"Stop-loss hit: {sl_pct:.1f}%"
            if astro.reason != "Astrological conditions clear":
                reason += f" ({astro.reason})"
            return True, reason

        return False, ""

    # -- exit / cleanup ---------------------------------------------------

    def on_sell(self) -> None:
        """Mark the position as closed and reset state."""
        self.active = False
        self.entry_price = None
        self.sl_price = None
        self.highest_price = None

    def current_sl(self) -> float | None:
        """Return the current SL price (for display/UI)."""
        return self.sl_price if self.active else None


# ---------------------------------------------------------------------------
# Default configurations
# ---------------------------------------------------------------------------

def default_config() -> StopLossConfig:
    """A robust default stop-loss configuration.

    - Hybrid SL: ATR bounded by 5% (adaptive to volatility but not
      excessively tight on calm days or excessively loose on wild days).
    - No trailing stop by default (enabled for swing/positional traders
      who want profit protection — can be turned on per strategy).
    - Astrological flatten on eclipses.
    - Astrological tightening when risk increases.
    """
    return StopLossConfig(
        enabled=True,
        method="hybrid",
        sl_pct=5.0,
        atr_period=14,
        atr_multiplier=2.0,
        trail_pct=0.0,
        astro_flatten=True,
        astro_tighten=True,
    )


def intraday_config() -> StopLossConfig:
    """A tighter configuration for intraday strategies.

    - Percentage SL at 3% (intraday moves are smaller).
    - ATR multiplier of 1.5 (tighter, since intraday volatility is lower).
    - Trailing stop at 1.5% to lock in intraday profits.
    """
    return StopLossConfig(
        enabled=True,
        method="hybrid",
        sl_pct=3.0,
        atr_period=14,
        atr_multiplier=1.5,
        trail_pct=1.5,
        astro_flatten=True,
        astro_tighten=True,
    )


def swing_config() -> StopLossConfig:
    """A looser configuration for swing/positional strategies.

    - Percentage SL at 8% (swing moves are larger).
    - ATR multiplier of 3.0 (wider, to avoid wick-outs on daily bars).
    - Trailing stop at 4% to protect accumulated swing profits.
    """
    return StopLossConfig(
        enabled=True,
        method="hybrid",
        sl_pct=8.0,
        atr_period=14,
        atr_multiplier=3.0,
        trail_pct=4.0,
        astro_flatten=True,
        astro_tighten=True,
    )

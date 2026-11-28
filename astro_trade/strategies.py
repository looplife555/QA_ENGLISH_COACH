"""Trading strategies based on financial-astrology concepts.

Each strategy is a stateful rule engine: given an AstroDay snapshot it emits
a Signal (BUY / SELL / HOLD) with a confidence score and a human-readable
astrological rationale. Strategies hold a flat (in-market) or empty (flat)
position and only act on state transitions, which keeps trade counts low.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from .ephemeris import AstroDay, NatalChart, aspect_between


class Action(Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


@dataclass
class Signal:
    action: Action
    confidence: float  # 0..1
    reason: str
    detail: dict = field(default_factory=dict)


class Strategy:
    """Base class. Subclasses define name/label/description and on_day()."""

    name = "base"
    label = "Base"
    description = ""

    def __init__(self) -> None:
        self.state: dict = {}

    def reset(self) -> None:
        self.state = {}

    def on_day(self, day: AstroDay, price: float) -> Signal:  # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 1. Lunar Cycle
# ---------------------------------------------------------------------------
class LunarCycleStrategy(Strategy):
    """Classic financial astrology: New Moon = accumulation (buy),
    Full Moon = distribution (sell)."""

    name = "lunar_cycle"
    label = "Lunar Cycle"
    description = "Buy at New Moon (accumulation), sell at Full Moon (distribution)."

    def on_day(self, day: AstroDay, price: float) -> Signal:
        if day.is_new_moon:
            return Signal(Action.BUY, 0.70, "New Moon: accumulation window",
                          {"phase": "new", "illumination": round(day.moon_illumination, 3)})
        if day.is_full_moon:
            return Signal(Action.SELL, 0.70, "Full Moon: distribution window",
                          {"phase": "full", "illumination": round(day.moon_illumination, 3)})
        return Signal(Action.HOLD, 0.0, "Between lunar phases")


# ---------------------------------------------------------------------------
# 2. Moon-Phase Momentum
# ---------------------------------------------------------------------------
class MoonPhaseMomentumStrategy(Strategy):
    """Treat the Moon's phase angle as a momentum oscillator:
    long only during the active growth arc of the waxing cycle
    (elongation 45-135 deg), flat outside it."""

    name = "moon_phase"
    label = "Moon-Phase Momentum"
    description = "Long during the waxing growth arc (45-135 deg), flat outside."

    LOW, HIGH = 45.0, 135.0

    def on_day(self, day: AstroDay, price: float) -> Signal:
        e = (day.moon_elongation + 360.0) % 360.0
        in_band = self.LOW <= e <= self.HIGH
        prev = self.state.get("in_band")
        self.state["in_band"] = in_band
        if in_band and prev is False:
            return Signal(Action.BUY, 0.6, "Entered waxing growth arc (45-135°)",
                          {"elongation": round(e, 1)})
        if not in_band and prev is True:
            return Signal(Action.SELL, 0.6, "Exited waxing growth arc",
                          {"elongation": round(e, 1)})
        return Signal(Action.HOLD, 0.0, "Inside/outside growth arc, no transition")


# ---------------------------------------------------------------------------
# 3. Mercury Retrograde Risk
# ---------------------------------------------------------------------------
class MercuryRetrogradeStrategy(Strategy):
    """Mercury rules trades, contracts and communication: while retrograde,
    flatten exposure (risk-off). Go long again when Mercury turns direct.
    Venus/Mars retrogrades add a secondary caution flag."""

    name = "mercury_retro"
    label = "Mercury Retrograde Risk"
    description = "Flat while Mercury is retrograde; re-enter when it turns direct."

    def on_day(self, day: AstroDay, price: float) -> Signal:
        merc = day.retrogrades["Mercury"]
        prev = self.state.get("merc_retro")
        flat = self.state.get("flat", False)
        self.state["merc_retro"] = merc

        # Secondary caution: Venus or Mars retrograde while long.
        caution = day.retrogrades["Venus"] or day.retrogrades["Mars"]

        if merc and not prev:
            self.state["flat"] = True
            return Signal(Action.SELL, 0.72, "Mercury turned retrograde - risk-off",
                          {"mercury": True, "venus_mars_retro": caution})
        if not merc and prev:
            self.state["flat"] = False
            return Signal(Action.BUY, 0.72, "Mercury turned direct - risk-on",
                          {"mercury": False, "venus_mars_retro": caution})
        if merc and not flat:
            self.state["flat"] = True
            return Signal(Action.SELL, 0.55, "Mercury retrograde - flattening")
        if not merc and flat:
            self.state["flat"] = False
            return Signal(Action.BUY, 0.55, "Mercury direct - re-entering")
        detail = {"mercury": merc, "venus_mars_retro": caution}
        if merc:
            return Signal(Action.HOLD, 0.0, "Mercury retrograde, already flat", detail)
        return Signal(Action.HOLD, 0.0, "Mercury direct, in-market", detail)


# ---------------------------------------------------------------------------
# 4. Jupiter-Saturn Cycle
# ---------------------------------------------------------------------------
class JupiterSaturnCycleStrategy(Strategy):
    """The ~20-year Jupiter-Saturn cycle marks macro regimes. Conjunctions
    and squares = expansion bias (long); trines and oppositions =
    consolidation bias (flat). Signals fire only on bias changes."""

    name = "jupiter_saturn"
    label = "Jupiter-Saturn Cycle"
    description = "Long at conjunction/square (expansion), flat at trine/opposition."

    EXPAND = {"conjunction", "square"}

    def on_day(self, day: AstroDay, price: float) -> Signal:
        js = day.aspect("Jupiter", "Saturn")
        if js is None:
            return Signal(Action.HOLD, 0.0, "No Jupiter-Saturn aspect today")
        bullish = js.kind in self.EXPAND
        prev = self.state.get("bullish")
        self.state["bullish"] = bullish
        if bullish and prev is False:
            return Signal(Action.BUY, 0.65,
                          f"Jupiter {js.kind} Saturn ({js.separation:.1f}°) - expansion bias",
                          {"aspect": js.kind, "separation": round(js.separation, 1)})
        if not bullish and prev is True:
            return Signal(Action.SELL, 0.65,
                          f"Jupiter {js.kind} Saturn ({js.separation:.1f}°) - consolidation bias",
                          {"aspect": js.kind, "separation": round(js.separation, 1)})
        return Signal(Action.HOLD, 0.0, f"Jupiter {js.kind} Saturn, no regime change")


# ---------------------------------------------------------------------------
# 5. Transit Aspect Momentum
# ---------------------------------------------------------------------------
class TransitAspectStrategy(Strategy):
    """Cast an event natal chart (default: BTC inception) and trade fast
    transits against its natal Sun/Jupiter: trine/sextile = momentum buy,
    square/opposition = caution sell."""

    name = "transit_aspects"
    label = "Transit Aspects"
    description = "Trade fast-planet transits (Moon, Mercury, Venus) to the event natal chart."

    BULLISH = {"trine", "sextile"}
    BEARISH = {"square", "opposition"}

    def __init__(self, natal: NatalChart | None = None) -> None:
        super().__init__()
        self.natal = natal or NatalChart.for_event(datetime(2009, 1, 3, 12, 0))

    def on_day(self, day: AstroDay, price: float) -> Signal:
        bull = bear = 0
        hits: list[str] = []
        for planet in ("Moon", "Mercury", "Venus"):
            for natal_planet in ("Sun", "Jupiter"):
                kind = aspect_between(day.longitudes[planet], self.natal.longitudes[natal_planet], orb=4.5)
                if kind in self.BULLISH:
                    bull += 1
                    hits.append(f"{planet} {kind} natal {natal_planet}")
                elif kind in self.BEARISH:
                    bear += 1
                    hits.append(f"{planet} {kind} natal {natal_planet}")
        long_now = self.state.get("long", False)
        self.state["bull"], self.state["bear"] = bull, bear
        if bull and not bear and not long_now:
            self.state["long"] = True
            return Signal(Action.BUY, min(0.6 + 0.1 * bull, 0.9), "Bullish transits: " + "; ".join(hits))
        if bear and not bull and long_now:
            self.state["long"] = False
            return Signal(Action.SELL, min(0.6 + 0.1 * bear, 0.9), "Bearish transits: " + "; ".join(hits))
        return Signal(Action.HOLD, 0.0, f"Transits mixed (bull={bull}, bear={bear})")


# ---------------------------------------------------------------------------
# 6. Eclipse Reversal
# ---------------------------------------------------------------------------
class EclipseReversalStrategy(Strategy):
    """Eclipses (new/full Moon at the nodes) are classic critical reversal
    dates. Flatten before the eclipse, re-enter the day after."""

    name = "eclipse"
    label = "Eclipse Reversal"
    description = "Flat at eclipses (reversal risk), re-enter the following day."

    def on_day(self, day: AstroDay, price: float) -> Signal:
        was_eclipse = self.state.get("prev_eclipse", False)
        self.state["prev_eclipse"] = day.is_eclipse
        flat = self.state.get("flat", False)
        if day.is_eclipse and not flat:
            self.state["flat"] = True
            return Signal(Action.SELL, 0.75, "Eclipse window - flatten before reversal")
        if was_eclipse and not day.is_eclipse and flat:
            self.state["flat"] = False
            return Signal(Action.BUY, 0.65, "Post-eclipse re-entry")
        return Signal(Action.HOLD, 0.0, "No eclipse action")


def default_strategies() -> list[Strategy]:
    """The full strategy lineup."""
    return [
        LunarCycleStrategy(),
        MoonPhaseMomentumStrategy(),
        MercuryRetrogradeStrategy(),
        JupiterSaturnCycleStrategy(),
        TransitAspectStrategy(),
        EclipseReversalStrategy(),
    ]

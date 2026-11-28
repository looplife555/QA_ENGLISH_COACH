"""Trading strategies based on financial-astrology concepts.

Each strategy is a stateful rule engine: given an AstroDay snapshot and the
price history it emits a Signal (BUY / SELL / HOLD) with a confidence score
and a human-readable astrological rationale. Strategies hold a long or flat
position and only act on state transitions, which keeps trade counts low.

The first six strategies are original concept implementations. The last six
are faithful ports of public open-source projects (see each class docstring
for the source repository), ported to this engine's interface:

- AstroTrendMAStrategy       -> financial-astrology-research/jesse-astrology-trading-strategy
- MoontraderScoreStrategy    -> crossrobertj/moontrader
- BradleySiderographStrategy -> winxdevop/gann-and-financial-astrology-indicators
- GannPlanetaryLevelStrategy -> winxdevop/gann-and-financial-astrology-indicators
- VedicNakshatraStrategy     -> sonimaharshi1999/JyotishTrader + BhramhaAI/BHRAMHA-Trading-System
- SunIngressSeasonStrategy   -> winxdevop/gann-and-financial-astrology-indicators
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from .ephemeris import (
    AstroDay,
    NatalChart,
    BLOCKED_NAKSHATRAS,
    aspect_between,
    in_cardinal_window,
    nakshatra_of,
)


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
    """Base class. Subclasses define name/label/description and on_day().

    `history` is the list of daily closes seen so far (oldest first),
    available for strategies that need price-derived indicators (MAs...).
    """

    name = "base"
    label = "Base"
    description = ""
    # When True, the engine evaluates this strategy at every bar (with a
    # Moon-only snapshot) instead of once per calendar day.
    intraday = False

    def __init__(self) -> None:
        self.state: dict = {}

    def reset(self) -> None:
        self.state = {}

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:  # pragma: no cover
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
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


# ---------------------------------------------------------------------------
# 7. Astro-Trend + MA Cross  (port of Jesse AstroStrategyMA)
# ---------------------------------------------------------------------------
class AstroTrendMAStrategy(Strategy):
    """Port of financial-astrology-research/jesse-astrology-trading-strategy
    (AstroStrategyMA).

    Jesse uses an ML-forecast daily astro trend index plus an SMA crossover:
    go long when the astro signal is bullish AND the fast MA crosses above
    the slow MA, and liquidate on the opposite cross. Here the ML index is
    replaced by a directly computable astro trend: over a rolling window,
    fast bodies (Moon, Mercury, Venus, Sun) are scored against the Sun and
    Jupiter - trine/sextile = bullish, square/opposition = bearish. The
    window decision ('buy'/'sell'/'neutral') mirrors Jesse's
    astro_signal_period_decision.
    """

    name = "astro_trend_ma"
    label = "Astro-Trend + MA Cross"
    description = "Astro trend (fast-planet aspects) confirmed by SMA crossover; exit on reversal."

    SLOW_MA = 62          # Jesse default slow_ma_period
    FAST_DIV = 2          # Jesse default fast_ma_devider -> fast MA = 31
    ASTRO_WINDOW = 2      # Jesse default astro_signal_trend_period

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        history = history or []
        # --- astro trend over the rolling window ---
        self.state.setdefault("trend", []).append(self._day_trend(day))
        self.state["trend"] = self.state["trend"][-self.ASTRO_WINDOW:]
        window = self.state["trend"]
        if all(t == 1 for t in window) and len(window) == self.ASTRO_WINDOW:
            astro = "buy"
        elif all(t == -1 for t in window) and len(window) == self.ASTRO_WINDOW:
            astro = "sell"
        else:
            astro = "neutral"

        # --- SMA crossover ---
        cross = self._ma_cross(history)
        position = self.state.get("long", False)
        self.state["astro"], self.state["cross"] = astro, cross

        if not position and astro == "buy" and cross == "above":
            self.state["long"] = True
            return Signal(Action.BUY, 0.75, "Bull astro trend + fast MA crossed above slow MA")
        if position and cross == "below":
            self.state["long"] = False
            return Signal(Action.SELL, 0.7, "MA crossover reversal - exit (Jesse exit_on_reversal)")
        if not position and astro == "sell" and cross == "below":
            return Signal(Action.SELL, 0.6, "Bear astro trend + MA cross below")
        return Signal(Action.HOLD, 0.0, f"astro={astro}, ma_cross={cross or 'none'}")

    @staticmethod
    def _day_trend(day: AstroDay) -> int:
        bull = bear = 0
        for planet in ("Moon", "Mercury", "Venus"):
            for target in ("Sun", "Jupiter"):
                kind = aspect_between(day.longitudes[planet], day.longitudes[target], orb=6)
                if kind in ("trine", "sextile"):
                    bull += 1
                elif kind in ("square", "opposition"):
                    bear += 1
        return 1 if bull > bear else (-1 if bear > bull else 0)

    def _ma_cross(self, history: list[float]) -> str | None:
        """'above'/'below' if the fast/slow SMA pair crossed today."""
        fast_n, slow_n = self.SLOW_MA // self.FAST_DIV, self.SLOW_MA
        if len(history) < slow_n + 1:
            return None
        fast_now = sum(history[-fast_n:]) / fast_n
        slow_now = sum(history[-slow_n:]) / slow_n
        prev = self.state.get("ma_prev")
        if prev is None:
            self.state["ma_prev"] = (fast_now, slow_now)
            return None
        fast_prev, slow_prev = prev
        self.state["ma_prev"] = (fast_now, slow_now)
        if fast_prev <= slow_prev and fast_now > slow_now:
            return "above"
        if fast_prev >= slow_prev and fast_now < slow_now:
            return "below"
        return None


# ---------------------------------------------------------------------------
# 8. Moontrader Composite Score  (port of crossrobertj/moontrader)
# ---------------------------------------------------------------------------
class MoontraderScoreStrategy(Strategy):
    """Port of crossrobertj/moontrader's scoring engine.

    Starts at 50 and applies weighted adjustments: moon phase bias,
    lunar declination, lunar latitude, cardinal-ingress window,
    retrograde pressure, and Moon-to-planet aspects. Clamped to [12, 88];
    >=60 BUY, <=40 SELL, else WAIT. A cardinal-ingress window overrides
    borderline buys (40-64) to WAIT. (Uranus/Neptune/Pluto are not part
    of our 7-body set and are skipped.)
    """

    name = "moontrader_score"
    label = "Moontrader Composite Score"
    description = "Weighted 0-100 astro score: phase, declination, latitude, retrogrades, Moon aspects."

    PHASE_BIAS = {
        "New Moon": 30.0, "Waxing Crescent": 21.7, "First Quarter": 13.4,
        "Waxing Gibbous": 5.1, "Full Moon": -3.4, "Waning Gibbous": -11.7,
        "Last Quarter": -19.4, "Waning Crescent": -27.1,
    }
    RETRO_WEIGHT = {"Mercury": -8.0, "Venus": -5.0, "Mars": -10.0,
                    "Jupiter": -4.0, "Saturn": -6.0}

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        decl = day.declinations
        score = 50.0
        notes: list[str] = []

        score += self.PHASE_BIAS.get(day.moon_phase, 0.0)
        notes.append(f"phase {day.moon_phase}")

        if decl["Moon"] > 0:
            score += 4; notes.append("positive lunar declination +4")
        elif decl["Moon"] < 0:
            score -= 4; notes.append("negative lunar declination -4")
        if day.moon_latitude > 0:
            score += 2; notes.append("positive lunar latitude +2")
        elif day.moon_latitude < 0:
            score -= 2; notes.append("negative lunar latitude -2")

        in_ingress = in_cardinal_window(day.longitudes["Sun"], width=3.0)
        if in_ingress:
            score -= 12; notes.append("cardinal ingress window -12")

        retro = [p for p, r in day.retrogrades.items() if r]
        for p in retro:
            score += self.RETRO_WEIGHT.get(p, 0.0)
        if len(retro) >= 4:
            score -= 6; notes.append("4+ simultaneous retrogrades -6")

        moon_lon = day.longitudes["Moon"]
        for planet in ("Jupiter", "Venus"):
            kind = aspect_between(moon_lon, day.longitudes[planet], orb=6)
            if kind in ("trine", "conjunction"):
                w = 7.0 if planet == "Jupiter" else 5.0
                score += w; notes.append(f"Moon {kind} {planet} +{w:.0f}")
        for planet in ("Saturn", "Mars"):
            kind = aspect_between(moon_lon, day.longitudes[planet], orb=6)
            if kind in ("square", "opposition"):
                score -= 8; notes.append(f"Moon {kind} {planet} -8")
        if day.retrogrades["Mercury"]:
            kind = aspect_between(moon_lon, day.longitudes["Mercury"], orb=6)
            if kind in ("conjunction", "square", "opposition"):
                score -= 6; notes.append("Moon hard aspect to retro Mercury -6")

        score = max(12.0, min(88.0, score))
        long_now = self.state.get("long", False)
        self.state["score"] = round(score, 1)

        if score >= 60 and not long_now and not in_ingress:
            self.state["long"] = True
            return Signal(Action.BUY, round(score / 100, 2), f"Score {score:.0f} >= 60: buy")
        if score <= 40 and long_now:
            self.state["long"] = False
            return Signal(Action.SELL, round(1 - score / 100, 2), f"Score {score:.0f} <= 40: sell")
        if in_ingress and 40 < score < 64 and not long_now:
            return Signal(Action.HOLD, 0.0, f"Score {score:.0f} held to WAIT by cardinal ingress")
        return Signal(Action.HOLD, 0.0, f"Score {score:.0f} in WAIT band")


# ---------------------------------------------------------------------------
# 9. Bradley Siderograph  (port of gann-and-financial-astrology-indicators)
# ---------------------------------------------------------------------------
class BradleySiderographStrategy(Strategy):
    """Port of the Bradley Siderograph from
    winxdevop/gann-and-financial-astrology-indicators.

    Donald Bradley's 1947 planetary barometer: a weighted sum of planetary
    aspects (longitude) plus declination parallels/contraparallels, turned
    into a momentum oscillator. Long when the siderograph score crosses
    above its own moving average, flat on the falling cross.
    """

    name = "bradley_siderograph"
    label = "Bradley Siderograph"
    description = "Weighted planetary aspects + declination parallels as a momentum barometer."

    LONG_W = {"conjunction": 3.0, "opposition": 3.0, "trine": 2.5,
              "square": 2.0, "sextile": 1.5}
    PARALLEL_W = 1.5
    SMA = 10

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        score = self._siderograph_score(day)
        self.state.setdefault("scores", []).append(score)
        if len(self.state["scores"]) < self.SMA + 1:
            ma = sum(self.state["scores"]) / len(self.state["scores"])
            self.state["prev_score"], self.state["prev_ma"] = score, ma
            return Signal(Action.HOLD, 0.0, f"Siderograph building (score {score:.1f})")
        scores = self.state["scores"]
        ma = sum(scores[-self.SMA:]) / self.SMA
        prev_score = self.state.get("prev_score")
        prev_ma = self.state.get("prev_ma")
        position = self.state.get("long", False)
        self.state["prev_score"], self.state["prev_ma"] = score, ma
        rising = prev_score is not None and prev_score <= prev_ma and score > ma
        falling = prev_score is not None and prev_score >= prev_ma and score < ma
        if not position and rising:
            self.state["long"] = True
            return Signal(Action.BUY, 0.7, f"Siderograph {score:.1f} rising above MA {ma:.1f}")
        if position and falling:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65, f"Siderograph {score:.1f} falling below MA {ma:.1f}")
        return Signal(Action.HOLD, 0.0, f"Siderograph {score:.1f} vs MA {ma:.1f}")

    def _siderograph_score(self, day: AstroDay) -> float:
        lon = day.longitudes
        dec = day.declinations
        total = 0.0
        names = sorted(lon)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                kind = aspect_between(lon[a], lon[b], orb=8)
                total += self.LONG_W.get(kind, 0.0)
                da, db = dec[a], dec[b]
                if abs(da - db) < 2.0:          # declination parallel
                    total += self.PARALLEL_W
                if abs(da + db) < 2.0:          # contraparallel
                    total += self.PARALLEL_W
        return total


# ---------------------------------------------------------------------------
# 10. Gann Planetary Price Levels  (port of gann-and-financial-astrology-indicators)
# ---------------------------------------------------------------------------
class GannPlanetaryLevelStrategy(Strategy):
    """Port of the Gann/Mikula price-and-longitude geometry from
    winxdevop/gann-and-financial-astrology-indicators.

    Gann's method converts planetary longitudes into price levels via a
    ratio (price per degree). The ratio is calibrated from the first bar
    so the Sun's level equals the starting price; Jupiter's level acts as
    the expansion support, Saturn's as the contraction resistance. Long
    on an upward cross of the Jupiter level, out on a downward cross.
    """

    name = "gann_levels"
    label = "Gann Planetary Levels"
    description = "Price-longitude ratio levels; long above Jupiter level, out below."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        if "ratio" not in self.state:
            sun_lon = day.longitudes["Sun"]
            self.state["ratio"] = price / sun_lon
            self.state["prev_above"] = price > self.state["ratio"] * day.longitudes["Jupiter"]
            return Signal(Action.HOLD, 0.0, "Calibrating Gann price-per-degree ratio")
        ratio = self.state["ratio"]
        jup = ratio * day.longitudes["Jupiter"]
        above = price > jup
        prev_above = self.state.get("prev_above")
        self.state["prev_above"] = above
        position = self.state.get("long", False)
        if not position and prev_above is False and above:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65, f"Price crossed above Jupiter level {jup:.0f}")
        if position and prev_above and not above:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65, f"Price crossed below Jupiter level {jup:.0f}")
        return Signal(Action.HOLD, 0.0, f"Price {price:.0f} vs Jupiter level {jup:.0f}")


# ---------------------------------------------------------------------------
# 11. Vedic Nakshatra Timing  (port of JyotishTrader + BHRAMHA)
# ---------------------------------------------------------------------------
class VedicNakshatraStrategy(Strategy):
    """Port of the Vedic timing layer from sonimaharshi1999/JyotishTrader
    and BhramhaAI/BHRAMHA-Trading-System.

    Trades only when the Moon's nakshatra (lunar mansion) is not blocked
    and lunar volatility is low. BHRAMHA hard-blocks trading in
    Ashwini/Dhanishta/Bharani/Mrigashira/Punarvasu, and treats the ~2
    days around new/full Moons as high-volatility risk windows.
    """

    name = "vedic_nakshatra"
    label = "Vedic Nakshatra Timing"
    description = "Flat in blocked nakshatras and near new/full Moon (lunar volatility gate)."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        nak, _ = nakshatra_of(day.longitudes["Moon"])
        blocked = nak in BLOCKED_NAKSHATRAS
        near_moon = day.is_new_moon or day.is_full_moon or day.is_eclipse
        flat = self.state.get("flat", False)
        self.state["nakshatra"], self.state["blocked"] = nak, blocked
        if (blocked or near_moon) and not flat:
            self.state["flat"] = True
            why = "blocked nakshatra" if blocked else "lunar volatility window (new/full Moon)"
            return Signal(Action.SELL, 0.6, f"{nak} {why} - risk-off", {"nakshatra": nak})
        if not blocked and not near_moon and flat:
            self.state["flat"] = False
            return Signal(Action.BUY, 0.55, f"{nak} - clear timing window, re-enter")
        if blocked or near_moon:
            return Signal(Action.HOLD, 0.0, f"{nak} - already flat, risk-off", {"nakshatra": nak})
        return Signal(Action.HOLD, 0.0, f"{nak} - clear, in-market", {"nakshatra": nak})


class VedicNakshatraIntradayStrategy(VedicNakshatraStrategy):
    """Intraday variant of the Vedic timing strategy.

    The Moon crosses a nakshatra boundary roughly once per day, at a random
    hour - a day-driven snapshot (00:00 UTC) can miss the exact transition.
    Evaluating the Moon at every bar lets this strategy flatten the instant
    a blocked mansion begins and re-enter the instant it clears, which is
    where the finer timeframes pay off.
    """

    name = "vedic_nakshatra_intraday"
    label = "Vedic Nakshatra (Intraday)"
    description = "Intraday nakshatra timing: blocked mansions and lunar-volatility gate at every bar."
    intraday = True


# ---------------------------------------------------------------------------
# 12. Sun Ingress Season  (port of gann-and-financial-astrology-indicators)
# ---------------------------------------------------------------------------
class SunIngressSeasonStrategy(Strategy):
    """Port of the planetary-ingress market-turn concept from
    winxdevop/gann-and-financial-astrology-indicators.

    The Sun's ingress into Aries (spring equinox) opens the expansion
    season; ingress into Libra (autumn equinox) closes it. Long from
    Aries ingress to Libra ingress, flat for the rest of the year.
    """

    name = "sun_ingress"
    label = "Sun Ingress Season"
    description = "Long from Aries ingress (equinox) to Libra ingress, flat otherwise."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        sun = day.longitudes["Sun"] % 360.0
        prev_season = self.state.get("season", False)
        long_now = self.state.get("long", False)
        # Aries ingress ~ 0 deg, Libra ingress ~ 180 deg (tolerance 1.5 deg).
        near_aries = min(sun, 360.0 - sun) < 1.5
        near_libra = abs(sun - 180.0) < 1.5
        season = sun < 180.0
        self.state["season"] = season
        if not prev_season and near_aries:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65, "Sun ingress into Aries - expansion season opens")
        if prev_season and near_libra:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65, "Sun ingress into Libra - season closes")
        if not long_now and season:
            return Signal(Action.HOLD, 0.0, "Expansion season (pre-entry transition pending)")
        return Signal(Action.HOLD, 0.0, "Outside seasonal ingress transitions")


def default_strategies() -> list[Strategy]:
    """The full strategy lineup: 6 original concepts + 6 ports."""
    return [
        LunarCycleStrategy(),
        MoonPhaseMomentumStrategy(),
        MercuryRetrogradeStrategy(),
        JupiterSaturnCycleStrategy(),
        TransitAspectStrategy(),
        EclipseReversalStrategy(),
        AstroTrendMAStrategy(),
        MoontraderScoreStrategy(),
        BradleySiderographStrategy(),
        GannPlanetaryLevelStrategy(),
        VedicNakshatraIntradayStrategy(),
        SunIngressSeasonStrategy(),
    ]

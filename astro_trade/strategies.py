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
from .indicators import ema, fib_levels, rsi, sma, swing_high_low
from .panchang import PanchangDay, panchang_from_astro


def _ma_cross(state: dict, history: list[float], fast_n: int, slow_n: int) -> str | None:
    """'above'/'below' if the fast/slow SMA pair crossed on the latest bar."""
    if len(history) < slow_n + 1:
        return None
    fast_now = sma(history, fast_n)
    slow_now = sma(history, slow_n)
    prev = state.get("ma_prev")
    if prev is None:
        state["ma_prev"] = (fast_now, slow_now)
        return None
    fast_prev, slow_prev = prev
    state["ma_prev"] = (fast_now, slow_now)
    if fast_prev <= slow_prev and fast_now > slow_now:
        return "above"
    if fast_prev >= slow_prev and fast_now < slow_now:
        return "below"
    return None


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
# Traditional indicator strategies (no astrology)
# ---------------------------------------------------------------------------
class SmaCrossStrategy(Strategy):
    """Classic SMA crossover trend following: long when the fast SMA
    crosses above the slow SMA, out on the opposite cross."""

    name = "sma_cross"
    label = "SMA Cross (TA)"
    description = "Trend following: long on fast SMA crossing above slow SMA."

    FAST, SLOW = 20, 60

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        cross = _ma_cross(self.state, history or [], self.FAST, self.SLOW)
        position = self.state.get("long", False)
        if not position and cross == "above":
            self.state["long"] = True
            return Signal(Action.BUY, 0.65, f"SMA{self.FAST} crossed above SMA{self.SLOW}")
        if position and cross == "below":
            self.state["long"] = False
            return Signal(Action.SELL, 0.65, f"SMA{self.FAST} crossed below SMA{self.SLOW}")
        return Signal(Action.HOLD, 0.0, "No SMA crossover")


class EmaCrossStrategy(Strategy):
    """EMA crossover trend following (12/26) - the classic MACD-family
    trend signal, without the MACD histogram."""

    name = "ema_cross"
    label = "EMA Cross (TA)"
    description = "Trend following: long on EMA12 crossing above EMA26."

    FAST, SLOW = 12, 26

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        history = history or []
        prev = self.state.get("ema_prev")
        fast_now, slow_now = ema(history, self.FAST), ema(history, self.SLOW)
        if fast_now is None or slow_now is None:
            return Signal(Action.HOLD, 0.0, "Building EMA warmup")
        cross = None
        if prev is not None:
            fp, sp = prev
            if fp <= sp and fast_now > slow_now:
                cross = "above"
            elif fp >= sp and fast_now < slow_now:
                cross = "below"
        self.state["ema_prev"] = (fast_now, slow_now)
        position = self.state.get("long", False)
        if not position and cross == "above":
            self.state["long"] = True
            return Signal(Action.BUY, 0.65, f"EMA{self.FAST} crossed above EMA{self.SLOW}")
        if position and cross == "below":
            self.state["long"] = False
            return Signal(Action.SELL, 0.65, f"EMA{self.FAST} crossed below EMA{self.SLOW}")
        return Signal(Action.HOLD, 0.0, "No EMA crossover")


class RsiStrategy(Strategy):
    """RSI mean reversion: long on oversold (<30), out on overbought (>70)."""

    name = "rsi"
    label = "RSI Mean Reversion (TA)"
    description = "Long when RSI < 30 (oversold), out when RSI > 70 (overbought)."

    PERIOD, OB, OS = 14, 70.0, 30.0

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        value = rsi(history or [], self.PERIOD)
        position = self.state.get("long", False)
        self.state["rsi"] = value
        if value is None:
            return Signal(Action.HOLD, 0.0, "Building RSI warmup")
        if not position and value < self.OS:
            self.state["long"] = True
            return Signal(Action.BUY, 0.6, f"RSI {value:.0f} oversold - mean reversion long")
        if position and value > self.OB:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6, f"RSI {value:.0f} overbought - exit")
        return Signal(Action.HOLD, 0.0, f"RSI {value:.0f} in neutral band")


class FibonacciRetracementStrategy(Strategy):
    """Fibonacci retracement trading: in an uptrend, buy the pullback into
    the 38.2-61.8% retracement band of the recent swing, sell at the
    prior swing high (0%) or when the trend breaks below 61.8%."""

    name = "fibonacci"
    label = "Fibonacci Retracement (TA)"
    description = "Buy pullbacks to 38-62% retracement in uptrends; sell at prior high."

    LOOKBACK = 60

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        history = history or []
        if len(history) < self.LOOKBACK + 1:
            return Signal(Action.HOLD, 0.0, "Building swing window")
        swing_high, swing_low = swing_high_low(history, self.LOOKBACK)
        levels = fib_levels(swing_high, swing_low)
        mid = levels[0.5]
        uptrend = price > mid
        retrace_band_lo, retrace_band_hi = levels[0.618], levels[0.382]
        position = self.state.get("long", False)
        self.state["levels"] = {f"{r:.3f}": round(v, 2) for r, v in levels.items()}

        if not position and uptrend and retrace_band_lo <= price <= retrace_band_hi:
            self.state["long"] = True
            return Signal(Action.BUY, 0.6,
                          f"Pullback into Fib band (38-62%) in uptrend; "
                          f"levels {self.state['levels']}")
        if position and (price >= levels[0.0] or not uptrend and price < retrace_band_lo):
            self.state["long"] = False
            why = "reached swing high (0%)" if price >= levels[0.0] else "trend broke below 61.8%"
            return Signal(Action.SELL, 0.6, f"Fib exit: {why}")
        return Signal(Action.HOLD, 0.0, f"Fib: uptrend={uptrend}, price vs band")


# ---------------------------------------------------------------------------
# Hybrid strategies - astrology + indicators combined for entries AND exits
# ---------------------------------------------------------------------------
class HybridStrategy(Strategy):
    """Combines an astrology strategy with an indicator strategy.

    - Entry: the astrology signal leads and the indicator gates it. With
      entry_mode="astro_lead" (default), a BUY fires when the astro strategy
      signals BUY and the indicator is not signalling SELL - the trade
      needs astrological confirmation and technical non-opposition. With
      entry_mode="both", the indicator must also signal BUY (strict).
    - Exit: fires SELL when EITHER sub-strategy signals SELL (either
      source of weakness ends the trade).
    """

    name = "hybrid"
    label = "Hybrid"
    description = "Astrology-led entry with indicator gate; exit when either flips."

    def __init__(self, astro: Strategy, indicator: Strategy,
                 entry_mode: str = "astro_lead") -> None:
        super().__init__()
        if entry_mode not in ("astro_lead", "both"):
            raise ValueError(f"Unknown entry_mode {entry_mode!r}")
        self.astro = astro
        self.indicator = indicator
        self.entry_mode = entry_mode

    def reset(self) -> None:
        super().reset()
        self.astro.reset()
        self.indicator.reset()

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        a = self.astro.on_day(day, price, history)
        t = self.indicator.on_day(day, price, history)
        position = self.state.get("long", False)
        a_buy, a_sell = a.action == Action.BUY, a.action == Action.SELL
        t_buy, t_sell = t.action == Action.BUY, t.action == Action.SELL
        detail = {"astro": a.reason, "indicator": t.reason}

        if position:
            if a_sell or t_sell:
                self.state["long"] = False
                who = "astrology" if a_sell else "indicator"
                conf = max(a.confidence if a_sell else 0.0,
                           t.confidence if t_sell else 0.0)
                return Signal(Action.SELL, conf, f"Hybrid exit - {who} signalled SELL", detail)
            return Signal(Action.HOLD, 0.0, "Hybrid: holding, both sources neutral", detail)

        if a_buy and t_buy:
            self.state["long"] = True
            return Signal(Action.BUY, min(a.confidence, t.confidence),
                          "Hybrid entry - astrology and indicator both BUY", detail)
        if self.entry_mode == "astro_lead" and a_buy and not t_sell:
            self.state["long"] = True
            return Signal(Action.BUY, round(a.confidence * 0.8, 2),
                          "Hybrid entry - astro BUY with indicator not opposed", detail)
        if a_sell and t_sell:
            return Signal(Action.SELL, max(a.confidence, t.confidence),
                          "Hybrid: both sources SELL - stay flat", detail)
        return Signal(Action.HOLD, 0.0, "Hybrid: waiting for astrology+indicator agreement", detail)


class AstroTrendOnlyStrategy(Strategy):
    """Astrology-only trend signal (no price indicator): BUY while the
    rolling fast-planet aspect window is bullish, SELL while bearish."""

    name = "astro_trend_only"
    label = "Astro Trend (astro only)"
    description = "Rolling fast-planet aspect trend: bullish window = BUY, bearish = SELL."

    WINDOW = 2

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        self.state.setdefault("trend", []).append(self._day_trend(day))
        self.state["trend"] = self.state["trend"][-self.WINDOW:]
        window = self.state["trend"]
        if len(window) == self.WINDOW and all(t == 1 for t in window):
            return Signal(Action.BUY, 0.6, "Astro trend window bullish")
        if len(window) == self.WINDOW and all(t == -1 for t in window):
            return Signal(Action.SELL, 0.6, "Astro trend window bearish")
        return Signal(Action.HOLD, 0.0, "Astro trend window mixed")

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


class AstroTrendEMAHybrid(HybridStrategy):
    """Astrology trend + EMA crossover: enter when the astro trend window
    is bullish AND the EMA12 crosses above EMA26; exit when either turns
    bearish."""

    name = "hybrid_astro_ema"
    label = "Hybrid: Astro Trend + EMA"
    description = "Entry: astro trend bullish + EMA12/26 bull cross; exit on either flip."

    def __init__(self) -> None:
        super().__init__(AstroTrendOnlyStrategy(), EmaCrossStrategy())


class LunarSMAHybrid(HybridStrategy):
    """Lunar cycle + SMA crossover: enter at New Moon only when the SMA
    trend is confirming (fast above slow); exit at Full Moon or on the
    SMA cross down."""

    name = "hybrid_lunar_sma"
    label = "Hybrid: Lunar + SMA"
    description = "Entry: New Moon + SMA bull cross; exit: Full Moon or SMA bear cross."

    def __init__(self) -> None:
        super().__init__(LunarCycleStrategy(), SmaCrossStrategy())


class FibonacciPhaseHybrid(HybridStrategy):
    """Fibonacci retracement + Moon-phase momentum: enter a Fib pullback
    only during the waxing growth arc; exit on the Fib target or when the
    Moon phase turns unfavourable."""

    name = "hybrid_fib_phase"
    label = "Hybrid: Fibonacci + Moon Phase"
    description = "Entry: Fib pullback during waxing arc; exit on Fib target or phase flip."

    def __init__(self) -> None:
        super().__init__(MoonPhaseMomentumStrategy(), FibonacciRetracementStrategy())


class LunarEMAHybrid(HybridStrategy):
    """Lunar cycle + EMA crossover: enter at New Moon only when the EMA
    trend is not opposing; exit at Full Moon or on the EMA cross down."""

    name = "hybrid_lunar_ema"
    label = "Hybrid: Lunar + EMA"
    description = "Entry: New Moon + EMA12/26 not bearish; exit: Full Moon or EMA bear cross."

    def __init__(self) -> None:
        super().__init__(LunarCycleStrategy(), EmaCrossStrategy())


class LunarRSIHybrid(HybridStrategy):
    """Lunar cycle + RSI mean reversion: enter at New Moon when RSI is
    oversold or neutral (dip-buying the lunar turn); exit at Full Moon or
    when RSI turns overbought."""

    name = "hybrid_lunar_rsi"
    label = "Hybrid: Lunar + RSI"
    description = "Entry: New Moon + RSI not overbought; exit: Full Moon or RSI overbought."

    def __init__(self) -> None:
        super().__init__(LunarCycleStrategy(), RsiStrategy())


class TransitEMAHybrid(HybridStrategy):
    """Transit aspects + EMA crossover: enter on a bullish transit-aspect
    day when the EMA trend is not opposing; exit on a bearish transit day
    or the EMA cross down."""

    name = "hybrid_transit_ema"
    label = "Hybrid: Transit + EMA"
    description = "Entry: transit bullish + EMA12/26 not bearish; exit on either flip."

    def __init__(self) -> None:
        super().__init__(TransitAspectStrategy(), EmaCrossStrategy())


class MoontraderEMAHybrid(HybridStrategy):
    """Moontrader composite score + EMA crossover: enter on a strong
    composite score when the EMA trend is not opposing; exit when the
    score weakens or the EMA turns down."""

    name = "hybrid_moontrader_ema"
    label = "Hybrid: Moontrader + EMA"
    description = "Entry: composite score bullish + EMA not bearish; exit on either flip."

    def __init__(self) -> None:
        super().__init__(MoontraderScoreStrategy(), EmaCrossStrategy())


class VedicEMAHybrid(HybridStrategy):
    """Intraday Vedic nakshatra gate + EMA crossover: enter only when the
    Moon's nakshatra allows trading AND the EMA trend is not opposing;
    flatten instantly on a blocked nakshatra, EMA bear cross, or the
    new/full-Moon volatility gate."""

    name = "hybrid_vedic_ema"
    label = "Hybrid: Vedic + EMA"
    description = "Intraday: Vedic nakshatra gate + EMA12/26 trend filter."
    intraday = True

    def __init__(self) -> None:
        super().__init__(VedicNakshatraIntradayStrategy(), EmaCrossStrategy())


class VedicSMAHybrid(HybridStrategy):
    """Intraday Vedic nakshatra gate + SMA crossover: enter only when the
    nakshatra allows trading AND the SMA trend is not opposing; flatten on
    a blocked nakshatra, SMA bear cross, or volatility gate."""

    name = "hybrid_vedic_sma"
    label = "Hybrid: Vedic + SMA"
    description = "Intraday: Vedic nakshatra gate + SMA20/60 trend filter."
    intraday = True

    def __init__(self) -> None:
        super().__init__(VedicNakshatraIntradayStrategy(), SmaCrossStrategy())


class AstroTrendRSIHybrid(HybridStrategy):
    """Astro trend + RSI mean reversion: enter on a bullish astro trend
    window when RSI is not overbought; exit when the trend window turns
    bearish or RSI turns overbought."""

    name = "hybrid_astro_rsi"
    label = "Hybrid: Astro Trend + RSI"
    description = "Entry: astro trend bullish + RSI not overbought; exit on either flip."

    def __init__(self) -> None:
        super().__init__(AstroTrendOnlyStrategy(), RsiStrategy())


# ---------------------------------------------------------------------------
# Panchang-based strategies
#
# These strategies base their decisions directly on the daily Vedic
# panchang - tithi, nakshatra, yoga and karana - computed locally from
# the Sun/Moon longitudes (see astro_trade/panchang.py). They are the
# strategies that make AstroTrade's "Vedic strategies" genuinely
# panchang-driven rather than only displaying panchang on the dashboard.
# ---------------------------------------------------------------------------
class PanchangMuhurtaStrategy(Strategy):
    """Trade only during auspicious muhurta - the classical Vedic rule
    for beginning any activity, including commerce.

    Entry (BUY) is allowed only when BOTH the day's **yoga** is
    auspicious (not one of the nine inauspicious Nitya Yogas) AND the
    **karana** is favourable for trade (Bava/Balava/Vanija/Chatushpada).
    If either turns inauspicious the strategy goes flat (SELL) - the
    muhurta is no longer suitable for a new venture. This is the
    muhurta-shastra logic applied directly to position management.
    """

    name = "panchang_muhurta"
    label = "Panchang Muhurta Gate"
    description = "Enter only on auspicious yoga + trade karana; flatten when either turns inauspicious."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["panchang"] = pc

        if long:
            if not pc.yoga_auspicious:
                self.state["long"] = False
                return Signal(Action.SELL, 0.65,
                              f"Yoga {pc.yoga} turned inauspicious - muhurta closed",
                              self._detail(pc))
            if pc.karana_inauspicious:
                self.state["long"] = False
                return Signal(Action.SELL, 0.65,
                              f"Karana {pc.karana} inauspicious - exiting",
                              self._detail(pc))
            return Signal(Action.HOLD, 0.0,
                          f"{pc.yoga}/{pc.karana} auspicious - holding",
                          self._detail(pc))

        if pc.yoga_auspicious and pc.karana_favorable:
            self.state["long"] = True
            return Signal(Action.BUY, 0.7,
                          f"Auspicious muhurta: yoga {pc.yoga}, karana {pc.karana}",
                          self._detail(pc))
        # Inauspicious: stay flat with a reason.
        why = []
        if not pc.yoga_auspicious:
            why.append(f"inauspicious yoga {pc.yoga}")
        if not pc.karana_favorable:
            why.append(f"karana {pc.karana} not trade-favourable")
        return Signal(Action.HOLD, 0.0,
                      "No entry - " + "; ".join(why), self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"tithi": pc.tithi, "nakshatra": pc.nakshatra,
                "yoga": pc.yoga, "karana": pc.karana,
                "yoga_auspicious": pc.yoga_auspicious,
                "karana_favorable": pc.karana_favorable}


class PanchangTithiyaStrategy(Strategy):
    """Trade on the tithi (lunar-day) phase.

    The tithi is the Moon's elongation from the Sun in 12-degree steps.
    Waxing **Shukla** tithis (growing light) are treated as a constructive
    accumulation window (BUY); waning **Krishna** tithis (diminishing
    light) are treated as a distribution window (SELL/flat). New Moon
    (Amavasya) is an accumulation buy, Full Moon (Poornima) a distribution
    sell - the classic lunar-phase rule, now driven by the actual tithi
    rather than the raw moon-phase flag.
    """

    name = "panchang_tithiya"
    label = "Panchang Tithi Phase"
    description = "BUY on Shukla (waxing) tithis, SELL on Krishna (waning); Amavasya buy, Poornima sell."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["tithi"] = pc.tithi

        if pc.is_new_moon:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65,
                          f"Amavasya ({pc.tithi}) - accumulation window",
                          self._detail(pc))
        if pc.is_full_moon:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Poornima ({pc.tithi}) - distribution window",
                          self._detail(pc))
        if pc.tithi_phase == "Shukla":
            self.state["long"] = True
            return Signal(Action.BUY, 0.55,
                          f"Shukla tithi {pc.tithi} - growing light, accumulate",
                          self._detail(pc))
        # Krishna (waning)
        self.state["long"] = False
        if long:
            return Signal(Action.SELL, 0.55,
                          f"Krishna tithi {pc.tithi} - waning light, distribute",
                          self._detail(pc))
        return Signal(Action.HOLD, 0.0,
                      f"Krishna tithi {pc.tithi} - waning, stay flat",
                      self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"tithi": pc.tithi, "tithi_number": pc.tithi_number,
                "tithi_phase": pc.tithi_phase, "nakshatra": pc.nakshatra}


class PanchangNakshatraYogaStrategy(Strategy):
    """Timing strategy that combines the Moon's **nakshatra** and the
    day's **yoga** into a single timing verdict.

    The Moon's nakshatra governs the *quality* of the day (blocked
    mansions are risk-off, per the existing Vedic layer), and the yoga
    governs whether the day is auspicious for a new venture. Entry is
    allowed only when the nakshatra is not blocked AND the yoga is
    auspicious. Exit fires when either condition fails. This layers the
    panchang's yoga directly on top of the nakshatra gate.
    """

    name = "panchang_nakshatra_yoga"
    label = "Panchang Nakshatra + Yoga"
    description = "Enter on unblocked nakshatra + auspicious yoga; flatten when either fails."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        nak, _ = nakshatra_of(day.longitudes["Moon"])
        blocked = nak in BLOCKED_NAKSHATRAS
        self.state["nakshatra"] = nak
        self.state["yoga"] = pc.yoga
        long = self.state.get("long", False)

        if long:
            if blocked:
                self.state["long"] = False
                return Signal(Action.SELL, 0.6,
                              f"{nak} blocked nakshatra - exit", self._detail(pc, nak, blocked))
            if not pc.yoga_auspicious:
                self.state["long"] = False
                return Signal(Action.SELL, 0.6,
                              f"Yoga {pc.yoga} inauspicious - exit", self._detail(pc, nak, blocked))
            return Signal(Action.HOLD, 0.0,
                          f"{nak} clear, {pc.yoga} auspicious - holding",
                          self._detail(pc, nak, blocked))

        if not blocked and pc.yoga_auspicious:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65,
                          f"{nak} clear + {pc.yoga} auspicious - enter",
                          self._detail(pc, nak, blocked))
        why = []
        if blocked:
            why.append(f"blocked nakshatra {nak}")
        if not pc.yoga_auspicious:
            why.append(f"inauspicious yoga {pc.yoga}")
        return Signal(Action.HOLD, 0.0,
                      "No entry - " + "; ".join(why), self._detail(pc, nak, blocked))

    @staticmethod
    def _detail(pc: PanchangDay, nak: str, blocked: bool) -> dict:
        return {"nakshatra": nak, "blocked": blocked,
                "yoga": pc.yoga, "yoga_auspicious": pc.yoga_auspicious,
                "tithi": pc.tithi, "karana": pc.karana}


class PanchangKaranaTrendStrategy(Strategy):
    """Trend strategy driven by the **karana** cycle.

    The karana (half-tithi) repeats on an 11-day cycle. Moveable
    karanas (Bava, Balava, Kaulava, Taitila, Gara, Vanija) are treated
    as constructive; the fixed karanas (Shakuni, Chatushpada, Naga,
    Kimstughna) and the inauspicious Vishti as cautionary. BUY while the
    karana is constructive, SELL/flat when it turns inauspicious. This
    is a pure panchang-timing trend overlay.
    """

    name = "panchang_karana"
    label = "Panchang Karana Trend"
    description = "BUY on constructive karanas, flatten on inauspicious karana."

    CONSTRUCTIVE = frozenset({"Bava", "Balava", "Kaulava", "Taitila",
                              "Gara", "Vanija", "Chatushpada"})

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        constructive = pc.karana in self.CONSTRUCTIVE
        self.state["karana"] = pc.karana

        if long and not constructive:
            self.state["long"] = False
            return Signal(Action.SELL, 0.55,
                          f"Karana {pc.karana} turned cautionary - flatten",
                          self._detail(pc))
        if not long and constructive:
            self.state["long"] = True
            return Signal(Action.BUY, 0.55,
                          f"Karana {pc.karana} constructive - enter",
                          self._detail(pc))
        reason = f"{pc.karana} constructive - holding" if long \
            else f"{pc.karana} cautionary - stay flat"
        return Signal(Action.HOLD, 0.0, reason, self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"karana": pc.karana, "karana_favorable": pc.karana_favorable,
                "tithi": pc.tithi, "yoga": pc.yoga}


class PanchangEMAHybrid(HybridStrategy):
    """Panchang muhurta gate + EMA trend filter.

    The panchang (auspicious yoga + trade karana) decides *whether* a
    trade is permitted; the EMA crossover decides *direction*. Enter only
    when the muhurta is open and the EMA trend is bullish; exit when the
    muhurta closes or the EMA turns bearish. This is a panchang-driven
    hybrid: the panchang is the leading gate, not a display overlay.
    """

    name = "hybrid_panchang_ema"
    label = "Hybrid: Panchang + EMA"
    description = "Panchang muhurta gate leads; EMA crossover confirms direction."

    def __init__(self) -> None:
        super().__init__(PanchangMuhurtaStrategy(), EmaCrossStrategy())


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
        return _ma_cross(self.state, history, self.SLOW_MA // self.FAST_DIV, self.SLOW_MA)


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
    """The full strategy lineup: astrology concepts, traditional TA
    strategies, and astrology+indicator hybrids."""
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
        SmaCrossStrategy(),
        EmaCrossStrategy(),
        RsiStrategy(),
        FibonacciRetracementStrategy(),
        AstroTrendEMAHybrid(),
        LunarSMAHybrid(),
        FibonacciPhaseHybrid(),
        LunarEMAHybrid(),
        LunarRSIHybrid(),
        TransitEMAHybrid(),
        MoontraderEMAHybrid(),
        VedicEMAHybrid(),
        VedicSMAHybrid(),
        AstroTrendRSIHybrid(),
        PanchangMuhurtaStrategy(),
        PanchangTithiyaStrategy(),
        PanchangNakshatraYogaStrategy(),
        PanchangKaranaTrendStrategy(),
        PanchangEMAHybrid(),
    ]

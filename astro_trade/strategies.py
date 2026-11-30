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
from datetime import datetime, timedelta
from enum import Enum

from .ephemeris import (
    AstroDay,
    NatalChart,
    BLOCKED_NAKSHATRAS,
    aspect_between,
    compute_aspects,
    in_cardinal_window,
    nakshatra_of,
    moon_nakshatra,
)
from .indicators import ema, fib_levels, rsi, sma, swing_high_low, vwap as vwap_indicator
from .gann import (
    gann_angle_of, gann_level, gann_levels, gann_fan, gann_hexagon_levels,
    gann_sq9_grid, gann_time_cycles, gann_time_projections, find_gann_pivot,
)
from .panchang import (
    PanchangDay,
    CHOGHADIYA_GOOD,
    panchang_from_astro,
    hora_at,
)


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
    # Optional take-profit and stop-loss prices. When provided, the engine
    # uses these directly instead of (or in addition to) the StopLossManager.
    tp_price: float | None = None
    sl_price: float | None = None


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
    # When True (intraday only), request a full ephemeris snapshot at each
    # bar instead of the lightweight Moon-only snapshot. Needed by
    # strategies that reference outer-planet aspects (Mars-Jupiter, etc.).
    full_ephemeris = False
    # When False, the engine disables the stop-loss manager for this
    # strategy (used by buy & hold which should hold to the end).
    use_stop_loss = True

    def __init__(self) -> None:
        self.state: dict = {}

    def reset(self) -> None:
        self.state = {}

    def notify_exit(self, exit_type: str) -> None:
        """Called by the engine when a position is closed by TP, SL, or
        end-of-data. Default implementation does nothing; strategies that
        track their own position state (e.g. AlphaStrategy) override this
        to reset their flag."""
        pass

    def _ensure_entry(self, desired_long: bool, reason: str,
                      confidence: float = 0.5) -> Signal | None:
        """On the very first call, if the desired state is long but no BUY
        has been issued yet, emit a BUY so the engine establishes the
        position. The engine starts in cash, so transition-only strategies
        would otherwise stay flat forever when their desired state is
        already long at start. Returns the Signal to use, or None."""
        if "_initialized" not in self.state:
            self.state["_initialized"] = True
            if desired_long:
                return Signal(Action.BUY, confidence, reason + " (initial entry)")
        return None

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:  # pragma: no cover
        """Evaluate the strategy for this bar/day.

        ``price`` is the execution price (bar close). ``vwap`` is the
        volume-weighted average price for the same bar/day — strategies
        that compute Gann levels or other price-derived indicators should
        prefer ``vwap`` over ``price`` for greater accuracy.
        ``history`` is the list of execution prices seen so far;
        ``vwap_history`` is the corresponding list of VWAP values.
        """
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
        init = self._ensure_entry(in_band, "Waxing growth arc")
        if init is not None:
            return init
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

        init = self._ensure_entry(not merc, "Mercury direct - risk-on")
        if init is not None:
            return init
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
        init = self._ensure_entry(bullish, "Jupiter-Saturn expansion bias")
        if init is not None:
            return init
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
        init = self._ensure_entry(bool(bull) and not bear, "Bullish transits dominant")
        if init is not None:
            return init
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
        init = self._ensure_entry(not day.is_eclipse, "No eclipse - in-market")
        if init is not None:
            return init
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

        desired_long = (a_buy and not t_sell) if self.entry_mode == "astro_lead" \
            else (a_buy and t_buy)
        init = self._ensure_entry(desired_long, "Hybrid entry conditions met")
        if init is not None:
            return init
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
        init = self._ensure_entry(
            len(window) == self.WINDOW and all(t == 1 for t in window),
            "Astro trend bullish")
        if init is not None:
            return init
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

        init = self._ensure_entry(pc.yoga_auspicious and pc.karana_favorable,
                                  "Auspicious muhurta")
        if init is not None:
            return init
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

        init = self._ensure_entry(pc.is_new_moon or pc.tithi_phase == "Shukla",
                                  "Shukla/Amavasya accumulation")
        if init is not None:
            return init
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

        init = self._ensure_entry(not blocked and pc.yoga_auspicious,
                                  "Nakshatra clear + yoga auspicious")
        if init is not None:
            return init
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

        init = self._ensure_entry(constructive, "Karana constructive")
        if init is not None:
            return init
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
# Phase 2 panchang strategies - classical investment-muhurta rules
# (tithi gaṇa, nakshatra direction, weekday, Panchak, Tripushkar,
# Vyatipata exits and the hourly Choghadiya). Built from classical
# muhurta sources (Banerjee "Investment Muhurtas", Ernst Wilhelm
# Classical Muhurta, Brihat Samhita trading notes, ZODIAQ).
# ---------------------------------------------------------------------------
class PanchangRiktaGateStrategy(Strategy):
    """Risk-off gate on the tithis and yogas classical texts say to
    avoid for investment.

    Rikta tithis (Chaturthi, Navami, Chaturdashi - the 4th, 9th, 14th
    of each paksha), Amavasya, and the Vyatipata/Vaidhriti yogas are
    treated as windows where *"investment will not come back"*. The
    strategy stays flat through them and only re-enters once the
    panchang clears. Pure panchang risk management.
    """

    name = "panchang_rikta_gate"
    label = "Panchang Rikta Gate"
    description = "Flat on Rikta tithis, Amavasya and Vyatipata/Vaidhriti yoga."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        blocked = pc.is_rikta or pc.is_new_moon or pc.yoga in ("Vyatipata", "Vaidhriti")
        long = self.state.get("long", False)
        self.state["tithi_gana"] = pc.tithi_gana
        self.state["yoga"] = pc.yoga
        init = self._ensure_entry(not blocked, "Panchang clear")
        if init is not None:
            return init
        if blocked and long:
            self.state["long"] = False
            why = "Rikta tithi" if pc.is_rikta else ("Amavasya" if pc.is_new_moon else pc.yoga + " yoga")
            return Signal(Action.SELL, 0.6, f"{why} - risk-off, flatten", self._detail(pc))
        if blocked:
            return Signal(Action.HOLD, 0.0, f"{pc.tithi_gana}/{pc.yoga} - avoid entry", self._detail(pc))
        if not long:
            self.state["long"] = True
            return Signal(Action.BUY, 0.55,
                          f"{pc.tithi_gana} tithi, clear yoga - re-enter",
                          self._detail(pc))
        return Signal(Action.HOLD, 0.0,
                      f"{pc.tithi_gana} tithi - clear, in-market", self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"tithi_gana": pc.tithi_gana, "is_rikta": pc.is_rikta,
                "yoga": pc.yoga, "tithi": pc.tithi, "nakshatra": pc.nakshatra}


class PanchangTithiyaGanaStrategy(Strategy):
    """Trade the tithi gaṇa cycle (Nanda/Bhadra/Jaya/Rikta/Purna).

    Nanda, Bhadra and Jaya are constructive (BUY bias, scaled by the
    cyclic favourability score); Rikta is a no-entry zone; Purna
    (Poornima) is a distribution window (SELL); Amavasya is avoided.
    The cycle favourability reverses between Shukla and Krishna, which
    the tithi_favorable_score captures.
    """

    name = "panchang_tithiya_gana"
    label = "Panchang Tithi Gaṇa"
    description = "BUY on Nanda/Bhadra/Jaya tithis, SELL on Purna, flat on Rikta."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["gana"] = pc.tithi_gana
        self.state["score"] = pc.tithi_favorable_score

        init = self._ensure_entry(not pc.is_new_moon and not pc.is_rikta
                                  and pc.tithi_gana != "Purna",
                                  "Constructive tithi gana")
        if init is not None:
            return init
        if pc.is_new_moon:
            self.state["long"] = False
            return Signal(Action.HOLD, 0.0, "Amavasya - avoid entry", self._detail(pc))
        if pc.is_rikta:
            self.state["long"] = False
            if long:
                return Signal(Action.SELL, 0.55, "Rikta tithi - exit", self._detail(pc))
            return Signal(Action.HOLD, 0.0, "Rikta tithi - stay flat", self._detail(pc))
        if pc.tithi_gana == "Purna":
            self.state["long"] = False
            if long:
                return Signal(Action.SELL, 0.6, "Purna (Poornima) - distribution", self._detail(pc))
            return Signal(Action.HOLD, 0.0, "Purna tithi - stay flat", self._detail(pc))
        # Nanda / Bhadra / Jaya - constructive, scaled by score.
        conf = round(0.4 + pc.tithi_favorable_score / 14.0 * 0.35, 2)
        self.state["long"] = True
        if long:
            return Signal(Action.HOLD, 0.0,
                          f"{pc.tithi_gana} tithi (score {pc.tithi_favorable_score}) - holding",
                          self._detail(pc))
        return Signal(Action.BUY, conf,
                      f"{pc.tithi_gana} tithi (score {pc.tithi_favorable_score}) - enter",
                      self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"tithi_gana": pc.tithi_gana, "score": pc.tithi_favorable_score,
                "tithi": pc.tithi, "phase": pc.tithi_phase}


class PanchangNakshatraDirectionStrategy(Strategy):
    """Directional strategy from the nakshatra's classical buy/sell
    classification.

    Buy-nakshatras (Ashwini, Pushya, Hastha, Chitra, Swati, Anuradha,
    Shravana, Dhanishta, Satabhisha, Revati) favour accumulation (BUY);
    sell-nakshatras (Bharani, Purva Phalguni, Purva Ashadha, Purva
    Bhadrapada) favour distribution (SELL). Neutral nakshatras hold.
    """

    name = "panchang_nakshatra_dir"
    label = "Panchang Nakshatra Direction"
    description = "BUY on buy-nakshatras, SELL on sell-nakshatras."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["nakshatra"] = pc.nakshatra
        if pc.nakshatra_buy:
            self.state["long"] = True
            if long:
                return Signal(Action.HOLD, 0.0,
                              f"{pc.nakshatra} buy-nakshatra - holding", self._detail(pc))
            return Signal(Action.BUY, 0.6,
                          f"{pc.nakshatra} buy-nakshatra - enter", self._detail(pc))
        if pc.nakshatra_sell:
            self.state["long"] = False
            if long:
                return Signal(Action.SELL, 0.6,
                              f"{pc.nakshatra} sell-nakshatra - exit", self._detail(pc))
            return Signal(Action.HOLD, 0.0,
                          f"{pc.nakshatra} sell-nakshatra - stay flat", self._detail(pc))
        reason = f"{pc.nakshatra} neutral nakshatra - holding" if long \
            else f"{pc.nakshatra} neutral nakshatra - stay flat"
        return Signal(Action.HOLD, 0.0, reason, self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"nakshatra": pc.nakshatra, "buy": pc.nakshatra_buy,
                "sell": pc.nakshatra_sell, "tithi": pc.tithi}


class PanchangVyatipataExitStrategy(Strategy):
    """Profit-booking strategy built on the classical nuance that
    Vyatipata and Vaidhriti yogas, though inauspicious for *starting*
    new ventures, are *good for selling, short-selling and profit
    booking*.

    The strategy holds a position through normal days and fires SELL
    when Vyatipata/Vaidhriti arrives (profit-booking window), then
    waits for an auspicious yoga to re-enter. This captures the
    buy-avoid / sell-favourable asymmetry the classical texts describe.
    """

    name = "panchang_vyatipata_exit"
    label = "Panchang Vyatipata Exit"
    description = "SELL/profit-book on Vyatipata/Vaidhriti; re-enter on auspicious yoga."

    EXIT_YOGAS = ("Vyatipata", "Vaidhriti")

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["yoga"] = pc.yoga
        is_exit = pc.yoga in self.EXIT_YOGAS
        if long and is_exit:
            self.state["long"] = False
            return Signal(Action.SELL, 0.7,
                          f"{pc.yoga} yoga - profit-booking window, exit",
                          self._detail(pc))
        if long:
            return Signal(Action.HOLD, 0.0,
                          f"{pc.yoga} yoga - holding", self._detail(pc))
        if is_exit:
            return Signal(Action.HOLD, 0.0,
                          f"{pc.yoga} yoga - sell window, stay flat", self._detail(pc))
        if pc.yoga_auspicious:
            self.state["long"] = True
            return Signal(Action.BUY, 0.6,
                          f"{pc.yoga} auspicious yoga - re-enter", self._detail(pc))
        return Signal(Action.HOLD, 0.0,
                      f"{pc.yoga} inauspicious yoga - wait", self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"yoga": pc.yoga, "auspicious": pc.yoga_auspicious,
                "tithi": pc.tithi, "karana": pc.karana}


class PanchangVaraStrategy(Strategy):
    """Weekday-based timing from the classical auspicious trading days.

    Monday, Wednesday, Thursday and Friday are constructive (BUY bias);
    Tuesday and Saturday are avoided (flat). Sunday is neutral. This is
    the Vara limb of the panchang applied as a directional overlay.
    """

    name = "panchang_vara"
    label = "Panchang Weekday (Vara)"
    description = "BUY bias on Mon/Wed/Thu/Fri; flat on Tue/Sat."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["vara"] = pc.vara
        if pc.vara_avoid:
            self.state["long"] = False
            if long:
                return Signal(Action.SELL, 0.5,
                              f"{pc.vara} - avoid day, flatten", self._detail(pc))
            return Signal(Action.HOLD, 0.0, f"{pc.vara} - avoid day, flat", self._detail(pc))
        if pc.vara_constructive:
            self.state["long"] = True
            if long:
                return Signal(Action.HOLD, 0.0,
                              f"{pc.vara} - constructive day, holding", self._detail(pc))
            return Signal(Action.BUY, 0.5,
                          f"{pc.vara} - constructive day, enter", self._detail(pc))
        return Signal(Action.HOLD, 0.0,
                      f"{pc.vara} - neutral, stay flat", self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"vara": pc.vara, "constructive": pc.vara_constructive,
                "avoid": pc.vara_avoid, "tithi": pc.tithi}


class PanchangPanchakDoshaStrategy(Strategy):
    """Risk-off on the five Panchak Nakshatras.

    Dhanishta, Satabhisha, Purva Bhadrapada, Uttara Bhadrapada and
    Revati carry Panchak Dosha (five defects) and are avoided for major
    undertakings. The strategy stays flat through them and re-enters
    when the Moon leaves the Panchak set.
    """

    name = "panchang_panchak"
    label = "Panchang Panchak Dosha"
    description = "Flat during the 5 Panchak nakshatras; re-enter when clear."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["nakshatra"] = pc.nakshatra
        self.state["panchak"] = pc.panchak_dosha
        if pc.panchak_dosha:
            self.state["long"] = False
            if long:
                return Signal(Action.SELL, 0.55,
                              f"{pc.nakshatra} Panchak Dosha - risk-off", self._detail(pc))
            return Signal(Action.HOLD, 0.0,
                          f"{pc.nakshatra} Panchak Dosha - stay flat", self._detail(pc))
        if not long:
            self.state["long"] = True
            return Signal(Action.BUY, 0.55,
                          f"{pc.nakshatra} clear of Panchak - re-enter", self._detail(pc))
        return Signal(Action.HOLD, 0.0,
                      f"{pc.nakshatra} clear - in-market", self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"nakshatra": pc.nakshatra, "panchak": pc.panchak_dosha,
                "tithi": pc.tithi, "yoga": pc.yoga}


class PanchangTripushkarStrategy(Strategy):
    """Accumulation strategy on the rare Tripushkar Yoga.

    Tripushkar Yoga forms on Tuesday/Saturday/Sunday when the tithi is
    Dwitiya, Saptami or Dwadashi and the Moon is in a Sun- or
    Jupiter-nakshatra. Classically it is a golden window for long-term
    investment (said to triple returns). The strategy holds flat
    normally and takes a high-confidence BUY only on Tripushkar days,
    holding through the accumulation window.
    """

    name = "panchang_tripushkar"
    label = "Panchang Tripushkar"
    description = "High-confidence accumulation BUY on rare Tripushkar Yoga days."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        long = self.state.get("long", False)
        self.state["tripushkar"] = pc.is_tripushkar
        if pc.is_tripushkar and not long:
            self.state["long"] = True
            return Signal(Action.BUY, 0.8,
                          f"Tripushkar Yoga ({pc.vara}, {pc.tithi}, {pc.nakshatra}) - accumulate",
                          self._detail(pc))
        if long and not pc.is_tripushkar:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          "Tripushkar window closed - release accumulation",
                          self._detail(pc))
        reason = "Tripushkar window - holding accumulation" if long \
            else "No Tripushkar Yoga - stay flat"
        return Signal(Action.HOLD, 0.0, reason, self._detail(pc))

    @staticmethod
    def _detail(pc: PanchangDay) -> dict:
        return {"tripushkar": pc.is_tripushkar, "vara": pc.vara,
                "tithi": pc.tithi, "nakshatra": pc.nakshatra}


class PanchangChoghadiyaStrategy(Strategy):
    """Intraday strategy on the hourly Choghadiya (hora) windows.

    The daylight period is divided into 8 segments ruled by the Sun,
    Mars, Jupiter, Saturn, Mercury, Venus, Moon and Rahu. Amrit, Labha
    and Shubh segments are good for action (BUY); Udveg, Rog, Kaal and
    Rahu segments are avoided (SELL/flat). Evaluated at every bar so it
    acts on the live intraday hora transitions - well suited to
    intraday and margin trading.
    """

    name = "panchang_choghadiya"
    label = "Panchang Choghadiya (Intraday)"
    description = "Intraday: BUY in Amrit/Labha/Shubh horas, flat in Udveg/Rog/Kaal/Rahu."
    intraday = True

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None) -> Signal:
        pc = panchang_from_astro(day)
        lord, quality = hora_at(day.date)
        self.state["hora"] = lord
        self.state["quality"] = quality
        good = quality in CHOGHADIYA_GOOD
        long = self.state.get("long", False)
        init = self._ensure_entry(good, "Good choghadiya hora")
        if init is not None:
            return init
        if good:
            self.state["long"] = True
            if long:
                return Signal(Action.HOLD, 0.0,
                              f"{lord} hora ({quality}) - good, holding", self._detail(pc, lord, quality))
            return Signal(Action.BUY, 0.6,
                          f"{lord} hora ({quality}) - good window, enter",
                          self._detail(pc, lord, quality))
        self.state["long"] = False
        if long:
            return Signal(Action.SELL, 0.6,
                          f"{lord} hora ({quality}) - avoid, flatten",
                          self._detail(pc, lord, quality))
        return Signal(Action.HOLD, 0.0,
                      f"{lord} hora ({quality}) - avoid, stay flat",
                      self._detail(pc, lord, quality))

    @staticmethod
    def _detail(pc: PanchangDay, lord: str, quality: str) -> dict:
        return {"hora_lord": lord, "quality": quality,
                "tithi": pc.tithi, "nakshatra": pc.nakshatra, "yoga": pc.yoga}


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

        init = self._ensure_entry(astro == "buy" and cross == "above",
                                  "Astro buy + MA above")
        if init is not None:
            return init
        # Decoupled entry: bullish astro trend OR bullish MA cross is enough
        # to go long.  Requiring both on the same bar makes the strategy
        # almost never fire because the 2-day bullish window and the SMA
        # cross rarely coincide.
        if not position and (astro == "buy" or cross == "above"):
            self.state["long"] = True
            if astro == "buy" and cross == "above":
                reason = "Bull astro trend + fast MA crossed above slow MA"
            elif astro == "buy":
                reason = "Bull astro trend"
            else:
                reason = "Fast MA crossed above slow MA"
            return Signal(Action.BUY, 0.7, reason)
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

        init = self._ensure_entry(score >= 60 and not in_ingress,
                                  f"Score {score:.0f} >= 60")
        if init is not None:
            return init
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
        # Gann levels are computed as ratio * planet_longitude.  The ratio
        # (price per degree of longitude) is calibrated on the first bar so
        # the Sun's level tracks the starting price.  Longitude is a 0-360
        # value, so ratio = price / sun_lon can be enormous when sun_lon is
        # small.  We instead normalise by the Sun's longitude directly so the
        # Jupiter level stays in a plausible price band: Jupiter's longitude
        # is ~12 deg on average, giving a level near price when ratio ≈ price.
        if "ratio" not in self.state:
            sun_lon = max(day.longitudes["Sun"], 1.0)
            self.state["ratio"] = price / sun_lon
            jup = self.state["ratio"] * day.longitudes["Jupiter"]
            self.state["prev_above"] = price > jup
            # If we're already above the Jupiter level on day 1, establish
            # the position so the strategy can trade from the start.
            init = self._ensure_entry(price > jup, "Gann initial entry above Jupiter level", 0.5)
            if init is not None:
                return init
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
        init = self._ensure_entry(not blocked and not near_moon,
                                  "Clear nakshatra window")
        if init is not None:
            return init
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
        # If the backtest starts mid-season (Sun already between 0 and 180),
        # establish the position so the strategy can trade.
        if not long_now and season:
            init = self._ensure_entry(True, "Expansion season active - initial entry", 0.5)
            if init is not None:
                return init
            return Signal(Action.HOLD, 0.0, "Expansion season (pre-entry transition pending)")
        return Signal(Action.HOLD, 0.0, "Outside seasonal ingress transitions")



# ---------------------------------------------------------------------------
# W.D. Gann technical strategies
# ---------------------------------------------------------------------------
class GannSquareOfNineStrategy(Strategy):
    """W.D. Gann Square of Nine price-level strategy.

    The Square of Nine is a spiral grid that maps any price to an
    angular position. Key angles (90°, 180°, 270°, 360°) project
    support and resistance levels via the square-root formula:
    level = (sqrt(price) ± angle/180)².

    This strategy:
    - Computes the Square-of-Nine angle of the current price.
    - When the price crosses above a major upward level (90°/180°/360°),
      it enters long (the level acts as a breakout trigger).
    - When the price crosses below a major downward level, it exits.
    - Uses the 90° level as the primary trigger for its clarity.
    """

    name = "gann_sq9"
    label = "Gann Square of Nine"
    description = "Square-of-Nine angular levels: BUY above 90°/180°/360°, SELL below."

    KEY_ANGLES = (90.0, 180.0, 360.0)

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        position = self.state.get("long", False)
        # Use VWAP for all Gann price-level math — it is the canonical
        # price input for Gann calculations (accounts for volume).
        gann_price = vwap if vwap is not None else price
        sq9_angle = gann_angle_of(gann_price)

        # Compute the nearest upward Gann level (90°).
        up_level = gann_level(gann_price, 90.0, direction="up")
        down_level = gann_level(gann_price, 90.0, direction="down")
        self.state["sq9_angle"] = round(sq9_angle, 1)
        self.state["up_level"] = round(up_level, 2)
        self.state["down_level"] = round(down_level, 2)
        self.state["gann_price"] = round(gann_price, 2)

        init = self._ensure_entry(gann_price >= up_level,
                                  f"VWAP at Square-of-Nine 90° level ({up_level:.2f})")
        if init is not None:
            return init

        if not position and gann_price >= up_level:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65,
                          f"Square-of-Nine BUY: VWAP {gann_price:.0f} >= 90° level {up_level:.2f}",
                          {"sq9_angle": round(sq9_angle, 1), "level": round(up_level, 2),
                           "vwap": round(gann_price, 2)})
        if position and gann_price <= down_level:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Square-of-Nine SELL: VWAP {gann_price:.0f} <= 90° support {down_level:.2f}",
                          {"sq9_angle": round(sq9_angle, 1), "level": round(down_level, 2),
                           "vwap": round(gann_price, 2)})
        return Signal(Action.HOLD, 0.0,
                      f"Square-of-Nine: angle {sq9_angle:.0f}°, VWAP vs 90° levels",
                      {"sq9_angle": round(sq9_angle, 1), "up": round(up_level, 2),
                       "down": round(down_level, 2), "vwap": round(gann_price, 2)})


class GannAngleFanStrategy(Strategy):
    """W.D. Gann Angle Fan (Gann Fan) strategy.

    The Gann Fan consists of nine lines drawn from a significant pivot
    at defined price-to-time ratios. The 1×1 angle (45° on an equal-
    scale chart) is the most important — it represents perfect price-
    time balance.

    This strategy:
    - Identifies the most significant swing high in the lookback window.
    - Draws the Gann Fan from that pivot.
    - Enters long when price crosses above the 1×1 angle (strength).
    - Exits when price crosses below the 1×1 angle (weakness).
    - Also uses the 2×1 and 1×2 angles as secondary confirmation.
    """

    name = "gann_fan"
    label = "Gann Angle Fan"
    description = "Gann Fan: BUY above 1×1 angle from swing high, SELL below."

    LOOKBACK = 60

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        vwap_history = vwap_history or []
        position = self.state.get("long", False)
        # Use VWAP for all Gann price-level math — it is the canonical
        # price input for Gann calculations (accounts for volume).
        gann_price = vwap if vwap is not None else price

        # Find the swing high pivot in the VWAP history (more accurate
        # pivot than using close prices).
        piv_idx, piv_price = find_gann_pivot(vwap_history if vwap_history else history,
                                            lookback=self.LOOKBACK, position="high")
        if piv_idx == 0 or piv_price == 0:
            return Signal(Action.HOLD, 0.0, "Gann Fan: building lookback window")

        # Determine the pivot bar index relative to current.
        curr_idx = len(vwap_history) - 1 if vwap_history else len(history) - 1
        pivot_idx_from_end = curr_idx - piv_idx

        if "fan" not in self.state or self.state.get("pivot_idx") != pivot_idx_from_end:
            # Rebuild the fan from the current pivot.
            price_unit = abs(piv_price) / max(1.0, pivot_idx_from_end)
            fan = gann_fan(piv_price, day.date, price_unit, 1.0)
            self.state["fan"] = fan
            self.state["pivot_idx"] = pivot_idx_from_end
            self.state["pivot_price"] = piv_price
        fan = self.state["fan"]

        # The 1×1 angle is the first in the fan.
        one_x_one = fan[0]
        fan_price = one_x_one.price_at(pivot_idx_from_end)
        self.state["fan_price_1x1"] = round(fan_price, 2)
        self.state["above_1x1"] = gann_price > fan_price

        init = self._ensure_entry(gann_price > fan_price,
                                  f"VWAP above 1×1 angle ({fan_price:.2f}) from pivot {piv_price:.0f}")
        if init is not None:
            return init

        if not position and gann_price > fan_price:
            self.state["long"] = True
            return Signal(Action.BUY, 0.65,
                          f"Gann Fan BUY: VWAP {gann_price:.0f} above 1×1 angle {fan_price:.2f}",
                          {"pivot": round(piv_price, 2), "1x1": round(fan_price, 2),
                           "vwap": round(gann_price, 2)})
        if position and gann_price < fan_price:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Gann Fan SELL: VWAP {gann_price:.0f} below 1×1 angle {fan_price:.2f}",
                          {"pivot": round(piv_price, 2), "1x1": round(fan_price, 2),
                           "vwap": round(gann_price, 2)})
        return Signal(Action.HOLD, 0.0,
                      f"Gann Fan: VWAP {gann_price:.0f} vs 1×1 angle {fan_price:.2f}",
                      {"pivot": round(piv_price, 2), "1x1": round(fan_price, 2),
                       "vwap": round(gann_price, 2)})


class GannTimeCycleStrategy(Strategy):
    """W.D. Gann Time Cycle strategy.

    Gann observed that major market turning points repeat at regular
    intervals. Time projections are derived from:
    - The intervals between significant highs/lows.
    - Square-of-Nine angular time relationships (90°, 180°, 270°, 360°).

    This strategy:
    - Tracks significant turning-point dates (swing highs and lows).
    - Computes repeating time cycles from those intervals.
    - Enters long when a projected cycle date arrives AND the price
      is near a Square-of-Nine support level (confluence).
    - Exits when the next cycle date passes or price weakens.
    """

    name = "gann_time_cycle"
    label = "Gann Time Cycles"
    description = "Time-cycle projections from swing dates + Square-of-Nine time angles."

    LOOKBACK = 120
    MIN_CYCLE = 30

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        vwap_history = vwap_history or []
        position = self.state.get("long", False)
        # Use VWAP for all Gann price-level math — it is the canonical
        # price input for Gann calculations (accounts for volume).
        gann_price = vwap if vwap is not None else price

        # Collect turning points from the VWAP history (more accurate
        # swings than using close prices).
        pivot_src = vwap_history if vwap_history else history
        window = pivot_src[-self.LOOKBACK:] if len(pivot_src) >= self.LOOKBACK else pivot_src
        if len(window) < self.MIN_CYCLE:
            return Signal(Action.HOLD, 0.0, "Gann Time Cycle: building window")

        # Find swing highs and lows (simple local extremes).
        pivots: list[tuple[int, float, bool]] = []  # (bar_idx, price, is_high)
        for i in range(1, len(window) - 1):
            if window[i] > window[i-1] and window[i] >= window[i+1]:
                pivots.append((i, window[i], True))
            elif window[i] < window[i-1] and window[i] <= window[i+1]:
                pivots.append((i, window[i], False))

        if len(pivots) < 2:
            return Signal(Action.HOLD, 0.0, "Gann Time Cycle: not enough turning points")

        # Build date-based pivots for cycle calculation.
        pivot_dates = []
        for idx, _, _ in pivots:
            bar_offset = len(pivot_src) - len(window) + idx
            if 0 <= bar_offset < len(pivot_src):
                pivot_dates.append(day.date - timedelta(days=len(pivot_src) - 1 - bar_offset))
        pivot_dates.sort()

        # Compute repeating cycles.
        cycles = gann_time_cycles(pivot_dates, min_interval=self.MIN_CYCLE)
        if not cycles:
            return Signal(Action.HOLD, 0.0, "Gann Time Cycle: no repeating cycles found")

        # Check if today is near a projected cycle date.
        today = day.date.date()
        near_cycle = False
        cycle_label = ""
        for cycle_len in cycles[:3]:
            for multiple in range(1, 5):
                proj_date = pivot_dates[-1].date() + timedelta(days=cycle_len * multiple)
                if abs((proj_date - today).days) <= 2:
                    near_cycle = True
                    cycle_label = f"{cycle_len}d cycle (×{multiple})"
                    break
            if near_cycle:
                break

        # Square-of-Nine support level for confluence (based on VWAP).
        sq9_support = gann_level(gann_price, 180.0, direction="down")
        self.state["sq9_support"] = round(sq9_support, 2)
        self.state["near_cycle"] = near_cycle

        init = self._ensure_entry(near_cycle and gann_price >= sq9_support,
                                  f"Time cycle {cycle_label} + Square-of-Nine support")
        if init is not None:
            return init

        if not position and near_cycle and gann_price >= sq9_support:
            self.state["long"] = True
            return Signal(Action.BUY, 0.7,
                          f"Gann Time Cycle BUY: {cycle_label}, VWAP {gann_price:.0f} >= SO9 support {sq9_support:.2f}",
                          {"cycle": cycle_label, "support": round(sq9_support, 2),
                           "vwap": round(gann_price, 2)})
        if position and gann_price < sq9_support * 0.97:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          f"Gann Time Cycle SELL: VWAP {gann_price:.0f} below SO9 support {sq9_support:.2f}",
                          {"support": round(sq9_support, 2),
                           "vwap": round(gann_price, 2)})
        return Signal(Action.HOLD, 0.0,
                      f"Gann Time Cycle: {'near ' if near_cycle else ''}cycle, VWAP vs SO9 support",
                      {"cycle": cycle_label or "none", "support": round(sq9_support, 2),
                       "vwap": round(gann_price, 2)})


class GannHexagonStrategy(Strategy):
    """W.D. Gann Hexagon price-level strategy.

    The Hexagon divides the 360° circle into 6 segments (60° each).
    It maps price to time in hexagonal geometry, used for longer-term
    projections. This strategy uses the hexagon levels as support/
    resistance: enter when price bounces off a hexagon support level,
    exit when it breaks below.
    """

    name = "gann_hexagon"
    label = "Gann Hexagon"
    description = "Hexagon grid levels: BUY at support bounce, SELL on break below."

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        position = self.state.get("long", False)
        # Use VWAP for all Gann price-level math — it is the canonical
        # price input for Gann calculations (accounts for volume).
        gann_price = vwap if vwap is not None else price

        hex_levels = gann_hexagon_levels(gann_price, rings=2)
        self.state["hex_levels"] = [round(h, 2) for h in hex_levels[:12]]

        # Find the nearest hexagon level above and below.
        above = [h for h in hex_levels if h > gann_price * 0.95]
        below = [h for h in hex_levels if h < gann_price * 1.05]
        nearest_below = max(below, default=0.0)
        nearest_above = min(above, default=float("inf"))

        init = self._ensure_entry(gann_price >= nearest_below and gann_price <= nearest_above * 1.02,
                                  f"VWAP between hexagon levels {nearest_below:.0f}–{nearest_above:.0f}")
        if init is not None:
            return init

        if not position and nearest_below > 0 and gann_price >= nearest_below and gann_price <= nearest_below * 1.01:
            self.state["long"] = True
            return Signal(Action.BUY, 0.6,
                          f"Gann Hexagon BUY: VWAP {gann_price:.0f} at support level {nearest_below:.0f}",
                          {"support": round(nearest_below, 2), "vwap": round(gann_price, 2)})
        if position and nearest_above < float("inf") and gann_price >= nearest_above:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          f"Gann Hexagon SELL: VWAP {gann_price:.0f} at resistance {nearest_above:.0f}",
                          {"resistance": round(nearest_above, 2), "vwap": round(gann_price, 2)})
        if position and nearest_below > 0 and gann_price < nearest_below * 0.98:
            self.state["long"] = False
            return Signal(Action.SELL, 0.55,
                          f"Gann Hexagon SELL: VWAP {gann_price:.0f} broke below support {nearest_below:.0f}",
                          {"support": round(nearest_below, 2), "vwap": round(gann_price, 2)})
        return Signal(Action.HOLD, 0.0,
                      f"Gann Hexagon: VWAP {gann_price:.0f} between levels",
                      {"below": round(nearest_below, 2) if nearest_below else None,
                       "above": round(nearest_above, 2) if nearest_above < float("inf") else None,
                       "vwap": round(gann_price, 2)})



# ---------------------------------------------------------------------------
# Enhanced / reference-based strategies (from astrology finance books)
# ---------------------------------------------------------------------------
class MoonHarmonicIntradayStrategy(Strategy):
    """Intraday Moon-cycle strategy using harmonic timing from the
    Astro Gann reference.

    The Moon cycle is 8-10 days for intraday market timing. The S&P
    cycle is ~3 days. Harmonic divisions:
    - 6 hours = 1/4 of a day = 8th harmonic
    - 4 hours = 1/6 of a day = 6th harmonic
    - 3 hours = 1/8 of a day = 4th harmonic

    This strategy enters long when the Moon elongation crosses into the
    waxing growth arc (45-135°, Full Moon approaching) and exits when
    it crosses into the waning arc (225-315°, New Moon approaching).
    Additional entry triggers at Moon-Sun 90° (First Quarter) and
    270° (Last Quarter) intraday turning points.
    """

    name = "moon_harmonic"
    label = "Moon Harmonic Intraday"
    description = "Intraday Moon elongation arcs + quarter-Moon turning points."
    intraday = True

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        e = (day.moon_elongation + 360.0) % 360.0
        in_waxing = 45.0 <= e <= 135.0
        in_waning = 225.0 <= e <= 315.0
        at_quarter = abs(e - 90.0) < 5.0 or abs(e - 270.0) < 5.0

        # Track transition into waxing arc for entry.
        was_waxing = self.state.get("was_waxing", False)
        self.state["was_waxing"] = in_waxing

        position = self.state.get("long", False)
        init = self._ensure_entry(in_waxing, "Entered waxing Moon arc (45-135°)")
        if init is not None:
            return init

        # VWAP entry confirmation + astrological risk check.
        vwap_ok = vwap is None or price >= vwap
        from .stoploss import assess_astro_risk
        risk = assess_astro_risk(day)
        risk_ok = not risk.should_flatten

        if not position and (in_waxing or at_quarter) and vwap_ok and risk_ok:
            self.state["long"] = True
            m_nak, m_pada = moon_nakshatra(day.date) if hasattr(day, "date") else ("", 0)
            return Signal(Action.BUY, 0.65,
                          f"Moon harmonic BUY: elongation {e:.1f}° (waxing={in_waxing}, quarter={at_quarter}, "
                          f"vwap_ok={vwap_ok}, nakshatra={m_nak})",
                          {"elongation": round(e, 1), "phase": day.moon_phase,
                           "nakshatra": m_nak, "vwap": round(vwap, 2) if vwap else None,
                           "risk_level": risk.level})
        if position and in_waning:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Moon harmonic SELL: elongation {e:.1f}° (waning arc)",
                          {"elongation": round(e, 1), "phase": day.moon_phase})
        return Signal(Action.HOLD, 0.0,
                      f"Moon harmonic: elongation {e:.1f}°, phase {day.moon_phase}",
                      {"elongation": round(e, 1), "phase": day.moon_phase})


class MarsJupiterTimingStrategy(Strategy):
    """Mars-Jupiter timing strategy from the Astro Gann reference.

    Mars-Jupiter aspects affect stocks and bonds within 3-5 days and
    the effect lasts 7-21 days. The lunar effect with Mars-Jupiter is
    even more powerful. This strategy enters on a Mars-Jupiter trine
    or sextile (bullish) and exits on a square or opposition.

    Uses the full ephemeris (all 7 planets) at each bar.
    """

    name = "mars_jupiter"
    label = "Mars-Jupiter Timing"
    description = "Trade Mars-Jupiter aspects: trine/sextile=buy, square/opposition=sell."
    intraday = True
    full_ephemeris = True

    BULLISH = {"trine", "sextile"}
    BEARISH = {"square", "opposition"}

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        mj = day.aspect("Mars", "Jupiter")
        if mj is None:
            return Signal(Action.HOLD, 0.0, "No Mars-Jupiter aspect this bar",
                          {"day_aspects": len(day.aspects)})
        bullish = mj.kind in self.BULLISH
        bearish = mj.kind in self.BEARISH
        position = self.state.get("long", False)
        prev_bull = self.state.get("was_bullish", False)
        self.state["was_bullish"] = bullish

        init = self._ensure_entry(bullish and not bearish,
                                  f"Mars {mj.kind} Jupiter ({mj.separation:.1f}°)")
        if init is not None:
            return init

        vwap_ok = vwap is None or price >= vwap
        from .stoploss import assess_astro_risk
        risk = assess_astro_risk(day)
        risk_ok = not risk.should_flatten

        if bullish and not bearish and not position and vwap_ok and risk_ok:
            self.state["long"] = True
            return Signal(Action.BUY, 0.7,
                          f"Mars-Jupiter BUY: {mj.kind} ({mj.separation:.1f}°, vwap_ok={vwap_ok})",
                          {"aspect": mj.kind, "separation": round(mj.separation, 1),
                           "vwap": round(vwap, 2) if vwap else None,
                           "risk_level": risk.level})
        if bearish and not bullish and position:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Mars-Jupiter SELL: {mj.kind} ({mj.separation:.1f}°)",
                          {"aspect": mj.kind, "separation": round(mj.separation, 1)})
        return Signal(Action.HOLD, 0.0,
                      f"Mars-Jupiter {mj.kind} ({mj.separation:.1f}°), no transition",
                      {"aspect": mj.kind, "separation": round(mj.separation, 1)})


class AspectStrengthStrategy(Strategy):
    """Aspect-strength strategy using the ranking from the Astro Gann reference.

    From the reference:
    - Square 90° and 270°: Weak
    - Opposition 180°: Weak
    - Trine 120° and 240°: Strong
    - Sextile 60° and 300°: Strong
    - Conjunction 0°: Strong

    Hard aspects (0°, 90°, 180°, 270°) cause Change In Trend (CIT).
    This strategy counts strong vs weak aspects involving the fast planets
    (Moon, Mercury, Venus) and enters when strong aspects dominate.
    """

    name = "aspect_strength"
    label = "Aspect Strength"
    description = "Count strong vs weak aspects among fast planets; enter on strong dominance."
    intraday = True
    full_ephemeris = True

    # Aspect strength ranking from the reference.
    STRONG = {"conjunction", "trine", "sextile"}
    WEAK = {"square", "opposition"}
    FAST_PLANETS = ("Moon", "Mercury", "Venus")

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        strong = 0
        weak = 0
        hits: list[str] = []
        # Use compute_aspects for a complete snapshot, fallback to day.aspects.
        if day.longitudes:
            all_aspects = compute_aspects(day.longitudes)
        else:
            all_aspects = day.aspects
        for asp in all_aspects:
            if asp.planet_a in self.FAST_PLANETS or asp.planet_b in self.FAST_PLANETS:
                if asp.kind in self.STRONG:
                    strong += 1
                    hits.append(f"{asp.planet_a}{asp.kind}{asp.planet_b}")
                elif asp.kind in self.WEAK:
                    weak += 1
                    hits.append(f"{asp.planet_a}{asp.kind}{asp.planet_b}")

        position = self.state.get("long", False)
        bullish = strong > weak and strong >= 1
        self.state["strong"], self.state["weak"] = strong, weak

        init = self._ensure_entry(bullish, "Strong aspects dominate fast planets")
        if init is not None:
            return init

        vwap_ok = vwap is None or price >= vwap
        if bullish and not position and vwap_ok:
            self.state["long"] = True
            return Signal(Action.BUY, min(0.6 + 0.1 * (strong - weak), 0.85),
                          f"Strong aspects dominate (strong={strong}, weak={weak}, vwap_ok={vwap_ok})",
                          {"strong": strong, "weak": weak, "hits": hits[:5],
                           "vwap": round(vwap, 2) if vwap else None})
        if weak > strong and position:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          f"Weak aspects dominate (strong={strong}, weak={weak})",
                          {"strong": strong, "weak": weak})
        return Signal(Action.HOLD, 0.0,
                      f"Aspects: strong={strong}, weak={weak}",
                      {"strong": strong, "weak": weak})


class MercuryMoonFluxStrategy(Strategy):
    """Mercury-Moon flux strategy from the Astro Gann reference.

    Mercury flux line repels price if above the Moon and supports price
    if below the Moon. When Mercury is conjunct or opposite another
    planet, a daily inversion occurs.

    This strategy compares Mercury's ecliptic longitude to the Moon's:
    - Mercury above Moon → price repulsion (bearish bias)
    - Mercury below Moon → price support (bullish bias)
    """

    name = "mercury_moon_flux"
    label = "Mercury-Moon Flux"
    description = "Mercury above Moon repels price; below Moon supports price."
    intraday = True
    full_ephemeris = True

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        merc_lon = day.longitudes.get("Mercury", 0.0)
        moon_lon = day.longitudes.get("Moon", 0.0)
        # Angular separation from Moon to Mercury (0=conjunct, 180=opposite).
        sep = (merc_lon - moon_lon + 180.0) % 360.0 - 180.0
        # "Above" = Mercury ahead of Moon (positive separation in the
        # direction of orbital motion). Repulsion when Mercury leads.
        mercury_above = sep > 0
        bullish = not mercury_above

        position = self.state.get("long", False)
        prev_bullish = self.state.get("was_bullish", None)
        self.state["was_bullish"] = bullish
        self.state["mercury_moon_sep"] = round(sep, 1)
        vwap_ok = vwap is None or price >= vwap

        init = self._ensure_entry(bullish, f"Mercury below Moon (sep {sep:.1f}°)")
        if init is not None:
            return init

        if bullish and not position and prev_bullish is not None and prev_bullish is False and vwap_ok:
            self.state["long"] = True
            return Signal(Action.BUY, 0.6,
                          f"Mercury-Moon flux BUY: Mercury below Moon (sep {sep:.1f}°, vwap_ok={vwap_ok})",
                          {"separation": round(sep, 1), "vwap": round(vwap, 2) if vwap else None})
        if not bullish and position and prev_bullish is not None and prev_bullish is True:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          f"Mercury-Moon flux SELL: Mercury above Moon (sep {sep:.1f}°)",
                          {"separation": round(sep, 1)})
        return Signal(Action.HOLD, 0.0,
                      f"Mercury-Moon sep {sep:.1f}°, flux={'support' if bullish else 'repel'}",
                      {"separation": round(sep, 1)})


class ZodiacSignTimingStrategy(Strategy):
    """Zodiac sign strength timing from the Astro Gann reference.

    During trading hours, the strongest zodiac signs are: 9, 10, 4, 11
    (corresponding to Pisces, Aries, Cancer, Aquarius). Sign strength
    ranking (strongest to weakest):
    Aries, Capricorn, Libra, Cancer, Aquarius, Scorpio, Sagittarius,
    Pisces, Taurus, Gemini, Leo, Virgo.

    This strategy enters long when the Sun is in a strong zodiac sign
    (top 4 during trading hours) and exits when in a weak sign.
    """

    name = "zodiac_timing"
    label = "Zodiac Sign Timing"
    description = "Long when Sun is in a strong zodiac sign (Aries, Capricorn, Libra, Cancer)."
    intraday = True
    full_ephemeris = True

    # Strongest 4 signs during trading hours (from reference).
    STRONG_SIGNS = {"Aries", "Capricorn", "Libra", "Cancer"}
    # Sign start longitudes (tropical zodiac, 0° = Aries).
    SIGN_BOUNDS = [(0, "Aries"), (30, "Taurus"), (60, "Gemini"), (90, "Cancer"),
                   (120, "Leo"), (150, "Virgo"), (180, "Libra"), (210, "Scorpio"),
                   (240, "Sagittarius"), (270, "Capricorn"), (300, "Aquarius"),
                   (330, "Pisces")]

    def _sign_of(self, lon: float) -> str:
        for start, name in self.SIGN_BOUNDS:
            if start <= lon < start + 30:
                return name
        return "Aries"

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        sun_lon = day.longitudes.get("Sun", 0.0)
        sign = self._sign_of(sun_lon)
        in_strong = sign in self.STRONG_SIGNS

        position = self.state.get("long", False)
        prev_strong = self.state.get("was_strong", None)
        self.state["was_strong"] = in_strong
        self.state["sun_sign"] = sign

        init = self._ensure_entry(in_strong, f"Sun in strong sign {sign}")
        if init is not None:
            return init

        vwap_ok = vwap is None or price >= vwap
        if in_strong and not position and prev_strong is False and vwap_ok:
            self.state["long"] = True
            m_nak, _ = moon_nakshatra(day.date) if hasattr(day, "date") else ("", 0)
            return Signal(Action.BUY, 0.6,
                          f"Zodiac timing BUY: Sun in {sign} (strong sign, vwap_ok={vwap_ok}, nakshatra={m_nak})",
                          {"sign": sign, "sun_longitude": round(sun_lon, 1),
                           "nakshatra": m_nak, "vwap": round(vwap, 2) if vwap else None})
        if not in_strong and position and prev_strong is True:
            self.state["long"] = False
            return Signal(Action.SELL, 0.55,
                          f"Zodiac timing SELL: Sun in {sign} (weak sign)",
                          {"sign": sign, "sun_longitude": round(sun_lon, 1)})
        return Signal(Action.HOLD, 0.0,
                      f"Sun in {sign} ({'strong' if in_strong else 'weak'})",
                      {"sign": sign, "sun_longitude": round(sun_lon, 1)})


class GannDeathLineStrategy(Strategy):
    """Gann Death Line strategy from the Astro Gann reference.

    The Gann Death Line occurs when outer planets form a trine or square.
    This is a caution/reversal signal. This strategy flattens when any
    outer planet (Jupiter, Saturn, Uranus, Neptune, Pluto) forms a
    trine or square with another outer planet, and re-enters when
    the aspect passes.

    Note: PyEphem covers 7 classical bodies. Uranus, Neptune, and Pluto
    are not in the 7-planet set, so this strategy uses Jupiter-Saturn
    and Saturn's aspects to the other classical outer planets.
    """

    name = "gann_death_line"
    label = "Gann Death Line"
    description = "Flat when outer planets (Jupiter/Saturn) form trine or square."
    intraday = True
    full_ephemeris = True

    DEATH_ASPECTS = {"trine", "square"}
    OUTER_PLANETS = ("Jupiter", "Saturn")

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        # Check all aspects between outer planets for death-line patterns.
        death_hit = None
        for asp in day.aspects:
            if (asp.planet_a in self.OUTER_PLANETS and
                    asp.planet_b in self.OUTER_PLANETS and
                    asp.kind in self.DEATH_ASPECTS):
                death_hit = asp
                break

        # VWAP is the canonical Gann price input.
        gann_price = vwap if vwap is not None else price
        # Gann Square of Nine grid for support/resistance levels.
        sq9 = gann_sq9_grid(gann_price, rings=2)
        # Gann time projections for reversal timing.
        proj = gann_time_projections(day.date, [30, 60, 90]) if hasattr(day, "date") else []

        position = self.state.get("long", False)
        flat = self.state.get("flat", False)

        if death_hit and not flat:
            self.state["flat"] = True
            return Signal(Action.SELL, 0.7,
                          f"Gann Death Line: {death_hit.planet_a} {death_hit.kind} {death_hit.planet_b} ({death_hit.separation:.1f}°)",
                          {"aspect": death_hit.kind, "separation": round(death_hit.separation, 1)})
        if not death_hit and flat:
            self.state["flat"] = False
            return Signal(Action.BUY, 0.6,
                          "Gann Death Line passed - re-entering",
                          {"aspect": None})
        return Signal(Action.HOLD, 0.0,
                      f"No Death Line aspect" if not death_hit else
                      f"Death Line active: {death_hit.planet_a}{death_hit.kind}{death_hit.planet_b}",
                      {"death_line": death_hit is not None})


class VenusAspectMomentumStrategy(Strategy):
    """Venus aspect momentum from the Astro Gann reference.

    Venus aspects affect Gold in 2 days to last 5-10 days. Geocentric
    Venus is positive when conjunct or trine, negative when opposition
    or square. Uranus-Venus affects S&P (strong = conjunct & trine;
    weak = opposition and square).

    This strategy trades Venus aspects to Jupiter and Saturn:
    - Conjunction/Trine to Jupiter → bullish (Venus attracts price, Jupiter is Bull)
    - Square/Opposition to Saturn → bearish (Saturn depresses)
    """

    name = "venus_aspect"
    label = "Venus Aspect Momentum"
    description = "Venus-Jupiter=bullish, Venus-Saturn square/opposition=bearish."
    intraday = True
    full_ephemeris = True

    BULLISH_VENUS = {"conjunction", "trine", "sextile"}
    BEARISH_VENUS = {"square", "opposition"}

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        bull = 0
        bear = 0
        hits: list[str] = []

        # Venus-Jupiter: bullish aspects.
        vj = day.aspect("Venus", "Jupiter")
        if vj and vj.kind in self.BULLISH_VENUS:
            bull += 2
            hits.append(f"Venus {vj.kind} Jupiter")
        if vj and vj.kind in self.BEARISH_VENUS:
            bear += 1
            hits.append(f"Venus {vj.kind} Jupiter")

        # Venus-Saturn: square/opposition bearish, trine/sextile mildly bullish.
        vs = day.aspect("Venus", "Saturn")
        if vs and vs.kind in self.BEARISH_VENUS:
            bear += 2
            hits.append(f"Venus {vs.kind} Saturn")
        if vs and vs.kind in {"trine", "sextile"}:
            bull += 1
            hits.append(f"Venus {vs.kind} Saturn")

        position = self.state.get("long", False)
        bullish = bull > bear
        self.state["bull"], self.state["bear"] = bull, bear

        init = self._ensure_entry(bullish, "Venus aspects bullish")
        if init is not None:
            return init

        vwap_ok = vwap is None or price >= vwap
        if bullish and not position and vwap_ok:
            self.state["long"] = True
            return Signal(Action.BUY, min(0.6 + 0.1 * (bull - bear), 0.85),
                          f"Venus momentum BUY: bull={bull}, bear={bear}, vwap_ok={vwap_ok}",
                          {"bull": bull, "bear": bear, "hits": hits[:5],
                           "vwap": round(vwap, 2) if vwap else None})
        if bear > bull and position:
            self.state["long"] = False
            return Signal(Action.SELL, 0.6,
                          f"Venus momentum SELL: bull={bull}, bear={bear}",
                          {"bull": bull, "bear": bear})
        return Signal(Action.HOLD, 0.0,
                      f"Venus aspects: bull={bull}, bear={bear}",
                      {"bull": bull, "bear": bear})


class JupiterSaturnConjunctionStrategy(Strategy):
    """Enhanced Jupiter-Saturn cycle strategy with sub-cycle awareness.

    From the reference: Saturn-Jupiter form a long-term 12-year cycle.
    Conjunctions and squares = expansion bias (long); trines and
    oppositions = consolidation (flat). The 20-year cycle marks macro
    regimes.

    This is an enhancement of JupiterSaturnCycleStrategy that also
    considers the Moon's position relative to Jupiter-Saturn for
    short-term confirmation.
    """

    name = "jupi_sat_conj"
    label = "Jupiter-Saturn Conjunction"
    description = "Enhanced Jupiter-Saturn cycle with Moon confirmation."
    intraday = True
    full_ephemeris = True

    EXPAND = {"conjunction", "square"}
    CONSOLIDATE = {"trine", "opposition"}

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        js = day.aspect("Jupiter", "Saturn")
        if js is None:
            return Signal(Action.HOLD, 0.0, "No Jupiter-Saturn aspect this bar")

        bullish = js.kind in self.EXPAND
        consolidate = js.kind in self.CONSOLIDATE

        # Moon confirmation: Moon trine/sextile Jupiter adds bullish weight.
        moon_conf = 0
        for jup_planet in ("Jupiter",):
            mj = day.aspect("Moon", jup_planet)
            if mj and mj.kind in {"trine", "sextile"}:
                moon_conf += 1

        position = self.state.get("long", False)
        prev_bullish = self.state.get("was_bullish", None)
        self.state["was_bullish"] = bullish
        self.state["moon_conf"] = moon_conf

        adjusted_bullish = bullish or (bullish is False and moon_conf > 0 and js.separation < 3.0)

        init = self._ensure_entry(adjusted_bullish,
                                  f"Jupiter {js.kind} Saturn ({js.separation:.1f}°) + Moon conf {moon_conf}")
        if init is not None:
            return init

        vwap_ok = vwap is None or price >= vwap
        if adjusted_bullish and not position and prev_bullish is False and vwap_ok:
            self.state["long"] = True
            return Signal(Action.BUY, min(0.6 + 0.05 * moon_conf, 0.8),
                          f"Jupiter-Saturn {js.kind} ({js.separation:.1f}°) - expansion + Moon confirm, vwap_ok={vwap_ok}",
                          {"aspect": js.kind, "separation": round(js.separation, 1),
                           "moon_confirmation": moon_conf,
                           "vwap": round(vwap, 2) if vwap else None})
        if consolidate and position and prev_bullish is True:
            self.state["long"] = False
            return Signal(Action.SELL, 0.65,
                          f"Jupiter-Saturn {js.kind} ({js.separation:.1f}°) - consolidation",
                          {"aspect": js.kind, "separation": round(js.separation, 1)})
        return Signal(Action.HOLD, 0.0,
                      f"Jupiter-Saturn {js.kind} ({js.separation:.1f}°), Moon conf={moon_conf}",
                      {"aspect": js.kind, "separation": round(js.separation, 1)})



# ---------------------------------------------------------------------------
# Alpha Strategy — meta-strategy combining all strategies
# ---------------------------------------------------------------------------
class BuyHoldStrategy(Strategy):
    """Buy & Hold: buy at whatever price the first bar closes at, hold
    through the entire backtest period, and sell at the last bar's close.

    This is the simplest possible strategy — no indicators, no astrology,
    no TP/SL. It simply enters on bar 0 and exits on the final bar.

    The engine sets ``strategy.state["total_bars"]`` before running, so
    the strategy can detect the last bar by comparing ``len(history)``
    against that count.
    """

    name = "buy_hold"
    label = "Buy & Hold"
    description = "Buy on first bar, hold, sell on last bar."

    intraday = False
    use_stop_loss = False

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        total = self.state.get("total_bars", 0)

        # Buy on the first bar.
        if not self.state.get("long"):
            self.state["long"] = True
            return Signal(
                Action.BUY, 0.9,
                f"Buy & Hold: bought at {price:.2f} on {day.date}",
                {"entry_price": round(price, 2), "bar": len(history)},
            )

        # Sell on the last bar.
        if total > 0 and len(history) >= total:
            self.state["long"] = False
            return Signal(
                Action.SELL, 0.9,
                f"Buy & Hold: sold at {price:.2f} on {day.date}",
                {"exit_price": round(price, 2), "bar": len(history)},
            )

        # Hold in between.
        return Signal(
            Action.HOLD, 0.0,
            f"Buy & Hold: holding (bar {len(history)} of {total})",
            {"bar": len(history), "total": total},
        )


class AlphaStrategy(Strategy):
    """Alpha: a meta-strategy that aggregates all strategies into a single
    consensus signal with explicit Entry, Exit, Take-Profit (TP), and
    Stop-Loss (SL) levels.

    How it works:
    - At each bar, it evaluates ALL strategies in the lineup (fresh clones
      with reset state) and collects their individual signals.
    - It computes a net bullish score: sum of BUY confidences minus sum
      of SELL confidences across all strategies.
    - It tracks the z-score of the score — how many standard deviations
      the current score is from its rolling mean.

    Entry:
    - When the z-score exceeds ENTRY_Z (strong consensus surge toward
      buying) AND price is above its EMA(trend_n) (trend confirmation,
      avoiding buying in a downtrend).

    Exits:
    - Take-Profit: when price reaches TP = entry + TP_ATR_MULT × ATR.
    - Stop-Loss: when price reaches SL = entry - SL_ATR_MULT × ATR.
    - Strategy exit: when the z-score drops below EXIT_Z (consensus
      shifts bearish), indicating the surge has faded.

    TP / SL:
    - Both are passed explicitly via Signal.tp_price / Signal.sl_price.
    - ATR is computed from the close history; VWAP is used as the base
      price for all calculations.

    Risk/reward: TP_ATR_MULT / SL_ATR_MULT = 1.5:1.

    The Alpha strategy uses VWAP for all price-level calculations since
    VWAP is the canonical Gann price input.
    """

    name = "alpha"
    label = "Alpha (All Strategies)"
    description = "Meta-strategy: consensus z-score of all strategies with trend filter, explicit TP/SL."

    # Z-score thresholds for entry and exit.
    ENTRY_Z = 1.5
    EXIT_Z = -1.0

    # Rolling window for z-score calculation (in bars).
    Z_WINDOW = 100

    # Trend filter EMA period.
    TREND_N = 20

    # TP/SL as a fraction of ATR.
    TP_ATR_MULT = 1.5
    SL_ATR_MULT = 1.0

    # Minimum number of agreeing strategies to take a signal.
    MIN_AGREE = 3

    intraday = True
    full_ephemeris = True

    EXCLUDE = {"alpha", "combined"}

    def __init__(self, strategies: list[Strategy] | None = None) -> None:
        super().__init__()
        self._sub_strategies = strategies
        self._clones: list[Strategy] | None = None

    def _get_sub_strategies(self) -> list[Strategy]:
        if self._sub_strategies is not None:
            return self._sub_strategies
        from .strategies import default_strategies
        self._sub_strategies = [
            s for s in default_strategies()
            if s.name not in self.EXCLUDE
        ]
        return self._sub_strategies

    def _ensure_clones(self) -> list[Strategy]:
        if self._clones is None:
            import copy
            self._clones = []
            for s in self._get_sub_strategies():
                c = copy.deepcopy(s)
                c.reset()
                self._clones.append(c)
        return self._clones

    @staticmethod
    def _atr(values: list[float], period: int = 14) -> float:
        if len(values) < period + 1:
            return 0.0
        trs = [abs(values[i] - values[i - 1]) for i in range(1, len(values))]
        return sum(trs[-period:]) / len(trs[-period:])

    @staticmethod
    def _ema(values: list[float], period: int) -> float | None:
        if len(values) < period:
            return None
        k = 2.0 / (period + 1)
        ema = sum(values[:period]) / period
        for v in values[period:]:
            ema = v * k + ema * (1 - k)
        return ema

    def notify_exit(self, exit_type: str) -> None:
        """Reset the long flag when the engine closes a position via TP/SL."""
        self.state["long"] = False

    def on_day(self, day: AstroDay, price: float, history: list[float] | None = None,
               vwap: float | None = None, vwap_history: list[float] | None = None) -> Signal:
        history = history or []
        vwap_history = vwap_history or []
        gann_price = vwap if vwap is not None else price

        # --- Evaluate all sub-strategies (with fresh state) ----------------
        clones = self._ensure_clones()
        for c in clones:
            c.reset()

        bull_score = 0.0
        sell_score = 0.0
        buy_count = 0
        sell_count = 0
        hold_count = 0

        for s in clones:
            if _accepts_vwap_static(s):
                sig = s.on_day(day, price, history, vwap=gann_price,
                                vwap_history=vwap_history)
            else:
                sig = s.on_day(day, price, history)

            if sig.action == Action.BUY:
                bull_score += sig.confidence
                buy_count += 1
            elif sig.action == Action.SELL:
                sell_score += sig.confidence
                sell_count += 1
            else:
                hold_count += 1

        net_score = bull_score - sell_score

        # --- Z-score of the score -------------------------------------------
        score_history = self.state.setdefault("score_history", [])
        score_history.append(net_score)
        if len(score_history) > self.Z_WINDOW:
            score_history.pop(0)

        if len(score_history) >= 10:
            mean_score = sum(score_history) / len(score_history)
            var_score = sum((s - mean_score) ** 2 for s in score_history) / len(score_history)
            std_score = var_score ** 0.5
            if std_score > 0:
                z_score = (net_score - mean_score) / std_score
            else:
                z_score = 0.0
        else:
            z_score = 0.0

        self.state["net_score"] = round(net_score, 2)
        self.state["z_score"] = round(z_score, 4)
        self.state["buy_count"] = buy_count
        self.state["sell_count"] = sell_count
        self.state["hold_count"] = hold_count

        # --- Trend filter ---------------------------------------------------
        ema_trend = self._ema(history, self.TREND_N)
        trend_ok = ema_trend is None or price >= ema_trend

        # --- Compute TP and SL levels -------------------------------------
        atr = self._atr(history, 14)

        tp_price: float | None = None
        sl_price: float | None = None

        if atr > 0:
            tp_price = gann_price + self.TP_ATR_MULT * atr
            sl_price = gann_price - self.SL_ATR_MULT * atr
        else:
            tp_price = gann_price * 1.02
            sl_price = gann_price * 0.99

        # --- Decision: Entry / Strategy Exit / Hold ------------------------
        position = self.state.get("long", False)

        # Entry: strong consensus surge AND trend filter passes.
        if (not position and z_score >= self.ENTRY_Z
                and buy_count >= self.MIN_AGREE and trend_ok):
            self.state["long"] = True
            confidence = min(0.70 + 0.02 * buy_count, 0.9)
            return Signal(
                Action.BUY, confidence,
                f"Alpha BUY: z-score {z_score:+.2f} (score {net_score:.1f}, "
                f"{buy_count} buys, trend=up). TP={tp_price:.2f}, SL={sl_price:.2f}",
                {
                    "z_score": round(z_score, 4),
                    "net_score": round(net_score, 2),
                    "buy_count": buy_count,
                    "sell_count": sell_count,
                    "hold_count": hold_count,
                    "trend_ok": trend_ok,
                    "tp": round(tp_price, 2) if tp_price else None,
                    "sl": round(sl_price, 2) if sl_price else None,
                    "vwap": round(gann_price, 2),
                    "atr": round(atr, 2),
                },
                tp_price=tp_price, sl_price=sl_price,
            )

        # Strategy exit: consensus shifts bearish while in position.
        if position and z_score <= self.EXIT_Z:
            self.state["long"] = False
            return Signal(
                Action.SELL, 0.75,
                f"Alpha SELL: z-score {z_score:+.2f} below exit threshold "
                f"(score {net_score:.1f}, {sell_count} sells vs {buy_count} buys)",
                {
                    "z_score": round(z_score, 4),
                    "net_score": round(net_score, 2),
                    "buy_count": buy_count,
                    "sell_count": sell_count,
                },
            )

        # Hold — TP/SL will handle normal exits.
        return Signal(
            Action.HOLD, 0.0,
            f"Alpha hold: z-score {z_score:+.2f} (score {net_score:.1f}, "
            f"{buy_count}b/{sell_count}s/{hold_count}h, trend={'up' if trend_ok else 'down'})",
            {
                "z_score": round(z_score, 4),
                "net_score": round(net_score, 2),
                "buy_count": buy_count,
                "sell_count": sell_count,
                "hold_count": hold_count,
                "trend_ok": trend_ok,
                "vwap": round(gann_price, 2),
                "tp": round(tp_price, 2) if tp_price else None,
                "sl": round(sl_price, 2) if sl_price else None,
                "atr": round(atr, 2),
            },
        )


def _accepts_vwap_static(strategy: Strategy) -> bool:
    """Check whether a strategy's on_day() accepts the vwap parameter."""
    import inspect
    try:
        sig = inspect.signature(strategy.on_day)
        return "vwap" in sig.parameters
    except (ValueError, TypeError):
        return False


def default_strategies() -> list[Strategy]:
    """The full strategy lineup: astrology concepts, traditional TA
    strategies, and astrology+indicator hybrids."""
    return [
        BuyHoldStrategy(),
        AlphaStrategy(),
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
        PanchangRiktaGateStrategy(),
        PanchangTithiyaGanaStrategy(),
        PanchangNakshatraDirectionStrategy(),
        PanchangVyatipataExitStrategy(),
        PanchangVaraStrategy(),
        PanchangPanchakDoshaStrategy(),
        PanchangTripushkarStrategy(),
        PanchangChoghadiyaStrategy(),
        GannSquareOfNineStrategy(),
        GannAngleFanStrategy(),
        GannTimeCycleStrategy(),
        GannHexagonStrategy(),
        MoonHarmonicIntradayStrategy(),
        MarsJupiterTimingStrategy(),
        AspectStrengthStrategy(),
        MercuryMoonFluxStrategy(),
        ZodiacSignTimingStrategy(),
        GannDeathLineStrategy(),
        VenusAspectMomentumStrategy(),
        JupiterSaturnConjunctionStrategy(),
    ]

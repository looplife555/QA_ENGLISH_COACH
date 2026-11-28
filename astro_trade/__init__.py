"""AstroTrade - crypto trading strategies based on financial astrology.

A self-contained experiment that maps classical astrological concepts
(lunar cycles, retrogrades, planetary aspects, eclipses, natal charts)
onto crypto market timing, then backtests them like a real strategy lab.

IMPORTANT: Financial astrology is a speculative, non-scientific concept.
This package is an educational/experimental toy for exploring how such
signals would behave against price data. It is NOT financial advice.
"""

from .ephemeris import (
    AstroDay,
    NatalChart,
    compute_day,
    aspect_between,
    nakshatra_of,
    next_events,
)
from .strategies import (
    Action,
    Signal,
    Strategy,
    LunarCycleStrategy,
    MoonPhaseMomentumStrategy,
    MercuryRetrogradeStrategy,
    JupiterSaturnCycleStrategy,
    TransitAspectStrategy,
    EclipseReversalStrategy,
    AstroTrendMAStrategy,
    MoontraderScoreStrategy,
    BradleySiderographStrategy,
    GannPlanetaryLevelStrategy,
    VedicNakshatraStrategy,
    VedicNakshatraIntradayStrategy,
    SunIngressSeasonStrategy,
    SmaCrossStrategy,
    EmaCrossStrategy,
    RsiStrategy,
    FibonacciRetracementStrategy,
    HybridStrategy,
    AstroTrendEMAHybrid,
    LunarSMAHybrid,
    FibonacciPhaseHybrid,
    LunarEMAHybrid,
    LunarRSIHybrid,
    TransitEMAHybrid,
    MoontraderEMAHybrid,
    VedicEMAHybrid,
    VedicSMAHybrid,
    AstroTrendRSIHybrid,
    default_strategies,
)
from .live import fetch_live_series, fetch_panchang, panchang_summary
from .engine import run_backtest, BacktestReport
from .data import load_csv, synthetic_series, DATASETS

__all__ = [
    "AstroDay",
    "NatalChart",
    "compute_day",
    "aspect_between",
    "nakshatra_of",
    "next_events",
    "Action",
    "Signal",
    "Strategy",
    "LunarCycleStrategy",
    "MoonPhaseMomentumStrategy",
    "MercuryRetrogradeStrategy",
    "JupiterSaturnCycleStrategy",
    "TransitAspectStrategy",
    "EclipseReversalStrategy",
    "AstroTrendMAStrategy",
    "MoontraderScoreStrategy",
    "BradleySiderographStrategy",
    "GannPlanetaryLevelStrategy",
    "VedicNakshatraStrategy",
    "VedicNakshatraIntradayStrategy",
    "SunIngressSeasonStrategy",
    "SmaCrossStrategy",
    "EmaCrossStrategy",
    "RsiStrategy",
    "FibonacciRetracementStrategy",
    "HybridStrategy",
    "AstroTrendEMAHybrid",
    "LunarSMAHybrid",
    "FibonacciPhaseHybrid",
    "LunarEMAHybrid",
    "LunarRSIHybrid",
    "TransitEMAHybrid",
    "MoontraderEMAHybrid",
    "VedicEMAHybrid",
    "VedicSMAHybrid",
    "AstroTrendRSIHybrid",
    "default_strategies",
    "run_backtest",
    "BacktestReport",
    "load_csv",
    "synthetic_series",
    "DATASETS",
    "fetch_live_series",
    "fetch_panchang",
    "panchang_summary",
]

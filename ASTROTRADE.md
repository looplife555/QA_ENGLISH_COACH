# AstroTrade — Crypto Trading Strategies on Financial Astrology

An experimental strategy lab that maps **classical astrological concepts** onto
crypto market timing and backtests them like a real quant lab. It computes real
astronomical positions (via [PyEphem](https://rhodesmill.org/pyephem/), fully
offline, no data downloads) and turns them into trading signals.

> ⚠️ **Disclaimer**: Financial astrology is a speculative, non-scientific
> concept. This project is an educational/experimental toy for exploring how
> such signals behave against price data. It is **not financial advice**.

## Concepts → strategies

The first six are original concept implementations; the last six are
**faithful ports of public open-source projects** (each class docstring names
its source repository):

| Astrological concept | Strategy | Rule | Source |
|---|---|---|---|
| Lunar cycle | **Lunar Cycle** | New Moon = accumulation (buy); Full Moon = distribution (sell) | original |
| Moon phase angle | **Moon-Phase Momentum** | Long during the waxing growth arc (elongation 45–135°), flat outside | original |
| Mercury retrograde | **Mercury Retrograde Risk** | Flat while Mercury is retrograde (trade/communication disruption); re-enter when it turns direct | original |
| Jupiter–Saturn cycle (~20y) | **Jupiter-Saturn Cycle** | Conjunction/square = expansion bias (long); trine/opposition = consolidation (flat); fires on regime changes | original |
| Transits vs natal chart | **Transit Aspects** | Trades fast-planet (Moon/Mercury/Venus) aspects to the event natal chart (default: BTC inception 2009-01-03): trine/sextile = buy, square/opposition = sell | original |
| Eclipses (node new/full Moon) | **Eclipse Reversal** | Flatten at eclipses (critical reversal risk), re-enter the next day | original |
| Astro trend + MA crossover | **Astro-Trend + MA Cross** | Bull/bear astro trend from fast-planet aspects vs Sun/Jupiter, confirmed by SMA(31/62) crossover; exit on reversal | `financial-astrology-research/jesse-astrology-trading-strategy` (⭐113, AstroStrategyMA) |
| Weighted composite score | **Moontrader Composite Score** | 0–100 score: phase bias, lunar declination/latitude, cardinal-ingress window, retrograde pressure, Moon aspects; ≥60 buy, ≤40 sell | `crossrobertj/moontrader` |
| Bradley Siderograph | **Bradley Siderograph** | Weighted sum of planetary aspects + declination parallels/contraparallels as a momentum barometer | `winxdevop/gann-and-financial-astrology-indicators` |
| Gann price-longitude levels | **Gann Planetary Levels** | Price-per-degree ratio converts planetary longitudes into dynamic levels; long above the Jupiter level | `winxdevop/gann-and-financial-astrology-indicators` (Gann/Mikula) |
| Vedic nakshatra timing | **Vedic Nakshatra (Intraday)** | Flat in blocked nakshatras (Ashwini, Bharani, Mrigashira, Punarvasu, Dhanishta) and near new/full Moon (lunar volatility gate), checked at every bar | `sonimaharshi1999/JyotishTrader` + `BhramhaAI/BHRAMHA-Trading-System` |
| Planetary ingress seasons | **Sun Ingress Season** | Long from Sun's Aries ingress (equinox) to Libra ingress; flat otherwise | `winxdevop/gann-and-financial-astrology-indicators` |

Plus a **Combined** strategy: a confidence-weighted vote across all twelve
(requires ~2 strategies in agreement to fire).

### Intraday strategies

Strategies may set `intraday = True` to be evaluated at **every bar** with
a Moon-only snapshot instead of once per day, so they can act on lunar
transitions that happen mid-day. The **Vedic Nakshatra (Intraday)** variant
is the default Vedic entry in the lineup: it checks the Moon's nakshatra and
the new/full-Moon volatility gate at each bar, flattening the instant a
blocked mansion begins and re-entering the instant it clears. (The
day-driven `VedicNakshatraStrategy` class is kept for A/B comparison; on
daily bars both produce identical signals and results.)

## Traditional indicator strategies (`astro_trade/indicators.py`)

Pure-TA strategies (no astrology), implemented on the same engine:

| Strategy | Rule |
|---|---|
| **SMA Cross (TA)** | Long on SMA20 crossing above SMA60, out on the opposite cross |
| **EMA Cross (TA)** | Long on EMA12 crossing above EMA26 |
| **RSI Mean Reversion (TA)** | Long on RSI < 30 (oversold), out on RSI > 70 (overbought) |
| **Fibonacci Retracement (TA)** | In an uptrend, buy the pullback into the 38.2–61.8% retracement band of the recent 60-bar swing; sell at the prior swing high or on trend break |

## Hybrid strategies — astrology + indicators combined

`HybridStrategy` pairs an astrology strategy with an indicator strategy:

- **Entry**: the astrology signal leads, the indicator gates it — a BUY
  fires when astro signals BUY and the indicator is *not* signalling SELL
  (`entry_mode="astro_lead"`; `"both"` requires a strict double-BUY).
- **Exit**: fires SELL when **either** source signals SELL.

Concrete hybrids in the lineup:

| Hybrid | Pair |
|---|---|
| **Hybrid: Astro Trend + EMA** | Astro trend window (fast-planet aspects) + EMA 12/26 cross |
| **Hybrid: Lunar + SMA** | New Moon / Full Moon cycle + SMA 20/60 cross |
| **Hybrid: Fibonacci + Moon Phase** | Fibonacci retracement pullbacks + waxing growth arc |

The 1-year study shows the hybrids shine at intraday timeframes — e.g.
**Lunar + SMA at hourly: +110.3%, Sharpe 2.17, 81.8% win rate**, the best
single result across all strategies and timeframes.

## Astronomy core (`astro_trade/ephemeris.py`)

- Geocentric **ecliptic longitudes** and **declinations** of the 7 classical
  bodies (Sun, Moon, Mercury, Venus, Mars, Jupiter, Saturn) — real astronomy,
  computed offline from PyEphem's built-in orbital data.
- **Moon phase**, illumination and elongation; **retrogrades** derived from
  direction of motion (12-hour longitude delta — verified against real
  Mercury retrograde dates).
- **Angular aspects** (conjunction, sextile, square, trine, opposition)
  with orbs, plus declination parallels/contraparallels.
- **Eclipses**: new/full Moon with the Moon near the ecliptic (nodes).
- **Natal charts**: planet positions at any event moment, for transit analysis.
- **Vedic helpers**: nakshatra (lunar mansion) computation and cardinal
  ingress windows for the ported strategies.

## Data (`astro_trade/data.py`)

- `synthetic_series()` — seeded, regime-cyclic daily price paths so the lab
  runs offline (`btc`, `eth` demo datasets, 4 years of daily data).
- `synthetic_series_tf(timeframe, ...)` — seeded BTC/USD series at `1d`,
  `4h` or `1h` bars with volatility scaled to the bar length.
- `load_csv()` — load your own price history (`date,close` columns).
- Upload a CSV from the dashboard; it is stored under `data/uploads/`.

## Engine (`astro_trade/engine.py`)

Long/flat, fee-aware backtest. Signals are **day-driven**: each calendar day
gets one ephemeris snapshot, the strategy is consulted once, and the position
transition executes at that day's first bar close (astrological events are
dated in advance, so no look-ahead bias). Works on **daily and intraday
bars** — Sharpe is annualized by the bar frequency. Per strategy: equity
curve, trades with reasons, and metrics — total return, CAGR, max drawdown,
Sharpe, trade count, win rate, profit factor, exposure — plus a buy-and-hold
benchmark.

## Multi-timeframe backtest (`backtest_tf.py`)

Runs all strategies on 1 year of BTC/USD (synthetic, seeded) at daily,
4-hour and hourly bars, prints a comparison table and writes
`data/backtest_btc_1y_timeframes.csv`:

```bash
.venv/bin/python backtest_tf.py --tf 1d,4h,1h --days 365 --fee 10
```

Higher timeframes let the day-driven signals execute earlier in the day,
which materially changes results — run it to compare. The 1-year study
shows the **Vedic Nakshatra (Intraday)** strategy peaking at the 4-hour
bar (+123.4%, Sharpe 1.86, beating buy & hold's +92.0%): the Moon crosses
a nakshatra boundary roughly once per day, so 4h bars capture the exact
transition without the extra noise/overtrading of hourly bars.

## Run

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-astrotrade.txt
.venv/bin/python run_astro_trade.py        # opens http://localhost:8100
```

The dashboard shows: an interactive price chart with BUY/SELL markers,
new/full Moon markers and Mercury-retrograde shading; a per-strategy
performance table; clickable signal lists; and a 60-day astro event calendar.

## Use as a library

```python
from astro_trade import run_backtest, default_strategies
from astro_trade.data import load_csv

report = run_backtest(load_csv("prices.csv"), strategies=default_strategies())
for r in report.results:
    print(r.label, r.metrics)
```

## Project layout

```
astro_trade/
  ephemeris.py    astronomy/astrology core (planets, phases, retrogrades, aspects, eclipses, natal charts)
  indicators.py   traditional TA indicators (SMA, EMA, RSI, Fibonacci levels)
  strategies.py   all strategies: astrology concepts, TA strategies, astrology+indicator hybrids
  engine.py       backtest engine and performance metrics
  data.py         CSV loader + synthetic price series (multi-timeframe)
  app.py          FastAPI dashboard (self-contained HTML/JS)
run_astro_trade.py  entry point (port 8100, override with ASTRO_PORT)
backtest_tf.py      multi-timeframe BTC/USD backtest CLI
```

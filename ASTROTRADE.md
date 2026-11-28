# AstroTrade — Crypto Trading Strategies on Financial Astrology

An experimental strategy lab that maps **classical astrological concepts** onto
crypto market timing and backtests them like a real quant lab. It computes real
astronomical positions (via [PyEphem](https://rhodesmill.org/pyephem/), fully
offline, no data downloads) and turns them into trading signals.

> ⚠️ **Disclaimer**: Financial astrology is a speculative, non-scientific
> concept. This project is an educational/experimental toy for exploring how
> such signals behave against price data. It is **not financial advice**.

## Concepts → strategies

| Astrological concept | Strategy | Rule |
|---|---|---|
| Lunar cycle | **Lunar Cycle** | New Moon = accumulation (buy); Full Moon = distribution (sell) |
| Moon phase angle | **Moon-Phase Momentum** | Long during the waxing growth arc (elongation 45–135°), flat outside |
| Mercury retrograde | **Mercury Retrograde Risk** | Flat while Mercury is retrograde (trade/communication disruption); re-enter when it turns direct |
| Jupiter–Saturn cycle (~20y) | **Jupiter-Saturn Cycle** | Conjunction/square = expansion bias (long); trine/opposition = consolidation (flat); fires on regime changes |
| Transits vs natal chart | **Transit Aspects** | Trades fast-planet (Moon/Mercury/Venus) aspects to the event natal chart (default: BTC inception 2009-01-03): trine/sextile = buy, square/opposition = sell |
| Eclipses (node new/full Moon) | **Eclipse Reversal** | Flatten at eclipses (critical reversal risk), re-enter the next day |

Plus a **Combined** strategy: a confidence-weighted vote across all six.

## Astronomy core (`astro_trade/ephemeris.py`)

- Geocentric **ecliptic longitudes** of the 7 classical bodies
  (Sun, Moon, Mercury, Venus, Mars, Jupiter, Saturn) — real astronomy,
  computed offline from PyEphem's built-in orbital data.
- **Moon phase**, illumination and elongation; **retrogrades** derived from
  direction of motion (12-hour longitude delta — verified against real
  Mercury retrograde dates).
- **Angular aspects** (conjunction, sextile, square, trine, opposition)
  with orbs.
- **Eclipses**: new/full Moon with the Moon near the ecliptic (nodes).
- **Natal charts**: planet positions at any event moment, for transit analysis.

## Data (`astro_trade/data.py`)

- `synthetic_series()` — seeded, regime-cyclic price paths so the lab runs
  offline (`btc`, `eth` demo datasets, 4 years of daily data).
- `load_csv()` — load your own price history (`date,close` columns).
- Upload a CSV from the dashboard; it is stored under `data/uploads/`.

## Engine (`astro_trade/engine.py`)

Long/flat, fee-aware backtest. Signal on day *t* executes at day *t*'s close
(astrological events are dated in advance, so no look-ahead bias). Per
strategy: equity curve, trades with reasons, and metrics — total return, CAGR,
max drawdown, Sharpe, trade count, win rate, profit factor, exposure — plus a
buy-and-hold benchmark.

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
  strategies.py   the 6 astrological strategies + combined vote
  engine.py       backtest engine and performance metrics
  data.py         CSV loader + synthetic price series
  app.py          FastAPI dashboard (self-contained HTML/JS)
run_astro_trade.py  entry point (port 8100, override with ASTRO_PORT)
```

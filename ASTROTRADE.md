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
| **Hybrid: Lunar + EMA** | New Moon / Full Moon cycle + EMA 12/26 cross |
| **Hybrid: Lunar + RSI** | New Moon / Full Moon cycle + RSI mean reversion |
| **Hybrid: Transit + EMA** | Transit aspects + EMA 12/26 cross |
| **Hybrid: Moontrader + EMA** | Composite score + EMA 12/26 cross |
| **Hybrid: Vedic + EMA** (intraday) | Vedic nakshatra gate + EMA 12/26 trend filter |
| **Hybrid: Vedic + SMA** (intraday) | Vedic nakshatra gate + SMA 20/60 trend filter |
| **Hybrid: Astro Trend + RSI** | Astro trend window + RSI mean reversion |

### Decline scenario backtest (`backtest_drop.py`)

Models the recent BTC drop (82k -> 59k, -28% over ~60 days) as a seeded
random walk and runs the full lineup on it to see which strategies
protect capital or profit during a sustained decline. Key observations
from the 1-year study and the decline scenario:

- **1y best hybrids (4h)**: Astro Trend + RSI +107.1% (Sharpe 1.70),
  Vedic + SMA +97.7% (Sharpe 1.73), Vedic + EMA +69.0%, Lunar + RSI
  +62.4%.
- **1y best at hourly**: Lunar + SMA +110.3% / Sharpe 2.17 / 81.8% win
  rate (best single result of the whole study), Lunar + EMA +70.4% /
  Sharpe 1.84, Moontrader + EMA +70.3% / Sharpe 1.84.
- **In a -28% decline**: trend-following TA and trend-gated hybrids
  take the heaviest losses (EMA Cross -14.7% at 4h, Astro Trend + RSI
  -22.4% at 4h); mean-reversion and event-driven astro strategies hold
  up better, and the combined vote still posts a positive daily return
  (+2.3%, Sharpe 0.73) while Buy & Hold falls -28%.

## Market behaviour research: do stock-market strategies apply to crypto?

A quick literature/Reddit scan (search results, not financial advice)
supports applying classic TA to crypto, with caveats:

- **Transferability**: the underlying math (RSI, MA, Fibonacci) is
  identical across markets; Reddit traders confirm price action and
  classic indicators apply to crypto [1](https://www.reddit.com/r/Daytrading/comments/14qm2zu/i_want_to_expand_my_knowledge_on_technical/).
  One commenter notes TA may actually work *better* on crypto than
  stocks because retail/sentiment-driven participation is higher
  [2](https://www.reddit.com/r/CryptoCurrency/comments/oc92pi/is_technical_analysis_for_crypto_legit/).
- **24/7 markets**: no overnight gaps mean indicator readings move
  smoothly, but thin-liquidity hours can push RSI to extremes on very
  little volume; wider thresholds (e.g. 80/20 in strong trends) are
  recommended [3](https://quantzee.com/crypto-trading-indicators/).
- **Crypto-specific parameters**: RSI(9) with 25/75 levels is more
  reliable for volatile crypto than the stock default RSI(14) 30/70;
  MA crossovers work but 20/50/200 EMA multi-timeframe systems are the
  Reddit consensus [4](https://theledgermind.com/trading-indicators-reddit/).
- **Crash correlation**: BTC's correlation with the S&P 500 roughly
  doubled from 0.29 (2024) to 0.5 (2025), and to ~0.8 with tech stocks
  during 2025 drawdowns - crypto now behaves as a high-beta risk asset,
  so stock-market strategies apply more directly than before
  [5](https://www.ainvest.com/news/bitcoin-2025-crash-historical-lens-investor-caution-strategies-2512/)
  [6](https://finance.yahoo.com/news/bitcoin-crashes-six-month-low-163000022.html).
- **Caveats**: Reddit is polarized - several traders call TA
  unpredictable noise, and strong crypto trends can keep RSI
  overbought/oversold for weeks, so thresholds must be widened in
  trending phases [7](https://robdiamond.net/essential-technical-indicators-for-bitcoin-trading).

The project's conclusion: classic TA strategies are meaningful on
BTC/USD, but the hybrid design (astro gate + indicator trend filter)
helps filter false signals in both trending and declining regimes.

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
  data.py         CSV loader + synthetic price series (multi-timeframe) + live dataset registry
  live.py         live data sources: Binance public klines + Nitya Panchangam daily panchang (no API keys)
  markettrace.py  MarketTrace agent-feed client (read-only MCP; bearer from env, attribution required)
  app.py          FastAPI dashboard (self-contained HTML/JS)
run_astro_trade.py  entry point (port 8100, override with ASTRO_PORT)
backtest_tf.py      multi-timeframe BTC/USD backtest CLI
backtest_drop.py    backtest all strategies on a modelled decline (e.g. 82k -> 59k)
backtest_crashes.py backtest all strategies across 9 major BTC/USDT drop periods
```

## Live data sources (no CSV, no API keys)

The dashboard now supports **live data** so you never have to upload a
CSV:

- **Prices — Binance public market data** (`data-api.binance.vision`):
  real BTC/USDT and ETH/USDT OHLCV klines at 1d/4h/1h, no account or
  API key required. Pick "BTC/USDT live (Binance, no key)" or
  "ETH/USDT live (Binance, no key)" in the dataset selector. If no feed
  is reachable, backtests on live datasets return an explicit error
  instead of substituting synthetic prices, and chart/direction panels
  fall back to a series labelled "synthetic (offline fallback)".
- **Daily Panchang — Nitya Panchangam** (`nityapanchangam.com`): free,
  no signup, CC-BY (attribution required), 1000 requests/day. Provides
  the daily Hindu calendar the Vedic strategies are built around -
  **tithi, nakshatra (+pada), yoga, karana, vara, sunrise/sunset,
  rahu kalam, yamagandam, abhijit muhurtam** and Sun/Moon
  longitudes. The dashboard shows today's panchang (Mumbai) in a
  dedicated panel; `astro_trade.fetch_panchang()` /
  `astro_trade.panchang_summary()` are available in code.

The built-in `ephemeris.py` still computes all planetary positions
locally (PyEphem) for the strategies - the panchang API is an extra
reference layer for daily predictions and muhurta timing.

## MarketTrace feed (read-only MCP, markettrace.ai)

The **MarketTrace** tab reads MarketTrace's free, read-only MCP server
(`https://api.markettrace.ai/mcp`, registry `ai.markettrace/agent-feed`)
for cross-exchange perps microstructure: market state, funding
percentile, executed liquidations and volume-profile levels for nine
assets across Binance, Bybit, OKX and Hyperliquid.

- Enable it by completing MarketTrace's OAuth sign-in (email magic link,
  see <https://markettrace.ai/agents>) and exporting the resulting token
  as the `MARKETTRACE_BEARER` environment variable before starting the
  app. The token is read at call time, never stored in the app,
  workspaces or logs, and is never requested in chat.
- The client spaces calls (2 s, 6 s for heavier tools) and caches for
  30 s to respect the documented per-account rate limits; results always
  carry the MarketTrace source label (their terms require attribution —
  data must not be presented as our own feed).
- Without a bearer the endpoints return an honest `not_configured`
  error; synthetic numbers are never substituted.
- Endpoints: `/api/markettrace/status`, `/api/markettrace/market-state`,
  `/api/markettrace/funding`, `/api/markettrace/liquidations`,
  `/api/markettrace/volume-profile`.
- Full feature catalog, free/Pro split, tool contract and verification
  limits: [MARKETTRACE.md](MARKETTRACE.md).

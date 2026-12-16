# US Macro strategy — historical event backtest

Generated 2026-12-06T04:42:54 by `macro_backtest.py` (stdlib; scoring reuses `astro_trade.us_macro` primitives: `map_event`, `rolling_z`, `score_event`, weights, gates, FOMC pattern).

## Data provenance

| Dataset | Rows used | Coverage | Notes |
|---|---|---|---|
| EPSOFT/dataset-forexfactory (GitHub) | 18499 raw | 2007-01 → 2023-03 | Forex Factory derived, all impacts, ET times |
| ehsanrs2/forexfactory-scraper (GitHub) | 1823 raw | 2020-01 → 2026-01 | High-impact only, ISO-UTC; fills after2023-03 |
| rcaljouw/btc-price-history (GitHub, Bitstamp) | 5589 days | 2011-08-18 → today | daily OHLCV used for forward returns |

- Scoreable events (mapped title **and** actual+forecast present): **3934** across 2545 report dates
- Same-(indicator, day) duplicates dropped: 533
- High/Medium-impact titles not in the strategy list (top10): Crude Oil Inventories (654), CPI m/m (226), PPI m/m (221), Core PPI m/m (221), Prelim UoM Consumer Sentiment (215), CB Consumer Confidence (214), Philly Fed Manufacturing Index (193), Revised UoM Consumer Sentiment (186), Core Durable Goods Orders m/m (184), Durable Goods Orders m/m (183)
- FOMC days detected from the dataset (production `FOMC_PAT`): 308

## Method

- `surprise = actual − forecast`; rolling z (window36, min12 priors, fixed-scale fallback) → `quality = tanh(clip(z, ±3))`
- `contribution = weight × impact × direction × quality` — current production weights (incl. context-only ADP/HPI/MBA which never enter the day net)
- Day verdict: net ≥ +0.35 BUY / ≤ −0.35 SELL / else NEUTRAL; gates: cluster weight <0.7, conflict >0.40, FOMC day, no-trade band
- **Regime**: offline CPI-level fallback only (last CPI YoY >3.0% → inflation, growth-type directions flip). The correlation regime needs DGS10 and is unavailable offline.
- **Entry model**: buy (or short) at the event day's BTC close, exit at close +1d / +3d; NEUTRAL and failed gates = flat. No fees/slippage.

## Signal statistics

- Report dates: **2545** · BUY 554 · SELL 475 · NEUTRAL 1516
- Tradeable (all gates pass): **746** days (1029 non-neutral)
- Gate rejections: no-trade band 1516, cluster weight 1060, FOMC day 134, conflict 81
- Days scored under the inflation-regime flip: 620

## Performance vs BTC (event-day close → forward close)

| Horizon | Variant | Trades | Hit rate | Avg ret | Total ret | Sharpe (per-trade) | Same days always-long |
|---|---|---:|---:|---:|---:|---:|---:|
| +1d | raw verdicts | 740 | 48.9% | 0.16% | 49.2% | 0.93 | 0.16% avg / 39.7% total |
| +1d | gates applied | 541 | 49.4% | 0.13% | 12.0% | 0.65 | 0.24% avg / 88.8% total |
| +3d | raw verdicts | 740 | 51.5% | 0.34% | 133.8% | 1.34 | 0.64% avg / 2002.6% total |
| +3d | gates applied | 541 | 50.8% | 0.30% | 25.3% | 0.94 | 0.73% avg / 1216.8% total |

Hit rate = share of trades moving in the signal direction. "always-long" is BTC on the identical days (the baseline to beat). Compounded totals over overlapping windows (esp. +3d) overstate the baseline — compare avg returns, not totals, across horizons.

## Descriptive variants (not tuned — read as diagnostics)

| Horizon | Variant | Trades | Hit rate | Avg ret | Same days always-long |
|---|---|---:|---:|---:|---:|
| +1d | regime flip off, raw | 735 | 50.9% | 0.32% | 0.16% |
| +1d | long-only (BUY days) | 397 | 49.4% | 0.29% | 0.29% |
| +1d | short-only (SELL days) | 343 | 48.4% | 0.00% | -0.00% |
| +3d | regime flip off, raw | 735 | 52.8% | 0.46% | 0.61% |
| +3d | long-only (BUY days) | 397 | 56.2% | 0.91% | 0.91% |
| +3d | short-only (SELL days) | 343 | 46.1% | -0.32% | 0.32% |

- **regime flip off** isolates the CPI-level fallback (620 days would flip growth-type directions under the regime).
- **long-only / short-only** show which side of the verdict carries the result in a secular bull asset.

## By year (raw verdicts, +1d)

| Year | Trades | Hit rate | Avg signed ret | Total (compounded) |
|---|---:|---:|---:|---:|
| 2011 | 20 | 25.0% | -1.29% | -26.1% |
| 2012 | 61 | 41.0% | 0.21% | 7.7% |
| 2013 | 60 | 55.0% | 2.06% | 180.2% |
| 2014 | 56 | 41.1% | -0.15% | -13.5% |
| 2015 | 52 | 57.7% | -0.73% | -35.6% |
| 2016 | 65 | 50.8% | 0.43% | 28.8% |
| 2017 | 50 | 54.0% | 0.21% | 2.2% |
| 2018 | 34 | 32.4% | -1.11% | -33.0% |
| 2019 | 44 | 61.4% | 0.20% | 5.2% |
| 2020 | 47 | 51.1% | 0.95% | 44.6% |
| 2021 | 36 | 58.3% | 0.45% | 14.8% |
| 2022 | 34 | 47.1% | -0.13% | -5.6% |
| 2023 | 57 | 49.1% | -0.09% | -7.1% |
| 2024 | 63 | 50.8% | 0.11% | 5.1% |
| 2025 | 61 | 44.3% | -0.25% | -15.3% |

## By indicator (directional alignment, +1d, context rows marked)

| Indicator | Events | With prices | Alignment | Notes |
|---|---:|---:|---:|---|
| Initial Jobless Claims | 979 | 742 | 48.8% |  |
| House Price Index | 298 | 214 | 59.8% | context-only (never flips a day) |
| Services PMI | 235 | 180 | 47.8% |  |
| Manufacturing PMI | 234 | 179 | 50.3% |  |
| ADP Non-Farm | 227 | 171 | 55.0% | context-only (never flips a day) |
| Unemployment Rate | 226 | 171 | 52.0% |  |
| Wage Growth | 226 | 171 | 50.3% |  |
| Non-Farm Payroll | 226 | 171 | 48.5% |  |
| Retail Sales MoM | 226 | 171 | 50.9% |  |
| CPI YoY | 225 | 171 | 49.1% |  |
| Core CPI MoM | 225 | 171 | 51.5% |  |
| GDP Growth QoQ | 222 | 168 | 42.3% |  |
| PCE YoY | 222 | 169 | 48.5% |  |
| JOLTS Job Openings | 163 | 163 | 53.4% |  |

Alignment = share of events whose contribution sign matched BTC's next-day return sign (50% ≈ coin flip).

## Caveats (read before believing anything)

- **Single asset, one path**: forward returns are Bitstamp BTC only; the platform's "risk assets" convention was never validated per asset.
- **Entry at event-day close**, not the release minute — intraday reaction (the15m confirm) is not modeled; same-day close is ~6h after the typical8:30 ET release.
- **Third-party archived calendar** (two GitHub scrapes of Forex Factory), not the live FF export; values can carry scrape errors or late revisions.2023-04 → 2026-01 is high-impact-only (second source).
- **No fees/slippage/leverage**; compounding assumes full notional per day.
- Correlation regime offline is **CPI-fallback only**; production may apply the DGS10 correlation regime instead (different flips).
- Multiple comparisons: thresholds were designed before this run, but per-year/per-indicator slices are descriptive, not significant.
- Not financial advice.

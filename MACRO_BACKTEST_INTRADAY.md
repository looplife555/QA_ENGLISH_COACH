# Intraday pre-event backtest — entry before the announcement, TP/SL pre-set, ≤10 min session

Generated 2026-12-06T12:34:52 by `macro_backtest_intraday.py`. This models the **live method as stated**: entry 2–5 min before the event, TP/SL calculated and set at entry, hard exit within 10 minutes.

## Data

| Input | Source | Coverage |
|---|---|---|
| Events (times to the minute, ET for pre-2023 rows, UTC after) | EPSOFT/dataset-forexfactory + ehsanrs2/forexfactory-scraper (GitHub) | 2007-01 → 2026-01 |
| BTC/USD **1-minute** bars (UTC) | alessiostomeo/btc-cycle-data (GitHub, derived from ff137/bitstamp-btcusd-minute-data) | 2012 → 2026, 280,575 bars pulled around event windows |

- Scoreable events: 3934 total · **2936** fall inside minute-data coverage (2012+) and drive every number below
- Minute data verified by the dataset README as continuous, no gaps/duplicates2012–2026

## Method (exactly the stated live rules)

- **Entry**: market order at `event time − 3 min` (sensitivity at −2 and −5 min below). Fill assumed at the minute bar open — no slippage; fees reported separately.
- **TP/SL pre-calculated**: `σ₁₀ = σ₁min × √10` from the **last120 one-minute returns before entry** (≥60 required). Primary preset `SL = TP = 1.0 × σ₁₀`, set as resting orders at entry and never modified. A full grid (0.5/1.0/1.5/2.0 × σ₁₀) is reported so live levels can be chosen from data.
- **Session ≤ 10 min**: minute bars walked from `entry+1` to `entry+9`; if neither level hit, **hard time exit at entry+10**. If TP and SL sit inside the same bar, the **SL is assumed first** (conservative).
- **Direction (pre-entry information only)**:
  - **V1 (primary)** — partial same-day net from releases strictly before entry; trade when |net| ≥ 0.35, partial conflict ≤ 0.40, not an FOMC day. (Production's cluster-weight gate is a full-day concept; it is not applicable pre-entry.)
  - **V2 (secondary)** — previous report-date verdict (production `day_signal` incl. all gates) carried into the session; NEUTRAL days skip.
- Direction sign from the net/verdict; long if BUY, short if SELL.

## Trade funnel

- Events in minute-data coverage: 2936
- skipped — no pre-entry signal (V1 and V2): 2119
- skipped — zero vol: 34
- **V1 trades (primary offset −3 min)**: 66
- **V2 trades**: 733

## Headline results (entry −3 min, SL = TP = 1.0 × σ₁₀)

| Signal | Trades | TP | SL | Time exit | Win % (TP/all) | Win % (TP/(TP+SL)) | Avg gross | Avg net (10 bp) | Avg hold |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V1 | 66 | 12 | 12 | 42 | 18.2% | 50.0% | +0.041% | -0.059% | 8.0 min |
| V2 | 733 | 166 | 175 | 392 | 22.6% | 48.7% | +0.014% | -0.086% | 7.4 min |

"Avg net" subtracts a **10 bp round-trip fee assumption** (5 bp per side). Adjust with the fee table below.

### Fee sensitivity (avg net per trade)

| Signal | 0 bp | 5 bp | 10 bp |
|---|---:|---:|---:|
| V1 | +0.041% | -0.009% | -0.059% |
| V2 | +0.014% | -0.036% | -0.086% |

## TP/SL grid (win % / avg gross, entry −3 min)

Rows = TP multiple of σ₁₀, columns = SL multiple of σ₁₀. Read your live TP/SL choice off this table.

### V1 (n = 66)

| TP \ SL | 0.5× | 1.0× | 1.5× | 2.0× |
|---|---:|---:|---:|---:|
| 0.5× | 35% / +0.03% | 35% / +0.04% | 36% / +0.03% | 36% / +0.03% |
| 1.0× | 17% / +0.04% | 18% / +0.04% | 18% / +0.03% | 18% / +0.04% |
| 1.5× | 5% / +0.03% | 6% / +0.03% | 6% / +0.03% | 6% / +0.03% |
| 2.0× | 5% / +0.05% | 6% / +0.06% | 6% / +0.05% | 6% / +0.05% |

### V2 (n = 733)

| TP \ SL | 0.5× | 1.0× | 1.5× | 2.0× |
|---|---:|---:|---:|---:|
| 0.5× | 41% / +0.01% | 46% / +0.00% | 47% / -0.01% | 48% / -0.02% |
| 1.0× | 20% / +0.02% | 23% / +0.01% | 23% / -0.00% | 24% / -0.01% |
| 1.5× | 10% / +0.02% | 13% / +0.01% | 13% / -0.00% | 14% / -0.01% |
| 2.0× | 7% / +0.03% | 9% / +0.02% | 9% / +0.00% | 10% / -0.01% |

## Excursions inside the 10-minute window (sizing evidence)

| Signal | Metric | p10 | p25 | p50 | p75 | p90 |
|---|---|---:|---:|---:|---:|---:|
| V1 | MFE (favorable) | 0.00% | 0.00% | 0.11% | 0.32% | 0.53% |
| V1 | MAE (adverse) | -0.01% | 0.00% | 0.13% | 0.28% | 0.44% |
| V1 | |10-min net move| | 0.00% | 0.02% | 0.11% | 0.27% | 0.43% |
| V2 | MFE (favorable) | 0.00% | 0.03% | 0.14% | 0.34% | 0.71% |
| V2 | MAE (adverse) | 0.00% | 0.03% | 0.14% | 0.35% | 0.72% |
| V2 | |10-min net move| | 0.01% | 0.06% | 0.16% | 0.36% | 0.72% |

All-event window moves (signal-independent, n=2902): avg -0.0091% · %up 46.8% · avg |move| 0.296% · p50 |move| 0.158% · p90 |move| 0.700%.

## Entry-offset sensitivity (V1, SL = TP = 1.0 × σ₁₀)

| Entry | Trades | Win % | Avg gross | Avg net (10 bp) |
|---|---:|---:|---:|---:|
| −3 min (primary) | 66 | 18.2% | +0.041% | -0.059% |
| −2 min | 68 | 13.2% | +0.045% | -0.055% |
| −5 min | 67 | 11.9% | -0.025% | -0.125% |

## By year (V1, primary offset, primary preset)

| Year | Trades | TP | SL | Time | Win % | Avg gross | Avg net (10 bp) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2012 | 5 | 0 | 0 | 5 | 0.0% | +0.000% | -0.100% |
| 2013 | 4 | 1 | 0 | 3 | 25.0% | +0.552% | +0.452% |
| 2014 | 8 | 1 | 0 | 7 | 12.5% | +0.011% | -0.089% |
| 2015 | 3 | 0 | 1 | 2 | 0.0% | -0.116% | -0.216% |
| 2016 | 11 | 1 | 2 | 8 | 9.1% | -0.000% | -0.100% |
| 2017 | 8 | 1 | 0 | 7 | 12.5% | +0.072% | -0.028% |
| 2018 | 3 | 0 | 1 | 2 | 0.0% | +0.091% | -0.009% |
| 2019 | 5 | 1 | 2 | 2 | 20.0% | -0.043% | -0.143% |
| 2020 | 4 | 2 | 2 | 0 | 50.0% | -0.050% | -0.150% |
| 2021 | 1 | 0 | 0 | 1 | 0.0% | -0.010% | -0.110% |
| 2022 | 1 | 0 | 0 | 1 | 0.0% | +0.158% | +0.058% |
| 2023 | 3 | 0 | 2 | 1 | 0.0% | -0.161% | -0.261% |
| 2024 | 5 | 3 | 1 | 1 | 60.0% | +0.145% | +0.045% |
| 2025 | 5 | 2 | 1 | 2 | 40.0% | -0.018% | -0.118% |

## Caveats

- **Fill model**: bar-open entry and level fills assume liquidity at the quoted price; real spreads widen sharply in the seconds around high-impact releases — live fills will be worse than modeled.
- Fees are a flat round-trip assumption; use your venue's real taker/maker schedule.
- **σ₁₀ is estimated from pre-event minutes only** (live-feasible), so it does not know the coming news scale — vol expands after big events, which is exactly when TP/SL get tested.
- V1 requires an already-fired partial net before entry, so it only trades later releases after earlier ones moved the day (by design — pre-entry you cannot know the upcoming print).
- Minute bars are Bitstamp BTC/USD; other venues diverge slightly.
- Same-bar TP+SL is resolved as SL (worst case); no intrabar path information exists at 1-minute granularity.
- Not financial advice.

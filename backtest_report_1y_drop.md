# AstroTrade — 1-Year Backtest Report (all timeframes, with drop-period highlight)

Window: 2025-11-28 → 2026-11-28, fee 10 bps, $10k starting capital. Data is synthetic (seeded); no exchange API is reachable in this environment.

**Highlighted period = the recent BTC drop: 82,000 → 59,000 (−28%) over the last ~60 days**, modelled with `backtest_drop.py` and shown in the highlighted columns / section below.

---

## Daily (1d) — 1-Year Returns

| # | Strategy | Return % | CAGR % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|-------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | +13.3 | +13.4 | -32.2 | 0.57 | 12 | 50.0 | 1.47 |
| 2 | Moon-Phase Momentum | -5.9 | -5.9 | -20.1 | -0.20 | 12 | 41.7 | 0.90 |
| 3 | Mercury Retrograde Risk | -13.8 | -13.8 | -35.9 | -0.28 | 3 | 33.3 | 0.51 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | +71.1 | +71.4 | -18.3 | 1.95 | 22 | 54.5 | 3.05 |
| 6 | Eclipse Reversal | -18.1 | -18.1 | -39.0 | -0.38 | 1 | 0.0 | 0.00 |
| 7 | Astro-Trend + MA Cross | -2.4 | -2.4 | -8.3 | -0.29 | 1 | 0.0 | 0.00 |
| 8 | Moontrader Composite Score | -4.8 | -4.8 | -36.4 | -0.07 | 13 | 46.2 | 0.99 |
| 9 | Bradley Siderograph | -19.3 | -19.4 | -36.4 | -0.57 | 68 | 45.6 | 0.84 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 11 | Vedic Nakshatra (Intraday) | +46.1 | +46.3 | -30.4 | 1.23 | 60 | 48.3 | 1.55 |
| 12 | Sun Ingress Season | -20.4 | -20.5 | -37.4 | -0.58 | 1 | 0.0 | 0.00 |
| 13 | SMA Cross (TA) | -7.7 | -7.8 | -11.9 | -0.96 | 1 | 0.0 | 0.00 |
| 14 | EMA Cross (TA) | +54.7 | +54.9 | -27.6 | 1.58 | 9 | 22.2 | 4.11 |
| 15 | RSI Mean Reversion (TA) | -18.6 | -18.7 | -26.7 | -0.75 | 1 | 0.0 | 0.00 |
| 16 | Fibonacci Retracement (TA) | -13.4 | -13.5 | -17.0 | -1.32 | 5 | 20.0 | 0.02 |
| 17 | Hybrid: Astro Trend + EMA | +33.1 | +33.2 | -33.2 | 1.00 | 12 | 66.7 | 2.09 |
| 18 | Hybrid: Lunar + SMA | +13.3 | +13.4 | -32.2 | 0.57 | 12 | 50.0 | 1.47 |
| 19 | Hybrid: Fibonacci + Moon Phase | -3.1 | -3.1 | -20.1 | -0.06 | 12 | 41.7 | 0.98 |
| 20 | Hybrid: Lunar + EMA | +17.6 | +17.6 | -30.0 | 0.73 | 12 | 50.0 | 1.60 |
| 21 | Hybrid: Lunar + RSI | +13.3 | +13.4 | -32.2 | 0.57 | 12 | 50.0 | 1.47 |
| 22 | Hybrid: Transit + EMA | +69.8 | +70.1 | -18.9 | 1.97 | 22 | 54.5 | 2.98 |
| 23 | Hybrid: Moontrader + EMA | -5.2 | -5.3 | -36.7 | -0.12 | 13 | 46.2 | 0.97 |
| 24 | Hybrid: Vedic + EMA | +58.8 | +59.1 | -26.3 | 1.51 | 59 | 49.2 | 1.75 |
| 25 | Hybrid: Vedic + SMA | +46.1 | +46.3 | -30.4 | 1.23 | 60 | 48.3 | 1.55 |
| 26 | Hybrid: Astro Trend + RSI | +24.5 | +24.6 | -39.5 | 0.77 | 7 | 71.4 | 2.01 |
| 27 | Combined (vote) | -16.0 | -16.0 | -27.8 | -0.68 | 23 | 39.1 | 0.68 |
| — | **Buy & Hold** | **+47.3** | **+47.5** | **-39.0** | **1.13** | **0** | **—** | **—** |

## 4-hour (4h) — 1-Year Returns

| # | Strategy | Return % | CAGR % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|-------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | +59.7 | +60.0 | -14.7 | 1.39 | 12 | 58.3 | 4.64 |
| 2 | Moon-Phase Momentum | +42.0 | +42.2 | -13.7 | 1.39 | 12 | 58.3 | 3.05 |
| 3 | Mercury Retrograde Risk | +76.7 | +77.1 | -25.6 | 1.50 | 3 | 100.0 | inf |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | +31.3 | +31.4 | -32.0 | 0.86 | 22 | 50.0 | 1.66 |
| 6 | Eclipse Reversal | +73.5 | +73.9 | -25.6 | 1.40 | 1 | 100.0 | inf |
| 7 | Astro-Trend + MA Cross | +31.3 | +31.4 | -23.2 | 0.90 | 2 | 50.0 | 35.42 |
| 8 | Moontrader Composite Score | +46.2 | +46.4 | -11.0 | 1.29 | 13 | 69.2 | 3.92 |
| 9 | Bradley Siderograph | -4.3 | -4.3 | -35.1 | 0.08 | 68 | 45.6 | 1.03 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 11 | Vedic Nakshatra (Intraday) | +123.4 | +124.0 | -23.4 | 1.86 | 70 | 60.0 | 1.91 |
| 12 | Sun Ingress Season | +57.0 | +57.2 | -25.6 | 1.33 | 1 | 100.0 | inf |
| 13 | SMA Cross (TA) | +49.7 | +50.0 | -23.2 | 1.22 | 2 | 100.0 | inf |
| 14 | EMA Cross (TA) | +11.1 | +11.1 | -27.4 | 0.46 | 8 | 62.5 | 1.58 |
| 15 | RSI Mean Reversion (TA) | +28.9 | +29.0 | -20.3 | 0.91 | 3 | 100.0 | inf |
| 16 | Fibonacci Retracement (TA) | +42.1 | +42.3 | -16.5 | 1.40 | 10 | 50.0 | 2.83 |
| 17 | Hybrid: Astro Trend + EMA | +68.8 | +69.0 | -32.5 | 1.26 | 12 | 50.0 | 2.71 |
| 18 | Hybrid: Lunar + SMA | +59.0 | +59.3 | -14.7 | 1.41 | 12 | 58.3 | 4.50 |
| 19 | Hybrid: Fibonacci + Moon Phase | +45.3 | +45.5 | -13.7 | 1.52 | 12 | 66.7 | 3.71 |
| 20 | Hybrid: Lunar + EMA | +49.5 | +49.7 | -13.7 | 1.32 | 12 | 58.3 | 4.38 |
| 21 | Hybrid: Lunar + RSI | +62.4 | +62.7 | -14.7 | 1.44 | 12 | 58.3 | 4.77 |
| 22 | Hybrid: Transit + EMA | +16.0 | +16.1 | -32.7 | 0.59 | 22 | 50.0 | 1.39 |
| 23 | Hybrid: Moontrader + EMA | +26.3 | +26.4 | -11.6 | 0.90 | 13 | 61.5 | 2.41 |
| 24 | Hybrid: Vedic + EMA | +69.0 | +69.3 | -36.7 | 1.62 | 70 | 55.7 | 1.68 |
| 25 | Hybrid: Vedic + SMA | +97.7 | +98.2 | -34.8 | 1.73 | 70 | 55.7 | 1.84 |
| 26 | Hybrid: Astro Trend + RSI | +107.1 | +107.6 | -26.6 | 1.70 | 10 | 70.0 | 5.91 |
| 27 | Combined (vote) | +14.4 | +14.4 | -26.5 | 0.56 | 23 | 60.9 | 1.42 |
| — | **Buy & Hold** | **+92.0** | **+92.4** | **-31.1** | **1.43** | **0** | **—** | **—** |

## Hourly (1h) — 1-Year Returns

| # | Strategy | Return % | CAGR % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|-------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | +81.4 | +81.8 | -24.5 | 1.72 | 12 | 75.0 | 4.34 |
| 2 | Moon-Phase Momentum | +43.5 | +43.7 | -19.3 | 1.44 | 12 | 66.7 | 2.88 |
| 3 | Mercury Retrograde Risk | +74.2 | +74.5 | -21.2 | 1.48 | 3 | 66.7 | 332.73 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | -1.4 | -1.4 | -43.4 | 0.17 | 22 | 40.9 | 1.10 |
| 6 | Eclipse Reversal | +43.6 | +43.8 | -40.7 | 1.01 | 1 | 100.0 | inf |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 8 | Moontrader Composite Score | +56.9 | +57.1 | -26.9 | 1.48 | 13 | 69.2 | 2.91 |
| 9 | Bradley Siderograph | +33.8 | +34.0 | -22.6 | 0.95 | 68 | 60.3 | 1.34 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 11 | Vedic Nakshatra (Intraday) | -0.8 | -0.8 | -46.3 | 0.23 | 70 | 57.1 | 1.07 |
| 12 | Sun Ingress Season | +26.6 | +26.7 | -40.7 | 0.79 | 1 | 100.0 | inf |
| 13 | SMA Cross (TA) | +4.9 | +5.0 | -37.4 | 0.31 | 3 | 33.3 | 1.55 |
| 14 | EMA Cross (TA) | +15.3 | +15.3 | -36.1 | 0.55 | 7 | 85.7 | 1.97 |
| 15 | RSI Mean Reversion (TA) | +29.0 | +29.1 | -29.8 | 0.96 | 5 | 60.0 | 4.68 |
| 16 | Fibonacci Retracement (TA) | +44.3 | +44.5 | -19.1 | 1.31 | 8 | 50.0 | 3.17 |
| 17 | Hybrid: Astro Trend + EMA | +49.5 | +49.8 | -31.5 | 1.08 | 11 | 63.6 | 3.69 |
| 18 | Hybrid: Lunar + SMA | +110.3 | +110.8 | -17.2 | 2.17 | 11 | 81.8 | 14.23 |
| 19 | Hybrid: Fibonacci + Moon Phase | +44.2 | +44.4 | -19.3 | 1.49 | 12 | 66.7 | 2.91 |
| 20 | Hybrid: Lunar + EMA | +70.4 | +70.7 | -18.6 | 1.84 | 10 | 80.0 | 6.45 |
| 21 | Hybrid: Lunar + RSI | +47.7 | +47.9 | -26.7 | 1.27 | 11 | 63.6 | 2.95 |
| 22 | Hybrid: Transit + EMA | -16.4 | -16.4 | -50.1 | -0.28 | 21 | 33.3 | 0.89 |
| 23 | Hybrid: Moontrader + EMA | +70.3 | +70.7 | -18.8 | 1.84 | 11 | 72.7 | 4.73 |
| 24 | Hybrid: Vedic + EMA | -5.0 | -5.0 | -29.6 | -0.12 | 69 | 47.8 | 0.97 |
| 25 | Hybrid: Vedic + SMA | -18.0 | -18.1 | -40.6 | -0.46 | 70 | 45.7 | 0.86 |
| 26 | Hybrid: Astro Trend + RSI | +35.6 | +35.7 | -37.5 | 0.85 | 10 | 60.0 | 2.52 |
| 27 | Combined (vote) | +21.6 | +21.7 | -32.2 | 0.88 | 20 | 50.0 | 1.60 |
| — | **Buy & Hold** | **+71.1** | **+71.4** | **-40.7** | **1.24** | **0** | **—** | **—** |

## All Strategies — 1-Year Return vs Drop-Period Return (highlighted)

Drop period = last 60 days modelled as **82k → 59k (−28%)**. 🔴 = loss, 🟢 = gain during the drop.

| # | Strategy | 1y 1d % | 1y 4h % | 1y 1h % | 🔴🟢 Drop 1d % | 🔴🟢 Drop 4h % | 🔴🟢 Drop 1h % |
|---|----------|--------:|--------:|--------:|--------------:|--------------:|--------------:|
| 1 | Lunar Cycle | +13.3 | +59.7 | +81.4 | **+1.6** 🟢 | **+3.8** 🟢 | **-15.5** 🔴 |
| 2 | Moon-Phase Momentum | -5.9 | +42.0 | +43.5 | **-3.7** 🔴 | **-6.7** 🔴 | **-4.0** 🔴 |
| 3 | Mercury Retrograde Risk | -13.8 | +76.7 | +74.2 | **-1.6** 🔴 | **-18.1** 🔴 | **+7.8** 🟢 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | **0.0** | **0.0** | **0.0** |
| 5 | Transit Aspects | +71.1 | +31.3 | -1.4 | **-4.9** 🔴 | **-13.3** 🔴 | **-8.6** 🔴 |
| 6 | Eclipse Reversal | -18.1 | +73.5 | +43.6 | **0.0** | **0.0** | **0.0** |
| 7 | Astro-Trend + MA Cross | -2.4 | +31.3 | +0.0 | **0.0** | **0.0** | **0.0** |
| 8 | Moontrader Composite Score | -4.8 | +46.2 | +56.9 | **+6.8** 🟢 | **-2.6** 🔴 | **-9.8** 🔴 |
| 9 | Bradley Siderograph | -19.3 | -4.3 | +33.8 | **-12.5** 🔴 | **-13.3** 🔴 | **+4.0** 🟢 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | **0.0** | **0.0** | **-3.0** 🔴 |
| 11 | Vedic Nakshatra (Intraday) | +46.1 | +123.4 | -0.8 | **-19.0** 🔴 | **-3.3** 🔴 | **-13.4** 🔴 |
| 12 | Sun Ingress Season | -20.4 | +57.0 | +26.6 | **0.0** | **0.0** | **0.0** |
| 13 | SMA Cross (TA) | -7.7 | +49.7 | +4.9 | **0.0** | **0.0** | **0.0** |
| 14 | EMA Cross (TA) | +54.7 | +11.1 | +15.3 | **0.0** | **-14.7** 🔴 | **0.0** |
| 15 | RSI Mean Reversion (TA) | -18.6 | +28.9 | +29.0 | **-6.0** 🔴 | **-18.8** 🔴 | **0.0** |
| 16 | Fibonacci Retracement (TA) | -13.4 | +42.1 | +44.3 | **0.0** | **0.0** | **0.0** |
| 17 | Hybrid: Astro Trend + EMA | +33.1 | +68.8 | +49.5 | **-18.0** 🔴 | **-7.3** 🔴 | **-0.7** 🔴 |
| 18 | Hybrid: Lunar + SMA | +13.3 | +59.0 | +110.3 | **+1.6** 🟢 | **+3.8** 🟢 | **-15.5** 🔴 |
| 19 | Hybrid: Fibonacci + Moon Phase | -3.1 | +45.3 | +44.2 | **-3.7** 🔴 | **-6.7** 🔴 | **-4.0** 🔴 |
| 20 | Hybrid: Lunar + EMA | +17.6 | +49.5 | +70.4 | **+1.6** 🟢 | **+3.8** 🟢 | **-15.5** 🔴 |
| 21 | Hybrid: Lunar + RSI | +13.3 | +62.4 | +47.7 | **+1.6** 🟢 | **-5.5** 🔴 | **-15.5** 🔴 |
| 22 | Hybrid: Transit + EMA | +69.8 | +16.0 | -16.4 | **-4.9** 🔴 | **-13.3** 🔴 | **-8.6** 🔴 |
| 23 | Hybrid: Moontrader + EMA | -5.2 | +26.3 | +70.3 | **+6.8** 🟢 | **-2.6** 🔴 | **-9.8** 🔴 |
| 24 | Hybrid: Vedic + EMA | +58.8 | +69.0 | -5.0 | **-19.0** 🔴 | **-3.7** 🔴 | **-11.5** 🔴 |
| 25 | Hybrid: Vedic + SMA | +46.1 | +97.7 | -18.0 | **-19.0** 🔴 | **-4.4** 🔴 | **-9.3** 🔴 |
| 26 | Hybrid: Astro Trend + RSI | +24.5 | +107.1 | +35.6 | **-18.0** 🔴 | **-22.4** 🔴 | **-0.7** 🔴 |
| 27 | Combined (vote) | -16.0 | +14.4 | +21.6 | **+2.3** 🟢 | **-5.8** 🔴 | **-9.9** 🔴 |
| — | **Buy & Hold** | **+47.3** | **+92.0** | **+71.1** | ****-28.0** 🔴** | ****-28.0** 🔴** | ****-28.0** 🔴** |

---

## 🔴 HIGHLIGHTED: Drop Period — 82,000 → 59,000 (−28%) over 60 days

Full metrics for every strategy during the modelled decline. Note: the seeded 1-year series actually *rose* over its last 60 days, so the drop period is modelled separately with `backtest_drop.py`.

### Daily (1d) — during the drop

| # | Strategy | Return % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | +1.6 🟢 | -9.9 | 0.52 | 2 | 100.0 | inf |
| 2 | Moon-Phase Momentum | -3.7 🔴 | -10.0 | -1.01 | 2 | 50.0 | 0.06 |
| 3 | Mercury Retrograde Risk | -1.6 🔴 | -4.6 | -0.51 | 1 | 0.0 | 0.00 |
| 4 | Jupiter-Saturn Cycle | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | -4.9 🔴 | -13.5 | -1.03 | 2 | 50.0 | 0.09 |
| 6 | Eclipse Reversal | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 7 | Astro-Trend + MA Cross | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 8 | Moontrader Composite Score | +6.8 🟢 | -5.3 | 1.92 | 2 | 100.0 | inf |
| 9 | Bradley Siderograph | -12.5 🔴 | -17.9 | -3.30 | 12 | 41.7 | 0.40 |
| 10 | Gann Planetary Levels | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 11 | Vedic Nakshatra (Intraday) | -19.0 🔴 | -21.8 | -3.40 | 11 | 18.2 | 0.20 |
| 12 | Sun Ingress Season | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 13 | SMA Cross (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 14 | EMA Cross (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 15 | RSI Mean Reversion (TA) | -6.0 🔴 | -8.8 | -1.22 | 1 | 0.0 | 0.00 |
| 16 | Fibonacci Retracement (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 17 | Hybrid: Astro Trend + EMA | -18.0 🔴 | -21.0 | -2.94 | 2 | 50.0 | 0.03 |
| 18 | Hybrid: Lunar + SMA | +1.6 🟢 | -9.9 | 0.52 | 2 | 100.0 | inf |
| 19 | Hybrid: Fibonacci + Moon Phase | -3.7 🔴 | -10.0 | -1.01 | 2 | 50.0 | 0.06 |
| 20 | Hybrid: Lunar + EMA | +1.6 🟢 | -9.9 | 0.52 | 2 | 100.0 | inf |
| 21 | Hybrid: Lunar + RSI | +1.6 🟢 | -9.9 | 0.52 | 2 | 100.0 | inf |
| 22 | Hybrid: Transit + EMA | -4.9 🔴 | -13.5 | -1.03 | 2 | 50.0 | 0.09 |
| 23 | Hybrid: Moontrader + EMA | +6.8 🟢 | -5.3 | 1.92 | 2 | 100.0 | inf |
| 24 | Hybrid: Vedic + EMA | -19.0 🔴 | -21.8 | -3.40 | 11 | 18.2 | 0.20 |
| 25 | Hybrid: Vedic + SMA | -19.0 🔴 | -21.8 | -3.40 | 11 | 18.2 | 0.20 |
| 26 | Hybrid: Astro Trend + RSI | -18.0 🔴 | -21.0 | -2.94 | 2 | 50.0 | 0.03 |
| 27 | Combined (vote) | +2.3 🟢 | -8.2 | 0.73 | 5 | 60.0 | 1.59 |

### 4-hour (4h) — during the drop

| # | Strategy | Return % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | +3.8 🟢 | -19.5 | 0.76 | 2 | 50.0 | 1.47 |
| 2 | Moon-Phase Momentum | -6.7 🔴 | -15.1 | -1.30 | 2 | 50.0 | 0.49 |
| 3 | Mercury Retrograde Risk | -18.1 🔴 | -18.2 | -3.84 | 1 | 0.0 | 0.00 |
| 4 | Jupiter-Saturn Cycle | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | -13.3 🔴 | -15.8 | -2.25 | 2 | 0.0 | 0.00 |
| 6 | Eclipse Reversal | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 7 | Astro-Trend + MA Cross | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 8 | Moontrader Composite Score | -2.6 🔴 | -19.3 | -0.31 | 2 | 50.0 | 1.00 |
| 9 | Bradley Siderograph | -13.3 🔴 | -19.5 | -1.91 | 14 | 21.4 | 0.44 |
| 10 | Gann Planetary Levels | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 11 | Vedic Nakshatra (Intraday) | -3.3 🔴 | -27.3 | -0.18 | 12 | 58.3 | 0.96 |
| 12 | Sun Ingress Season | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 13 | SMA Cross (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 14 | EMA Cross (TA) | -14.7 🔴 | -17.1 | -2.97 | 1 | 0.0 | 0.00 |
| 15 | RSI Mean Reversion (TA) | -18.8 🔴 | -19.3 | -3.87 | 1 | 0.0 | 0.00 |
| 16 | Fibonacci Retracement (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 17 | Hybrid: Astro Trend + EMA | -7.3 🔴 | -7.5 | -2.00 | 2 | 0.0 | 0.00 |
| 18 | Hybrid: Lunar + SMA | +3.8 🟢 | -19.5 | 0.76 | 2 | 50.0 | 1.47 |
| 19 | Hybrid: Fibonacci + Moon Phase | -6.7 🔴 | -15.1 | -1.30 | 2 | 50.0 | 0.49 |
| 20 | Hybrid: Lunar + EMA | +3.8 🟢 | -19.5 | 0.76 | 2 | 50.0 | 1.47 |
| 21 | Hybrid: Lunar + RSI | -5.5 🔴 | -19.3 | -0.91 | 2 | 50.0 | 0.78 |
| 22 | Hybrid: Transit + EMA | -13.3 🔴 | -15.8 | -2.25 | 2 | 0.0 | 0.00 |
| 23 | Hybrid: Moontrader + EMA | -2.6 🔴 | -19.3 | -0.31 | 2 | 50.0 | 1.00 |
| 24 | Hybrid: Vedic + EMA | -3.7 🔴 | -22.6 | -0.33 | 12 | 50.0 | 0.94 |
| 25 | Hybrid: Vedic + SMA | -4.4 🔴 | -27.6 | -0.33 | 12 | 50.0 | 0.92 |
| 26 | Hybrid: Astro Trend + RSI | -22.4 🔴 | -27.7 | -3.18 | 2 | 0.0 | 0.00 |
| 27 | Combined (vote) | -5.8 🔴 | -20.9 | -0.84 | 6 | 50.0 | 0.80 |

### Hourly (1h) — during the drop

| # | Strategy | Return % | MaxDD % | Sharpe | Trades | Win % | Profit Factor |
|---|----------|--------:|--------:|-------:|--------:|------:|---------------|
| 1 | Lunar Cycle | -15.5 🔴 | -23.2 | -2.40 | 2 | 0.0 | 0.00 |
| 2 | Moon-Phase Momentum | -4.0 🔴 | -16.1 | -0.77 | 2 | 50.0 | 0.39 |
| 3 | Mercury Retrograde Risk | +7.8 🟢 | -9.1 | 1.78 | 1 | 100.0 | inf |
| 4 | Jupiter-Saturn Cycle | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 5 | Transit Aspects | -8.6 🔴 | -15.4 | -1.54 | 2 | 0.0 | 0.00 |
| 6 | Eclipse Reversal | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 7 | Astro-Trend + MA Cross | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 8 | Moontrader Composite Score | -9.8 🔴 | -18.1 | -1.74 | 2 | 0.0 | 0.00 |
| 9 | Bradley Siderograph | +4.0 🟢 | -21.1 | 0.81 | 14 | 42.9 | 1.26 |
| 10 | Gann Planetary Levels | -3.0 🔴 | -9.3 | -0.77 | 3 | 33.3 | 0.56 |
| 11 | Vedic Nakshatra (Intraday) | -13.4 🔴 | -30.2 | -1.52 | 12 | 33.3 | 0.41 |
| 12 | Sun Ingress Season | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 13 | SMA Cross (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 14 | EMA Cross (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 15 | RSI Mean Reversion (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 16 | Fibonacci Retracement (TA) | +0.0  | 0.0 | 0.00 | 0 | 0.0 | 0.00 |
| 17 | Hybrid: Astro Trend + EMA | -0.7 🔴 | -4.6 | -0.24 | 1 | 0.0 | 0.00 |
| 18 | Hybrid: Lunar + SMA | -15.5 🔴 | -23.2 | -2.40 | 2 | 0.0 | 0.00 |
| 19 | Hybrid: Fibonacci + Moon Phase | -4.0 🔴 | -16.1 | -0.77 | 2 | 50.0 | 0.39 |
| 20 | Hybrid: Lunar + EMA | -15.5 🔴 | -23.2 | -2.40 | 2 | 0.0 | 0.00 |
| 21 | Hybrid: Lunar + RSI | -15.5 🔴 | -23.2 | -2.40 | 2 | 0.0 | 0.00 |
| 22 | Hybrid: Transit + EMA | -8.6 🔴 | -15.4 | -1.54 | 2 | 0.0 | 0.00 |
| 23 | Hybrid: Moontrader + EMA | -9.8 🔴 | -18.1 | -1.74 | 2 | 0.0 | 0.00 |
| 24 | Hybrid: Vedic + EMA | -11.5 🔴 | -21.4 | -2.61 | 11 | 36.4 | 0.55 |
| 25 | Hybrid: Vedic + SMA | -9.3 🔴 | -23.0 | -1.60 | 12 | 25.0 | 0.61 |
| 26 | Hybrid: Astro Trend + RSI | -0.7 🔴 | -4.6 | -0.24 | 1 | 0.0 | 0.00 |
| 27 | Combined (vote) | -9.9 🔴 | -13.3 | -1.87 | 5 | 0.0 | 0.00 |

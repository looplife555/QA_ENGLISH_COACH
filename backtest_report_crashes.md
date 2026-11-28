# AstroTrade — Backtest Across All Major BTC/USDT Drop Periods

Each historical drop is modelled as a seeded random walk between the documented peak and trough prices/dates, then the full 26-strategy lineup (plus combined vote and buy & hold) is backtested at 1d / 4h / 1h.

## The Major Drop Periods

| # | Crash | Peak date | Trough date | Peak $ | Trough $ | Drop % | Days |
|---|-------|-----------|-------------|-------:|----------:|-------:|-----:|
| 1 | 2018 Crypto Winter | 2017-12-17 | 2018-12-15 | 19,783 | 3,100 | **-84.3%** | 363 |
| 2 | COVID-19 Black Thursday | 2020-03-01 | 2020-03-13 | 9,000 | 3,850 | **-57.2%** | 12 |
| 3 | May 2021 China Crackdown | 2021-04-14 | 2021-07-20 | 64,800 | 29,300 | **-54.8%** | 97 |
| 4 | 2022 Bear Market | 2021-11-08 | 2022-11-22 | 67,567 | 15,480 | **-77.1%** | 379 |
| 5 | Terra/LUNA Collapse | 2022-05-05 | 2022-05-13 | 40,000 | 26,000 | **-35.0%** | 8 |
| 6 | FTX Collapse | 2022-11-02 | 2022-11-22 | 21,000 | 15,480 | **-26.3%** | 20 |
| 7 | Aug 2024 Yen-Carry Crash | 2024-07-29 | 2024-08-05 | 70,000 | 49,000 | **-30.0%** | 7 |
| 8 | 2025-2026 Bear Market | 2025-10-06 | 2026-11-28 | 124,753 | 59,000 | **-52.7%** | 418 |
| 9 | Recent 2-Month Drop | 2026-09-29 | 2026-11-28 | 82,000 | 59,000 | **-28.0%** | 60 |

## 2018 Crypto Winter (2017-12-17 → 2018-12-15, 19,783 → 3,100, **-84.3%** over 363 days)

Buy & Hold reference: **-84.3%** (max drawdown ~84.3%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -49.8 | -48.6 | -48.4 | -52.2 | -56.5 | -58.0 |
| 2 | Moon-Phase Momentum | -21.7 | -32.1 | -42.4 | -25.2 | -40.2 | -47.3 |
| 3 | Mercury Retrograde Risk | -71.9 | -68.1 | -54.5 | -77.0 | -75.6 | -63.8 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | -44.1 | -54.9 | -58.7 | -52.6 | -58.5 | -60.6 |
| 6 | Eclipse Reversal | -30.6 | -23.0 | -12.9 | -33.3 | -31.3 | -24.5 |
| 7 | Astro-Trend + MA Cross | +0.0 | -15.1 | +0.0 | +0.0 | -17.1 | +0.0 |
| 8 | Moontrader Composite Score | -42.6 | -45.6 | -33.6 | -45.5 | -55.1 | -44.8 |
| 9 | Bradley Siderograph | -54.0 | -63.1 | -40.9 | -60.9 | -68.5 | -55.6 |
| 10 | Gann Planetary Levels | -15.0 | -8.1 | -10.4 | -26.0 | -17.2 | -14.9 |
| 11 | Vedic Nakshatra (Intraday) | -71.5 | -60.3 | -67.6 | -74.2 | -67.5 | -75.4 |
| 12 | Sun Ingress Season | -65.4 | -50.3 | -61.6 | -68.5 | -56.2 | -72.7 |
| 13 | SMA Cross (TA) | +3.6 | -9.5 | -7.0 | -14.0 | -10.8 | -24.5 |
| 14 | EMA Cross (TA) | +1.5 | -57.5 | -52.8 | -17.8 | -58.5 | -54.3 |
| 15 | RSI Mean Reversion (TA) | -75.7 | -65.0 | +7.9 | -79.1 | -65.2 | -16.4 |
| 16 | Fibonacci Retracement (TA) | +14.1 | -36.7 | -18.1 | -3.1 | -36.7 | -18.9 |
| 17 | Hybrid: Astro Trend + EMA | -67.1 | -61.1 | -48.4 | -71.6 | -70.9 | -52.8 |
| 18 | Hybrid: Lunar + SMA | -49.8 | -49.6 | -48.3 | -52.2 | -49.6 | -54.3 |
| 19 | Hybrid: Fibonacci + Moon Phase | -22.5 | -29.4 | -42.7 | -25.2 | -37.9 | -44.9 |
| 20 | Hybrid: Lunar + EMA | -49.8 | -50.6 | -44.6 | -52.2 | -51.0 | -51.1 |
| 21 | Hybrid: Lunar + RSI | -45.9 | -50.5 | -48.3 | -48.1 | -50.5 | -54.3 |
| 22 | Hybrid: Transit + EMA | -49.9 | -42.2 | -52.8 | -53.7 | -47.7 | -55.6 |
| 23 | Hybrid: Moontrader + EMA | -42.6 | -40.1 | -37.1 | -45.5 | -50.5 | -47.6 |
| 24 | Hybrid: Vedic + EMA | -70.1 | -17.8 | -37.7 | -73.0 | -32.2 | -48.8 |
| 25 | Hybrid: Vedic + SMA | -71.5 | -43.9 | -49.5 | -74.2 | -54.1 | -65.7 |
| 26 | Hybrid: Astro Trend + RSI | -62.2 | -61.8 | -68.9 | -67.3 | -71.3 | -74.7 |
| 27 | Panchang Muhurta Gate | -34.2 | -35.7 | -49.2 | -37.9 | -44.8 | -59.7 |
| 28 | Panchang Tithi Phase | -48.6 | -44.1 | -50.4 | -53.2 | -52.7 | -59.6 |
| 29 | Panchang Nakshatra + Yoga | -66.7 | -53.4 | -45.4 | -68.1 | -62.0 | -66.4 |
| 30 | Panchang Karana Trend | -64.8 | -57.9 | -73.7 | -66.7 | -67.2 | -76.2 |
| 31 | Hybrid: Panchang + EMA | -37.9 | -30.6 | -49.6 | -41.3 | -41.5 | -59.0 |
| 27 | **Combined (vote)** | **-47.5** | **-61.0** | **-54.4** | -56.1 | -68.3 | -64.6 |
| — | **Buy & Hold** | **-84.3** | **-84.3** | **-84.3** | 84.3 | 84.3 | 84.3 |

## COVID-19 Black Thursday (2020-03-01 → 2020-03-13, 9,000 → 3,850, **-57.2%** over 12 days)

Buy & Hold reference: **-57.2%** (max drawdown ~57.2%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 2 | Moon-Phase Momentum | +0.0 | -31.6 | -17.8 | +0.0 | -32.8 | -17.8 |
| 3 | Mercury Retrograde Risk | -29.7 | -28.2 | -42.6 | -29.7 | -28.6 | -42.9 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | +0.0 | -21.5 | -9.9 | +0.0 | -21.4 | -12.1 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | +0.0 | -27.1 | -13.6 | +0.0 | -27.0 | -14.6 |
| 9 | Bradley Siderograph | -42.1 | -32.6 | -33.0 | -42.1 | -33.0 | -35.7 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -42.4 | -39.0 | -45.1 | -42.3 | -39.4 | -45.4 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 18 | Hybrid: Lunar + SMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 19 | Hybrid: Fibonacci + Moon Phase | +0.0 | -31.6 | -17.8 | +0.0 | -32.8 | -17.8 |
| 20 | Hybrid: Lunar + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 21 | Hybrid: Lunar + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 22 | Hybrid: Transit + EMA | +0.0 | -21.5 | -9.9 | +0.0 | -21.4 | -12.1 |
| 23 | Hybrid: Moontrader + EMA | +0.0 | -27.1 | -13.6 | +0.0 | -27.0 | -14.6 |
| 24 | Hybrid: Vedic + EMA | -42.4 | -39.0 | -31.6 | -42.3 | -39.4 | -31.9 |
| 25 | Hybrid: Vedic + SMA | -42.4 | -31.9 | -31.7 | -42.3 | -31.9 | -32.1 |
| 26 | Hybrid: Astro Trend + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 27 | Panchang Muhurta Gate | -25.1 | -23.8 | -23.1 | -25.0 | -23.7 | -23.0 |
| 28 | Panchang Tithi Phase | -39.9 | -40.1 | -30.0 | -39.9 | -40.4 | -29.9 |
| 29 | Panchang Nakshatra + Yoga | -38.2 | -26.1 | -35.1 | -38.1 | -26.6 | -35.4 |
| 30 | Panchang Karana Trend | -27.9 | -30.1 | -41.1 | -27.9 | -30.6 | -41.4 |
| 31 | Hybrid: Panchang + EMA | -25.1 | -23.8 | -23.1 | -25.0 | -23.7 | -23.0 |
| 27 | **Combined (vote)** | **-27.4** | **-29.6** | **-34.0** | -27.4 | -29.9 | -34.4 |
| — | **Buy & Hold** | **-57.2** | **-57.2** | **-57.2** | 57.2 | 57.2 | 57.2 |

## May 2021 China Crackdown (2021-04-14 → 2021-07-20, 64,800 → 29,300, **-54.8%** over 97 days)

Buy & Hold reference: **-54.8%** (max drawdown ~54.8%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -14.5 | -37.7 | -22.9 | -20.1 | -37.7 | -30.6 |
| 2 | Moon-Phase Momentum | -16.1 | -7.8 | -5.3 | -18.0 | -14.0 | -22.6 |
| 3 | Mercury Retrograde Risk | +7.3 | -30.0 | -8.1 | -7.3 | -33.4 | -17.1 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | -18.4 | -22.0 | -27.5 | -26.9 | -39.0 | -37.9 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | -9.6 | -19.2 | -11.5 | -17.5 | -21.3 | -19.7 |
| 9 | Bradley Siderograph | -5.5 | -36.3 | -31.6 | -16.3 | -42.5 | -32.1 |
| 10 | Gann Planetary Levels | -21.6 | +0.0 | +0.0 | -33.1 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -20.5 | -29.0 | -35.5 | -23.2 | -40.3 | -46.0 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | -2.1 | +0.0 | +0.0 | -4.3 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +7.4 | +0.0 | +0.0 | -4.2 | +0.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | +0.0 | -44.4 | +0.0 | +0.0 | -44.8 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +3.4 | +0.0 | +0.0 | -0.4 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | -6.5 | -18.7 | -24.6 | -15.5 | -33.2 | -40.8 |
| 18 | Hybrid: Lunar + SMA | -14.5 | -37.8 | -22.9 | -20.1 | -37.8 | -30.6 |
| 19 | Hybrid: Fibonacci + Moon Phase | -14.3 | -7.8 | -5.3 | -14.3 | -14.0 | -22.6 |
| 20 | Hybrid: Lunar + EMA | -14.5 | -19.6 | -22.9 | -20.1 | -19.7 | -30.6 |
| 21 | Hybrid: Lunar + RSI | -14.5 | -37.7 | -22.9 | -20.1 | -37.7 | -30.6 |
| 22 | Hybrid: Transit + EMA | -18.4 | -19.9 | -27.5 | -26.9 | -37.3 | -37.9 |
| 23 | Hybrid: Moontrader + EMA | -9.6 | -17.0 | -11.5 | -17.5 | -19.1 | -19.7 |
| 24 | Hybrid: Vedic + EMA | -20.5 | -28.1 | -4.3 | -23.2 | -38.3 | -11.8 |
| 25 | Hybrid: Vedic + SMA | -20.5 | -32.1 | -8.8 | -23.2 | -40.3 | -18.8 |
| 26 | Hybrid: Astro Trend + RSI | -7.7 | -18.7 | -24.6 | -15.5 | -33.2 | -40.8 |
| 27 | Panchang Muhurta Gate | -4.2 | -4.2 | +3.1 | -9.6 | -23.8 | -15.2 |
| 28 | Panchang Tithi Phase | -21.1 | -14.6 | -24.7 | -26.4 | -24.2 | -40.9 |
| 29 | Panchang Nakshatra + Yoga | -23.0 | -25.8 | -13.3 | -25.5 | -36.8 | -30.6 |
| 30 | Panchang Karana Trend | -0.8 | -24.6 | -20.3 | -16.5 | -36.4 | -36.8 |
| 31 | Hybrid: Panchang + EMA | -7.5 | -4.2 | +3.1 | -11.3 | -23.8 | -15.2 |
| 27 | **Combined (vote)** | **-11.8** | **-15.9** | **-26.7** | -20.9 | -26.8 | -44.9 |
| — | **Buy & Hold** | **-54.8** | **-54.8** | **-54.8** | 54.8 | 54.8 | 54.8 |

## 2022 Bear Market (2021-11-08 → 2022-11-22, 67,567 → 15,480, **-77.1%** over 379 days)

Buy & Hold reference: **-77.1%** (max drawdown ~77.1%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -50.0 | -12.9 | -36.5 | -56.8 | -32.8 | -51.8 |
| 2 | Moon-Phase Momentum | +0.6 | -21.5 | -5.1 | -17.4 | -30.7 | -23.7 |
| 3 | Mercury Retrograde Risk | -60.8 | -33.6 | -30.3 | -67.5 | -49.5 | -62.3 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | -57.3 | -17.2 | -51.3 | -62.2 | -46.9 | -63.4 |
| 6 | Eclipse Reversal | -71.4 | -26.8 | -29.5 | -72.7 | -45.4 | -57.5 |
| 7 | Astro-Trend + MA Cross | +8.2 | +0.0 | -14.5 | -15.8 | +0.0 | -25.5 |
| 8 | Moontrader Composite Score | -31.3 | -2.6 | -12.4 | -39.4 | -32.2 | -42.7 |
| 9 | Bradley Siderograph | -50.5 | -29.7 | -17.4 | -61.1 | -48.9 | -48.6 |
| 10 | Gann Planetary Levels | +0.0 | -55.3 | -60.0 | +0.0 | -70.5 | -74.7 |
| 11 | Vedic Nakshatra (Intraday) | -47.9 | -45.5 | -35.6 | -60.3 | -64.1 | -55.5 |
| 12 | Sun Ingress Season | -67.3 | -19.0 | -35.4 | -67.3 | -39.0 | -57.5 |
| 13 | SMA Cross (TA) | +23.4 | -33.3 | -9.8 | -12.5 | -38.2 | -31.1 |
| 14 | EMA Cross (TA) | +14.3 | -60.1 | -56.0 | -15.3 | -62.9 | -58.2 |
| 15 | RSI Mean Reversion (TA) | -71.6 | -21.6 | -47.7 | -72.7 | -42.2 | -63.5 |
| 16 | Fibonacci Retracement (TA) | +4.2 | -34.2 | -14.0 | -10.1 | -39.9 | -30.6 |
| 17 | Hybrid: Astro Trend + EMA | -24.2 | -27.6 | -50.9 | -45.9 | -43.2 | -62.3 |
| 18 | Hybrid: Lunar + SMA | -47.7 | -11.8 | -36.2 | -54.8 | -31.9 | -51.5 |
| 19 | Hybrid: Fibonacci + Moon Phase | -1.5 | -24.5 | +5.2 | -16.8 | -27.8 | -21.7 |
| 20 | Hybrid: Lunar + EMA | -47.1 | -35.5 | -20.2 | -56.8 | -38.1 | -39.0 |
| 21 | Hybrid: Lunar + RSI | -47.2 | -15.6 | -32.3 | -56.8 | -32.8 | -48.6 |
| 22 | Hybrid: Transit + EMA | -53.6 | -19.7 | -50.4 | -58.9 | -46.0 | -54.9 |
| 23 | Hybrid: Moontrader + EMA | -26.9 | -21.1 | -3.4 | -39.4 | -38.9 | -34.4 |
| 24 | Hybrid: Vedic + EMA | -49.5 | -21.5 | +4.7 | -60.3 | -39.1 | -23.0 |
| 25 | Hybrid: Vedic + SMA | -45.6 | -5.0 | -36.1 | -59.2 | -32.8 | -45.2 |
| 26 | Hybrid: Astro Trend + RSI | -34.9 | -27.6 | -48.5 | -47.6 | -49.7 | -66.2 |
| 27 | Panchang Muhurta Gate | -23.5 | -26.5 | -15.2 | -36.0 | -52.0 | -37.4 |
| 28 | Panchang Tithi Phase | -35.2 | -9.8 | -13.3 | -45.8 | -36.3 | -41.4 |
| 29 | Panchang Nakshatra + Yoga | -13.7 | -33.9 | -38.0 | -40.9 | -57.0 | -54.9 |
| 30 | Panchang Karana Trend | -58.8 | -29.7 | -11.4 | -64.5 | -56.1 | -56.7 |
| 31 | Hybrid: Panchang + EMA | -26.4 | -23.9 | -10.1 | -36.0 | -50.3 | -33.1 |
| 27 | **Combined (vote)** | **-40.0** | **-10.8** | **+5.3** | -46.1 | -35.7 | -35.4 |
| — | **Buy & Hold** | **-77.1** | **-77.1** | **-77.1** | 77.1 | 77.1 | 77.1 |

## Terra/LUNA Collapse (2022-05-05 → 2022-05-13, 40,000 → 26,000, **-35.0%** over 8 days)

Buy & Hold reference: **-35.0%** (max drawdown ~35.0%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 2 | Moon-Phase Momentum | -31.4 | -31.2 | -19.5 | -31.4 | -31.8 | -19.6 |
| 3 | Mercury Retrograde Risk | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | -31.5 | +0.0 | +0.0 | -31.4 | +0.0 | +0.0 |
| 9 | Bradley Siderograph | +0.0 | -15.9 | -3.4 | +0.0 | -15.8 | -7.6 |
| 10 | Gann Planetary Levels | -31.5 | +0.0 | +0.0 | -31.4 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -28.8 | -33.2 | -22.5 | -28.8 | -33.2 | -23.8 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 18 | Hybrid: Lunar + SMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 19 | Hybrid: Fibonacci + Moon Phase | -31.4 | -31.2 | -19.5 | -31.4 | -31.8 | -19.6 |
| 20 | Hybrid: Lunar + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 21 | Hybrid: Lunar + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 22 | Hybrid: Transit + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 23 | Hybrid: Moontrader + EMA | -31.5 | +0.0 | +0.0 | -31.4 | +0.0 | +0.0 |
| 24 | Hybrid: Vedic + EMA | -28.8 | -16.0 | -5.3 | -28.8 | -16.0 | -7.6 |
| 25 | Hybrid: Vedic + SMA | -28.8 | -33.2 | -5.7 | -28.8 | -33.2 | -7.3 |
| 26 | Hybrid: Astro Trend + RSI | -27.0 | +0.0 | +0.0 | -27.0 | +0.0 | +0.0 |
| 27 | Panchang Muhurta Gate | -0.1 | -3.0 | -4.9 | -0.1 | -3.0 | -6.1 |
| 28 | Panchang Tithi Phase | -31.5 | -33.2 | -23.5 | -31.4 | -33.2 | -23.8 |
| 29 | Panchang Nakshatra + Yoga | -12.9 | -16.2 | -7.5 | -12.9 | -16.2 | -9.2 |
| 30 | Panchang Karana Trend | -18.6 | -19.4 | -8.5 | -18.6 | -20.1 | -12.2 |
| 31 | Hybrid: Panchang + EMA | -0.1 | -3.0 | -4.9 | -0.1 | -3.0 | -6.1 |
| 27 | **Combined (vote)** | **-31.5** | **-33.2** | **-23.5** | -31.4 | -33.2 | -23.8 |
| — | **Buy & Hold** | **-35.0** | **-35.0** | **-35.0** | 35.0 | 35.0 | 35.0 |

## FTX Collapse (2022-11-02 → 2022-11-22, 21,000 → 15,480, **-26.3%** over 20 days)

Buy & Hold reference: **-26.3%** (max drawdown ~26.3%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 2 | Moon-Phase Momentum | -2.5 | -1.6 | +2.3 | -2.4 | -6.3 | -4.2 |
| 3 | Mercury Retrograde Risk | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | -22.0 | +1.0 | -16.5 | -22.0 | -11.5 | -27.2 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 9 | Bradley Siderograph | -11.3 | +5.4 | -21.0 | -15.2 | -4.9 | -22.1 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | -2.2 | +0.0 | +0.0 | -13.3 |
| 11 | Vedic Nakshatra (Intraday) | -7.2 | +9.9 | -25.1 | -9.8 | -6.7 | -26.7 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | -8.0 | +0.0 | +0.0 | -9.8 | +0.0 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 18 | Hybrid: Lunar + SMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 19 | Hybrid: Fibonacci + Moon Phase | -2.5 | -1.6 | +2.3 | -2.4 | -6.3 | -4.2 |
| 20 | Hybrid: Lunar + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 21 | Hybrid: Lunar + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 22 | Hybrid: Transit + EMA | -22.0 | +1.0 | -16.5 | -22.0 | -11.5 | -27.2 |
| 23 | Hybrid: Moontrader + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 24 | Hybrid: Vedic + EMA | -7.2 | +4.2 | -13.4 | -9.8 | -3.6 | -16.1 |
| 25 | Hybrid: Vedic + SMA | -7.2 | +9.9 | -16.9 | -9.8 | -6.7 | -18.5 |
| 26 | Hybrid: Astro Trend + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 27 | Panchang Muhurta Gate | -3.3 | +4.9 | -6.3 | -3.9 | -4.2 | -7.5 |
| 28 | Panchang Tithi Phase | -8.4 | -7.4 | +11.4 | -8.3 | -10.7 | -4.2 |
| 29 | Panchang Nakshatra + Yoga | -7.9 | -0.9 | -17.8 | -8.6 | -7.9 | -20.8 |
| 30 | Panchang Karana Trend | -8.9 | +6.6 | -8.8 | -9.5 | -9.9 | -18.4 |
| 31 | Hybrid: Panchang + EMA | -3.3 | +4.9 | -6.3 | -3.9 | -4.2 | -7.5 |
| 27 | **Combined (vote)** | **-20.2** | **+1.5** | **-9.9** | -20.2 | -11.5 | -21.4 |
| — | **Buy & Hold** | **-26.3** | **-26.3** | **-26.3** | 26.3 | 26.3 | 26.3 |

## Aug 2024 Yen-Carry Crash (2024-07-29 → 2024-08-05, 70,000 → 49,000, **-30.0%** over 7 days)

Buy & Hold reference: **-30.0%** (max drawdown ~30.0%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -2.1 | -9.7 | -10.4 | -2.1 | -9.7 | -10.4 |
| 2 | Moon-Phase Momentum | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 3 | Mercury Retrograde Risk | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 4 | Jupiter-Saturn Cycle | -24.7 | +0.0 | +0.0 | -24.6 | +0.0 | +0.0 |
| 5 | Transit Aspects | +0.0 | -14.8 | -2.1 | +0.0 | -14.7 | -6.9 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | -2.1 | -9.7 | -10.4 | -2.1 | -9.7 | -10.4 |
| 9 | Bradley Siderograph | -2.0 | -10.8 | -11.2 | -2.0 | -11.8 | -11.8 |
| 10 | Gann Planetary Levels | -24.7 | +0.0 | +0.0 | -24.6 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -12.5 | -18.8 | -9.3 | -12.5 | -19.1 | -11.7 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 18 | Hybrid: Lunar + SMA | -2.1 | +0.0 | +0.0 | -2.1 | +0.0 | +0.0 |
| 19 | Hybrid: Fibonacci + Moon Phase | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 20 | Hybrid: Lunar + EMA | -2.1 | +0.0 | +0.0 | -2.1 | +0.0 | +0.0 |
| 21 | Hybrid: Lunar + RSI | -2.1 | +0.0 | +0.0 | -2.1 | +0.0 | +0.0 |
| 22 | Hybrid: Transit + EMA | +0.0 | -14.8 | -2.1 | +0.0 | -14.7 | -6.9 |
| 23 | Hybrid: Moontrader + EMA | -2.1 | -9.7 | -10.4 | -2.1 | -9.7 | -10.4 |
| 24 | Hybrid: Vedic + EMA | -12.5 | -18.8 | -6.7 | -12.5 | -19.1 | -9.2 |
| 25 | Hybrid: Vedic + SMA | -12.5 | -18.8 | -6.9 | -12.5 | -19.1 | -9.3 |
| 26 | Hybrid: Astro Trend + RSI | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 27 | Panchang Muhurta Gate | -4.5 | -9.8 | -8.5 | -4.5 | -10.0 | -8.7 |
| 28 | Panchang Tithi Phase | -2.1 | -9.7 | -10.4 | -2.1 | -9.7 | -10.4 |
| 29 | Panchang Nakshatra + Yoga | -11.4 | -15.4 | -13.0 | -11.4 | -16.4 | -13.7 |
| 30 | Panchang Karana Trend | -15.8 | -22.3 | -10.9 | -15.8 | -22.3 | -15.4 |
| 31 | Hybrid: Panchang + EMA | -4.5 | -9.8 | -8.5 | -4.5 | -10.0 | -8.7 |
| 27 | **Combined (vote)** | **-16.4** | **-22.9** | **-18.0** | -16.3 | -22.8 | -18.2 |
| — | **Buy & Hold** | **-30.0** | **-30.0** | **-30.0** | 30.0 | 30.0 | 30.0 |

## 2025-2026 Bear Market (2025-10-06 → 2026-11-28, 124,753 → 59,000, **-52.7%** over 418 days)

Buy & Hold reference: **-52.7%** (max drawdown ~52.7%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -25.6 | -18.0 | +41.1 | -52.0 | -49.3 | -44.9 |
| 2 | Moon-Phase Momentum | -31.7 | +22.8 | +25.8 | -44.9 | -19.6 | -17.8 |
| 3 | Mercury Retrograde Risk | +0.1 | -14.8 | -7.6 | -51.4 | -43.4 | -60.3 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | +2.0 | +14.8 | -23.9 | -41.7 | -34.7 | -35.1 |
| 6 | Eclipse Reversal | -50.2 | -13.5 | +37.9 | -57.5 | -30.4 | -45.5 |
| 7 | Astro-Trend + MA Cross | +36.2 | -10.8 | +0.0 | -17.4 | -17.3 | +0.0 |
| 8 | Moontrader Composite Score | -0.9 | +14.0 | -0.2 | -35.2 | -25.7 | -41.3 |
| 9 | Bradley Siderograph | -22.6 | -37.0 | +92.9 | -45.9 | -48.6 | -27.8 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -31.6 | -2.6 | +41.9 | -49.2 | -39.7 | -53.5 |
| 12 | Sun Ingress Season | -53.4 | -5.7 | -12.7 | -54.0 | -30.4 | -45.5 |
| 13 | SMA Cross (TA) | +4.8 | -17.1 | +3.1 | -11.4 | -33.1 | -39.8 |
| 14 | EMA Cross (TA) | +18.8 | -45.8 | -5.0 | -20.4 | -55.4 | -44.5 |
| 15 | RSI Mean Reversion (TA) | -48.7 | +19.3 | +9.8 | -57.7 | -24.0 | -43.6 |
| 16 | Fibonacci Retracement (TA) | -14.7 | -22.6 | -2.7 | -20.3 | -28.6 | -30.8 |
| 17 | Hybrid: Astro Trend + EMA | +2.4 | +16.2 | -0.7 | -33.9 | -29.1 | -53.4 |
| 18 | Hybrid: Lunar + SMA | -26.2 | -7.8 | +41.2 | -52.4 | -49.3 | -43.6 |
| 19 | Hybrid: Fibonacci + Moon Phase | -32.3 | +19.3 | +22.9 | -42.2 | -19.6 | -18.9 |
| 20 | Hybrid: Lunar + EMA | -1.2 | -19.2 | +43.1 | -31.8 | -49.1 | -28.2 |
| 21 | Hybrid: Lunar + RSI | -25.6 | -21.4 | +39.6 | -52.0 | -48.6 | -41.4 |
| 22 | Hybrid: Transit + EMA | -6.1 | +1.7 | -17.2 | -39.1 | -30.6 | -33.5 |
| 23 | Hybrid: Moontrader + EMA | -7.1 | +19.3 | +11.2 | -27.8 | -26.7 | -33.3 |
| 24 | Hybrid: Vedic + EMA | -28.1 | -22.2 | +48.7 | -45.2 | -44.6 | -27.0 |
| 25 | Hybrid: Vedic + SMA | -32.2 | +27.2 | +34.6 | -49.6 | -31.6 | -32.4 |
| 26 | Hybrid: Astro Trend + RSI | -19.4 | -4.9 | +8.4 | -51.4 | -36.5 | -53.0 |
| 27 | Panchang Muhurta Gate | -2.5 | -0.1 | +57.2 | -27.9 | -24.3 | -19.6 |
| 28 | Panchang Tithi Phase | -19.2 | -8.2 | +40.2 | -47.6 | -50.0 | -46.5 |
| 29 | Panchang Nakshatra + Yoga | -33.6 | -20.3 | -6.5 | -44.6 | -41.4 | -41.2 |
| 30 | Panchang Karana Trend | -15.4 | -11.3 | +82.1 | -49.3 | -38.3 | -37.8 |
| 31 | Hybrid: Panchang + EMA | -4.8 | -0.3 | +45.5 | -27.9 | -22.9 | -19.6 |
| 27 | **Combined (vote)** | **-15.7** | **-30.4** | **+25.0** | -39.8 | -54.6 | -37.6 |
| — | **Buy & Hold** | **-52.7** | **-52.7** | **-52.7** | 52.7 | 52.7 | 52.7 |

## Recent 2-Month Drop (2026-09-29 → 2026-11-28, 82,000 → 59,000, **-28.0%** over 60 days)

Buy & Hold reference: **-28.0%** (max drawdown ~28.0%).

| # | Strategy | 1d % | 4h % | 1h % | 1d MaxDD | 4h MaxDD | 1h MaxDD |
|---|----------|-----:|-----:|-----:|---------:|---------:|---------:|
| 1 | Lunar Cycle | -1.0 | +2.1 | -16.1 | -10.6 | -22.4 | -26.5 |
| 2 | Moon-Phase Momentum | -7.3 | -3.7 | +1.8 | -10.6 | -13.1 | -13.0 |
| 3 | Mercury Retrograde Risk | -0.1 | -13.2 | +3.4 | -4.3 | -15.4 | -9.1 |
| 4 | Jupiter-Saturn Cycle | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 5 | Transit Aspects | -8.2 | -15.6 | -6.5 | -13.4 | -21.2 | -12.8 |
| 6 | Eclipse Reversal | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 7 | Astro-Trend + MA Cross | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 8 | Moontrader Composite Score | +1.8 | -1.9 | -5.1 | -8.1 | -19.9 | -16.9 |
| 9 | Bradley Siderograph | -10.1 | -11.9 | +18.5 | -16.9 | -23.2 | -12.8 |
| 10 | Gann Planetary Levels | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 11 | Vedic Nakshatra (Intraday) | -8.8 | -9.4 | +5.0 | -12.4 | -29.4 | -15.7 |
| 12 | Sun Ingress Season | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 13 | SMA Cross (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 14 | EMA Cross (TA) | +0.0 | -14.6 | +0.0 | +0.0 | -17.0 | +0.0 |
| 15 | RSI Mean Reversion (TA) | -4.7 | -18.6 | +0.0 | -8.7 | -20.9 | +0.0 |
| 16 | Fibonacci Retracement (TA) | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 | +0.0 |
| 17 | Hybrid: Astro Trend + EMA | -13.0 | -14.8 | -1.6 | -14.9 | -17.0 | -4.8 |
| 18 | Hybrid: Lunar + SMA | -1.0 | +2.1 | -16.1 | -10.6 | -22.4 | -26.5 |
| 19 | Hybrid: Fibonacci + Moon Phase | -7.3 | -3.7 | +1.8 | -10.6 | -13.1 | -13.0 |
| 20 | Hybrid: Lunar + EMA | -2.7 | +2.1 | -16.1 | -12.1 | -22.4 | -26.5 |
| 21 | Hybrid: Lunar + RSI | -1.0 | -3.1 | -16.1 | -10.6 | -19.2 | -26.5 |
| 22 | Hybrid: Transit + EMA | +0.3 | -15.6 | -6.5 | -2.4 | -21.2 | -12.8 |
| 23 | Hybrid: Moontrader + EMA | +1.8 | -1.9 | -5.1 | -8.1 | -19.9 | -16.9 |
| 24 | Hybrid: Vedic + EMA | -8.8 | -10.3 | +4.5 | -12.4 | -24.7 | -10.4 |
| 25 | Hybrid: Vedic + SMA | -8.7 | -9.3 | -0.0 | -12.4 | -29.4 | -10.8 |
| 26 | Hybrid: Astro Trend + RSI | -0.7 | -27.1 | -1.6 | -2.4 | -35.0 | -4.8 |
| 27 | Panchang Muhurta Gate | -13.8 | +24.7 | -1.3 | -14.8 | -6.3 | -13.7 |
| 28 | Panchang Tithi Phase | +0.9 | +0.1 | -20.4 | -10.6 | -22.4 | -27.8 |
| 29 | Panchang Nakshatra + Yoga | -16.2 | +2.2 | -6.8 | -20.9 | -16.4 | -22.5 |
| 30 | Panchang Karana Trend | -0.4 | +8.4 | -31.1 | -8.6 | -18.9 | -34.9 |
| 31 | Hybrid: Panchang + EMA | -13.8 | +24.7 | -1.3 | -14.8 | -6.3 | -13.7 |
| 27 | **Combined (vote)** | **-15.6** | **+3.8** | **-11.2** | -20.2 | -20.3 | -31.9 |
| — | **Buy & Hold** | **-28.0** | **-28.0** | **-28.0** | 28.0 | 28.0 | 28.0 |

---

## Cross-Crash Resilience Summary (return across all 9 crashes)

Average and best/worst return across the 9 drop periods at each timeframe. Strategies that stay positive or lose the least during declines are highlighted.

| # | Strategy | Avg 1d % | Avg 4h % | Avg 1h % | Positive in (1d/4h/1h) crashes |
|---|----------|---------:|---------:|---------:|-------------------------------:|
| 1 | Astro-Trend + MA Cross | +4.9 | -2.9 | -1.6 | 2/0/0 |
| 2 | Jupiter-Saturn Cycle | -2.7 | +0.0 | +0.0 | 0/0/0 |
| 3 | SMA Cross (TA) | +3.3 | -6.7 | -1.5 | 3/0/1 |
| 4 | Fibonacci Retracement (TA) | +0.8 | -10.4 | -3.9 | 3/0/0 |
| 5 | Eclipse Reversal | -16.9 | -7.0 | -0.5 | 0/0/1 |
| 6 | Gann Planetary Levels | -10.3 | -7.0 | -8.1 | 0/0/0 |
| 7 | Panchang Muhurta Gate | -12.3 | -8.2 | -5.3 | 0/2/2 |
| 8 | Hybrid: Panchang + EMA | -13.7 | -7.3 | -6.1 | 0/2/2 |
| 9 | EMA Cross (TA) | +4.7 | -19.8 | -12.6 | 4/0/0 |
| 10 | Hybrid: Fibonacci + Moon Phase | -12.4 | -12.3 | -5.9 | 0/1/4 |
| 11 | Moon-Phase Momentum | -12.2 | -11.9 | -6.7 | 1/1/3 |
| 12 | Hybrid: Moontrader + EMA | -13.1 | -10.8 | -7.8 | 1/1/1 |
| 13 | Moontrader Composite Score | -12.9 | -10.2 | -9.6 | 1/1/0 |
| 14 | Hybrid: Lunar + EMA | -13.0 | -13.6 | -6.7 | 0/1/1 |
| 15 | Hybrid: Lunar + SMA | -15.7 | -11.7 | -9.1 | 0/1/1 |
| 16 | Hybrid: Astro Trend + EMA | -12.0 | -11.8 | -14.0 | 1/1/0 |
| 17 | Hybrid: Lunar + RSI | -15.1 | -14.2 | -8.9 | 0/0/1 |
| 18 | Lunar Cycle | -15.9 | -13.9 | -10.4 | 0/1/1 |
| 19 | RSI Mean Reversion (TA) | -23.2 | -14.5 | -3.3 | 0/1/2 |
| 20 | Sun Ingress Season | -20.7 | -8.3 | -12.2 | 0/0/0 |
| 21 | Hybrid: Astro Trend + RSI | -16.9 | -15.6 | -15.0 | 0/0/1 |
| 22 | Hybrid: Transit + EMA | -16.6 | -14.6 | -20.3 | 1/2/0 |
| 23 | Transit Aspects | -16.4 | -14.5 | -21.8 | 1/2/0 |
| 24 | Bradley Siderograph | -22.0 | -25.8 | -5.2 | 0/1/2 |
| 25 | Hybrid: Vedic + EMA | -29.8 | -18.8 | -4.6 | 0/1/3 |
| 26 | Mercury Retrograde Risk | -17.2 | -20.9 | -15.5 | 2/0/1 |
| 27 | Panchang Tithi Phase | -22.8 | -18.6 | -13.5 | 1/1/2 |
| 28 | Panchang Karana Trend | -23.5 | -20.0 | -13.7 | 0/2/1 |
| 29 | Hybrid: Vedic + SMA | -29.9 | -15.2 | -13.4 | 0/2/1 |
| 30 | Panchang Nakshatra + Yoga | -24.8 | -21.1 | -20.4 | 0/1/0 |
| 31 | Vedic Nakshatra (Intraday) | -30.1 | -25.3 | -21.5 | 0/1/2 |

**Reading the table:** positive average = the strategy is net profitable across the declines; higher 'Positive in' counts = more crashes where it stayed green.

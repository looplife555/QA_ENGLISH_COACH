# GEX, order flow around key levels, and options whale alerts

Real-time gamma exposure (three modes), order flow clustered around the
resulting key levels, and large options-trade alerts printed on the chart —
**free sources only, no API keys, no paid tiers**.

- Engine: `astro_trade/gex_flow.py` · API: `/api/gex*` · UI: **Ω GEX** tab
  + gold whale diamonds on the Live Feed chart
- Tests: `tests/test_gex_flow.py` (26 tests) · JSDOM smoke covers the tab

## Sources (all free)

| Data | Source | Notes |
|---|---|---|
| Option chain (mark IV, OI, volume, mark price) | **Deribit public REST** `get_book_summary_by_currency` | No key; paced ≥2 s between calls, cached 45 s |
| Recent option trades (whale alerts) | **Deribit public REST** `get_last_trades_by_currency` | No key; paced ≥2 s, cached 4 s |
| Spot trade flow around levels | **Binance public data-api** (`orderflow.fetch_binance_snapshot`, aggTrades + book) | No key; paced ≥5 s, cached 12 s |

Supported symbols: `BTC`, `ETH`, `SOL` (whatever Deribit lists options for
among these three). Every payload carries `source: deribit | binance | mock`.

## The three GEX modes

All three produce the same shape: per-strike signed exposure, net GEX, the
**flip** (strike where cumulative exposure changes sign), the **call wall**
(largest positive strike) and the **put wall** (largest negative strike).

| Mode | Weight | Expiries | Use |
|---|---|---|---|
| **`0dte`** | open interest | expiries within the next **24 h** | where dealers hedge *today* — the hot zone |
| **`synthetic`** | recent **trade volume** | all | positioning inferred from live flow instead of stored OI; fresh without waiting for OI updates |
| **`static`** | open interest | all | levels **frozen at the first fetch of each UTC day** — a stable reference that doesn't jitter intraday |

### Formula

Black–Scholes gamma per BTC (calls and puts share Γ):

```
Γ = φ(d1) / (S · σ · √T)            [1/$]
```

Signed strike exposure **per 1 % spot move** (what the ladder plots):

```
gex = ± weight × Γ × S² × 0.01       [$ per 1% move;  calls +, puts −]
```

- `weight` = OI (`0dte`, `static`) or volume (`synthetic`), in BTC —
  Deribit option amounts are denominated in BTC, so no contract multiplier.
- `T` is floored at **1 hour** so 0DTE gamma stays finite at expiry.
- `σ` = mark IV (per-instrument; smile-nearest IV when an instrument lacks
  one, last-resort default 60 %).
- Instrument names only carry a date (`BTC-27DEC26-100000-C`); Deribit daily
  options settle at **08:00 UTC**, so expiry is interpreted as 08:00 UTC on
  that date. Unparsable names are skipped, never guessed.

## Order flow around key levels

`/api/gex/flow` takes the current mode's key levels (walls, flip, largest
|GEX|, capped at 8) and buckets the latest ~1000 Binance aggregate trades
inside a band around each level (±0.10 % / 0.15 % / 0.25 % of the strike,
selectable in the UI). Per level: buy/sell quantity and notional, **delta**,
trade count and buy/sell imbalance. This answers "what are buyers and
sellers actually doing at the wall / flip?"

## Options whale alerts (the headline feature)

- Source: Deribit recent option trades, filtered by **underlying notional**
  = `amount (BTC) × index price` ≥ `ASTRO_GEX_WHALE_USD`
  (default **$250,000**, env-configurable).
- Endpoint `/api/gex/whales` is **stateless**: it returns every threshold
  trade in the current window; the browser dedupes by `trade_id`.
- UI: the alert table on the GEX tab, **and gold diamonds drawn directly on
  the Live Feed chart** (marker size grows with notional, label `$1.2M`).
  Polling runs while the GEX tab is open or a live session is running
  (every 5 s), and stops when neither is visible.

Each alert carries: time, side (buy/sell of the option), notional, premium
paid, strike, call/put, expiry, IV and the spot at the print.

## API

| Endpoint | Params | Returns |
|---|---|---|
| `GET /api/gex/status` | — | provider state, mock flag, whale threshold, source list |
| `GET /api/gex` | `symbol` (BTC/ETH/SOL), `mode` (0dte/synthetic/static) | full ladder payload (levels, net, flip, walls, expiries) |
| `GET /api/gex/flow` | `symbol`, `mode`, `band_pct` (0.01–5) | key levels + per-level flow buckets |
| `GET /api/gex/whales` | `currency`, `limit` (≤100) | threshold option trades, newest first |

Errors are honest (`502` upstream unavailable, `400` bad input) and never
leak request URLs or upstream bodies.

## Mock mode

`ASTRO_GEX_MOCK=1` serves a deterministic seeded chain/trades/flow so the
dashboard, tests and the JSDOM smoke work without network egress (this
sandbox cannot reach Deribit/Binance). Mock payloads are labelled
`source: "mock"` and the status line prints `MOCK (ASTRO_GEX_MOCK)` — live
data is never silently replaced by mock data.

## Limitations (read before trading)

- Gamma exposure describes **where dealer hedging flow may concentrate**,
  not a forecast. Positive gamma can pin prices; negative gamma can
  accelerate them — both are tendencies, not certainties.
- OI/volume are exchange-reported aggregates; positioning assumptions
  (long/short, dealer vs. client) are not observable from free data.
- Whale alerts are prints, not intent: a large option trade can be a hedge,
  a roll, or an unwind.
- Flow buckets come from Binance spot only (other venues diverge slightly).
- Fees, slippage and latency are not modeled anywhere in this feature.
- Pacing/caching keep us inside free-tier limits; if Deribit rate-limits,
  the panel degrades to an honest error, never to stale numbers labelled
  live.
- Not financial advice.

## Tests

`tests/test_gex_flow.py` — instrument-name parsing, gamma sanity, the three
mode filters and weights, wall/flip/cumulative math, whale threshold and
fields, flow banding/delta/imbalance, mock determinism + static-day
freeze, and all four endpoints (400s included). Full suite: 149 tests.

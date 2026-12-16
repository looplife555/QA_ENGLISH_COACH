# MarketTrace (markettrace.ai) — feature catalog and API notes

Verified by reading the public site on 2026-12-04 (home, `/pro`,
`/perpetuals/footprint`, `/agents`, `/terms`, `/privacy`) plus the
project's GitHub front door
([MarketTrace/markettrace-agent-feed](https://github.com/MarketTrace/markettrace-agent-feed)).
Page content can change; re-check before relying on details.

## What it is

MarketTrace is a read-only microstructure analytics site for **crypto
perpetual futures**: the book, the tape and the pressure under them,
read from **Binance, Bybit, OKX and Hyperliquid** and shown on one
screen. Explicitly "no predictions, no signals" — descriptive data only.
Nine perpetuals: **BTC, ETH, SOL, BNB, XRP, DOGE, HYPE, ZEC, ENA**.
Liquidations come from Binance, Bybit and OKX only (Hyperliquid has no
liquidation feed).

## Licensing — what "open source" actually means

This matters before reusing anything:

| Piece | License / status |
| --- | --- |
| MCP front-door repo (stdio bridge, `tools.json` contract, configs) | **MIT** on GitHub |
| Hosted MCP endpoint (`api.markettrace.ai/mcp`) | Free to use, but **not open source** — requires OAuth sign-in, per-account rate limits |
| Website, charts, data pipeline (4-venue ingest, archives, normalization) | **Not open source** (their README says so explicitly) |
| Site images/diagrams | Copyrighted; no republication |

Terms of Service (relevant parts): presenting MarketTrace data **as your
own feed is not allowed**, bulk redistribution needs written consent,
circumventing sign-in or rate limits is not allowed, and automated
reading of the website is "fine in moderation" — but **programs and
agents are directed to the MCP server**, which is the path this project
uses. Every result this app shows is labelled with the MarketTrace
source.

## Feature catalog (site)

### Free, no sign-up (live views)

1. **Footprint chart** — bid × ask volume at every price inside every
   1-minute candle, four venues consolidated; live, ~30 days of
   scrollback and replay (14 days for ZEC/ENA). Markers/layers: POC tag,
   last-price line, cumulative-delta (CVD) line, per-candle delta bar,
   delta-flip tag, ≥3:1 diagonal imbalance outlines (single and stacked),
   column totals, absorbed-wall / pulled-wall markers, POC/absorption/
   exhaustion/imbalance filters. Row size auto-scales (e.g. $1 ≈ 0.002%
   of price). AI "Explain" commentary panel (AI-generated, labelled).
2. **Volume profile** — volume by price with POC, value area (70%) and
   thin spots; visible-range and session views.
3. **Order book heatmap** — resting orders through time, all four
   exchanges in one book; **free: live last 15 minutes** (Pro: 1 h–30 d,
   by exchange).
4. **Order book depth** — combined live book with cost-to-fill for your
   size.
5. **Positioning radar** — who is pushing and whether positions are
   opening/closing, per coin, against its own last two weeks; last hour
   live plus 4 h / 24 h states (Pro: replay, by exchange).
6. **Liquidation heatmap** — expected liquidation levels above/below
   price (model `liqmap_model_v2`, 5x–125x leverage spread over
   Binance/Bybit/OKX open interest); **free: last 24 h** (Pro: 7 d, 30 d,
   per-leverage, long/short in separate colours, CSV).
7. **Liquidations tape & cascade pages** — every forced order on
   Binance/Bybit/OKX as it prints, long vs short, USD-sized; cascade
   anatomy pages (free: open demo; Pro: every cascade).
8. **Funding rates** — each perp's funding ranked against up to **two
   years** of its own history, with same-sign streaks, distribution,
   outcomes and term structure.
9. **Market profile (TPO)** — free: yesterday; Pro: any day, today
   live, up to 30 days together, CSV.
10. **Canvas** — arrange any modules/perps side by side; layout travels
    in the link.
11. **Guides/blog, glossary, compare** (vs CoinGlass, Exocharts,
    Coinalyze, Hyblock, ATAS) and plain-language "learn to read it"
    pages.

### Pro ($4.99/mo, $12/3 mo, billed by Creem) — longer windows, not new assets

7/30-day liquidation heatmap (+ per leverage, long/short colours, CSV);
order-book heatmap 1 h–30 d by exchange with CSV; funding history 7/30 d
by exchange with CSV; TPO any day + live today + 30 days with CSV;
positioning 4 h/24 h, 14-day replay, all four corners, by exchange,
7-day liquidations; footprint with two exchanges side by side and area
measure; MCP liquidation history + 7 d/30 d map + full state archive +
**10× rate limits**; AI chat (50 messages/month); no ads.

### Roadmap shown on the site (plans, no dates)

Footprint filter by trade size (Pro); Pro requests/changelog; Canvas
replay across modules; 90-day liquidation heatmap; settings sync;
"Prism" market-event annotations (Pro).

## Programmatic API — the MCP endpoint

The only documented programmatic interface:

| Field | Value |
| --- | --- |
| URL | `https://api.markettrace.ai/mcp` |
| Transport | Streamable HTTP (JSON-RPC `POST`; answers JSON or one SSE `data:` frame) |
| Registry | `ai.markettrace/agent-feed` (MCP registry) |
| Version seen | v1.14.1 (2026-11-26); contract snapshot in GitHub repo was v1.11.0 |
| Auth | OAuth via **email magic link** (Stytch). No API keys. Unauthenticated → HTTP 401 with `WWW-Authenticate` |
| Access | Read-only; every tool `readOnlyHint` |
| Price | Free tier; some history/map tools need Pro |

**Rate limits (per account), as documented on `/agents`:** normal tools
burst 60 then 1 call / 2 s (~30/min); the five heavier tools
(`get_ohlcv`, `get_state_history`, `get_big_trades`,
`get_stacked_imbalances`, `get_liquidations_history`) burst 20 then 1 /
6 s (~10/min); all requests together burst 200 then 10/s. Throttled
calls return a readable tool error; past the budget HTTP 429 with
`Retry-After`. Pro multiplies limits ×10.

### The 15 tools (14 data + help), all `symbol`-first

| Tool | Inputs (essentials) | Returns (essentials) |
| --- | --- | --- |
| `get_market_state` | symbol | Price + 1h/4h/24h change, ATR1h, RV24h; funding rate/percentile/streak; OI USD + 1h change + rel-to-median; 24h volume; 30-min CVD + taker-buy ratio; book imbalance ±1 + depth at 10/25/50 bps; last-hour liquidations; basis; per-venue split, next funding times, plain-text drivers |
| `get_funding_percentile` | symbol | `rate_bps` (8h-normalized), percentile 0–100, `streak_h`, coverage (≤730 d) |
| `get_open_interest` | symbol, optional `from`/`to`/`max_points`/`by_venue` | OI USD, 1h change, rel to 1d/1w/1m medians, per venue; with `from`: time series from the 15-min archive (31 d free, all with Pro) |
| `get_liquidations_recent` | symbol, `window_s` (≤86400, default 3600) | Total/long/short USD, `long_ratio`, event count — **estimates** (base qty × venue reference price; Bybit/OKX publish bankruptcy price) |
| `get_liquidation_map` | symbol, `window` 24h/7d/30d | Expected vs realized levels within ±10% of price, largest clusters per side — **7d/30d need Pro**; model estimate, not a forecast |
| `get_liquidations_history` | symbol, `from`/`to` (≤31 d), `bucket` 5m…1d | Long/short USD + counts per bucket — **Pro**; archive starts Sept 2026, keeps 365 d |
| `get_ohlcv` | symbol, `interval` 5m/15m/1h/4h/1d, `limit` ≤200 | t, OHLC, volume, **delta** per candle, `partial` flag; 31-day tape (14 d ZEC/ENA) |
| `get_cvd` | symbol, `interval`, `limit` or `from` | Per-candle delta + running CVD, base and approx USD, taker-buy ratio, current rolling CVD |
| `get_conditional_outcomes` | symbol, condition fields (funding percentile band/sign/streak or archived feature), `horizons` 1–168 h | n_matches, n_effective (overlap-collapsed), median/p10/p90 forward returns, share-up, median drawdown; `history_silent` when <12 effective matches |
| `get_state_history` | symbol, `fields` (≤16 dotted paths), `from`/`to`, `max_points` ≤1000 | Time series from the 15-min archive (started 2026-07-03); **free: last 31 days** |
| `get_volume_profile` | symbol, `days` 1–30 (default 7) | Per UTC day: POC, VAH, VAL (70% value area), VA width, volume, taker-buy ratio; composite; naked POCs |
| `get_big_trades` | symbol, `from`/`to` (≤12 h per call, ≤31 d old), `min_usd` ≥50 000, `limit` ≤150 | Swept market orders aggregated by venue+side+timestamp; per-side totals + biggest prints |
| `get_footprint_events` | symbol, `from`/`to`, `kinds`, `limit`, `min_usd` | Absorbed / pulled book walls (peak, executed, closing USD), thin-book minutes |
| `get_stacked_imbalances` | symbol, `interval` 1m…1h, `ratio`, `kinds`, `from`/`to`, `limit` | Diagonal buy/sell imbalance runs per candle with price band and USD size |
| `help` | none | Guide with worked examples (prose) |

Every metric response carries **coverage** (which venues, how much
history, partial flags) and **age_seconds** — the source's own honesty
model. Thin history is reported as thin, never padded.

## How this project uses it

| App endpoint | MCP tool | Notes |
| --- | --- | --- |
| `GET /api/markettrace/status` | — | configured?, endpoint, docs, rate-limit summary; **never the bearer** |
| `GET /api/markettrace/market-state?symbol=` | `get_market_state` | symbol normalized (`BTCUSDT` → `BTC`) |
| `GET /api/markettrace/funding?symbol=` | `get_funding_percentile` | |
| `GET /api/markettrace/liquidations?symbol=&window_s=` | `get_liquidations_recent` | window 60–86400 s |
| `GET /api/markettrace/volume-profile?symbol=&days=` | `get_volume_profile` | days 1–30 |

Client behaviour (`astro_trade/markettrace.py`):

- **Auth**: reads `MARKETTRACE_BEARER` from the environment at call time
  (OAuth token from the sign-in described at
  <https://markettrace.ai/agents>). Never stored in the app, workspaces
  or logs; never requested in chat. `MARKETTRACE_MCP_URL` overrides the
  endpoint. Without a bearer, endpoints return an honest
  `reason: not_configured` 503 — **no synthetic substitute is ever
  returned**.
- **Politeness**: client-side spacing of 2 s (6 s for the five heavy
  tools) plus a 30 s response cache, so UI polling cannot trip their
  limits; HTTP 429 surfaces `Retry-After`.
- **Attribution**: every response includes `source`, `endpoint`, `tool`
  and a notice; the dashboard renders them next to the numbers.
- **Scope**: display only — no bulk export or redistribution.

## Verification limits

- Site pages and the GitHub repo were read directly; the MCP protocol
  handling follows their MIT bridge's request format exactly.
- The sandbox cannot reach `api.markettrace.ai` (network restricted) and
  no sign-in exists here, so **no live MCP call was made** — tests in
  `tests/test_markettrace.py` mock JSON, SSE, 401, 429, tool errors,
  caching and pacing. First live run happens on a machine with the
  bearer set.
- The website's private page APIs (whatever its own charts call) were
  deliberately **not** reverse-engineered; the MCP is the sanctioned
  interface.

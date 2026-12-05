# US Macro heatmap and report-date signal

The **US Macro** tab turns the US economic calendar into a surprise heatmap and a
per-report-date BUY/SELL/NEUTRAL reading for risk assets (equities/crypto). It is
an informational scoring of how far each released number landed from consensus —
not financial advice, and never a fabricated print.

## What it tracks

The15 indicators from the strategy list, matched to Forex Factory calendar titles
(exact after normalization, so `CPI m/m` never scores as the `CPI y/y` row):

| Indicator | Direction (risk assets) | Weight |
|---|---|---|
| GDP Growth QoQ | higher is bullish | 1.2 |
| Manufacturing PMI | higher is bullish | 0.8 |
| Services PMI | higher is bullish | 0.7 |
| Retail Sales MoM | higher is bullish | 0.9 |
| CPI YoY | hotter is bearish | 1.5 |
| PPI YoY | hotter is bearish | 0.8 |
| PCE YoY (incl. core PCE m/m title) | hotter is bearish | 1.2 |
| Wage Growth (AHE y/y or m/m) | hotter is bearish | 0.8 |
| Unemployment Rate | higher is bearish | 1.0 |
| Initial Jobless Claims | higher is bearish | 0.6 |
| JOLTS Job Openings | higher is bullish | 0.6 |
| ADP Non-Farm | higher is bullish | 0.9 |
| Non-Farm Payroll | higher is bullish | 1.5 |
| House Price Index | higher is bullish | 0.5 |
| US MBA Mortgage (applications) | higher is bullish | 0.4 |

## Signal math (per report date)

1. `surprise = actual − forecast` (parsed from `7.44M` / `92K` / `4.1%` style text).
2. `scale = max(indicator_scale, 0.02 × max(|forecast|, |previous|))`.
3. `quality = tanh(clip(surprise / scale, −3, 3))` — a surprise in −1…+1.
4. `contribution = weight × impact × direction × quality`, where impact is
   Forex Factory's High/Medium/Low (1.0 / 0.55 / 0.3).
5. Day verdict: sum of contributions ≥ **+0.35 → BUY**, ≤ **−0.35 → SELL**,
   otherwise NEUTRAL. Confidence = `100 × |net| / (|net| + 0.9)`.

The heatmap shows the direction-adjusted `quality` per indicator per report date
(green = bullish surprise, red = bearish surprise). Events with no actual yet show
as pending, contribute nothing, and never appear as scored cells.

## Data sources and provenance

| Layer | Source | Notes |
|---|---|---|
| Schedule, impact, consensus, previous | Forex Factory weekly JSON (`nfs.faireconomy.media/ff_calendar_thisweek.json` + `nextweek`) | Public export; refreshed at most every30 minutes (the file itself updates hourly;2 requests /5 minutes is the upstream limit — override with `US_MACRO_FF_URLS` if you host your own mirror) |
| Actuals: CPI, PPI, unemployment, NFP, wage growth, JOLTS | **BLS public API v1** (keyless, one batched query per6 hours) | Authoritative; current values include normal revisions |
| Actuals: GDP q/q, retail sales, PCE (headline y/y + core m/m), initial claims, house price index | **FRED** — requires a free `FRED_API_KEY` (https://fred.stlouisfed.org/docs/api/api_key.html) | Without the key these indicators stay *pending* |
| Actuals: Manufacturing/Services PMI, ADP, MBA mortgage | — no free JSON source | Shown from the schedule; they never score until you add a provider |

The Forex Factory export **does not contain actual values** (confirmed upstream),
so actuals always come from the official providers above. Everything is stored
locally in `ASTRO_CACHE_DIR` (`us_macro_history.json`, `us_macro_ff.json`), which
is why the heatmap fills in over time as reports come out while the app runs.
Sources and errors are shown live in the tab's status line; a failed provider is
reported, never papered over.

## Matching actuals to releases

Each indicator has a reference-period rule (monthly release → previous month;
JOLTS → two months; GDP → previous quarter; claims → the week-ending date inside
the release week). Candidates are checked against the calendar's `previous` field
so a wrong lag cannot silently attach the wrong print. An actual is attached only
after the release timestamp — upcoming events can never show a value early.

## Limitations (read before trading anything)

- Consensus history is not available for free: the heatmap can only score releases
  seen while the app is running (plus anything kept in the local history file).
- Revisions: BLS/FRED return current (possibly revised) values, not the
  first-print vintage.
- The direction table encodes a *risk-asset* view (hot inflation bearish, weak
  labor bearish). It is a convention, not a law — USD, bonds and gold often
  disagree with equities on the same print.
- No backtest of future performance is implied or provided. Signals are
  informational only, not financial advice.

## API

- `GET /api/macro/status` — provider states and history count.
- `GET /api/macro/calendar?days_back=7` — mapped events (released + upcoming).
- `GET /api/macro/signal?date=YYYY-MM-DD` — day aggregate (latest by default).
- `GET /api/macro/heatmap?days=30` — indicator × report-date score matrix.

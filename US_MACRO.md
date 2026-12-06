# US Macro heatmap and report-date signal

The **US Macro** tab turns the US economic calendar into a surprise heatmap and a
per-report-date BUY/SELL/NEUTRAL reading for risk assets (equities/crypto). It is
an informational scoring of how far each released number landed from consensus —
not financial advice, and never a fabricated print.

## What it tracks

The16 indicators from the strategy list, matched to Forex Factory calendar titles
(exact after normalization, so `CPI m/m` never scores as the `CPI y/y` row):

| Indicator | Direction (risk assets) | Weight | Notes |
|---|---|---|---|
| GDP Growth QoQ | higher is bullish | 1.2 | |
| Manufacturing PMI | higher is bullish | 0.8 | |
| Services PMI | higher is bullish | 0.7 | |
| Retail Sales MoM | higher is bullish | 0.9 | |
| CPI YoY | hotter is bearish | 1.5 | |
| Core CPI MoM | hotter is bearish | 1.0 | BLS `CUSR0000SA0L1E`, unrounded MoM from the index |
| PPI YoY | hotter is bearish | 0.8 | |
| PCE YoY (incl. core PCE m/m title) | hotter is bearish | 1.2 | |
| Wage Growth (AHE y/y or m/m) | hotter is bearish | 0.8 | |
| Unemployment Rate | higher is bearish | 1.0 | |
| Initial Jobless Claims | higher is bearish | 0.6 | |
| JOLTS Job Openings | higher is bullish | 0.6 | |
| ADP Non-Farm | higher is bullish | 0.2 | context-only — never flips a day verdict |
| Non-Farm Payroll | higher is bullish | 1.5 | |
| House Price Index | higher is bullish | 0.1 | context-only |
| US MBA Mortgage (applications) | higher is bullish | 0.1 | context-only |

## Signal math (per report date)

1. `surprise = actual − forecast` (parsed from `7.44M` / `92K` / `4.1%` style text).
2. **Rolling z**: with ≥12 prior surprises of the same indicator (window36),
   `z = surprise / sd(priors)`; until then fall back to the fixed scale:
   `scale = max(indicator_scale, 0.02 × max(|forecast|, |previous|))`.
3. `quality = tanh(clip(norm, −3, 3))` where `norm` is the z (or fallback).
4. `contribution = weight × impact × direction × quality`, where impact is
   Forex Factory's High/Medium/Low (1.0 / 0.55 / 0.3).
5. **Fire flag** (intraday trigger, Mode A): an event *fires* when
   `weight ≥ 0.3` and `|norm| ≥ 1.0`; `size = min(1, weight × |norm|)` is the
   displayed strength (halved in a neutral regime).
6. **Context rows** (ADP, HPI, MBA) print their actual and a `CONTEXT` badge but
   contribute `0` to the day net — a huge ADP beat can never flip a verdict.
7. Day verdict: sum of contributions ≥ **+0.35 → BUY**, ≤ **−0.35 → SELL**,
   otherwise NEUTRAL. Confidence = `100 × |net| / (|net| + 0.9)`.
8. **Bundles**: releases sharing the same minute are also summed into a bundle
   chip (e.g. NFP + unemployment + wage growth, or headline CPI + core CPI).
9. **Trade gates** (ported from the macro_signal.py review, informational — the
   verdict never changes): the signal reports `tradable` plus reasons when
   - the release cluster's total weight is below **0.7** (a lone claims/housing
     release cannot carry a day), or
   - opposing contributions exceed **40%** of the total flow
     (`conflict = min(pos, neg) / (pos + neg)`), or
   - it is an **FOMC day** (schedule contains *Fed Interest Rate Decision* /
     FOMC meeting-statement-press titles), or
   - the day verdict is NEUTRAL (score inside the no-trade band).

All quality/z/fire values are recomputed **at read time** from stored
actual/forecast/history, so weight or regime changes apply retroactively; the
written record keeps its original values for provenance.

### Market regime filter

`corr(daily asset returns, Δ DGS10)` over the last60 sessions decides the
regime (FRED `DGS10` + the `MACRO_REGIME_DATASET` series, default `btc`):

| corr band | Regime | Effect |
|---|---|---|
| < −0.25 | inflation | growth-type directions flip (strong growth data = hawkish = bearish, weak labor = dovish = bullish); inflation-type signs unchanged |
| > +0.25 | growth | base direction table as-is |
| −0.25…+0.25 | neutral | base signs, all contributions ×0.5 |
| no key / <40 aligned days | unavailable* | **no modifier at all** — never guessed |

\* **CPI-level fallback**: when the correlation regime is unavailable, the last
released CPI YoY is compared against `MACRO_CPI_REGIME_HI` (default **3.0%**):
above → `inflation` (same sign-flip effect), at/below → `growth` (base
directions — identical to no modifier). The chip labels the source
(`CPI x.x% fallback`); with neither DGS10 nor a released CPI in history the
regime stays `unavailable`. Released official data only — nothing is guessed.

The dataset series is read from the app's dataset loader; when it is synthetic
(the default demo series) the chip is labelled *(synthetic)* so the regime is
never mistaken for a live read.

### Composite (as-of) reading

Alongside the day verdict the signal card shows a 7-day half-life composite over
the last60 days of released surprises (context rows excluded): each event's
direction-adjusted quality is weighted by `weight × impact × decay`, decayed by
`0.5^(age_days / 7)` and averaged — ≥ +0.3 BUY bias, ≤ −0.3 SELL bias. It
answers "how have surprises been drifting" while the day verdict answers "what
did today's batch say".

The heatmap shows the direction-adjusted `quality` per indicator per report date
(green = bullish surprise, red = bearish surprise). Events with no actual yet show
as pending, contribute nothing, and never appear as scored cells.

## Trade plan (Mode A, informational)

When the day verdict is BUY/SELL, the signal card also shows a plan for the
day's dominant release — a risk *frame*, not an order:

- **Confirm**: BTC's move from the release minute to +15 minutes
  (`MACRO_PLAN_DATASET`, default `btc_live`, 15m bars). `agree` / `disagree` /
  `unavailable` — intraday history only reaches back ~10 days, and older
  releases report `unavailable` honestly instead of guessing.
- **Trend gate**: EMA200 + ATR14 on daily bars strictly before the release day
  (same dataset as the regime). Long only above the EMA, short only below.
- **Stop & sizing**: stop distance = `1.5 × ATR14` from the confirm entry;
  leverage suggestion = `min(1% risk / stop-fraction, 3×)` — framing only, no
  order is ever placed.
- The plan repeats the day gates plus `15m confirm disagrees` and trend-block
  reasons; `tradable: false` means every listed reason must clear first.

## Data sources and provenance

| Layer | Source | Notes |
|---|---|---|
| Schedule, impact, consensus, previous | Forex Factory weekly JSON (`nfs.faireconomy.media/ff_calendar_thisweek.json` + `nextweek`) | Public export; refreshed at most every30 minutes (the file itself updates hourly;2 requests /5 minutes is the upstream limit — override with `US_MACRO_FF_URLS` if you host your own mirror) |
| Actuals: CPI (headline + core), PPI, unemployment, NFP, wage growth, JOLTS | **BLS public API v1** (keyless, one batched query per6 hours) | Authoritative; current values include normal revisions |
| Actuals: GDP q/q, retail sales, PCE (headline y/y + core m/m), initial claims, house price index, DGS10 (regime) | **FRED** — requires a free `FRED_API_KEY` (https://fred.stlouisfed.org/docs/api/api_key.html) | Without the key these indicators stay *pending* and the regime shows *unavailable* |
| Actuals: Manufacturing/Services PMI, ADP, MBA mortgage | **Trading Economics calendar** — optional, requires your own `TRADINGECONOMICS_API_KEY` | With the key: mapped actuals attach with source `te`, and a one-time **history backfill** (default365 days, `US_MACRO_TE_BACKFILL_DAYS`, chunked85 days/request) warm-starts the rolling z — coverage-deduped so schedule releases are never duplicated (`backfilled: true` on those records, count shown in the status line). Without the key: these indicators stay pending and the status line says `TE key not set` — never guessed |
| Regime returns | App dataset (`MACRO_REGIME_DATASET`, default `btc`) | Daily closes of the named dataset; synthetic datasets are labelled as such |
| Historical backtest inputs (not used live) | GitHub archives: EPSOFT/dataset-forexfactory (2007-2023 all impacts), ehsanrs2/forexfactory-scraper (2020-2026 high impact), rcaljouw/btc-price-history (Bitstamp daily) | Fetched manually into `data/macro_backtest/` (untracked); scored by `macro_backtest.py` into `MACRO_BACKTEST.md` |
| Optional second aggregator + point-in-time metadata | **Narwhal economics calendar** (`api.narwhalapi.com`) — optional, requires your own `NARWHAL_API_KEY` | Fills releases that have no official source, carries `version`/`observed_at` onto records, **holds back provisional (publisher-unconfirmed) actuals**, and can one-time backfill (`US_MACRO_NARWHAL_BACKFILL_DAYS`, default365,90-day chunks) to warm history. Endpoint unverifiable from restricted sandboxes — every failure degrades to an honest `Narwhal: …` status error; titles always route through **our** `ALIAS_MAP`, never provider label rules |

**Attach priority** (never second-hand over first-hand): official publishers
(BLS/FRED) → Trading Economics → Narwhal. Aggregators only fill releases the
publishers don't serve (PMI, ADP, MBA, ...).

The Forex Factory export **does not contain actual values** (confirmed upstream),
so actuals always come from the official providers above. Everything is stored
locally in `ASTRO_CACHE_DIR` (`us_macro_history.json`, `us_macro_ff.json`), which
is why the heatmap fills in over time as reports come out while the app runs.

### Point-in-time provenance

Every history record carries `forecast_captured_at` / `actual_captured_at` —
when *we* first observed that exact value. Re-refreshes never slide the stamps
forward while the value is unchanged. When a released actual **changes** across
fetches (a publisher revision), the superseded value is preserved on the record
as `versions[] = [{captured_at, actual, source, version?}]`, `revised: true` is
set (shown as ↻ in the calendar), and `previous_revised_from` keeps the prior
number. Scoring always uses the latest official value; the versions list is the
audit trail. Revision capture happens while a release is still in the active
schedule window (or on a re-backfill) — values revised after the release leaves
the window keep their last observed state.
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
  Rolling z needs12+ prior surprises of the same indicator; before that the fixed
  per-indicator scale is used.
- Revisions: BLS/FRED return current values; revisions are captured in
  `versions[]` while the release is in the active window (see provenance
  above), but the first-print vintage *before our first observation* cannot be
  reconstructed retroactively.
- The direction table encodes a *risk-asset* view (hot inflation bearish, weak
  labor bearish). It is a convention, not a law — USD, bonds and gold often
  disagree with equities on the same print. The regime filter flips growth-type
  signs in inflation regimes for the same reason.
- Regime and composite are context, not instructions: an *unavailable* regime
  applies no modifier at all.
- A **historical event backtest** (2007-2026 archived releases scored with
  these same primitives against real BTC daily prices) lives in
  `MACRO_BACKTEST.md` (`macro_backtest.py`), and the **intraday pre-event
  method** (entry 2-5 min before the announcement, TP/SL pre-set from
  pre-event vol, hard exit within 10 minutes) is backtested in
  `MACRO_BACKTEST_INTRADAY.md` (`macro_backtest_intraday.py`, Bitstamp
  1-minute bars 2012-2026). They study the past only — no backtest implies
  future performance. Signals are informational only, not financial advice.

## API

- `GET /api/macro/status` — provider states (ff/bls/fred/te/narwhal/history) and history count.
- `GET /api/macro/calendar?days_back=7` — mapped events (released + upcoming).
- `GET /api/macro/signal?date=YYYY-MM-DD` — day aggregate (latest by default),
  including `regime`, `composite`, same-minute `bundles`, trade `gates`
  (`tradable`/`reasons`/`conflict`/`cluster_weight`/`fomc_day`) and the
  informational Mode A `plan`.
- `GET /api/macro/heatmap?days=30` — indicator × report-date score matrix.

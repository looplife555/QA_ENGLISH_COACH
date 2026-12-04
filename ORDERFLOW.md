# Trade-based order-flow snapshots

The Order Flow tab is an initial implementation, not a replacement for a
professional streaming order-flow platform. It works in the existing web app
and in the desktop launcher. It does not place orders.

## Data sources

- **Binance Spot:** manually fetches at most the latest 1,000 public aggregated
  trades and a separate 100-level order-book snapshot. Binance aggregates fills
  from a taker order at the same price and time; these are not individual ticks.
  The buyer-maker flag determines the aggressor: buyer maker means sell,
  otherwise buy. The book and trades are separate requests and are not time
  synchronized. Neither is a WebSocket stream. The DOM shows the top 20 levels
  each side. Trade filters do not filter the book.
- **Coinbase Exchange Spot:** a manual request loads up to 1,000 recent public
  trades and a separate aggregated Level 2 book. No API key is required. The
  maker side is inverted to compute aggressor buy/sell. A book in auction mode
  is labelled because prices may be indicative. Coinbase is a separate venue,
  not a substitute for Binance's order book or a continuous stream.
- **CSV:** upload up to 10 MB / 100,000 trade rows. No file is stored on the
  server. Required UTF-8 headers and sample:

  ```csv
  timestamp,price,quantity,side
  2024-01-01T00:00:01Z,100.5,2,buy
  1704067202000,101.0,1,sell
  ```

  Timestamps are Unix **milliseconds** or ISO-8601 with timezone. Side means
  aggressor (market buy or sell). Prices and quantities are positive. You are
  responsible for the source's units and side accuracy. There is no DOM with a
  CSV upload.

If the selected venue is unavailable or blocks a region, the UI shows an error.
It does not silently substitute another exchange or fabricate trade/book data.
Both venue sources are REST snapshots with limited recent trades, not complete
history or synchronized streams. See [FREE_MARKET_DATA.md](FREE_MARKET_DATA.md)
for provider details and the separate Alpha Vantage daily equity panel.

## What is calculated

Trade-size, aggressor and optional time filters apply before calculation.
Time start is inclusive, end exclusive; use ISO timestamps with timezone.
See [FOOTPRINT.md](FOOTPRINT.md) for chart controls and volume/range bar rules.
A price bucket is `[lower edge, lower edge + price bucket size)`; choose a
bucket size appropriate for the instrument. Intervals are aligned to Unix UTC
boundaries. The footprint table shows actual aggregated buy/sell quantities by
interval and bucket; the profile combines all selected records. The VWAP is
trade price × quantity divided by quantity; delta and cumulative delta use
aggressor buy minus sell. CVD resets at the first selected trade in each
snapshot. The composite volume profile combines all selected trades and shows
a POC and contiguous 70% value area; its tie rules are described below. These
are only as complete as the selected input and are not full-market/session
statistics. Results in the UI are capped for display; POC and summaries use all
selected records. From/until lets you recompute a range profile, but there is
no draggable dynamic-profile tool or saved session manager yet.

## Advanced trade-based studies

The Order Flow tab also computes these studies over **the filtered sample**:

- **Diagonal buy imbalance:** buy quantity in bucket P divided by sell quantity
  in P minus one price bucket. **Diagonal sell imbalance:** sell in P divided
  by buy in P plus one price bucket. A ratio at or above the selected threshold
  is flagged. If the denominator is zero or absent the ratio is undefined and
  is not flagged (this deliberately avoids infinite ratios). Filtering out a
  side can therefore remove imbalance flags.
- A **stacked imbalance** is a run of at least the selected number of adjacent
  flagged buckets in the same direction within one interval; missing buckets
  break the run. These definitions are configurable and need not match a
  vendor's proprietary implementation. The table displays only the top 30
  buckets per interval, but calculations use all buckets.
- **Trade size:** count, average and maximum input-record quantity by interval.
  Binance aggregate trades are already aggregated, not individual fills.
- **Delta bars:** interval delta opens at zero, records the running delta high
  and low in timestamp order, and closes at that interval's buy-minus-sell.
  The separate CVD accumulates across the selected snapshot.
- **VWAP bands:** selected-trade quantity-weighted population standard deviation
  of price, displayed as ±1 and ±2 standard deviations around the selected
  sample's VWAP. Interval VWAP is calculated separately. These are not
  automatically exchange-session or anchored VWAPs.
- **Large-trade markers:** selected records whose quantity meets the threshold;
  only the latest 100 are displayed. They are size flags, not trade signals.

## Session profiles and TPO

The session table groups the selected trades into 24-hour UTC sessions with a
configurable UTC start hour. Choose 15, 30 or 60 minute TPO periods. Within
**each observed period**, it fills the price buckets between the lowest and
highest recorded trade, counting each as one TPO. It does not invent missing
periods or trades; the resulting profile may be incomplete even when all
periods have some records. Binance's recent 1,000 aggregate trades are not a
complete session. Filters apply before the profile is calculated. This is a
range-fill TPO, not an exchange-calendar-aware session or a claim of identical
vendor behavior. Session volume at price uses actual recorded trade quantities.

Both session profiles and the selected-range composite volume profile provide POC and contiguous 70% value-area boundaries.
POC ties choose the bucket nearest the profile midpoint and then the lower
bucket. Value area expands from POC to the more active adjacent bucket, choosing
the lower bucket on ties. The high boundary is the **exclusive** upper edge.
Only the latest 30 sessions are returned. To limit calculation, a session is
marked unavailable if its range exceeds 2,000 buckets or the shared 250,000
TPO-cell budget is exhausted; use a larger bucket or narrower time range. The
composite value area also has a 2,000-bucket range limit. For API compatibility,
the legacy top-level `poc` still uses the highest bucket on volume ties; use
`composite_volume.poc` for the midpoint-based composite result.

The separate observed-price profile counts selected chart bars in which an actual
trade was recorded in each bucket; unlike range-fill TPO it does not fill the
high-to-low range. OHLC-based indicators in the legacy Charts tab are explicitly
marked as estimates: its CVD, footprint, open interest and long/short indicators
do not represent actual exchange order flow, positions or open interest.

## Not yet implemented

There is no streaming/replay, synchronized order book, exchange-calendar-aware
TPO sessions, full composite/dynamic profile tools, vendor-specific
TSize/DBars/FPBS, liquidations, actual open interest/net positions or synthetic
volume. Multi-window workspaces can link venue, symbol and interval, but do not have
cross-window drag-and-drop tabs, split panes, live data synchronization or
monitor-position restoration. See [WORKSPACES.md](WORKSPACES.md).
BitMEX, Bybit, Binance futures/US and dxFeed connectors are not included. The project does not have
ExoCharts ticker-plant access, six years of ticks, auto-added pairs, dxFeed
market entitlements or two years of dxFeed history. Those require implementing
the respective data feeds and potentially contracts, paid entitlements and
storage; they must not be inferred from candle data.

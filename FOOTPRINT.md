# Footprint chart controls

The Order Flow tab has a trade-based footprint inspired by the public
[CoinGlass BTC footprint page](https://www.coinglass.com/footprint/BTC).
It is not a copy of CoinGlass's data or proprietary signals.

1. Select Binance Spot or Coinbase Spot and a valid pair, or upload a trade CSV.
   Click **Load venue snapshot** or **Analyze CSV**. These free venue requests
   are snapshots, not continuous streams. CSV side must be aggressor side.
2. Choose a price bucket, filters, imbalance ratio, and a bar type before loading.
   Time bars use UTC-aligned 1m, 3m, 5m, 15m, 30m, 1h, 2h or 4h intervals.
   Volume bars close when whole-record base quantity reaches the threshold;
   range bars close when observed high minus low reaches the price threshold.
   A bar can overshoot: trades are never split. The first bar starts at the
   first loaded record, so history gaps affect boundaries. The last volume/range
   bar is marked partial when it has not reached its threshold. Time bars are
   not asserted complete: all chart data may be an incomplete sample.
3. Switch **Show** between bid × ask (aggressive sells × buys), delta, volume,
   record count and average record size. Base/quote changes the cell values;
   quote notional sums `price × quantity` at each trade, not bucket midpoint.
   Quote currency is determined by the source, not automatically USD: USDT and
   USD are not treated as interchangeable. CSV quote units are user-defined.
   Binance aggregates trades, so record count and average are not fill counts.
4. POC and imbalance flags are optional; `◆` is a diagonal imbalance and `▣` a
   stacked imbalance. They are calculated from base quantities, even when the
   display is quote notional. Hover a cell for details; click a bar header for
   OHLC, volume, delta and the per-bar POC/value area. POC/VA use the same
   midpoint tie and 70% contiguous expansion rules as session profiles.
5. Choose bars on screen and use Older/Newer/Latest to navigate. Panes show
   volume, delta and CVD starting from the leftmost displayed bar. They are
   numerical tables, not graphical chart panes. Scroll the footprint grid to
   see rows/columns. To keep the interface responsive, only 200 observed price
   buckets with the highest visible volume are shown, sorted by price. Missing
   rows are **not** zero-volume rows; POC and bar stats use all data. The chart
   reports how many buckets were omitted. Recompute filters by loading again.

The calculations run only on the filtered trades in the loaded sample. Thus a
CSV or snapshot that begins partway through a bar cannot reproduce CoinGlass's
full bars or 90-day history. The session TPO and composite profile below the
chart have their own limits and are documented in [ORDERFLOW.md](ORDERFLOW.md).
These studies are experimental and are not trading advice.

## Remaining differences from CoinGlass

There is no streaming or multi-exchange aggregation, futures venue, open
interest or liquidations, pair search, auto row-size, volume profile of the
visible range, VWAP overlay, graphical pane scaling, chart screenshot editor,
marker extension, price-axis pan/zoom or CoinGlass proprietary signals. The
current footprint is a bounded scrollable grid, not the full CoinGlass UI.
Exchange rate limits, availability and licenses still apply. See
[FREE_MARKET_DATA.md](FREE_MARKET_DATA.md) for sources and limitations.

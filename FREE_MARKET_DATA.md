# Free market-data alternatives

These integrations are **not equivalent to dxFeed or a paid ticker plant**.
No provider is silently substituted when another fails. Quotes and trades are
venue-specific and may be delayed, incomplete, restricted by region, or subject
to rate limits. Check each provider's current license, redistribution terms and
exchange entitlements before using this in a product or for trading.

## Coinbase Exchange — alternative crypto venue

In **Order Flow**, select **Coinbase Exchange Spot** and enter a product such as
`BTC-USD` or `ETH-USD`. A manual request gets up to 1,000 recent public trades
and a separate Level 2 order-book snapshot. No API key is needed. Coinbase's
REST trade `side` is the **maker** side, so it is inverted for the aggressor
buy/sell calculations. The Level 2 size is already aggregated at each price;
we do not multiply it by order count. The app keeps the best 100 levels per
side and shows the best 20. An auction-mode book is explicitly flagged because
its prices can be indicative or crossed.

The trade and book requests are separate, are not synchronized and do not
constitute streaming or replay. The source is Coinbase's own spot market, not
Binance's market or an aggregated view; `BTC-USD` and Binance `BTCUSDT` are
not identical instruments. The other order-flow indicators and TPO profiles
apply to the selected trade sample and remain incomplete when the sample is
incomplete. Provider errors are displayed instead of fabricated data.

Official references: [trades and maker side](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades),
[Level 2 book and auction mode](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-book),
[public exchange rate limits](https://docs.cdp.coinbase.com/exchange/rest-api/rate-limits).

## Alpha Vantage — limited free daily equity data

The **Charts → Free daily equity data** panel fetches the provider's compact
`TIME_SERIES_DAILY` series: up to 100 raw, unadjusted daily OHLCV bars. It
shows a close-price line and a daily-bar table. Data is not tick-by-tick, not a
DOM, not CME/NYMEX/EUREX futures data, and not guaranteed real time. The latest
daily bar may be incomplete. The panel is standalone: its bars are not
currently inserted into the existing backtest/dataset selector. The free tier
is rate limited (the provider's support page currently states 25 requests per
day) and entitlements, symbols and terms can change. No synthetic data is used
if a request fails.

The provider's public `demo` key is used by default for the IBM example. To
query other supported symbols, obtain your own free key from the official
[Alpha Vantage site](https://www.alphavantage.co/support/#api-key). Configure it
**locally**, not in chat and not in the repository, before starting the app.
For example, in PowerShell set the environment variable
`ALPHAVANTAGE_API_KEY` to your key, then launch `python run_astro_trade.py` or
the desktop executable from that same shell. On macOS/Linux, set/export the
same environment variable before launching. Restart the app after changing it.
The app does not store the key in workspace settings or send it to the browser;
the server sends it to Alpha Vantage in the provider-required query string.
Anyone with access to an exposed app server can make requests against its quota,
so use the local desktop launcher or restrict server access. Do not paste the
key in bug reports, screenshots or chat.

Official references: [daily API and compact/full entitlement](https://www.alphavantage.co/documentation/),
[free-tier and US-market licensing](https://www.alphavantage.co/support/).

## Verification and limitations

The adapters and error handling are tested with representative mocked
responses, not with the providers' live servers: outbound market-data hosts are
not reachable from this development environment. An actual Windows/macOS
packaged build and live provider connectivity still require testing on the
target machine. The Windows GitHub build was previously blocked by billing.

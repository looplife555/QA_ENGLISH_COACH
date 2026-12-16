# AstroTrade for Windows

AstroTrade can run as a desktop window, using the existing dashboard and a
local-only Python server. It does not need a hosted web server or a browser tab.
It is **not** a full native rewrite: charts still use WebView2 and strategy
calculations and online data sources are unchanged. A local connection may
remove network/hosting delays, but it will not necessarily eliminate lag from
heavy calculations, chart rendering or external market-data services.

## Run the packaged app

1. Download the **AstroTrade-Windows** artifact from a successful Windows
   desktop build in the repository's Actions tab. Extract the zip completely.
2. Open the extracted `AstroTrade` folder and double-click `AstroTrade.exe`.
   Keep the `_internal` folder alongside it. No Python installation is needed
   on the target PC.
3. Windows 10/11 64-bit and Microsoft Edge WebView2 Runtime are required. If
   WebView2 is missing, install it from Microsoft's official WebView2 page.
   The build is unsigned, so Windows SmartScreen may show a warning.
4. Close all AstroTrade windows to stop the local server. Uploaded CSV files and cached
   data live in `%LOCALAPPDATA%\AstroTrade\uploads` and `cache`. The WebView
   profile is stored under `%LOCALAPPDATA%\AstroTrade\webview`. Existing web
   app uploads/cache are not automatically migrated; copy files if needed.

The app's local server listens only on `127.0.0.1`, uses a random port, and
requires a per-session token. It is not a remote access service. Live prices and
Panchang still need internet access and remain subject to their providers'
availability. Synthetic datasets can be used without those services.

## Build on Windows

Install 64-bit Python 3.11 (including the `py` launcher) and run in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```

The script installs dependencies in `.venv-windows`, builds a one-folder app at
`dist\AstroTrade`, and smoke-tests the packaged app across the dashboard's
offline feature APIs: chart types and chart data, datasets, the ephemeris
calendar, a full synthetic backtest, workspaces and the MarketTrace status —
plus explicit imports of every feature module (order flow, profiles, free
market data, MarketTrace, workspaces), so a missing module fails the build.
Zip or copy the **entire** folder to distribute it. PyInstaller must build on
Windows for a Windows executable; building on Linux will not create a Windows
`.exe`. For development, install `requirements-desktop.txt` and run
`python desktop_astro_trade.py` on Windows.

The `Windows desktop build` GitHub Actions workflow builds the same folder,
smoke-tests it, and uploads a zip. Artifact availability depends on Actions
being enabled and the run succeeding; artifacts expire after 30 days. The smoke
test checks packaged imports and HTTP endpoints but does not verify an
interactive WebView window, actual chart responsiveness, or live data feeds.

## What is included in the executable

The whole dashboard ships in one bundle: backtest engine and strategies,
charts (all chart types, indicators, drawings), order flow and footprint,
session TPO/volume profiles, workspaces, free market-data adapters
(Alpha Vantage, Binance/Coinbase snapshots) and the MarketTrace tab. The
dashboard HTML/JS lives inside `astro_trade/app.py`, so UI changes are
packaged automatically; new modules under `astro_trade/` are picked up by
PyInstaller's import analysis and are covered by the packaged smoke test.

Runtime notes for the packaged app:

- Live/online panels (live prices, order-flow snapshots, panchang,
  Alpha Vantage, MarketTrace) still need internet access on the target PC.
- The MarketTrace tab additionally needs the `MARKETTRACE_BEARER`
  environment variable (set it as a Windows user variable before
  launching; see MARKETTRACE.md). Without it the tab shows an honest
  "not configured" error — no fake data.
- Uploaded CSVs, backtest cache and workspaces are stored under
  `%LOCALAPPDATA%\AstroTrade\` (`uploads`, `cache`, `workspaces`).

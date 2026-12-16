# AstroTrade on macOS (experimental)

The desktop launcher uses macOS's native webview when run on macOS. This is
still the existing web interface and local Python server, not a native charting
rewrite. No signed or notarized macOS build is supplied or verified here.

On macOS with Python 3.11 installed, run from the project directory:

```sh
bash build_macos.sh
```

The script builds `dist/AstroTrade.app` and performs a packaged server/API smoke
test. It must run on macOS; a Linux or Windows build cannot create a macOS app.
A locally built app is unsigned and not notarized, so macOS Gatekeeper can warn
or block it. An interactive window and live data feeds still require testing on
an actual Mac. Persistent desktop data is stored under
`~/Library/Application Support/AstroTrade`.

For development without packaging, install `requirements-desktop.txt` into a
virtual environment on macOS and run `python desktop_astro_trade.py`.

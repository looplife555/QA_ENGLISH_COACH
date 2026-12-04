#!/bin/bash
# Build on macOS with Python 3.11; a macOS application cannot be built on Linux.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then
  echo 'Run this script on macOS.' >&2
  exit 1
fi
python3.11 -m venv .venv-macos
.venv-macos/bin/python -m pip install -r requirements-desktop.txt
.venv-macos/bin/python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name AstroTrade --collect-all webview \
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto \
  --hidden-import uvicorn.loops.asyncio --hidden-import uvicorn.protocols.http.auto \
  --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.lifespan.on \
  desktop_astro_trade.py
./dist/AstroTrade.app/Contents/MacOS/AstroTrade --smoke-test
echo 'Built dist/AstroTrade.app. This local build is unsigned and not notarized.'

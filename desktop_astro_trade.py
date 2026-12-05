"""AstroTrade Windows and macOS desktop launcher.

The UI is the existing dashboard in a WebView2 window. Its FastAPI server is
private to this machine and exists only for the lifetime of the window.
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from urllib.parse import parse_qs


def configure_data_directory() -> Path:
    """Keep mutable files out of a frozen bundle and protected install folders."""
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".astrotrade")
    base = root / "AstroTrade"
    base.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ASTRO_UPLOAD_DIR", str(base / "uploads"))
    os.environ.setdefault("ASTRO_CACHE_DIR", str(base / "cache"))
    os.environ.setdefault("ASTRO_WORKSPACE_DIR", str(base / "workspaces"))
    return base


def protect_local_app(app, token: str, port: int):
    """Require a random session cookie and reject foreign hosts/origins.

    The first navigation exchanges the one-time URL token for an HttpOnly
    cookie. This also prevents unrelated websites from using the local API.
    """
    from starlette.responses import PlainTextResponse, RedirectResponse

    expected_host = f"127.0.0.1:{port}"
    expected_origin = f"http://{expected_host}"
    cookie_name = f"astro_desktop_{port}"

    async def protected(scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        host = headers.get(b"host", b"").decode("latin-1")
        origin = headers.get(b"origin", b"").decode("latin-1")
        if host != expected_host or (origin and origin != expected_origin):
            response = PlainTextResponse("Forbidden", status_code=403)
        else:
            from http.cookies import SimpleCookie
            cookies = SimpleCookie()
            try:
                cookies.load(headers.get(b"cookie", b"").decode("latin-1"))
            except Exception:
                cookies = SimpleCookie()
            session = cookies.get(cookie_name)
            query = parse_qs(scope.get("query_string", b"").decode("utf-8", "replace"))
            supplied = query.get("desktop_token", [""])[0]
            if scope.get("path") == "/" and hmac.compare_digest(supplied, token):
                response = RedirectResponse("/", status_code=303)
                response.set_cookie(cookie_name, token, httponly=True,
                                    samesite="strict", path="/")
                response.headers["Cache-Control"] = "no-store"
            elif session and hmac.compare_digest(session.value, token):
                await app(scope, receive, send)
                return
            else:
                response = PlainTextResponse("Forbidden", status_code=403)
        await response(scope, receive, send)
    return protected


class LocalServer:
    def __init__(self, app):
        import uvicorn

        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.port = self.socket.getsockname()[1]
        self.token = secrets.token_urlsafe(32)
        config = uvicorn.Config(protect_local_app(app, self.token, self.port),
                                host="127.0.0.1", port=self.port,
                                log_config=None, access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run,
                                       kwargs={"sockets": [self.socket]}, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?desktop_token={self.token}"

    def start(self):
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("The local server stopped during startup.")
            if time.monotonic() >= deadline:
                raise RuntimeError("The local server took too long to start.")
            time.sleep(0.02)

    def close(self):
        self.server.should_exit = True
        if self.thread.is_alive():
            self.thread.join(timeout=5)
        self.socket.close()


class DesktopWorkspaceAPI:
    """Narrow JS bridge: only opens a new local AstroTrade window."""
    def __init__(self, webview, server):
        self._webview = webview
        self._server = server

    def open_workspace(self, workspace_id):
        import re
        if not isinstance(workspace_id, str) or not re.fullmatch(r'[a-z0-9-]{1,64}', workspace_id):
            raise ValueError('Invalid workspace ID')
        window = self._webview.create_window(
            'AstroTrade workspace', f'{self._server.url}#workspace={workspace_id}',
            width=1200, height=850, min_size=(900, 600), js_api=self)
        if window is None:
            raise RuntimeError('Could not open workspace window')
        return True


def run_smoke_checks(server):
    """Exercise packaged imports and offline feature endpoints.

    Every check works without internet access, so a build machine can
    verify the frozen bundle contains the whole dashboard — charts,
    backtest engine, workspaces, MarketTrace status, order-flow modules —
    not just the launcher.
    """
    import json
    from http.cookiejar import CookieJar
    from urllib.request import HTTPCookieProcessor, build_opener

    # These modules must be importable from the frozen bundle.
    import astro_trade.charting
    import astro_trade.data
    import astro_trade.engine
    import astro_trade.free_market_data
    import astro_trade.indicators
    import astro_trade.live
    import astro_trade.markettrace
    import astro_trade.orderflow
    import astro_trade.profiles
    import astro_trade.strategies
    import astro_trade.us_macro
    import astro_trade.workspaces

    client = build_opener(HTTPCookieProcessor(CookieJar()))
    base = f"http://127.0.0.1:{server.port}"
    with client.open(server.url, timeout=10) as response:
        if b"AstroTrade" not in response.read():
            raise RuntimeError("Desktop dashboard did not load.")

    # Offline feature endpoints (key presence, not truthiness: some are
    # legitimately empty before any data is loaded).
    checks = {
        "/api/chart/types": "chart_types",
        "/api/datasets": "datasets",
        "/api/calendar?days=5": "events",
        "/api/markettrace/status": "configured",
        "/api/workspaces": "workspaces",
    }
    for path, key in checks.items():
        with client.open(base + path, timeout=10) as response:
            data = json.load(response)
        if key not in data:
            raise RuntimeError(f"Desktop endpoint {path} did not return {key!r}.")

    # Backtest engine + strategies on the offline synthetic dataset.
    with client.open(
        base + "/api/backtest?dataset=btc&mode=historical"
               "&start=2024-01-01&end=2024-02-01", timeout=30) as response:
        if "report" not in json.load(response):
            raise RuntimeError("Desktop backtest API did not load.")

    # Chart transformations (renko/heikin-ashi/... live in charting.py).
    with client.open(base + "/api/chart?dataset=btc&bars=30", timeout=20) as response:
        if not json.load(response).get("chart_data"):
            raise RuntimeError("Desktop chart data API did not load.")


def main():
    data_dir = configure_data_directory()
    # Imports must happen after configuring writable runtime paths.
    import webview
    from astro_trade.app import app

    server = LocalServer(app)
    try:
        server.start()
        if "--smoke-test" in sys.argv:
            run_smoke_checks(server)
            return
        bridge = DesktopWorkspaceAPI(webview, server)
        webview.create_window("AstroTrade", server.url, width=1440, height=900,
                              min_size=(900, 600), js_api=bridge)
        gui = "edgechromium" if sys.platform == "win32" else None
        webview.start(gui=gui, private_mode=False, storage_path=str(data_dir / "webview"))
    finally:
        server.close()


def show_error(message: str):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "AstroTrade could not start", 0x10)
    else:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if "--smoke-test" not in sys.argv:
            hint = "\n\nMake sure Microsoft Edge WebView2 Runtime is installed." if sys.platform == "win32" else ""
            show_error(f"{exc}{hint}")
        raise

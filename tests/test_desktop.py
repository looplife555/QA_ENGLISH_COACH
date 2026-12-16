import http.cookiejar
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from desktop_astro_trade import LocalServer, configure_data_directory
from unittest.mock import patch
from astro_trade.app import app, HTML_PAGE


class DesktopServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer(app)
        cls.server.start()
        cls.base = f"http://127.0.0.1:{cls.server.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def test_authentication_and_real_endpoints(self):
        client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with self.assertRaises(HTTPError) as denied:
            client.open(self.base + "/api/chart/types")
        self.assertEqual(denied.exception.code, 403)
        with client.open(self.server.url) as response:
            self.assertEqual(response.url, self.base + "/")
            self.assertIn(b"AstroTrade", response.read())
        with client.open(self.base + "/api/chart/types") as response:
            self.assertIn(b"chart_types", response.read())
        with self.assertRaises(HTTPError) as forbidden:
            client.open(Request(self.base + "/api/datasets", headers={"Origin": "https://evil.example"}))
        self.assertEqual(forbidden.exception.code, 403)
        with self.assertRaises(HTTPError) as bad_host:
            client.open(Request(self.base + "/api/datasets", headers={"Host": "evil.example"}))
        self.assertEqual(bad_host.exception.code, 403)

    def test_sessions_are_separate_for_multiple_instances(self):
        second = LocalServer(app)
        second.start()
        try:
            client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            client.open(self.server.url).close()
            client.open(second.url).close()
            with client.open(self.base + "/api/datasets") as response:
                self.assertEqual(response.status, 200)
            with client.open(f"http://127.0.0.1:{second.port}/api/datasets") as response:
                self.assertEqual(response.status, 200)
        finally:
            second.close()

    def test_smoke_checks_cover_feature_endpoints(self):
        # Same checks the packaged --smoke-test runs: every offline feature
        # API (charts, datasets, calendar, backtest, workspaces, MarketTrace)
        # must answer through the desktop server.
        from desktop_astro_trade import run_smoke_checks
        run_smoke_checks(self.server)

    def test_data_directory_is_writable_and_independent_of_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"LOCALAPPDATA": directory}, clear=True), patch('desktop_astro_trade.sys.platform', 'win32'):
                base = configure_data_directory()
                self.assertEqual(base, Path(directory) / "AstroTrade")
                self.assertEqual(os.environ["ASTRO_CACHE_DIR"], str(base / "cache"))
                self.assertEqual(os.environ["ASTRO_UPLOAD_DIR"], str(base / "uploads"))
                (base / "test.txt").write_text("ok", encoding="utf-8")
                self.assertEqual((base / "test.txt").read_text(encoding="utf-8"), "ok")

    def test_dashboard_javascript_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is not installed")
        # Check the *served* page: escapes inside the triple-quoted Python
        # string are evaluated before the browser sees them, so checking the
        # raw source text can miss a script that is broken at runtime.
        script = HTML_PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dashboard.js"
            path.write_text(script, encoding="utf-8")
            subprocess.run([node, "--check", str(path)], check=True)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
import json
import shutil
import subprocess
from http.cookiejar import CookieJar
from urllib.request import Request, HTTPCookieProcessor, build_opener
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from astro_trade import workspaces
from astro_trade.app import app, api_workspace_get, api_workspace_put, api_workspaces, api_workspace_delete
from desktop_astro_trade import DesktopWorkspaceAPI, LocalServer


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch.object(workspaces, 'WORKSPACE_DIR', Path(self.temp.name))
        self.patcher.start()
        self.value = {'name':'Scalping', 'group':'Crypto', 'tab':'orderflow',
                      'tab_order':['orderflow','charts','backtest','live','markettrace','macro'],
                      'controls':{'ofSymbol':'ETHUSDT','ofStep':'0.1','ofRatio':'3',
                                  'ofSessionHour':'18','ofTpoMinutes':'30','wsLink':'true'}}

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_persistent_save_list_get_delete_and_validation(self):
        self.assertEqual(api_workspace_put('ws-one', self.value), self.value)
        self.assertEqual(api_workspace_get('ws-one'), self.value)
        self.assertEqual(api_workspaces()['workspaces'][0]['group'], 'Crypto')
        self.assertEqual(api_workspace_put('../bad', self.value).status_code, 400)
        self.assertEqual(api_workspace_put('bad', {**self.value, 'controls':{'password':'x'}}).status_code, 400)
        self.assertEqual(api_workspace_put('bad', {**self.value, 'tab_order':[[], 'charts', 'live', 'backtest']}).status_code, 400)
        self.assertEqual(api_workspace_get('missing').status_code, 404)
        self.assertEqual(api_workspace_delete('ws-one'), {'deleted':True})
        self.assertEqual(api_workspace_delete('ws-one'), {'deleted':False})
        self.assertEqual(api_workspaces()['workspaces'], [])

    def test_pre_markettrace_workspace_order_migrates(self):
        old = {**self.value, 'tab_order': ['orderflow', 'charts', 'backtest', 'live']}
        saved = api_workspace_put('ws-old', old)
        self.assertEqual(saved['tab_order'],
                         ['orderflow', 'charts', 'backtest', 'live', 'markettrace', 'macro'])
        self.assertEqual(api_workspace_get('ws-old')['tab_order'], saved['tab_order'])
        # A four-tab order that is not the pre-MarketTrace layout stays invalid.
        bad = {**self.value, 'tab_order': ['orderflow', 'charts', 'backtest', 'markettrace']}
        self.assertEqual(api_workspace_put('ws-bad', bad).status_code, 400)

    def test_pre_macro_workspace_order_migrates(self):
        old = {**self.value,
               'tab_order': ['orderflow', 'charts', 'backtest', 'live', 'markettrace']}
        saved = api_workspace_put('ws-five', old)
        self.assertEqual(saved['tab_order'],
                         ['orderflow', 'charts', 'backtest', 'live', 'markettrace', 'macro'])
        # Five tabs that are not the saved layout stay invalid.
        bad = {**self.value, 'tab_order': ['orderflow', 'charts', 'backtest',
                                           'markettrace', 'macro']}
        self.assertEqual(api_workspace_put('ws-bad5', bad).status_code, 400)

    def test_workspace_link_javascript(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        subprocess.run([node, 'tests/workspace_link_test.js'], check=True)

    def test_workspace_http_round_trip(self):
        server = LocalServer(app)
        server.start()
        try:
            client = build_opener(HTTPCookieProcessor(CookieJar()))
            client.open(server.url).close()
            url = f'http://127.0.0.1:{server.port}/api/workspaces/ws-test'
            request = Request(url, data=json.dumps(self.value).encode(), method='PUT',
                              headers={'Content-Type': 'application/json'})
            with client.open(request) as response:
                self.assertEqual(json.load(response), self.value)
            with client.open(url) as response:
                self.assertEqual(json.load(response)['controls']['ofSymbol'], 'ETHUSDT')
        finally:
            server.close()

    def test_corrupt_files_do_not_break_list(self):
        (Path(self.temp.name) / 'broken.json').write_text('{', encoding='utf-8')
        self.assertEqual(api_workspaces()['workspaces'], [])
        self.assertEqual(api_workspace_get('broken').status_code, 400)

    def test_desktop_bridge_only_opens_local_workspace_ids(self):
        webview = SimpleNamespace(create_window=MagicMock(return_value=object()))
        bridge = DesktopWorkspaceAPI(webview, SimpleNamespace(url='http://127.0.0.1:1234/?desktop_token=secret'))
        self.assertTrue(bridge.open_workspace('ws-123'))
        args, kwargs = webview.create_window.call_args
        self.assertEqual(args[1], 'http://127.0.0.1:1234/?desktop_token=secret#workspace=ws-123')
        self.assertIs(kwargs['js_api'], bridge)
        with self.assertRaises(ValueError):
            bridge.open_workspace('../outside')
        self.assertEqual(webview.create_window.call_count, 1)


if __name__ == '__main__':
    unittest.main()

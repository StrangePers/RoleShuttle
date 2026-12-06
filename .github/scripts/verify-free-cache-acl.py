import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from roleshuttle import free_catalog_panel
from roleshuttle.settings_server import SettingsServer


def verify(root):
    (root / "opencode-free-native.enabled").touch()
    cache = root / "opencode-free-native-verified.json"
    cache.write_bytes(b"{}")
    account = subprocess.check_output(["whoami.exe"], text=True).strip()
    subprocess.run(["icacls.exe", str(cache), "/deny", f"{account}:(RD)"], check=True)
    try:
        with TestCase().assertRaises(PermissionError):
            cache.read_bytes()
        with TestCase().assertLogs("roleshuttle.settings_server", level="WARNING") as diagnostics:
            server = SettingsServer(0, autonomous_tasks=True)
        assert cache.name in diagnostics.output[0]

        def request(path, payload=None):
            headers = {"Authorization": "Bearer " + server.token, "Origin": server.origin,
                       "Content-Type": "application/json"}
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("GET" if payload is None else "POST", path,
                                   None if payload is None else json.dumps(payload), headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        with server, ThreadPoolExecutor(max_workers=1) as threads:
            service = threads.submit(server.serve_forever)
            try:
                assert request("/api/local-tasks")[0] == 200
                with patch.object(free_catalog_panel, "bridge") as bridge:
                    for action, payload in (("free-catalog", {}), ("free-probe", {"model": "opencode/example-free"})):
                        status, body = request(f"/api/local/{action}", payload)
                        assert status == 503 and body["code"] == "opencode_free_cache_access_denied", (status, body)
                        assert cache.name in body["error"] and str(root) not in body["error"]
                    bridge.assert_not_called()
                    subprocess.run(["icacls.exe", str(cache), "/remove:d", account], check=True)
                    bridge.return_value = ["opencode/example-free"]
                    status, catalog = request("/api/local/free-catalog", {})
                    assert status == 200 and catalog["authorization"] == "native"
                    assert cache.read_bytes() == b"{}"
            finally:
                server.shutdown()
                service.result(timeout=5)
    finally:
        subprocess.run(["icacls.exe", str(cache), "/remove:d", account], check=True)


with TemporaryDirectory(prefix="roleshuttle-acl-") as tmp:
    with patch.dict(os.environ, {"ROLESHUTTLE_HOME": tmp, "AGENT_CONSOLE_EXTRA_USAGE": "0"}):
        verify(Path(tmp))
receipt = {"startup_warning": True, "panel_http": 200, "denied_catalog_and_probe_http": 503,
           "provider_calls_while_denied": 0, "catalog_after_acl_restore_http": 200,
           "restart_needed": False, "cache_contents_preserved": True, "actual_windows_acl": True}
Path(sys.argv[1]).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
print(json.dumps(receipt))

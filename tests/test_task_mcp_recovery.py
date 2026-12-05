"""Verify OpenCode V2 recovery without touching a user's OpenCode catalog."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


@unittest.skipUnless(importlib.util.find_spec("mcp"), "install RoleShuttle's mcp extra")
class TaskMCPRecoveryTests(unittest.TestCase):
    def setUp(self):
        from roleshuttle import task_mcp_recovery

        self.recovery = task_mcp_recovery
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp).resolve()
        self.checkout = self.root / "checkout with spaces"
        self.checkout.mkdir()
        self.descriptor = self.root / "desktop.json"
        self.descriptor.write_text(json.dumps({"opencode": sys.executable}), encoding="utf-8")
        self.task = "a" * 32
        self.name = "rs_task_" + self.task
        self.endpoint = "/api/experimental/mcp/" + self.name
        self.owner_file = self.root / "worktree-locks" / (self.task + "-mcp.json")
        self.elapsed = 0
        self.calls = []

    def simulate(self, catalogs, *, checkout=None, fail_first_put=False, resolved_checkout=None):
        def status(descriptor, task_id, action, *, timeout):
            self.assertEqual((descriptor, task_id, action, timeout), (self.descriptor, self.task, "status", 5))
            return {"contract": {"repository": str(checkout or self.checkout)},
                    "status": "review", "phase": "patch_applied"}

        def api(command, *, cwd, **options):
            executable, api, method, target, *body = command
            route = urlsplit(target)
            self.assertEqual((executable, api, cwd), (sys.executable, "api", self.checkout))
            self.assertEqual(parse_qs(route.query), {"location[directory]": [str(self.checkout)]})
            self.assertTrue(options["check"])
            self.calls.append((method, route.path, body))
            if method == "GET":
                self.assertEqual(route.path, "/api/mcp")
                catalog = {"location": {"directory": str(resolved_checkout or self.checkout)},
                           "data": [*next(catalogs), {"name": "unrelated"}]}
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(catalog).encode())
            self.assertEqual(route.path, self.endpoint)
            if method == "PUT" and fail_first_put:
                raise subprocess.TimeoutExpired(command, 10)
            return subprocess.CompletedProcess(command, 0, stdout=b"")

        def sleep(delay):
            self.elapsed += delay

        with patch.object(self.recovery, "task_request", side_effect=status), \
                patch.object(self.recovery.subprocess, "run", side_effect=api), \
                patch.object(self.recovery.time, "monotonic", side_effect=lambda: self.elapsed), \
                patch.object(self.recovery.time, "sleep", side_effect=sleep):
            self.recovery.watch(self.descriptor, self.task, self.checkout, seconds=20)

    def test_restores_only_missing_scoped_registration_and_removes_it_on_exit(self):
        pending = {"name": self.name, "status": {"status": "pending"}}
        active = {"name": self.name, "status": {"status": "connected"}}
        self.simulate(iter([[], [pending], [active], [], [active]]))
        changes = [(method, path, body) for method, path, body in self.calls if method != "GET"]
        self.assertEqual([method for method, _, _ in changes], ["PUT", "PUT", "DELETE"])
        self.assertFalse(self.owner_file.exists())
        for _, _, body in changes[:2]:
            flag, payload = body
            self.assertEqual(flag, "--data")
            self.assertEqual(json.loads(payload), {"config": {"type": "local", "codemode": False,
                "protocol": "2026-07-28", "command": [
                sys.executable, "-I", "-B", "-m", "roleshuttle.task_mcp", "--desktop", str(self.descriptor),
                "--task", self.task, "--client-acceptance"]}})

    def test_uncertain_put_is_reconciled_by_catalog_before_any_retry(self):
        active = {"name": self.name, "status": {"status": "connected"}}
        self.simulate(iter([[], [active], [active], [active], [active]]), fail_first_put=True)
        self.assertEqual([method for method, _, _ in self.calls if method != "GET"], ["PUT", "DELETE"])

    def test_existing_entry_is_left_untouched(self):
        self.simulate(iter([[{"name": self.name}]] * 4))
        self.assertTrue(self.calls)
        self.assertTrue(all(method == "GET" for method, _, _ in self.calls))

    def test_recovers_cleanup_ownership_from_an_interrupted_watch(self):
        self.owner_file.parent.mkdir()
        self.owner_file.write_text(json.dumps({"checkout": str(self.checkout), "name": self.name}), encoding="utf-8")
        self.simulate(iter([[{"name": self.name}]] * 5))
        self.assertEqual([method for method, _, _ in self.calls if method != "GET"], ["DELETE"])
        self.assertFalse(self.owner_file.exists())

    def test_rejects_different_task_checkout_before_opencode_access(self):
        with self.assertRaisesRegex(RuntimeError, "different checkout"):
            self.simulate(iter([]), checkout=self.root)
        self.assertEqual(self.calls, [])

    def test_rejects_a_catalog_resolved_to_a_different_checkout(self):
        with self.assertRaisesRegex(RuntimeError, "different checkout"):
            self.simulate(iter([[]]), resolved_checkout=self.root)
        self.assertEqual([method for method, _, _ in self.calls], ["GET"])

    def test_orca_checkout_configuration_survives_until_watch_exit(self):
        path = self.checkout / ".opencode" / "opencode.jsonc"
        plugin = path.parent / "plugins" / "roleshuttle-mcp-readiness.js"
        config = {"type": "local", "protocol": "2026-07-28", "command": [sys.executable]}
        with self.recovery._orca_config(self.checkout, self.name, config):
            self.assertEqual(json.loads(path.read_bytes()), {"mcp": {"servers": {self.name: config}}})
            self.assertIn('export default createReadinessPlugin({"taskId": "' + self.task, plugin.read_text(encoding="utf-8"))
        self.assertFalse(path.parent.exists())

    def test_preserves_existing_orca_checkout_configuration(self):
        path = self.checkout / ".opencode" / "opencode.jsonc"
        path.parent.mkdir()
        path.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "already has an OpenCode configuration"):
            with self.recovery._orca_config(self.checkout, self.name, {"type":"local"}):
                self.fail("Should not replace existing configuration")
        self.assertEqual(path.read_text(encoding="utf-8"), "{}")

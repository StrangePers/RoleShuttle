"""Returning to a task must never switch to a different Orca terminal."""
import json
import os
from pathlib import Path
from subprocess import CompletedProcess, PIPE, Popen, TimeoutExpired
import shutil
import sys
import time
import unittest
from unittest.mock import patch

from roleshuttle import local_panel
from roleshuttle.local_tasks import database, update_task


class OriginTerminalTests(unittest.TestCase):
    def setUp(self):
        self.handle = "term_12345678-abcd-abcd-abcd-123456789012"
        self.repo = str(Path.cwd())
        self.task = {"task_id": "a" * 32, "contract": {"repository": self.repo}, "panel_input": {
            "origin": {"client": "opencode", "checkout": os.path.normcase(self.repo), "session": "ses_fixture"},
            "orca_terminal": self.handle,
        }}

    def test_only_switch_to_local_handle_listed_in_bound_checkout(self):
        rows = [{"handle": self.handle, "executionHostId": "local"}]
        def invoke(args, **kwargs):
            result = {"terminals": rows} if args[2] == "list" else {}
            return CompletedProcess(args, 0, stdout=json.dumps({"ok": True, "result": result}).encode())

        with patch.dict(os.environ, {"ROLESHUTTLE_ORCA_CLI": sys.executable}), patch.object(
                local_panel.subprocess, "run", side_effect=invoke) as run:
            self.assertTrue(local_panel.open_origin_terminal(self.task)["opened"])
            self.assertEqual(run.call_args_list[0].args[0][3:], ["--environment", "local", "--worktree", "path:"+self.repo, "--json"])
            self.assertEqual(run.call_args_list[1].args[0][2:], ["switch", "--environment", "local", "--terminal", self.handle, "--json"])
            for listed in ([], [{"handle": self.handle, "executionHostId":"remote"}],
                           [{"handle":"another", "executionHostId":"local"}]):
                rows[:] = listed
                run.reset_mock()
                with self.assertRaisesRegex(ValueError, "closed or unavailable"):
                    local_panel.open_origin_terminal(self.task)
                run.assert_called_once()

    def test_legacy_task_and_wrong_checkout_do_not_invoke_orca(self):
        with patch.object(local_panel.subprocess, "run") as run:
            for binding in ({}, {**self.task["panel_input"], "origin": {"client":"opencode", "checkout":"elsewhere"}}):
                with self.assertRaisesRegex(ValueError, "No source terminal"):
                    local_panel.open_origin_terminal({**self.task, "panel_input":binding})
            run.assert_not_called()

class OrcaSessionBindingTests(unittest.TestCase):
    def test_prepare_stores_only_one_explicit_orca_source(self):
        from test_local_execution import LocalExecutionTests
        fixture = LocalExecutionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.model_task()
        selected = {"provider":"codex", "model_id":"example-codex", "effort":"medium"}
        row = {"boundary":"external", "route":"codex_engineer", "provider":"codex",
               "model":"example-codex", "effort":"medium"}
        session = "00000000-1111-4111-8111-111111111111"
        request = {"checkout":str(fixture.repo), "session":"ses_fixture", "project_id":"example",
                   "title":"Session test", "prompt":"Fixture", "allowed_paths":["src/"],
                   "assignment":selected, "orca_session_id":session}
        with patch.object(local_panel, "model_route", return_value={"assignment":selected}), patch.object(
                local_panel.launch_routing, "plan", return_value=[row]):
            with self.assertRaisesRegex(ValueError, "Invalid local Orca session"):
                local_panel.action("session-prepare", {**request, "orca_session_id":"a display name"})
            task = local_panel.action("session-prepare", request)
            self.assertEqual(task["panel_input"]["orca_session_id"], session)
            self.assertEqual(local_panel.action("session-prepare", request)["task_id"], task["task_id"])
            with self.assertRaisesRegex(ValueError, "already"):
                local_panel.action("session-prepare", {**request, "orca_session_id":"00000000-2222-4222-8222-222222222222"})
            self.assertEqual(local_panel.action("session-task", request)["task_id"], task["task_id"])

        # The desktop publishes owner requests, so make this task actionable
        # before checking that the published row retains its explicit binding.
        with database(write=True) as db:
            update_task(db, task, owner_decision_pending=True)

        launcher = fixture.root / "companion-follow.py"
        source = Path(local_panel.__file__).with_name("windows") / launcher.name
        shutil.copyfile(source, launcher)
        state = Path(os.environ["ROLESHUTTLE_HOME"])
        launcher.with_name("desktop.json").write_text(json.dumps({"profile":str(state)}), encoding="utf-8")
        env = {**os.environ, "PYTHONPATH":str(Path(local_panel.__file__).resolve().parents[1])}
        with Popen([sys.executable, str(launcher)], stdin=PIPE, env=env) as publisher:
            snapshot = state / "agentwhisker-status.json"
            try:
                deadline = time.monotonic() + 5
                while not snapshot.exists() and publisher.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                rows = json.loads(snapshot.read_bytes())["items"]
                linked = next(row for row in rows if row["id"] == task["task_id"])
                self.assertEqual(linked["orcaSessionId"], session)
                self.assertNotIn("prompt", linked)
            finally:
                publisher.stdin.close()
                try:
                    publisher.wait(timeout=3)
                except TimeoutExpired:
                    publisher.kill()

class VerifiedOrcaContextTests(unittest.TestCase):
    def test_only_a_unique_local_opencode_session_in_the_selected_checkout_is_verified(self):
        checkout = Path.cwd().resolve()
        session = "12345678-1234-4234-8234-123456789012"
        place = {"hostId":"local", "agent":"opencode", "worktreeId":"fixture"}
        agent = {"orcaSessionId":session, "places":[place]}
        worktree = {"worktree":{"id":"fixture","hostId":"local","path":str(checkout)}}
        with patch.object(local_panel, "run_local_orca", side_effect=[agent,worktree]) as orca:
            local_panel.verify_orca_context(session,checkout)
            self.assertEqual(orca.call_args.args, (("worktree", "show"), "--worktree", "id:fixture"))
        for places in ([place,place], [{**place,"agent":"codex"}], [{**place,"hostId":"remote"}]):
            with patch.object(local_panel, "run_local_orca", return_value={**agent,"places":places}) as orca:
                with self.assertRaises(ValueError):
                    local_panel.verify_orca_context(session,checkout)
                orca.assert_called_once()
        with patch.object(local_panel, "run_local_orca", side_effect=[agent,worktree]):
            with self.assertRaisesRegex(ValueError, "different checkout"):
                local_panel.verify_orca_context(session,checkout.parent)

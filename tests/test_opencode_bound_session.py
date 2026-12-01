"""Offline Windows smoke. Set ROLESHUTTLE_TEST_OPENCODE to the native executable."""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from roleshuttle import local_model, local_panel
from roleshuttle.local_acceptance import accept_task
from roleshuttle.local_execution import inspect_result
from roleshuttle.local_tasks import show_task
from roleshuttle.settings_server import SettingsServer
import test_local_execution


class ChatFixture(BaseHTTPRequestHandler):
    """Drive the installed client's actual tool loop through a loopback model."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = request["messages"]
        start = max((i for i, row in enumerate(messages) if row["role"] == "user"), default=0)
        results = [row["content"] for row in messages[start:] if row["role"] == "tool"]
        case = self.server.case
        tool, args = None, {}
        if request.get("tools"):
            if results:
                self.server.outputs.append(results[-1])
            if not results:
                if case == "prepare":
                    tool, args = "roleshuttle_local_prepare", {"title":"Session test", "prompt":"Approved fixture"}
                elif case in {"launch", "apply"}:
                    tool = "roleshuttle_local_launch" if case == "launch" else "roleshuttle_local_apply_patch"
                elif case in {"question", "receipt"}:
                    tool = "roleshuttle_local_status"
                else:
                    tool = "roleshuttle_local_diff"
            elif len(results) == 1 and case == "review":
                tool = "roleshuttle_local_revise"
                args = {"fingerprint": json.loads(results[-1])["fingerprint"], "message": "Use final"}
            elif len(results) == 1 and case == "final":
                tool = "roleshuttle_local_check"
                args = {"fingerprint": json.loads(results[-1])["fingerprint"]}
            elif len(results) == 1 and case == "question":
                tool = "roleshuttle_local_answer"
                args = {"operation_id": json.loads(results[-1])["operation_id"], "message": "Use LF"}
        delta = {"role": "assistant", "content": "Fixture complete"}
        if tool:
            delta = {"role": "assistant", "tool_calls": [{
                "index": 0, "id": "call_" + uuid4().hex, "type": "function",
                "function": {"name": tool, "arguments": json.dumps(args)},
            }]}
        frames = []
        for content, reason in [(delta, None), ({}, "tool_calls" if tool else "stop")]:
            frames.append("data: " + json.dumps({
                "id": "chatcmpl-fixture", "object": "chat.completion.chunk", "created": 1,
                "model": "fixture", "choices": [{"index": 0, "delta": content, "finish_reason": reason}],
            }))
        body = ("\n\n".join([*frames, "data: [DONE]", ""]) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(os.environ.get("ROLESHUTTLE_TEST_OPENCODE"), "requires an explicitly selected OpenCode executable")
class BoundSessionSmoke(unittest.TestCase):
    def test_question_review_and_correction_in_one_session(self):
        fixture = test_local_execution.LocalExecutionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        _, snapshot = fixture.model_task()
        responses = [
            ("needs_input", "Which line endings?"), ("returned", fixture.input.read_text()),
            ("returned", fixture.text_patch("src/allowed.txt", "after", "final").decode()),
        ]
        with ExitStack() as stack:
            stage = stack.enter_context(patch.object(local_model, "codex_stage", side_effect=[
                {"model": "example-codex", "effort": "medium", "status": state, "result": value}
                for state, value in responses]))
            stack.enter_context(patch.object(local_panel, "live_snapshot", return_value=snapshot))
            server = stack.enter_context(SettingsServer(0, autonomous_tasks=True))
            model = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), ChatFixture))
            for service in (server, model):
                thread = Thread(target=service.serve_forever, daemon=True)
                thread.start()
                stack.callback(thread.join)
                stack.callback(service.shutdown)
            selected = {"provider":"codex", "model_id":"example-codex", "effort":"medium"}
            stack.enter_context(patch.object(local_panel, "model_route", return_value={"assignment":selected}))
            row = {"boundary":"external", "route":"codex_engineer", "provider":"codex", "model":"example-codex", "effort":"medium"}
            stack.enter_context(patch.object(local_panel.launch_routing, "plan", return_value=[row]))
            env = {**os.environ, **{f"XDG_{key}_HOME": str(fixture.root / key)
                                     for key in ("CONFIG", "DATA", "CACHE", "STATE")}}
            for key in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR"):
                env.pop(key, None)
            folder = fixture.root / "CONFIG/opencode"
            plugins = folder / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "roleshuttle-local-task.js").write_bytes(files("roleshuttle").joinpath("opencode-local-task.mjs").read_bytes())
            config = {"provider": {"fixture": {"npm": "@ai-sdk/openai-compatible", "name": "Fixture",
                      "options": {"baseURL": f"http://127.0.0.1:{model.server_port}/v1", "apiKey": "local-fixture"},
                      "models": {"fixture": {"name": "Fixture", "limit": {"context": 65536, "output": 4096}}}}}}
            (folder / "opencode.json").write_text(json.dumps(config))
            desktop = fixture.root / "desktop.json"
            desktop.write_text(json.dumps({"port": server.server_port}))
            (fixture.root / "panel.cap").write_text(json.dumps({"token": server.token}))
            session = "ses_" + uuid4().hex
            binding = fixture.root / "binding.json"
            binding.write_text(json.dumps({"checkout": str(fixture.repo), "desktop":str(desktop),
                                           "prepare":{"assignment":selected, "project_id":"example", "allowed_paths":["src/"]}}))
            env["ROLESHUTTLE_SESSION_BINDING"] = str(binding)

            def turn(case, sid, message):
                model.case = case
                model.outputs = []
                subprocess.run([env["ROLESHUTTLE_TEST_OPENCODE"], "run", "--standalone", "--session", sid,
                                "--model", "fixture/fixture", "--auto", message],
                               cwd=fixture.repo, env=env, capture_output=True, timeout=90, check=True)
                return model.outputs

            created = turn("prepare", session, "Prepare the approved fixture")
            self.assertIn("task_id", json.loads(created[-1]), created)
            task = json.loads(created[-1])["task_id"]
            request = {"checkout":str(fixture.repo), "session":session, "project_id":"example",
                       "title":"Session test", "prompt":"Approved fixture", "allowed_paths":["src/"], "assignment":selected}
            self.assertEqual(local_panel.action("session-prepare", request)["task_id"], task)
            with self.assertRaises(ValueError):
                local_panel.action("session-prepare", {**request, "prompt":"Changed scope"})
            with self.assertRaises(ValueError):
                local_panel.action("session-task", {"checkout":str(fixture.root), "session":session})
            from roleshuttle.stages import run_stage, stage_items
            from datetime import datetime, timezone
            with patch.dict(os.environ, {"ROLESHUTTLE_PARENT_TASK_ID":task}):
                child = run_stage("fixture", lambda: {"result":"Reviewed"}, record=True, outcome=lambda _: "review")
            published = {item["id"]:item for item in stage_items(datetime.now(timezone.utc))}
            self.assertEqual(published[child["stage_id"]]["parentId"], task)
            self.assertIn("waiting_model_input", str(turn("launch", session, "Launch the approved task")))
            wrong = turn("wrong", "ses_" + uuid4().hex, "Inspect the task")
            self.assertTrue(any("No RoleShuttle task bound" in result for result in wrong))
            answered = turn("question", session, "Answer the pending question with Use LF")
            self.assertTrue(any("Which line endings?" in result for result in answered))
            self.assertIn("Use LF", stage.call_args.args[1])
            self.assertIn("patch_applied", str(turn("apply", session, "Apply in the task worktree")))
            before = inspect_result(task)["fingerprint"]
            selected_diff = inspect_result(task, display_path="src/allowed.txt")
            self.assertEqual(selected_diff["fingerprint"], before)
            self.assertIn("+after", selected_diff["diff"])
            with self.assertRaises(ValueError):
                inspect_result(task, display_path="../unrelated")
            reviewed = turn("review", session, "Review the diff and request Use final")
            self.assertTrue(any(before in result and "+after" in result for result in reviewed))
            self.assertIn("Use final", stage.call_args.args[1])
            self.assertEqual(stage.await_count, 3)
            self.assertEqual(show_task(task)["phase"], "model_revision_ready")
            self.assertIn("patch_applied", str(turn("apply", session, "Apply in the task worktree")))
            after = inspect_result(task)["fingerprint"]
            self.assertNotEqual(before, after)
            final = turn("final", session, "Show the revised changes")
            self.assertTrue(any(after in result and "+final" in result for result in final))
            self.assertTrue(json.loads(final[-1])["check"]["passed"])
            self.assertEqual(stage.await_count, 3)
            with self.assertRaises(ValueError):
                accept_task(task, before)
            decision = accept_task(task, after)["acceptance"]
            self.assertEqual(accept_task(task, after)["acceptance"], decision)
            received = turn("receipt", session, "Read the owner decision")
            self.assertEqual(json.loads(received[-1])["acceptance"], decision)

"""Exercise the optional MCP transport, including the loss of a correction response."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest

import roleshuttle


@unittest.skipUnless(importlib.util.find_spec("mcp"), "install RoleShuttle's mcp extra")
class TaskMCPTests(unittest.TestCase):
    def test_stdio_binds_requests_and_never_retries_an_uncertain_write(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        task = "a" * 32
        fingerprint = "b" * 64
        current = {"id": "replacement", "provider": "opencode_go", "state": "returned",
                   "model": "deepseek-v4.1-flash", "retried_operation_id": "original",
                   "usage": {"billing_source": "go-plus", "balance_cost": 0}}
        first = {"id": "original", "provider": "opencode_go", "model": "glm-5.3-flash",
                 "go_fallback_ready": True, "go_stream": {"response_id": "private-response-id"},
                 "reconciliation": {"finish_reason": "length", "outcome": "terminal_completion",
                                    "source": "original_stream", "billing_source": "go-plus",
                                    "balance_cost": 0, "response_id": "private-response-id"}}
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, body, self.headers["Authorization"], self.headers["Origin"]))
                if self.path.endswith("/revise"):
                    self.close_connection = True
                    return
                payload = json.dumps({"task_id":task, "files":["src/a"], "diff":"+new", "fingerprint":fingerprint,
                                      "reviewable":True, "matches_receipt":True, "truncated":False}).encode()
                if self.path.endswith("/status"):
                    waiting = current["state"] == "needs_input"
                    payload = json.dumps({"task_id":task,"phase":"waiting_model_input" if waiting else "worktree_ready",
                                          "status":"waiting" if waiting else "planned","revision":1,
                                          "model_operation":current, "model_history":[first],
                                          "panel_input":{"origin":{"client":"opencode","session":"ses_fixture",
                                                                   "checkout":"private-path"}}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        async def check(root):
            params = StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "roleshuttle.task_mcp", "--desktop", str(root / "desktop.json"), "--task", task],
                env={**os.environ, "PYTHONPATH": str(Path(roleshuttle.__file__).resolve().parents[1])})
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                self.assertEqual({tool.name for tool in (await client.list_tools()).tools},
                                 {"task_status", "task_diff", "request_revision", "answer_question"})
                status = await client.call_tool("task_status", {})
                summary = status.structured_content or json.loads(status.content[0].text)
                self.assertEqual(summary["source_session"], {"client":"opencode", "session":"ses_fixture"})
                self.assertEqual(summary["fallback"], {"from_model": "glm-5.3-flash",
                                                       "to_model": "deepseek-v4.1-flash", "reason": "length"})
                self.assertNotIn("private-response-id", json.dumps(summary))
                current.update(state="needs_input", question="Which evidence should be shown?")
                waiting = await client.call_tool("task_status", {})
                question = waiting.structured_content or json.loads(waiting.content[0].text)
                self.assertEqual(question["phase"], "waiting_model_input")
                self.assertEqual(question["question"], current["question"])
                self.assertEqual(question["fallback"], summary["fallback"])
                current["state"] = "returned"
                for invalid in ({"id": "unrelated"}, {"go_fallback_ready": False}, {"model": current["model"]},
                                {"go_stream": {"response_id": "unrelated-response"}}):
                    before = first.copy()
                    first.update(invalid)
                    limited = await client.call_tool("task_status", {})
                    self.assertFalse(limited.is_error)
                    self.assertNotIn("fallback", limited.structured_content or json.loads(limited.content[0].text))
                    first.update(before)
                current["usage"] = {"billing_source": "go-plus", "balance_cost": 1}
                limited = await client.call_tool("task_status", {})
                self.assertFalse(limited.is_error)
                self.assertNotIn("fallback", limited.structured_content or json.loads(limited.content[0].text))
                result = await client.call_tool("task_diff", {"path":"src/a"})
                self.assertFalse(result.is_error, result.content)
                value = result.structured_content or json.loads(result.content[0].text)
                self.assertEqual(value["fingerprint"], fingerprint)
                lost = await client.call_tool("request_revision", {"fingerprint":fingerprint, "message":"Revise"})
                self.assertTrue(lost.is_error)
                self.assertIn("Unconfirmed", lost.content[0].text)

        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(folder)
            (root / "desktop.json").write_text(json.dumps({"port":server.server_port}))
            (root / "panel.cap").write_text(json.dumps({"token":"fixture"}))
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                asyncio.run(check(root))
            finally:
                server.shutdown()
                thread.join()
            origin = f"http://127.0.0.1:{server.server_port}"
            self.assertEqual(calls, [
                *(("/api/local/status", {"task_id":task}, "Bearer fixture", origin) for _ in range(7)),
                ("/api/local/diff", {"task_id":task, "path":"src/a"}, "Bearer fixture", origin),
                ("/api/local/revise", {"task_id":task, "fingerprint":fingerprint, "message":"Revise"},
                 "Bearer fixture", origin)])

    def test_client_acceptance_needs_an_affirmative_form_and_the_confirmed_run(self):
        from mcp import ClientSession, StdioServerParameters, types
        from mcp.client.stdio import stdio_client

        task, fp = "a" * 32, "b" * 64
        record = {"task_id":task, "phase":"patch_applied", "status":"review", "revision":1, "contract":{},
                  "check_receipt":{"id":"run-1", "fingerprint":fp, "passed":True}}
        writes = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/local/accept":
                    writes.append(body)
                    record["acceptance"] = {"check_run_id":"run-1", "fingerprint":fp, "accepted_at":"fixture"}
                payload = json.dumps(record).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        async def exercise(root):
            decision = types.ElicitResult(action="decline")
            questions = []

            async def confirm(_ctx, form):
                self.assertEqual(set(form.requested_schema), {"type", "properties", "required"})
                questions.append(form.message)
                return decision

            params = StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "roleshuttle.task_mcp", "--desktop", str(root/"desktop.json"), "--task", task, "--client-acceptance"],
                env={**os.environ, "PYTHONPATH":str(Path(roleshuttle.__file__).resolve().parents[1])})
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer, elicitation_callback=confirm) as client:
                await client.initialize()
                async def ask():
                    return await client.call_tool("request_acceptance", {"fingerprint":fp})
                record["contract"]["acceptance_mode"] = "project"
                self.assertTrue((await ask()).is_error)
                self.assertFalse(questions)
                record["contract"].clear()
                for decision in (types.ElicitResult(action="decline"), types.ElicitResult(action="cancel"),
                                 types.ElicitResult(action="accept", content={"approve":False})):
                    self.assertFalse((await ask()).is_error)
                    self.assertFalse(writes)
                decision = types.ElicitResult(action="accept", content={"approve":True})
                self.assertFalse((await ask()).is_error)
                self.assertFalse((await ask()).is_error)
                self.assertEqual(writes, [{"task_id":task, "fingerprint":fp, "check_run_id":"run-1"}])
                self.assertEqual(len(questions), 4)
                self.assertTrue(all(task in q and fp in q and "run-1" in q for q in questions))

        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(folder)
            (root/"desktop.json").write_text(json.dumps({"port":server.server_port}))
            (root/"panel.cap").write_text(json.dumps({"token":"fixture"}))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                asyncio.run(exercise(root))
            finally:
                server.shutdown()
                thread.join()

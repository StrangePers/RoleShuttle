import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from roleshuttle.mcp_tools import WorkflowTools


class WorkflowToolsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = self.root / "checkout"
        self.profile = self.root / "profile"
        self.checkout.mkdir()
        self.profile.mkdir()
        self.desktop = self.root / "desktop.json"
        self.desktop.write_text(json.dumps({"python": sys.executable, "profile": str(self.profile)}), encoding="utf-8")
        self.tools = WorkflowTools(self.checkout, self.desktop)
        self.workflow = self.tools.begin()["workflow_id"]

    def receipt(self, kind, **extra):
        identity = {"reviewer": "a", "implementer": "b", "application": "c"}[kind] * 64
        data = dict(id=identity, state="completed", role=kind, session=self.workflow, diff_sha256="d" * 64)
        if kind != "application":
            data.update(provider="opencode_go", assigned={"provider": "opencode_go", "model_id": "role-model"},
                        returned_model="role-model", response_id="fixture", finish_reason="stop",
                        usage={"billing_source": "go-plus", "balance_cost": 0},
                        allow_extra_usage=False, provider_useBalance=False)
        return {**data, **extra}

    def save_receipt(self, kind, record):
        path = self.profile / (kind + "-receipts") / (record["id"] + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")

    def response(self, result):
        return subprocess.CompletedProcess([], 0, json.dumps(result), "")

    def test_review_uses_only_the_pinned_checkout_and_runtime(self):
        with (patch.dict("os.environ", {"ROLESHUTTLE_OPENCODE_GO_KEY": "ambient",
                                        "AGENT_CONSOLE_EXTRA_USAGE": "1"}),
              patch("roleshuttle.mcp_tools.subprocess.run", return_value=self.response(self.receipt("reviewer"))) as run):
            answer = self.tools.review(self.workflow)
        self.assertEqual(answer["id"], "a" * 64)
        args = run.call_args.args[0]
        self.assertEqual(args, [str(Path(sys.executable).resolve()), "-I", "-B", "-m",
                                "roleshuttle.opencode.request_review", str(self.checkout), self.workflow])
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["ROLESHUTTLE_HOME"], str(self.profile))
        self.assertEqual(env["ROLESHUTTLE_DESKTOP_DESCRIPTOR"], str(self.desktop))
        self.assertEqual(env["AGENT_CONSOLE_EXTRA_USAGE"], "0")
        self.assertNotIn("ROLESHUTTLE_OPENCODE_GO_KEY", env)

    def test_references_are_bound_to_the_same_workflow(self):
        source = self.receipt("reviewer", session=self.tools.begin()["workflow_id"])
        self.save_receipt("review", source)
        with patch("roleshuttle.mcp_tools.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "workflow"):
                self.tools.correct(self.workflow, source["id"])
            with self.assertRaisesRegex(ValueError, "receipt"):
                self.tools.apply(self.workflow, "../../desktop.json")
        run.assert_not_called()

    def test_same_workflow_can_continue_from_another_stdio_process(self):
        source = self.receipt("reviewer")
        self.save_receipt("review", source)
        worker = self.receipt("implementer", source_review=source["id"], diff="approved change",
                              original_response="raw response must stay private")
        self.save_receipt("correction", worker)
        resumed = WorkflowTools(self.checkout, self.desktop)
        with patch("roleshuttle.mcp_tools.subprocess.run", side_effect=[
            self.response(worker), self.response({**source, "correction_receipt": worker["id"]}),
            self.response(self.receipt("application", review_receipt=source["id"])),
        ]) as run:
            proposed = resumed.correct(self.workflow, source["id"])
            resumed.review(self.workflow, worker["id"])
            resumed.apply(self.workflow, source["id"])
        self.assertEqual(proposed["diff"], "approved change")
        self.assertNotIn("original_response", proposed)
        self.assertEqual([call.args[0][-2:] for call in run.call_args_list], [
            [self.workflow, source["id"]], ["--correction-receipt", worker["id"]],
            [self.workflow, source["id"]],
        ])

    def test_timeout_keeps_workflow_and_never_retries_automatically(self):
        with patch("roleshuttle.mcp_tools.subprocess.run", side_effect=subprocess.TimeoutExpired([], 300)) as run:
            with self.assertRaisesRegex(ValueError, "same workflow"):
                self.tools.review(self.workflow)
        run.assert_called_once()

    def test_followup_is_bound_to_the_final_rejection_receipt(self):
        denial = self.receipt("reviewer", decision="request_changes", correction_receipt="b" * 64)
        self.save_receipt("review", denial)
        followup = self.receipt("implementer", source_review="e" * 64, rejected_review=denial["id"])
        with patch("roleshuttle.mcp_tools.subprocess.run", side_effect=[
            self.response(followup), self.response({**followup, "rejected_review": "f" * 64}),
        ]):
            result = self.tools.correct(self.workflow, denial["id"])
            self.assertEqual(result["rejected_review"], denial["id"])
            with self.assertRaisesRegex(ValueError, "Unverified"):
                self.tools.correct(self.workflow, denial["id"])

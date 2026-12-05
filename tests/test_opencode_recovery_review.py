from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from roleshuttle.local_tasks import register_project
from roleshuttle.model_settings import save_settings
from roleshuttle.opencode import apply_approved, preapply_checks, request_correction as correction, request_review as review


class RecoveryReviewTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(temp)
        self.failed = {"id": "a" * 64, "passed": False, "checks": [
            {"id": "missing-reading-returns-false", "status": "failed", "exit_code": 1},
        ]}
        self.view = {
            "source_diff": "original diff", "source_findings": "original findings",
            "source_review": "b" * 64, "diff": "correction diff",
            "fingerprint": "snapshot", "files": ["window.py"],
            "failed_acceptance_receipt": self.failed,
        }

    def test_final_review_submits_and_records_verified_recovery_context(self):
        assignment = {"provider": "opencode_go", "model_id": "reviewer"}
        with ExitStack() as stack:
            def mock(name, **kwargs):
                return stack.enter_context(patch.object(review, name, **kwargs))

            stack.enter_context(patch.object(correction, "corrected_view", return_value=(
                {"id": "project", "revision": "revision"}, "base", self.view,
            )))
            stack.enter_context(patch.dict(review.os.environ, {"ROLESHUTTLE_DESKTOP_DESCRIPTOR": "desktop.json"}))
            stack.enter_context(patch.object(review.os, "chdir"))
            stack.enter_context(patch.object(review.runpy, "run_path", return_value={
                "settings": {"opencode": "fixture"}, "load_go_key": lambda executable: None,
            }))
            stack.enter_context(patch.object(review.model_settings, "read_settings", return_value={
                "settings": {"roles": {"reviewer": assignment}},
            }))
            stack.enter_context(patch.object(review.advanced_settings, "enforce_go"))
            mock("configured_stage")
            mock("ReviewStage")
            mock("review_epoch", return_value="c" * 32)
            mock("profile_home", return_value=self.directory)
            submit = mock("submit_review")
            review.run(self.directory, "session", correction_receipt="d" * 64)
        submit.assert_called_once()
        _, receipt, _, _, prompt = submit.call_args.args
        payload = json.loads(prompt.split("\n", 1)[1])
        self.assertEqual(payload["failed_acceptance_receipt"], self.failed)
        self.assertEqual(payload["original_diff_base_to_reviewed_candidate"], self.view["source_diff"])
        self.assertEqual(payload["findings_on_original_diff"], self.view["source_findings"])
        self.assertEqual(payload["correction_diff_reviewed_candidate_to_final_candidate"], self.view["diff"])
        self.assertEqual(receipt["failed_check_receipt"], self.failed["id"])
        self.assertEqual(receipt["prompt_sha256"], review.digest(prompt))

    def test_legacy_final_receipt_reconstructs_original_prompt(self):
        ordinary = {name: value for name, value in self.view.items() if name != "failed_acceptance_receipt"}
        old_prompt = review.rereview_prompt("base", ordinary)
        self.assertEqual(review.recorded_rereview_prompt("base", self.view, {}), old_prompt)
        self.assertNotIn("failed_acceptance_receipt", old_prompt)
        with self.assertRaisesRegex(ValueError, "Failed check"):
            review.recorded_rereview_prompt("base", self.view, {"failed_check_receipt": "e" * 64})

    def test_corrected_view_rejects_receipt_from_different_failure(self):
        cid = "d" * 64
        path = self.directory / "correction.json"
        receipt = {
            "id": cid, "state": "completed", "session": "session", "source_review": self.view["source_review"],
            "failed_check_receipt": self.failed["id"], "failed_check_ids": ["missing-reading-returns-false"],
            "failed_check_sha256": correction.failed_check_digest(self.failed),
        }
        with (patch.object(correction, "receipt_path", return_value=path),
              patch.object(correction, "source", return_value=({}, {}, "base", {})),
              patch.object(correction, "failed_acceptance", return_value=self.failed)):
            for mismatched, message in [
                ({"failed_check_receipt": "e" * 64}, "receipt does not match"),
                ({"failed_check_ids": ["different-check"]}, "receipt does not match"),
                ({"failed_check_sha256": "f" * 64}, "evidence changed"),
            ]:
                with self.subTest(mismatched=mismatched):
                    path.write_text(json.dumps({**receipt, **mismatched}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "Failed check " + message):
                        correction.corrected_view(self.directory, "session", cid)

    def test_final_rejection_is_handed_off_from_the_corrected_candidate(self):
        root = self.directory.resolve()
        checkout, profile = root / "project", root / "profile"
        checkout.mkdir()
        profile.mkdir()
        initial_cwd = Path.cwd()
        self.addCleanup(os.chdir, initial_cwd)
        desktop = root / "desktop.py"
        desktop.write_text('settings = {"opencode": "fixture"}\ndef load_go_key(_): pass\n', encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {"ROLESHUTTLE_HOME": str(profile),
                                                "ROLESHUTTLE_DESKTOP_DESCRIPTOR": str(desktop.with_suffix(".json"))}))
        def git(*args):
            subprocess.run(["git", "-C", str(checkout), "-c", "core.autocrlf=false",
                            "-c", "core.hooksPath=" + os.devnull, *args], check=True, capture_output=True)
        git("init", "-q")
        git("config", "core.autocrlf", "false")
        target = checkout / "window.py"
        target.write_bytes(b"values = (0, 0)\n")
        git("add", "window.py")
        git("-c", "user.name=RoleShuttle test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        target.write_bytes(b"values = (1, 1)\n")
        register_project({
            "id": "test-project", "repository": str(checkout), "allowed_paths": ["window.py"],
            "external_code_allowed": True, "worktrees_allowed": True, "automatic_cloud": ["opencode_go"],
            "checks": [{"id": "values", "argv": [sys.executable, "-B", "-c",
                                               "from window import values; assert values == (2, 3)"]}],
        }, "empty")
        save_settings({"roles": {role: {"provider": "opencode_go", "model_id": role}
                                 for role in ("reviewer", "implementer")}, "lanes": {}}, "empty")
        advanced = review.advanced_settings.defaults()
        advanced["fallbacks"]["roles"] = {
            "reviewer": [{"provider": "opencode_go", "model_id": "qwen4-max"}],
            "implementer": [{"provider": "opencode_go", "model_id": "deepseek-v4.1-flash"}],
        }
        review.advanced_settings.save(advanced, "empty")

        def edit(old, new):
            return json.dumps([{"path": "window.py", "old": old, "new": new}])

        replies = iter([
            "Change the first value to 2.",
            edit("(1, 1)", "(2, 1)"),
            json.dumps({"decision": "request_changes", "review": "The second value must be 3. Preserve the first."}),
            edit("(2, 1)", "(2, 3)"),
            json.dumps({"decision": "approve", "review": "Both values are correct."}),
        ])
        prompts = []

        class Stage:
            finish_reason = "stop"
            task_timeout = 150

            def __init__(self, key):
                self.key = key

            def check_model(self, _):
                pass

            def authorize(self):
                pass

            def complete(self, key, model, prompt, **kwargs):
                self.identity = key
                self.returned_model = model
                if model in {"reviewer", "implementer"}:
                    raise review.GoTerminalLength({
                        "response_id": key, "finish_reason": "length",
                        "billing_source": "go-plus", "balance_cost": 0,
                    })
                prompts.append(prompt)
                return {"status": "returned", "result": next(replies),
                        "usage": {"billing_source": "go-plus", "balance_cost": 0}}

        with (patch.object(review, "ReviewStage", Stage), patch.object(review, "configured_stage"),
              patch.object(correction, "configured_stage")):
            initial = review.run(checkout, "session")
            first = correction.run(checkout, "session", initial["id"])
            denied = review.run(checkout, "session", correction_receipt=first["id"])
            with self.assertRaisesRegex(ValueError, "approval is required"):
                apply_approved.apply(checkout, "session", denied["id"])
            with self.assertRaisesRegex(ValueError, "belong to this session"):
                correction.run(checkout, "another-session", denied["id"])
            path = correction.receipt_path("review", denied["id"])
            path.write_text(json.dumps({**denied, "snapshot_fingerprint": "tampered"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "rejected candidate or final review evidence changed"):
                correction.run(checkout, "session", denied["id"])
            path.write_text(json.dumps(denied), encoding="utf-8")
            followup = correction.run(checkout, "session", denied["id"])
            self.assertEqual(correction.run(checkout, "session", denied["id"]), followup)
            self.assertEqual(target.read_bytes(), b"values = (1, 1)\n")
            self.assertEqual(followup["rejected_review"], denied["id"])
            self.assertEqual(followup["source_review"], initial["id"])
            self.assertIn(denied["review"], prompts[-1])
            self.assertIn("(2, 1)", prompts[-1])
            check = preapply_checks.check_candidate(checkout, "session", followup["id"])
            with self.assertRaisesRegex(ValueError, "does not match"):
                review.run(checkout, "session", correction_receipt=first["id"], check_receipt=check)
            final = review.run(checkout, "session", correction_receipt=followup["id"], check_receipt=check)
            self.assertEqual(final["current_check_receipt"], check)
            self.assertIn("verified_checks_on_final_candidate", prompts[-1])
            self.assertEqual(final["rejected_review"], denied["id"])
            self.assertIn(denied["review"], prompts[-1])
            self.assertEqual((initial["returned_model"], followup["returned_model"], final["returned_model"]),
                             ("qwen4-max", "deepseek-v4.1-flash", "qwen4-max"))
            self.assertEqual(final["go_failure"]["model_id"], "reviewer")
            self.assertEqual(followup["go_failure"]["model_id"], "implementer")
            with self.assertRaisesRegex(ValueError, "Unverified primary Go failure"):
                apply_approved.confirm({**final, "go_failure": {**final["go_failure"], "balance_cost": 1}}, "reviewer")
            self.assertEqual(review.run(checkout, "session", correction_receipt=followup["id"],
                                        check_receipt=check), final)
            result = apply_approved.apply(checkout, "session", final["id"])
        self.assertEqual(len(prompts), 5)
        self.assertEqual(result["diff_sha256"], final["diff_sha256"])
        self.assertEqual(target.read_bytes(), b"values = (2, 3)\n")

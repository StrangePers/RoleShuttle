from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from roleshuttle.opencode import request_correction as correction, request_review as review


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

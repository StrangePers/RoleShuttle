from http.client import IncompleteRead
import io
import json
from pathlib import Path
import socket
import tempfile
import time
from urllib.error import HTTPError, URLError
import unittest
from unittest.mock import Mock

from roleshuttle.opencode import request_review as review


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name).resolve() / "review-receipts"
        folder.mkdir()
        self.path = folder / ("a" * 64 + ".json")
        self.calls = []

    def submit(self, outcome, *, prompt="review", authorize=True):
        stage = review.ReviewStage("fake")
        if authorize:
            stage.authorized_at = time.monotonic()
        def transport(request, **kwargs):
            self.calls.append((request.get_method(), request.get_header("X-opencode-session")))
            self.assertEqual("requesting", self.read()["state"])
            if isinstance(outcome, Exception):
                raise outcome
            if hasattr(outcome, "read"):
                return outcome
            return io.BytesIO(json.dumps(outcome).encode())
        stage.open_request = transport
        record = dict(id="a"*64, state="requesting", started=review.now(),
                      correction_receipt="b"*64, prompt_sha256=review.digest(prompt))
        return review.submit_review(self.path, record, stage, "kimi-test", prompt)

    def read(self):
        return json.loads(self.path.read_bytes())

    def response(self):
        return {"model":"kimi-test","id":"completion-test",
                "choices":[{"finish_reason":"stop","message":{"content":'{"decision":"approve","review":"OK"}'}}],
                "usage":{"opencode":{"billing_source":"go-plus"},"cost":0}}

    def test_go_output_limit_defaults_and_explicit_override(self):
        bodies = []
        for parameters in ({}, {"max_output_tokens": 16384}):
            stage = review.ReviewStage("fake")
            stage.authorized_at = time.monotonic()

            def transport(request, **kwargs):
                bodies.append(json.loads(request.data))
                return io.BytesIO(json.dumps(self.response()).encode())

            stage.open_request = transport
            stage.complete("fixture", "kimi-test", "review", **parameters)
        self.assertEqual([8192, 16384], [body["max_tokens"] for body in bodies])
        self.assertEqual({body["model"] for body in bodies}, {"kimi-test"})

    def test_terminal_failure_switches_only_once_and_replays_the_saved_review(self):
        primary = review.ReviewStage("fake")
        primary.authorized_at = time.monotonic()
        primary.open_request = Mock(return_value=io.BytesIO(json.dumps({
            **self.response(), "choices": [{"finish_reason": "length"}],
        }).encode()))
        backup = review.ReviewStage("fake")
        backup.authorized_at = time.monotonic()
        calls = []
        def complete_backup(request, **kwargs):
            calls.append(request.get_header("X-opencode-session"))
            receipt = self.read()
            self.assertEqual(receipt["state"], "requesting")
            self.assertEqual(receipt["go_failure"]["response_id"], "completion-test")
            self.assertEqual(receipt["go_fallback"]["model_id"], "backup-test")
            return io.BytesIO(json.dumps({
                **self.response(), "model": "backup-test", "id": "backup-completion",
            }).encode())
        backup.open_request = complete_backup
        prompt = "review"
        record = dict(id="a"*64, state="requesting", started=review.now(), role="reviewer",
                      assigned={"provider": "opencode_go", "model_id": "kimi-test"},
                      correction_receipt="b"*64, prompt_sha256=review.digest(prompt))
        admit = Mock(return_value=("backup-test", backup, "routing-revision"))
        result = review.submit_review(self.path, record.copy(), primary, "kimi-test", prompt, admit_fallback=admit)
        self.assertEqual("backup-test", result["returned_model"])
        self.assertEqual("approve", result["decision"])
        self.assertEqual(result, review.submit_review(
            self.path, record.copy(), primary, "kimi-test", prompt, admit_fallback=admit))
        admit.assert_called_once()
        self.assertEqual(1, len(calls))
        self.assertNotEqual(calls[0], record["id"])

    def test_both_models_reach_output_cap_without_a_third_submission(self):
        def limited_stage(model, response_id):
            stage = review.ReviewStage("fake")
            stage.authorized_at = time.monotonic()
            stage.open_request = Mock(return_value=io.BytesIO(json.dumps({
                **self.response(), "model": model, "id": response_id,
                "choices": [{"finish_reason": "length"}],
            }).encode()))
            return stage

        primary = limited_stage("kimi-test", "primary-completion")
        backup = limited_stage("backup-test", "backup-completion")
        admit = Mock(return_value=("backup-test", backup, "routing-revision"))
        prompt = "review"
        record = dict(id="a" * 64, state="requesting", started=review.now(),
                      prompt_sha256=review.digest(prompt))

        with self.assertRaises(review.GoTerminalLength):
            review.submit_review(self.path, record.copy(), primary, "kimi-test", prompt, admit_fallback=admit)
        receipt = self.read()
        self.assertEqual(receipt["state"], "terminal_failure")
        for field, response_id in (("go_failure", "primary-completion"),
                                   ("fallback_failure", "backup-completion")):
            self.assertEqual(receipt[field]["response_id"], response_id)
            self.assertEqual(receipt[field]["finish_reason"], "length")
            self.assertEqual(receipt[field]["balance_cost"], 0)

        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "requires reconciliation"):
            review.submit_review(self.path, record.copy(), primary, "kimi-test", prompt, admit_fallback=admit)
        self.assertEqual(before, self.path.read_bytes())
        admit.assert_called_once()
        primary.open_request.assert_called_once()
        backup.open_request.assert_called_once()

    def test_pre_send_network_failures_then_completed_receipt_replay(self):
        for error, reason in ((ConnectionRefusedError(), "connection_refused"),
                              (socket.gaierror(socket.EAI_AGAIN, "temporary"), "temporary_dns_failure")):
            with self.assertRaisesRegex(ValueError, "was not sent"):
                self.submit(URLError(error))
            self.assertEqual("not_sent", self.read()["state"])
            self.assertEqual(reason, self.read()["failure"])
        result = self.submit(self.response())
        self.assertEqual("approve", result["decision"])
        self.assertEqual(3, result["attempt"])
        self.assertEqual("temporary_dns_failure", result["last_pre_send_failure"])
        self.assertEqual(result, self.submit(AssertionError("unexpected replay")))
        self.assertEqual([("POST", "a"*64)]*3, self.calls)

    def test_expired_admission_is_retryable(self):
        with self.assertRaisesRegex(ValueError,"was not sent"):
            self.submit(None, authorize=False)
        self.assertEqual([], self.calls)
        self.assertEqual("local_admission", self.read()["failure"])
        self.assertEqual(2, self.submit(self.response())["attempt"])

    def test_timeout_and_uncertain_responses_are_reserved(self):
        for error in (URLError(TimeoutError()), URLError(ConnectionResetError()),
                      HTTPError(review.COMPLETIONS, 503, "failed", {}, None), {}):
            with self.subTest(error=error):
                if self.path.exists():
                    self.path.unlink()
                self.calls.clear()
                with self.assertRaises(Exception):
                    self.submit(error)
                self.assertEqual("unconfirmed", self.read()["state"])
                with self.assertRaisesRegex(ValueError,"requires reconciliation"):
                    self.submit(self.response())
                self.assertEqual(1, len(self.calls))

    def test_truncated_response_body_without_completion_id_is_not_resubmitted(self):
        class TruncatedBody(io.BytesIO):
            def read(self, size=-1):
                raise IncompleteRead(b'{"choices":', 100)

        with self.assertRaises((IncompleteRead, ValueError)):
            self.submit(TruncatedBody())

        receipt = self.read()
        self.assertEqual("unconfirmed", receipt["state"])
        self.assertIsNone(receipt["response_id"])
        with self.assertRaisesRegex(ValueError, "requires reconciliation"):
            self.submit(self.response())
        self.assertEqual([("POST", "a" * 64)], self.calls)

    def test_recovery_fetches_original_completion_without_post(self):
        self.check_lookup(valid_billing=True)

    def test_unverified_billing_cannot_recover_review(self):
        self.check_lookup(valid_billing=False)

    def check_lookup(self, *, valid_billing):
        stage = review.ReviewStage("fake")
        record = dict(id="a"*64, state="requesting", started=review.now(),
                      correction_receipt="b"*64, prompt_sha256=review.digest("review"))
        review.save(self.path, dict(record, state="unconfirmed", response_id="completion-test"))
        retrieved = dict(self.response(), object="chat.completion")
        if not valid_billing:
            del retrieved["usage"]
        def read_only(request, **kwargs):
            self.assertEqual("GET", request.get_method())
            self.calls.append(request.full_url)
            data = retrieved if request.full_url.endswith("/completion-test") else {"useBalance": False}
            return io.BytesIO(json.dumps(data).encode())
        stage.open_request = read_only
        if valid_billing:
            receipt = review.submit_review(self.path, record, stage, "kimi-test", "review")
            self.assertEqual("approve", receipt["decision"])
            self.assertEqual("completion-test", receipt["response_id"])
            self.assertTrue(receipt["recovered_by_lookup"])
        else:
            with self.assertRaisesRegex(ValueError, "requires reconciliation"):
                review.submit_review(self.path, record, stage, "kimi-test", "review")
            self.assertEqual("unconfirmed", self.read()["state"])
        self.assertEqual(2, len(self.calls))
        self.assertEqual(review.COMPLETIONS + "/completion-test", self.calls[-1])

    def test_changed_prompt_cannot_replay_unsent_receipt(self):
        with self.assertRaisesRegex(ValueError,"was not sent"):
            self.submit(None, authorize=False)
        with self.assertRaisesRegex(ValueError,"different context"):
            self.submit(self.response(), prompt="different")
        self.assertEqual([], self.calls)

    def test_crash_reservation_and_concurrent_lock_block_a_second_request(self):
        with review._operation_lock(self.path.parent.parent,"opencode-review-"+"a"*64):
            with self.assertRaisesRegex(ValueError,"operation is in progress"):
                self.submit(self.response())
        review.save(self.path,dict(id="a"*64,state="requesting",correction_receipt="b"*64,
                                   prompt_sha256=review.digest("review")))
        with self.assertRaisesRegex(ValueError,"requires reconciliation"):
            self.submit(self.response())
        self.assertEqual([],self.calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)

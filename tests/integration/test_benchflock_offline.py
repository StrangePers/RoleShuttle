"""Opt-in BenchFlock loopback to RoleShuttle acceptance fixture."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("BENCHFLOCK_OFFLINE_FIXTURE"),
                                reason="requires BenchFlock's loopback test fixture")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verified_patch(expected, receipt, data, *, confirmed_cancel=False):
    """Pilot handoff validator. The installed model adapter does not import receipts."""
    if confirmed_cancel:
        raise ValueError("job cancellation was confirmed")
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("receipt binding mismatch")
    if receipt.get("state") != "succeeded":
        raise ValueError("remote job is not successful")
    if (receipt.get("artifact_sha256") != digest(data)
            or receipt.get("diff_sha256") != digest(data)):
        raise ValueError("artifact or diff digest mismatch")
    return data


@pytest.mark.parametrize("cancel", [False, True], ids=["accepted", "late-success-after-cancel"])
def test_benchflock_offline_receipt_to_acceptance(env, tmp_path, monkeypatch, cancel):
    from agent_mesh import submitintent
    from agent_mesh.client import Unreachable
    from agent_mesh.gitpack import make_bundle
    from agent_mesh.requestjournal import RequestJournal
    from agent_mesh.submission import SubmissionError
    from roleshuttle.local_acceptance import accept_task, check_task
    from roleshuttle.local_execution import execute_patch
    from roleshuttle.local_tasks import prepare_task, register_project
    from roleshuttle.local_worktrees import create_worktree

    monkeypatch.setenv("ROLESHUTTLE_HOME", str(tmp_path / "rs-profile"))
    repo = tmp_path / "shared"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    path = repo / "result.txt"
    path.write_bytes(b"before\n")
    git(repo, "add", "result.txt")
    git(repo, "-c", "user.name=Offline", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    path.write_bytes(b"after\n")
    patch = git(repo, "diff", "--binary")
    git(repo, "restore", "result.txt")
    register_project({
        "id": "offline", "repository": str(repo), "allowed_paths": ["result.txt"],
        "worktrees_allowed": True,
        "checks": [{"id": "content", "argv": [sys.executable, "-B", "-c",
                   "from pathlib import Path; assert Path('result.txt').read_bytes() == b'after\\n'"],
                   "timeout": 30}],
    }, "empty")
    task = prepare_task({"project_id": "offline", "title": "Offline receipt integration",
                         "mode": "write", "allowed_paths": ["result.txt"]})
    target = Path(create_worktree(task["task_id"])["worktree"])
    peer = env.client()
    post = peer.submit_envelope
    submissions = []

    def lose_after_commit(envelope, **kwargs):
        submissions.append(envelope.request_id)
        post(envelope, **kwargs)
        raise Unreachable("fixture drops the committed response")

    monkeypatch.setattr(peer, "submit_envelope", lose_after_commit)
    with RequestJournal(tmp_path / "bridge.sqlite", create=True) as journal:
        request = submitintent.prepare_intent(journal, peer, operation="build", repo=repo,
            payload={"project": "demo", "sha": base, "args": [":app:assembleDebug"],
                     "build_mode": "debug"}, require_durable=True)
        local = {"task_id": task["task_id"], "attempt_id": uuid4().hex,
                 "request_id": request["request_id"], "base": base}
        bundle = tmp_path / "source.bundle"
        make_bundle(repo, base, [], bundle)
        with pytest.raises(SubmissionError):
            submitintent.dispatch_intent(journal, peer, request,
                                         upload=lambda: peer.upload_bundle("demo", bundle))
        pending = journal.get(local["request_id"])
        assert pending["state"] == "submission_unknown"
        assert (target / "result.txt").read_bytes() == b"before\n"
        for _ in range(2):
            reconciled = submitintent.reconcile_intent(journal, peer, pending)
            assert reconciled["status"] == "accepted"
            binding = reconciled["binding"]
        assert submissions == [local["request_id"]] and len(env.store.list()) == 1
        assert binding["request_id"] == local["request_id"]
        assert journal.get(local["request_id"])["job_id"] == binding["job"]
        expected = {**local, "job_id": binding["job"]}
        receipt = {**expected, "state": "succeeded", "artifact_sha256": digest(patch),
                   "diff_sha256": digest(patch)}

        for field in (*expected, "artifact_sha256", "diff_sha256"):
            with pytest.raises(ValueError):
                verified_patch(expected, {**receipt, field: "other"}, patch)
        for state in ("refused", "submission_unknown", "cancelled"):
            with pytest.raises(ValueError):
                verified_patch(expected, {**receipt, "state": state}, patch)
        with pytest.raises(ValueError):
            verified_patch(expected, receipt, patch + b"x")
        assert git(target, "status", "--porcelain") == b""
        if cancel:
            cancellation = peer.cancel_scoped(binding["job"], binding["store_id"])
            assert cancellation["acknowledged"] and cancellation["state"] == "cancelled"
            readback = peer.cancellation_status(binding["job"], binding["store_id"])
            assert readback["acknowledged"] and readback["state"] == "cancelled"
            with pytest.raises(ValueError, match="cancellation was confirmed"):
                verified_patch(expected, receipt, patch, confirmed_cancel=readback["acknowledged"])
            assert git(target, "status", "--porcelain") == b""
            return
        # The executor is a loopback test process. The diff artifact is a fixture.
        artifact = tmp_path / "returned.patch"
        artifact.write_bytes(verified_patch(expected, receipt, patch))
        applied = execute_patch(task["task_id"], artifact)
        fingerprint = applied["attempts"][-1]["receipt"]["fingerprint"]
        with pytest.raises(ValueError):
            accept_task(task["task_id"], fingerprint)
        checks = check_task(task["task_id"], fingerprint)["check_receipt"]
        assert checks["passed"]
        with pytest.raises(ValueError):
            accept_task(task["task_id"], fingerprint, expected_check_run=uuid4().hex)
        accepted = accept_task(task["task_id"], fingerprint, expected_check_run=checks["id"])
        assert accepted["status"] == "accepted"
        assert accepted["acceptance"]["fingerprint"] == fingerprint
        assert (target / "result.txt").read_bytes() == b"after\n"
        assert accept_task(task["task_id"], fingerprint, expected_check_run=checks["id"])["acceptance"] == accepted["acceptance"]

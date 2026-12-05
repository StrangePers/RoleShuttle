"""Opt-in import of a real BenchFlock runner bundle into RoleShuttle."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("BENCHFLOCK_OFFLINE_FIXTURE"),
                                reason="requires BenchFlock loopback executor and installed Mesh CLI")


def test_manager_restart_to_roleshuttle_acceptance(tmp_path, monkeypatch, capsys):
    from conftest import Env, make_repo
    from agent_mesh.requestjournal import RequestJournal
    from roleshuttle.cli import main
    from roleshuttle.local_tasks import register_project, prepare_task
    from roleshuttle.local_worktrees import create_worktree

    env = Env(tmp_path, monkeypatch, agent=True)
    try:
        repo = tmp_path / "source"
        make_repo(repo)
        brief = tmp_path / "brief.md"
        brief.write_text("# Update README\n", encoding="utf-8")
        monkeypatch.setenv("FAKE_OC_EDIT", "README.md")
        monkeypatch.setenv("ROLESHUTTLE_HOME", str(tmp_path / "role-profile"))
        env.scheduler.start()
        config = env.manager_config(repo)[1]
        submit = """
import sys
from agent_mesh.cli import main
from agent_mesh.client import ExecutorClient, Unreachable
original = ExecutorClient.submit_envelope
def lost(self, envelope, **kwargs):
    original(self, envelope, **kwargs)
    raise Unreachable('accepted response lost')
ExecutorClient.submit_envelope = lost
raise SystemExit(main(sys.argv[1:]))
"""
        first = subprocess.Popen([sys.executable, "-B", "-c", submit, "--config", config,
                                  "agent", "demo", "h", "--brief", str(brief)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        logs = first.communicate(timeout=90)
        assert first.returncode == 3, logs
        journal_path = env.state_dir / "requests.sqlite"
        with RequestJournal(journal_path, read_only=True, deadline=time.monotonic() + 5) as journal:
            row, = journal.pending()
            assert row["state"] == "submission_unknown"
            request_id = row["request_id"]
        manager = """
import sys
from agent_mesh.cli import main
from agent_mesh.client import ExecutorClient
def forbid_resubmission(*args, **kwargs):
    raise AssertionError('recovery must never submit an agent request')
ExecutorClient.submit_envelope = forbid_resubmission
raise SystemExit(main(sys.argv[1:]))
"""
        second = subprocess.Popen([sys.executable, "-B", "-c", manager, "--config", config,
                                   "reconcile", request_id], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        logs = second.communicate(timeout=90)
        assert second.returncode == 0 and second.pid != first.pid, logs
        assert len(env.store.list()) == 1
        with RequestJournal(journal_path, read_only=True, deadline=time.monotonic() + 5) as journal:
            reconciled = journal.get(request_id)
        job = reconciled["job_id"]
        completed = subprocess.run([sys.executable, "-B", "-c", manager, "--config", config,
                                    "wait", job, "--no-notify", "--poll", "0.1"],
                                   capture_output=True, check=True, timeout=90)
        assert completed.returncode == 0
        assert env.store.get(job).state == "succeeded"

        register_project({"id": "benchflock", "repository": str(repo), "allowed_paths": ["README.md"],
            "worktrees_allowed": True, "checks": [{"id": "readme", "argv": [sys.executable, "-B", "-c",
                "from pathlib import Path; assert Path('README.md').stat().st_size > 0"], "timeout": 30}]}, "empty")
        task = prepare_task({"project_id": "benchflock", "title": "BenchFlock agent result",
                             "mode": "write", "allowed_paths": ["README.md"]})
        task_id = task["task_id"]
        target = Path(create_worktree(task_id)["worktree"])
        command = ["local-task", "import-benchflock", task_id, "--manager-config", config, "--request-id"]
        assert main([*command, str(uuid4())]) != 0
        capsys.readouterr()
        assert subprocess.check_output(["git", "-C", str(target), "status", "--porcelain"]) == b""
        assert main([*command, request_id]) == 0
        imported = json.loads(capsys.readouterr().out)
        attempt = imported["attempts"][-1]
        binding = attempt["benchflock_source"]
        assert binding["request_id"] == request_id and binding["job_id"] == job
        assert binding["base_revision"] == reconciled["payload"]["sha"]
        assert len(binding["artifact_sha256"]) == 64 and len(attempt["patch_sha256"]) == 64
        assert (target / "README.md").is_file() and not (repo / "README.md").exists()
        assert main([*command, request_id]) == 0
        assert json.loads(capsys.readouterr().out)["attempts"] == imported["attempts"]
        assert main([*command, str(uuid4())]) != 0
        assert "already has a patch from another source" in capsys.readouterr().err
        fingerprint = attempt["receipt"]["fingerprint"]
        assert main(["local-task", "check", task_id, "--fingerprint", fingerprint]) == 0
        check = json.loads(capsys.readouterr().out)["check_receipt"]
        assert check["passed"]
        assert main(["local-task", "accept", task_id, "--fingerprint", fingerprint]) == 0
        accepted = json.loads(capsys.readouterr().out)
        assert accepted["status"] == "accepted"
        assert accepted["acceptance"]["fingerprint"] == fingerprint
        assert accepted["acceptance"]["check_run_id"] == check["id"]
    finally:
        env.close()

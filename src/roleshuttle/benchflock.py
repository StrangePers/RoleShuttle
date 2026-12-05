"""Read a completed BenchFlock manager request and import its verified result bundle."""
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from uuid import UUID

MAX_BUNDLE_BYTES = 16 * 1024 * 1024
SHA256 = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
JOB_ID = re.compile(r"[A-Za-z0-9._-]+-\d{4,}")


def read_result(config_path, request_id, repository, base, destination):
    """Run under the installed BenchFlock interpreter. Only send read requests."""
    from agent_mesh.client import ExecutorClient
    from agent_mesh.config import load_manager_config
    from agent_mesh.requestjournal import RequestJournal
    from agent_mesh.submission import principal_id
    from agent_mesh.submitintent import envelope_of

    config = load_manager_config(Path(config_path))
    with RequestJournal(config.state_dir / "requests.sqlite", read_only=True, deadline=time.monotonic() + 5) as journal:
        row = journal.get(request_id)
    if (not row or row["operation"] != "agent"
            or row["state"] not in {"submission_unknown", "accepted", "terminal"}):
        raise ValueError("No durable BenchFlock agent request is available for lookup")
    payload = row["payload"]
    if (payload.get("sha") != base or payload.get("mode") != "write"
            or not isinstance(row["provenance"].get("repo"), str)
            or Path(row["provenance"]["repo"]).resolve() != Path(repository).resolve()):
        raise ValueError("BenchFlock request does not match the task checkout and base")
    host = config.hosts[row["host"]]
    if principal_id(host.token) != row["principal"]:
        raise ValueError("BenchFlock request belongs to a different principal")
    client = ExecutorClient(host)
    binding = client.lookup_request(envelope_of(row))
    if (not binding or binding["tombstone"] or binding["state"] != "succeeded"
            or (row["job_id"] and binding["job"] != row["job_id"])):
        raise ValueError("BenchFlock request has no matching successful job")
    job_id = binding["job"]
    job = client.job(job_id)
    if (job.get("id") != job_id or job.get("kind") != "agent" or job.get("state") != "succeeded"
            or job.get("sha") != base or job.get("project") != payload["project"]):
        raise ValueError("BenchFlock job does not match the retained request")
    artifacts = [item for item in job["artifacts"] if item["name"] == "result.bundle"]
    if len(artifacts) != 1:
        raise ValueError("Expected one BenchFlock result.bundle artifact")
    artifact = artifacts[0]
    size, digest = artifact["size"], artifact["sha256"]
    if type(size) is not int or not 0 < size <= MAX_BUNDLE_BYTES or not SHA256.fullmatch(digest):
        raise ValueError("BenchFlock bundle requires a bounded size and SHA-256")
    client.fetch_artifact(job_id, "result.bundle", Path(destination), size, sha256=digest)
    return {"request_id": request_id, "store_id": binding["store_id"], "job_id": job_id,
            "payload_sha256": row["payload_hash"], "base_revision": base,
            "artifact_size": size, "artifact_sha256": digest}


def _download(config, request_id, repository, base, directory):
    from .mesh_stage import mesh_python

    try:
        result = subprocess.run(
            [str(mesh_python()), "-I", "-B", str(Path(__file__).resolve()),
             str(config), request_id, str(repository), base, str(directory)],
            capture_output=True, timeout=90, check=True,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("BenchFlock request or artifact could not be verified") from None


def _bundle_patch(repository, base, bundle, scratch):
    from .local_execution import MAX_PATCH_BYTES
    from .review import _git

    heads = _git(scratch, "bundle", "list-heads", str(bundle), limit=4096).decode("ascii").splitlines()
    if len(heads) != 1:
        raise ValueError("BenchFlock bundle must advertise a single result commit")
    candidate, ref = heads[0].split()
    if ref != "HEAD" or not OID.fullmatch(candidate):
        raise ValueError("BenchFlock bundle does not contain a result HEAD")
    _git(scratch, "init", "--quiet", "--template=")
    _git(scratch, "-c", "core.hooksPath=" + str(scratch), "fetch", "--quiet", "--no-tags",
         "--no-write-fetch-head", str(repository), base)
    _git(scratch, "bundle", "verify", str(bundle))
    _git(scratch, "-c", "core.hooksPath=" + str(scratch), "fetch", "--quiet", "--no-tags",
         "--no-write-fetch-head", str(bundle), "HEAD:refs/benchflock/result")
    summary = _git(scratch, "rev-list", "--parents", "-n", "1", "refs/benchflock/result").decode().split()
    if summary != [candidate, base]:
        raise ValueError("BenchFlock result must be exactly one commit on the pinned base")
    return _git(scratch, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                "--no-color", "--no-relative", "--src-prefix=a/", "--dst-prefix=b/",
                base, candidate, "--", limit=MAX_PATCH_BYTES)


def import_result(task_id, config, request_id):
    from .local_execution import execute_patch
    from .local_tasks import show_task
    from .profile import profile_home

    task = show_task(task_id)
    if task["phase"] not in {"worktree_ready", "patch_applied"} or task.get("model_operation"):
        raise ValueError("Expected a ready or previously imported RoleShuttle task")
    if task["phase"] == "patch_applied":
        prior = task["attempts"][-1].get("benchflock_source") or {}
        if prior.get("request_id") != request_id:
            raise ValueError("This task already has a patch from another source")
    contract = task["contract"]
    base = contract["base_revision"]
    repository = Path(contract["repository"])
    home = profile_home().resolve()
    with tempfile.TemporaryDirectory(prefix="benchflock-", dir=home) as folder:
        directory = Path(folder)
        source = _download(Path(config).resolve(strict=True), request_id, repository, base, directory)
        if (source.get("request_id") != request_id or source.get("base_revision") != base
                or not JOB_ID.fullmatch(str(source.get("job_id", "")))
                or ".." in source["job_id"]
                or not SHA256.fullmatch(str(source.get("payload_sha256", "")))):
            raise ValueError("BenchFlock helper returned an invalid request binding")
        if str(UUID(str(source.get("store_id")))) != source["store_id"]:
            raise ValueError("BenchFlock helper returned an invalid store identity")
        bundle = directory / "result.bundle"
        info = bundle.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_size != source.get("artifact_size")
                or not 0 < info.st_size <= MAX_BUNDLE_BYTES
                or hashlib.sha256(bundle.read_bytes()).hexdigest() != source.get("artifact_sha256")):
            raise ValueError("BenchFlock artifact differs from its receipt")
        scratch = directory / "git"
        scratch.mkdir()
        patch = directory / "result.patch"
        patch.write_bytes(_bundle_patch(repository, base, bundle, scratch))
        return execute_patch(task_id, patch, benchflock_source=source)


if __name__ == "__main__":
    import sys
    try:
        print(json.dumps(read_result(*sys.argv[1:])))
    except Exception:
        sys.exit(1)

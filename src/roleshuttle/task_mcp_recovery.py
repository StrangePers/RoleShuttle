"""Keep one task's stdio MCP registration available in a local OpenCode V2 checkout."""
import argparse
from contextlib import contextmanager, nullcontext, suppress
from importlib.resources import files
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlencode

from mcp.server.mcpserver.exceptions import ToolError

from .local_worktrees import _operation_lock
from .profile import write_json
from .task_mcp import _validate_binding, task_request


POLL_SECONDS = 5


def _api(opencode, checkout, method, path, data=None):
    query = urlencode({"location[directory]": str(checkout)})
    command = [str(opencode), "api", method, f"{path}?{query}"]
    if data is not None:
        command.extend(["--data", json.dumps(data)])
    return subprocess.run(command, cwd=checkout, check=True, capture_output=True, timeout=10,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def _catalog(opencode, checkout):
    result = json.loads(_api(opencode, checkout, "GET", "/api/mcp"))
    directory = result["location"]["directory"]
    rows = result["data"]
    if not Path(directory).is_absolute() or Path(directory).resolve() != checkout:
        raise RuntimeError("OpenCode resolved a different checkout")
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("name"), str) for row in rows):
        raise RuntimeError("OpenCode returned an invalid MCP catalog")
    return {row["name"] for row in rows}


def _bound_task(descriptor, task_id, checkout):
    task = task_request(descriptor, task_id, "status", timeout=5)
    repository = Path(task["contract"]["repository"])
    if not repository.is_absolute() or repository.resolve() != checkout:
        raise RuntimeError("The RoleShuttle task is registered to a different checkout")
    return task


@contextmanager
def _managed_directory(folder):
    if folder.resolve() != folder:
        raise ValueError("The Orca MCP configuration directory must stay in the checkout")
    created = not folder.exists()
    folder.mkdir(exist_ok=True)
    try:
        yield
    finally:
        if created:
            with suppress(OSError):
                folder.rmdir()


@contextmanager
def _managed_file(path, payload):
    if path.is_symlink() or (path.exists() and path.read_bytes() != payload):
        raise ValueError(f"The checkout already has an OpenCode configuration at {path.name}")
    if not path.exists():
        with path.open("xb") as output:
            output.write(payload)
    try:
        yield
    finally:
        if path.is_file() and not path.is_symlink() and path.read_bytes() == payload:
            path.unlink()


@contextmanager
def _orca_config(checkout, name, config):
    folder = checkout / ".opencode"
    plugins = folder / "plugins"
    payload = (json.dumps({"mcp": {"servers": {name: config}}}, indent=2) + "\n").encode("utf-8")
    binding = json.dumps({"taskId": name.removeprefix("rs_task_"), "checkout": str(checkout)})
    source = files("roleshuttle").joinpath("opencode-mcp-readiness.mjs").read_bytes()
    plugin = source + f"\nexport default createReadinessPlugin({binding});\n".encode("utf-8")
    with _managed_directory(folder), _managed_file(folder / "opencode.jsonc", payload):
        with _managed_directory(plugins), _managed_file(plugins / "roleshuttle-mcp-readiness.js", plugin):
            yield


def watch(descriptor, task_id, checkout, *, seconds, orca_project_config=False):
    _validate_binding(descriptor, task_id)
    if not checkout.is_absolute() or not checkout.is_dir() or not 1 <= seconds <= 86400:
        raise ValueError("Expected an absolute checkout and a watch duration of 1 to 86400 seconds")
    descriptor = descriptor.resolve(strict=True)
    checkout = checkout.resolve(strict=True)
    opencode = Path(json.loads(descriptor.read_text(encoding="utf-8-sig"))["opencode"])
    if not opencode.is_absolute() or not opencode.is_file():
        raise ValueError("The desktop descriptor must name an absolute local OpenCode executable")

    name = "rs_task_" + task_id
    endpoint = "/api/experimental/mcp/" + name
    config = {"type": "local", "codemode": False, "protocol": "2026-07-28", "command": [
        sys.executable, "-I", "-B", "-m", "roleshuttle.task_mcp", "--desktop", str(descriptor),
        "--task", task_id, "--client-acceptance",
    ]}
    _bound_task(descriptor, task_id, checkout)
    project_config = _orca_config(checkout, name, config) if orca_project_config else nullcontext()
    with _operation_lock(descriptor.parent, task_id + "-mcp"), project_config:
        owner_file = descriptor.parent / "worktree-locks" / (task_id + "-mcp.json")
        owner = {"checkout": str(checkout), "name": name}
        owns_registration = owner_file.exists()
        if owns_registration and json.loads(owner_file.read_text(encoding="utf-8")) != owner:
            raise RuntimeError("Existing MCP recovery record belongs to a different checkout")
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                try:
                    task = _bound_task(descriptor, task_id, checkout)
                    if task["status"] in {"accepted", "cancelled"} or task["phase"] == "model_closed":
                        break
                    if not orca_project_config and name not in _catalog(opencode, checkout):
                        # Re-read the catalog before any later PUT, including after an uncertain reply.
                        if not owns_registration:
                            write_json(owner_file, owner)
                            owns_registration = True
                        _api(opencode, checkout, "PUT", endpoint, {"config": config})
                        print(f"Registered {name} for {checkout}", flush=True)
                except (OSError, subprocess.SubprocessError, ToolError):
                    pass
                delay = min(POLL_SECONDS, deadline - time.monotonic())
                if delay > 0:
                    time.sleep(delay)
        finally:
            if owns_registration:
                watch_failed = sys.exception() is not None
                try:
                    if name in _catalog(opencode, checkout):
                        _api(opencode, checkout, "DELETE", endpoint)
                    owner_file.unlink()
                except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError):
                    print(f"MCP cleanup unconfirmed for {name}; run recovery again at this checkout.", file=sys.stderr)
                    if not watch_failed:
                        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--watch-seconds", type=int, default=1800)
    parser.add_argument("--orca-project-config", action="store_true",
                        help="Use checkout configuration for Orca's private OpenCode server")
    args = parser.parse_args(argv)
    try:
        watch(args.desktop, args.task, args.checkout, seconds=args.watch_seconds,
              orca_project_config=args.orca_project_config)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError, ToolError) as error:
        parser.exit(1, f"RoleShuttle MCP recovery stopped: {error}\n")


if __name__ == "__main__":
    main()

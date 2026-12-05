"""A local, client-neutral MCP transport for RoleShuttle's guarded patch workflow."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from uuid import uuid4

from .opencode.apply_approved import confirm
from .review import redact


_RECEIPT_ID = re.compile(r"[0-9a-f]{64}")
_PUBLIC_FIELDS = (
    "id", "state", "role", "assigned", "returned_model", "usage", "provider_useBalance",
    "allow_extra_usage", "review", "decision", "diff", "diff_sha256", "files",
    "source_review", "correction_receipt", "review_receipt", "check_receipt",
    "failed_check_receipt", "failed_check_ids", "rejected_review", "current_check_receipt",
    "go_failure", "go_fallback",
)
_OPERATIONS = {
    "review": ("request_review", "reviewer", "correction", "correction_receipt"),
    "correction": ("request_correction", "implementer", "review", "source_review"),
    "apply": ("apply_approved", "application", "review", "review_receipt"),
}


def _absolute_path(value, label):
    if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
        raise ValueError(f"{label} must be an absolute path")
    return Path(value).resolve(strict=True)


class WorkflowTools:
    def __init__(self, workspace, desktop):
        self.workspace = _absolute_path(workspace, "Workspace")
        self.desktop = _absolute_path(desktop, "Desktop descriptor")
        if not self.workspace.is_dir() or self.desktop.is_relative_to(self.workspace):
            raise ValueError("Use a checkout directory and a trusted desktop descriptor outside it")
        config = json.loads(self.desktop.read_text(encoding="utf-8-sig"))
        self.python = _absolute_path(config["python"], "Desktop Python")
        self.profile = _absolute_path(config["profile"], "Private profile")
        if self.python != Path(sys.executable).resolve() or not self.profile.is_dir():
            raise ValueError("Launch the server with the Python and private profile from its desktop descriptor")
        scope = os.path.normcase(str(self.profile)) + "\0" + os.path.normcase(str(self.workspace))
        self.workflow_prefix = "mcp-" + sha256(scope.encode("utf-8")).hexdigest()[:16] + "-"

    def begin(self):
        return {"workflow_id": self.workflow_prefix + uuid4().hex, "workspace": self.workspace.name}

    def review(self, workflow, correction_receipt=None, check_receipt=None):
        return self._call("review", workflow, correction_receipt, check_receipt=check_receipt)

    def correct(self, workflow, review_receipt):
        return self._call("correction", workflow, review_receipt)

    def apply(self, workflow, review_receipt):
        return self._call("apply", workflow, review_receipt)

    def _validate_reference(self, workflow, category, identity):
        if not isinstance(identity, str) or not _RECEIPT_ID.fullmatch(identity):
            raise ValueError("Expected a RoleShuttle receipt ID")
        path = self.profile / (category + "-receipts") / (identity + ".json")
        try:
            record = json.loads(path.read_bytes())
        except FileNotFoundError:
            raise ValueError("Receipt was not found in the configured profile") from None
        if record.get("id") != identity or record.get("session") != workflow:
            raise ValueError("Receipt belongs to a different workflow")
        if record.get("state") != "completed":
            raise ValueError("A completed receipt is required")
        return record

    def _call(self, operation, workflow, identity, *, check_receipt=None):
        if not isinstance(workflow, str) or not re.fullmatch(self.workflow_prefix + r"[0-9a-f]{32}", workflow):
            raise ValueError("Use the workflow ID for this workspace and private profile")
        module, role, category, reference = _OPERATIONS[operation]
        if identity is not None or operation != "review":
            requested = self._validate_reference(workflow, category, identity)
            if operation == "correction" and "correction_receipt" in requested:
                reference = "rejected_review"
        command = [str(self.python), "-I", "-B", "-m", "roleshuttle.opencode." + module,
                   str(self.workspace), workflow]
        if identity is not None:
            if operation == "review":
                command.append("--correction-receipt")
            command.append(identity)
        if check_receipt is not None:
            if not _RECEIPT_ID.fullmatch(check_receipt) or identity is None:
                raise ValueError("A check receipt requires a correction receipt")
            command.extend(("--check-receipt", check_receipt))
        env = {
            **os.environ,
            "ROLESHUTTLE_HOME": str(self.profile),
            "ROLESHUTTLE_DESKTOP_DESCRIPTOR": str(self.desktop),
            "AGENT_CONSOLE_EXTRA_USAGE": "0",
        }
        env.pop("ROLESHUTTLE_OPENCODE_GO_KEY", None)
        try:
            result = subprocess.run(command, cwd=self.desktop.parent, env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=300)
        except subprocess.TimeoutExpired:
            raise ValueError("RoleShuttle timed out. Reconcile or resume with the same workflow and inputs.") from None
        except OSError:
            raise ValueError("Unable to start the configured RoleShuttle runtime") from None
        if result.returncode:
            lines = result.stderr.strip().splitlines()
            detail = redact(lines[0])[:900] if len(lines) == 1 else "RoleShuttle could not complete this operation"
            raise ValueError(detail)
        try:
            record = json.loads(result.stdout)
            if (record["state"] != "completed" or record["session"] != workflow or record["role"] != role
                    or not _RECEIPT_ID.fullmatch(record["id"]) or not _RECEIPT_ID.fullmatch(record["diff_sha256"])
                    or identity is not None and record.get(reference) != identity
                    or check_receipt is not None and record.get("current_check_receipt") != check_receipt):
                raise ValueError("Receipt is not bound to this workflow")
            if operation != "apply":
                confirm(record, role)
        except (ValueError, KeyError, TypeError):
            raise ValueError("Unverified RoleShuttle receipt") from None
        return {"workflow_id": workflow, **{key: record[key] for key in _PUBLIC_FIELDS if key in record}}


def serve(tools):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    server = MCPServer("RoleShuttle")

    def call(operation, *args):
        try:
            return operation(*args)
        except ValueError as error:
            raise ToolError(str(error)) from None

    @server.tool()
    def roleshuttle_begin_workflow() -> dict[str, str]:
        """Allocate a workflow ID for this checkout without calling a model. Keep it for retries and reconnects."""
        return tools.begin()

    @server.tool()
    def roleshuttle_request_review(workflow_id: str, correction_receipt: str | None = None,
                                  check_receipt: str | None = None) -> dict[str, Any]:
        """Review the current diff or an exact correction with optional operator-issued check evidence."""
        return call(tools.review, workflow_id, correction_receipt, check_receipt)

    @server.tool()
    def roleshuttle_request_correction(workflow_id: str, review_receipt: str) -> dict[str, Any]:
        """Send a source review or a final request_changes receipt to the assigned implementer."""
        return call(tools.correct, workflow_id, review_receipt)

    @server.tool()
    def roleshuttle_apply_approved(workflow_id: str, review_receipt: str) -> dict[str, Any]:
        """Run registered checks and apply the exact independently approved diff. A failed check requires fresh review."""
        return call(tools.apply, workflow_id, review_receipt)

    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description="Serve the local RoleShuttle MCP tools over stdio.")
    parser.add_argument("--workspace", required=True, help="Absolute path of the authorized checkout")
    parser.add_argument("--desktop-descriptor", required=True, help="Absolute path of the trusted desktop.json")
    args = parser.parse_args()
    try:
        serve(WorkflowTools(args.workspace, args.desktop_descriptor))
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        parser.exit(2, "Install the RoleShuttle [mcp] extra in the selected runtime.\n")
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f"RoleShuttle MCP startup failed: {error}\n")


if __name__ == "__main__":
    main()

"""Serve the controller-selected local task over MCP stdio."""
import argparse
import asyncio
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
from urllib.parse import urlencode
import webbrowser

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError


def _settled_go_fallback(record, operation):
    def subscription_use(usage):
        cost = usage.get("balance_cost")
        return (usage.get("billing_source") in {"go", "go-plus", "go-teams"}
                and type(cost) in {int, float} and cost == 0)

    previous_id = operation.get("retried_operation_id")
    if (not previous_id or operation.get("provider") != "opencode_go"
            or operation.get("state") not in {"returned", "needs_input"}
            or not subscription_use(operation.get("usage") or {})):
        return None
    previous = next((item for item in record.get("model_history") or [] if item.get("id") == previous_id), {})
    evidence = previous.get("reconciliation") or {}
    response_id = evidence.get("response_id")
    if (previous.get("provider") != "opencode_go" or previous.get("go_fallback_ready") is not True
            or evidence.get("outcome") != "terminal_completion" or evidence.get("source") != "original_stream"
            or evidence.get("finish_reason") != "length" or not subscription_use(evidence)
            or not response_id or response_id != (previous.get("go_stream") or {}).get("response_id")):
        return None
    from_model, to_model = previous.get("model"), operation.get("model")
    if (isinstance(from_model, str) and isinstance(to_model, str)
            and from_model and to_model and from_model != to_model):
        return {"from_model": from_model, "to_model": to_model, "reason": "length"}
    return None


def _validate_binding(descriptor, task_id):
    if not descriptor.is_absolute() or not re.fullmatch("[0-9a-f]{32}", task_id):
        raise ValueError("Expected an absolute desktop descriptor and a local task ID")


def _panel_access(descriptor):
    port = json.loads(descriptor.read_text(encoding="utf-8-sig"))["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ToolError("Invalid RoleShuttle port")
    token = json.loads(descriptor.with_name("panel.cap").read_bytes())["token"]
    return port, token


def task_request(descriptor, task_id, action, *, timeout=300, **fields):
    _validate_binding(descriptor, task_id)
    port, token = _panel_access(descriptor)
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", "/api/local/" + action, json.dumps({"task_id": task_id, **fields}),
                     {"Origin": f"http://127.0.0.1:{port}", "Authorization": "Bearer " + token,
                      "Content-Type": "application/json"})
        response = conn.getresponse()
        value = json.loads(response.read())
    except (OSError, HTTPException, ValueError) as error:
        raise ToolError("Unconfirmed response. Inspect task status before retrying.") from error
    finally:
        conn.close()
    if response.status != 200:
        raise ToolError(value.get("error", "RoleShuttle request failed"))
    if value.get("task_id") != task_id:
        raise ToolError("Task identity mismatch")
    return value


def _open_review_card(descriptor, task_id, fingerprint):
    port, token = _panel_access(descriptor)
    fragment = urlencode({"token": token, "task": task_id, "fingerprint": fingerprint})
    return webbrowser.open(f"http://127.0.0.1:{port}/#{fragment}")


def task_server(descriptor, task_id, *, client_acceptance=False):
    _validate_binding(descriptor, task_id)
    server = MCPServer("roleshuttle")

    def request(action, **fields):
        return task_request(descriptor, task_id, action, **fields)

    def summary(record):
        operation = record.get("model_operation") or {}
        result = {key: record[key] for key in ("task_id", "phase", "status", "revision")}
        origin = (record.get("panel_input") or {}).get("origin") or {}
        if origin.get("client") == "opencode" and isinstance(origin.get("session"), str):
            result["source_session"] = {"client": "opencode", "session": origin["session"]}
        result["operation_id"] = operation.get("id")
        fallback = _settled_go_fallback(record, operation)
        if fallback:
            result["fallback"] = fallback
        if record["phase"] == "waiting_model_input":
            result["question"] = operation.get("question")
        if record.get("acceptance"):
            result["acceptance"] = {key: record["acceptance"][key]
                                    for key in ("fingerprint", "check_run_id", "accepted_at")}
        return result

    @server.tool()
    def task_status() -> dict:
        """Read the selected task, its pending question or its acceptance receipt."""
        return summary(request("status"))

    @server.tool()
    def task_diff(path: str | None = None) -> dict:
        """Read the reviewed patch and its exact fingerprint."""
        value = request("diff", path=path)
        return {key: value[key] for key in ("task_id", "files", "diff", "fingerprint", "reviewable", "matches_receipt", "truncated")}

    @server.tool()
    def answer_question(operation_id: str, message: str) -> dict:
        """Return an answer to the specific pending question."""
        return summary(request("answer", operation_id=operation_id, message=message))

    @server.tool()
    def request_revision(fingerprint: str, message: str) -> dict:
        """Send a correction against the reviewed version through the task's existing route."""
        return summary(request("revise", fingerprint=fingerprint, message=message))

    if client_acceptance:
        opened_cards = set()
        acceptance_lock = asyncio.Lock()

        @server.tool()
        async def request_acceptance(fingerprint: str, ctx: Context) -> dict:
            """Ask the client for explicit approval of a reviewed and checked task version."""
            async with acceptance_lock:
                return await confirm_acceptance(fingerprint, ctx)

        async def confirm_acceptance(fingerprint, ctx):
            task = await asyncio.to_thread(request, "status")
            receipt = task.get("check_receipt") or {}
            if not receipt.get("passed") or receipt.get("fingerprint") != fingerprint:
                raise ToolError("Passing checks for the reviewed fingerprint are required")
            if (task.get("acceptance") or {}).get("fingerprint") == fingerprint:
                return summary(task)
            if task["contract"].get("acceptance_mode") == "project":
                raise ToolError("Complete the registered project acceptance workflow with its proof")
            try:
                decision = await ctx.request_context.session.elicit_form(
                    message=f"Accept task {task_id}? Reviewed fingerprint: {fingerprint}. Passed check run: {receipt['id']}.",
                    requested_schema={"type":"object", "properties":{
                        "approve":{"type":"boolean", "title":"Accept this checked version"}}, "required":["approve"]},
                    related_request_id=ctx.request_id)
            except Exception:
                if fingerprint not in opened_cards:
                    try:
                        opened = await asyncio.to_thread(_open_review_card, descriptor, task_id, fingerprint)
                    except (OSError, ValueError, KeyError, ToolError, webbrowser.Error):
                        opened = False
                    if not opened:
                        raise ToolError("Confirmation unavailable. Open the RoleShuttle review card for this task.") from None
                    opened_cards.add(fingerprint)
                return {"task_id": task_id, "decision": "review_card_opened", "fingerprint": fingerprint,
                        "check_run_id": receipt["id"]}
            if decision.action != "accept" or (decision.content or {}).get("approve") is not True:
                return {"task_id":task_id, "decision":"not_accepted"}
            result = await asyncio.to_thread(request, "accept", fingerprint=fingerprint, check_run_id=receipt["id"])
            return summary(result)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", required=True, type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--client-acceptance", action="store_true",
                        help="Trust this selected client to present an explicit acceptance dialog")
    args = parser.parse_args()
    task_server(args.desktop, args.task, client_acceptance=args.client_acceptance).run(transport="stdio")


if __name__ == "__main__":
    main()

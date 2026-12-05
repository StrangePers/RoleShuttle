"""Authenticated web actions for privately stored autonomous tasks."""

import asyncio
import hashlib
import os
from pathlib import Path
from datetime import datetime, timezone
import json
import time
import re
import subprocess

from . import advanced_settings, go_stage, launch_routing
from .codex_stage import native_client, subscription_limits
from .local_acceptance import accept_task, check_baseline, check_task, read_check_log
from .local_check_setup import check_setup_status, configure_checks
from .local_execution import execute_patch, inspect_result
from .local_model import GoFallbackReady, answer_question, cancel_model, close_go, codex_route, propose_patch, reconcile_go, request_patch, revise_patch, validate_go_retry
from .local_tasks import database, load_project, prepare_task, show_task
from .local_worktrees import create_worktree
from .mesh_stage import MeshStage
from . import free_stage, free_catalog_panel, role_panel
from .model_settings import preset_assignments, read_settings
from .profile import profile_home
from .recommended import pool_pressure, project_route_reasons
from .project_import import target_projects
from .r28_archive import archive_card, list_archive

ACTIONS = {"open-origin-terminal", "session-prepare", "session-task", "check-setup-status", "configure-checks", "prepare", "prepare-baseline", "launch", "status", "apply", "diff", "check", "check-baseline",
           "check-log", "accept", "revise", "answer", "cancel", "reconcile-go", "retry-go", "close-go", "archive-list", "archive-card", "preset-status", "free-catalog", "free-probe", "role-stage"}


def run_local_orca(command, *args):
    cli = Path(os.environ.get("ROLESHUTTLE_ORCA_CLI", ""))
    if not cli.is_absolute() or not cli.is_file():
        raise ValueError("Configure the local Orca CLI in the RoleShuttle profile")

    try:
        process = subprocess.run([str(cli), *command, "--environment", "local", *args, "--json"],
                                 capture_output=True, timeout=12, check=True)
        reply = json.loads(process.stdout)
        if reply.get("ok") is True:
            return reply["result"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    raise ValueError("Could not verify the source in the local Orca CLI. Review is available here.")


def verify_orca_context(session, checkout):
    agent = run_local_orca(("agent", "show"), "orca_session_id:" + session)
    places = agent.get("places")
    if agent.get("orcaSessionId") != session or not isinstance(places, list) or len(places) != 1:
        raise ValueError("Orca does not report a unique source session")
    place = places[0]
    if (not isinstance(place, dict) or place.get("hostId") != "local" or place.get("agent") != "opencode"
            or not isinstance(place.get("worktreeId"), str) or not place["worktreeId"]):
        raise ValueError("Expected a local Orca OpenCode session")
    workspace = run_local_orca(("worktree", "show"), "--worktree", "id:" + place["worktreeId"]).get("worktree")
    if (not isinstance(workspace, dict) or workspace.get("id") != place["worktreeId"] or workspace.get("hostId") != "local"
            or not isinstance(workspace.get("path"), str) or Path(workspace["path"]).resolve() != checkout):
        raise ValueError("The Orca session is in a different checkout")


def open_origin_terminal(task):
    binding = task.get("panel_input") or {}
    terminal = binding.get("orca_terminal")
    origin = binding.get("origin") or {}
    checkout = task["contract"]["repository"]
    if (not terminal or origin.get("client") != "opencode" or
            os.path.normcase(checkout) != origin.get("checkout")):
        raise ValueError("No source terminal is bound to this task")
    terminals = run_local_orca(("terminal", "list"), "--worktree", "path:" + checkout)["terminals"]
    if not any(row.get("handle") == terminal and row.get("executionHostId") == "local" for row in terminals):
        raise ValueError("The source terminal is closed or unavailable in this checkout. Review is available here.")
    run_local_orca(("terminal", "switch"), "--terminal", terminal)
    return {"task_id": task["task_id"], "opened": True}


def model_route(models=None):
    models = read_settings()["settings"] if models is None else models
    configured = models["roles"].get("implementer")
    selected = configured
    if not selected or selected["provider"] == "opencode_go" and not go_stage.configured():
        selected = preset_assignments()["codex"]["roles"]["implementer"]
    return {"configured_assignment": configured, "assignment": selected}


def model_allowed(project, provider):
    return project["external_code_allowed"] and provider in project.get("automatic_cloud", [])


def listing():
    models = read_settings()["settings"]
    advanced = advanced_settings.read()
    route = model_route(models)
    primary = route["configured_assignment"] if advanced["revision"] != "empty" and route["configured_assignment"] else route["assignment"]
    plans = {category: launch_routing.plan(category,models,advanced["settings"],primary)
             for category in advanced_settings.LANES}
    route.update(routing_categories=list(plans), ordered_routing=advanced["revision"] != "empty")
    if not (profile_home() / "local-tasks.sqlite3").is_file():
        return {"projects": [], "tasks": [], **route}
    with database() as db:
        projects = []
        for row in target_projects(db).values():
            projects.append({"id": row["id"], "name": row.get("name", row["id"]),
                             "paths": row["allowed_paths"], "has_checks": bool(row.get("checks")),
                             "free_allowed": row["external_code_allowed"] or any(
                                 item["provider"] == "mac-omlx" and launch_routing.eligible(item,row)
                                 for plan in plans.values() for item in plan),
                             "codex_allowed": model_allowed(row, "codex"),
                             "model_allowed": any(launch_routing.eligible(item,row) for item in plans["medium"]),
                             "allowed_categories": [key for key,plan in plans.items()
                                 if any(launch_routing.eligible(item,row) for item in plan)]})
        tasks = []
        for record, in db.execute("SELECT record FROM tasks ORDER BY rowid DESC LIMIT 200"):
            row = json.loads(record)
            tasks.append({"id": row["task_id"], "title": row["contract"]["title"], "status": row["status"]})
    return {"projects": projects, "tasks": tasks, **route}


async def live_snapshot(selected):
    model, effort = selected["model_id"], selected["effort"]
    try:
        async with native_client() as (client, _, unused), asyncio.timeout(30):
            try:
                limits = await subscription_limits(client)
            except (ValueError, OSError, TimeoutError):
                raise launch_routing.SubscriptionUnavailable("Codex quota or admission unavailable") from None
            routes = await client.request("model/list", {"limit": 100})
            match = next((row for row in routes["data"] if row.get("model") == model), None)
            if not match or effort not in {value.get("reasoningEffort") for value in match.get("supportedReasoningEfforts", [])}:
                raise ValueError("The native Codex catalog cannot confirm this model and effort")
    except (TimeoutError, KeyError, TypeError, OSError) as error:
        raise ValueError("Codex availability could not be verified") from error
    bucket = limits["rateLimits"]
    usage = [bucket[key]["usedPercent"] for key in ("primary", "secondary") if bucket.get(key)]
    if bucket.get("individualLimit"):
        usage.append(100 - bucket["individualLimit"]["remainingPercent"])
    windows = [
        {"used_percent": window["usedPercent"], "resets_at": window["resetsAt"],
         "window_minutes": window.get("windowDurationMins")}
        for key in ("primary", "secondary")
        if (window := bucket.get(key)) and window.get("resetsAt")
    ]
    now = int(time.time())
    observed = datetime.fromtimestamp(now, timezone.utc).isoformat()
    route = "codex_engineer"
    return {
        "now": now, "baseline_routing": {"medium": [route]},
        "task": {"type": "feature", "complexity": "medium", "risk": "low", "priority": "normal",
                 "role": "implementer", "required_tools": ["read", "edit"],
                 "external_code_allowed": True, "allow_extra_usage": False, "context_tokens": 4096},
        "policy": {"schema_version": 2, "extra_usage_supported": False, "activate_saved_resets": False,
                   "snapshot_max_age_seconds": 120, "admission": {"mode": "provider_authoritative"},
                   "routing": {"medium": [route]}, "routes": {route: {"worker": "codex", "provider": "codex",
                       "model": model, "effort": effort, "tier": 3, "pool": "codex", "boundary": "external"}}},
        "availability": {"observed_at": observed, "routes": {route: {"available": True, "adapter_available": True,
                        "model": model, "effort": effort, "capabilities": ["read", "edit"], "context_tokens": 4096}},
                         "pools": {"codex": {"status": "known", "used_percent": max(usage), "observed_at": observed,
                                            "extra_usage_disabled": True, "windows": windows}}},
    }


def action(name, request):
    try:
        return _action(name, request)
    except GoFallbackReady as failure:
        return _action("retry-go", {"task_id": request["task_id"], "operation_id": failure.operation_id},
                       switch_go_model=True)


def _action(name, request, *, switch_go_model=False):
    if not isinstance(request, dict):
        raise ValueError("Expected a task request")
    if name in {"free-catalog", "free-probe"}:
        return free_catalog_panel.action(name, request)
    if name == "role-stage":
        return role_panel.run_role(request, live_snapshot)
    if name == "preset-status":
        quotas = {}
        try:
            selected = preset_assignments()["codex"]["roles"]["implementer"]
            snapshot = asyncio.run(live_snapshot(selected))
            quotas["codex"] = snapshot["availability"]["pools"]["codex"]["used_percent"]
        except (ValueError, OSError, RuntimeError):
            quotas["codex"] = None
        try:
            quotas["opencode_go"] = go_stage.configured_stage().authorize()
        except (ValueError, OSError, RuntimeError):
            quotas["opencode_go"] = None
        return {"used_percent": quotas}
    if name == "archive-list":
        return list_archive()
    if name == "archive-card":
        return archive_card(request.get("task_id"))
    expected_project = None
    origin = None
    if name in {"session-task", "session-prepare"}:
        session = request.get("session")
        checkout = request.get("checkout")
        if (not isinstance(session, str) or not 1 <= len(session) <= 256 or
                not isinstance(checkout, str) or not Path(checkout).is_absolute()):
            raise ValueError("Expected a session and absolute checkout")
        root = Path(checkout).resolve()
        origin = {"client": "opencode", "session": session, "checkout": os.path.normcase(str(root))}
        key = "oc-" + hashlib.sha256(json.dumps(origin, sort_keys=True).encode()).hexdigest()
        if name == "session-task":
            with database() as db:
                row = db.execute("SELECT record FROM tasks WHERE request_id=?", (key,)).fetchone()
            record = json.loads(row[0]) if row else {}
            if (record.get("panel_input") or {}).get("origin") != origin:
                raise ValueError("No RoleShuttle task bound to this session and checkout")
            return {"task_id": record["task_id"]}
        with database() as db:
            project = load_project(db, request.get("project_id"))
        if Path(project["repository"]) != root:
            raise ValueError("Session checkout differs from registered project")
        terminal = request.get("orca_terminal")
        if terminal is not None and (not isinstance(terminal, str) or not re.fullmatch(
                r"term_[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", terminal)):
            raise ValueError("Invalid Orca terminal handle")
        orca_session = request.get("orca_session_id")
        if orca_session is not None and (not isinstance(orca_session, str) or not re.fullmatch(
                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", orca_session)):
            raise ValueError("Invalid local Orca session ID")
        if request.get("verify_orca_context") is True:
            if orca_session is None:
                raise ValueError("No Orca session ID supplied by the OpenCode context")
            verify_orca_context(orca_session, root)
        expected_project = (root, project["revision"])
        request = {**request, "request_id": key}
    if name in {"prepare", "session-prepare"}:
        prompt = request.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode("utf-8")) > 16_384:
            raise ValueError("Supply approved instructions and excerpts up to 16 KiB")
        models = read_settings()["settings"]
        selected = model_route(models)["assignment"]
        if request.get("assignment") != selected:
            raise ValueError("Model assignment changed. Refresh the panel before preparing the task.")
        advanced=advanced_settings.read()
        category=request.get("category","medium")
        primary = models["roles"].get("implementer") if advanced["revision"] != "empty" else selected
        mode = request.get("launch_mode", "configured")
        if mode not in {"configured", "recommended", "free"}:
            raise ValueError("Unknown launch mode")
        candidates=launch_routing.plan(category,models,advanced["settings"],primary or selected,mode=mode)
        if mode == "free":
            if category not in {"bounded", "medium"}:
                raise ValueError("Free only supports bounded and medium tasks")
            candidates = [row for row in candidates if row["provider"] == "mac-omlx"]
        with database() as db:
            project = load_project(db, request.get("project_id"))
        if mode == "free" and project["external_code_allowed"]:
            try:
                candidates.extend(free_stage.candidates())
            except ValueError:
                if not candidates:
                    raise
        if not any(launch_routing.eligible(row,project) for row in candidates):
            raise ValueError("The project does not authorize any saved model route")
        contract = {key: request.get(key) for key in ("project_id", "title", "allowed_paths")}
        return prepare_task({**contract, "mode": "write", "allow_extra_usage": False},
                            request_id=request.get("request_id"), expected_project=expected_project,
                            panel_input={"prompt": prompt, "assignment": request["assignment"],
                                         "advanced_revision":advanced["revision"],"category":category,"launch_mode":mode,
                                         "candidates":candidates, **({"origin": origin} if origin else {}),
                                         **({"orca_terminal": terminal} if origin and terminal else {}),
                                         **({"orca_session_id": orca_session} if origin and orca_session else {})})
    if name == "prepare-baseline":
        project_id = request.get("project_id")
        with database() as db:
            project = load_project(db, project_id)
        if not project.get("checks"):
            raise ValueError("Register project checks before preparing a baseline task")
        return prepare_task({"project_id": project_id, "title": f"Baseline checks: {project_id}",
                             "mode": "read", "allowed_paths": [], "allow_extra_usage": False},
                            request_id=request.get("request_id"))
    task_id = request.get("task_id")
    if name == "check-setup-status":
        return check_setup_status(task_id)
    if name == "configure-checks":
        return configure_checks(request)
    if name == "check-log":
        return read_check_log(task_id, request.get("receipt_id"), request.get("check_id"))
    task = show_task(task_id)
    fingerprint = request.get("fingerprint")
    if name == "open-origin-terminal":
        return open_origin_terminal(task)
    if name == "status":
        return task
    if name == "apply":
        return execute_patch(task_id)
    if name == "diff":
        return inspect_result(task_id, display_path=request.get("path"))
    if name == "check":
        return check_task(task_id, fingerprint)
    if name == "check-baseline":
        if task["phase"] == "prepared" and task["contract"]["mode"] == "read":
            create_worktree(task_id)
        return check_baseline(task_id)
    if name == "accept":
        return accept_task(task_id, fingerprint, proof=request.get("proof"), expected_check_run=request.get("check_run_id"))
    if name == "cancel":
        return cancel_model(task_id, request.get("operation_id"))
    if name == "reconcile-go":
        return reconcile_go(task_id, request.get("operation_id"))
    if name == "close-go":
        return close_go(task_id, request.get("operation_id"), request.get("comment"),
                        revision=request.get("revision"), acknowledge_unknown=request.get("acknowledge_unknown"))
    if task["phase"] == "model_closed":
        raise ValueError("This task is closed manually. Its saved history is read-only.")
    panel = task.get("panel_input")
    if not panel:
        raise ValueError("This task has no operator-approved panel input")
    if name == "launch" and task["phase"] in {"prepared", "worktree_ready"}:
        if check_setup_status(task_id)["requires_setup"]:
            raise ValueError("No checks are registered. Add task checks before launching.")
    if name == "launch" and task["phase"] == "prepared":
        create_worktree(task_id)
    if name == "retry-go":
        retry = validate_go_retry(task, request.get("operation_id"))
    choice = None
    if "candidates" in panel:
        if name == "launch" and task.get("model_operation"):
            return propose_patch(task_id, panel["prompt"], None)
        advanced = advanced_settings.read()
        if advanced["revision"] != panel["advanced_revision"]:
            raise ValueError("Advanced settings changed. Prepare a task against the current revision.")
        contract=task["contract"]
        with database() as db:
            project=load_project(db,contract["project_id"])
        if project["revision"] != contract["project_revision"]:
            raise ValueError("Project policy changed. Prepare a task against the current revision.")

        go_usage = {}

        def observe(row):
            if row["provider"] in launch_routing.FREE:
                stage = free_stage.FreeStage(row["model"])
                stage.authorize()
                return stage
            if row["provider"] == "mac-omlx":
                if project_route_reasons(project,row,{"required_tools":["read","edit"]},time.time()):
                    raise ValueError("Local model capability evidence is not valid")
                stage=MeshStage(row["model"],advanced["settings"])
                stage.authorize()
                return stage
            if row["provider"] == "codex":
                result=asyncio.run(live_snapshot({"model_id":row["model"],"effort":row["effort"]}))
                codex_route(result,contract)
                return result
            advanced_settings.enforce_go(row["model"],advanced)
            stage=go_stage.configured_stage()
            if advanced["revision"] != "empty":
                stage.health_timeout=advanced["settings"]["timeouts"]["local_health_seconds"]
                stage.task_timeout=max(go_stage.DEFAULT_TASK_TIMEOUT, advanced["settings"]["timeouts"]["task_default_seconds"])
            try:
                go_usage[row["model"]] = stage.authorize()
            except (ValueError, OSError, RuntimeError, TimeoutError):
                raise launch_routing.SubscriptionUnavailable("OpenCode Go quota or admission unavailable") from None
            stage.check_model(row["model"])
            return stage

        def pressure(row, observation):
            if row["provider"] == "mac-omlx":
                return 0, -1
            now = time.time()
            if row["provider"] == "codex":
                pool = observation["availability"]["pools"]["codex"]
            else:
                pool = {"used_percent": go_usage[row["model"]], "status": "known",
                        "observed_at": datetime.fromtimestamp(int(now), timezone.utc).isoformat(),
                        "windows": observation.quota_windows}
            result = pool_pressure(pool, now, 120)
            if not result["known"]:
                raise launch_routing.SubscriptionUnavailable("Quota observation unavailable")
            return result["used_percent"], result["pressure"]

        mode = panel.get("launch_mode", "configured")
        candidates = panel["candidates"]
        if mode == "free":
            candidates = [row for row in candidates if row["provider"] in launch_routing.FREE | {"mac-omlx"}]
        existing = task.get("model_operation")
        if switch_go_model:
            candidates = list(launch_routing.go_fallback_candidates(candidates, existing))
            existing = None
        choice=launch_routing.choose(candidates,project,observe,existing=existing,
                                     recommended=mode == "recommended",pressure=pressure)
        if mode == "recommended" and choice[0]["provider"] == "opencode_go":
            # Comparing pools can take longer than Go's authorization lifetime.
            if choice[1].authorize() >= 85:
                raise ValueError("OpenCode Go reached its quota reserve during selection")
        snapshot=choice[1] if choice[0]["provider"]=="codex" else None
    else:
        selected=panel["assignment"]
        snapshot=asyncio.run(live_snapshot(selected)) if selected["provider"]=="codex" else None
    if name == "retry-go":
        if switch_go_model:
            route, stage, skipped = choice
            choice = route, stage, [{**retry["reconciliation"], "route": retry["route"],
                                     "model": retry["model"], "provider": retry["provider"],
                                     "reason": "confirmed output token limit"}, *skipped]
        return request_patch(task_id, panel["prompt"], snapshot, choice=choice, retry_operation_id=retry["id"],
                             switch_go_model=switch_go_model)
    if name == "launch":
        return propose_patch(task_id, panel["prompt"], snapshot, choice=choice)
    if name == "answer":
        return answer_question(task_id, panel["prompt"], snapshot, request.get("operation_id"), request.get("message"), choice=choice)
    if name == "revise":
        return revise_patch(task_id, panel["prompt"], snapshot, fingerprint, request.get("message"), choice=choice)
    raise ValueError("Unknown local action")

"""Run one approved, read-only role stage from the local panel."""
import asyncio
from uuid import uuid4

from . import advanced_settings, go_stage, launch_routing, model_settings
from .codex_stage import ROLE_TASKS, codex_stage
from .local_tasks import database, load_project
from .stages import run_stage

MAX_STAGE_BYTES = 16_384


def run_role(request, codex_snapshot):
    role = request.get("role")
    prompt = request.get("prompt")
    if role not in ROLE_TASKS or not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode("utf-8")) > MAX_STAGE_BYTES:
        raise ValueError("Choose a role and supply up to 16 KiB of approved material")
    if request.get("approved") is not True:
        raise ValueError("Confirm the supplied material may be sent to this project's providers")
    author = request.get("author_model")
    if role == "reviewer" and (not isinstance(author, str) or not author.strip()):
        raise ValueError("Enter the author model for an independent review")
    with database() as db:
        project = load_project(db, request.get("project_id"))
    advanced = advanced_settings.read()
    settings = model_settings.read_settings()["settings"]
    primary = settings["roles"].get(role)
    if not primary:
        raise ValueError("Save a model assignment for this role")
    assignments = [primary, *model_settings.effective_fallbacks(
        "roles", role, primary, advanced["settings"]["fallbacks"])]
    rows = []
    for index, assignment in enumerate(assignments):
        provider, model = assignment["provider"], assignment["model_id"]
        if role == "reviewer" and model.casefold().split("/")[-1] == author.strip().casefold().split("/")[-1]:
            continue
        if role in {"architect", "reviewer"} and not launch_routing.quality_ok(
            {"provider": provider, "model": model}, "critical", mode="configured"
        ):
            continue
        row = {"route": f"role:{role}:{index}", "provider": provider,
               "model": model, "effort": assignment.get("effort"), "boundary": "external"}
        if not any((r["provider"], r["model"], r["effort"]) == (provider, model, row["effort"]) for r in rows):
            rows.append(row)

    def observe(row):
        if row["provider"] == "codex":
            return asyncio.run(codex_snapshot({"model_id": row["model"], "effort": row["effort"]}))
        advanced_settings.enforce_go(row["model"], advanced)
        native = go_stage.configured_stage()
        try:
            native.authorize()
        except (OSError, ValueError, TimeoutError, RuntimeError):
            raise launch_routing.SubscriptionUnavailable("Go subscription admission unavailable") from None
        native.check_model(row["model"])
        return native

    selected, stage, skipped = launch_routing.choose(rows, project, observe)
    with database() as db:
        if load_project(db, project["id"])["revision"] != project["revision"]:
            raise ValueError("Project changed during model admission")
    if advanced_settings.read()["revision"] != advanced["revision"]:
        raise ValueError("Advanced settings changed during model admission")

    def invoke():
        if selected["provider"] == "codex":
            result = asyncio.run(codex_stage(role, prompt, model=selected["model"], effort=selected["effort"]))
        else:
            stage.authorize()
            body = ROLE_TASKS[role] + (
                " Use only the supplied material. Return a text result. "
                "If a requirement is missing, return one line starting with QUESTION:.\n\n"
            ) + prompt
            result = stage.complete(uuid4().hex, selected["model"], body)
        return {**result, "role": role, "provider": selected["provider"], "route": selected["route"],
                "skipped_routes": skipped, "allow_extra_usage": False}

    return run_stage("role-stage", invoke, record=True,
                     outcome=lambda result: "waiting" if result["status"] == "needs_input" else "review")

"""Plan and admit a task's ordered model candidates before transmitting its prompt."""
from .advanced_settings import LANES
from .model_settings import effective_fallbacks, preset_assignments
from .recommended import GO_MODELS, LANE_ROLES, FLOORS

CODEX_TIERS = {"gpt-6.2-astra": 4, "gpt-6-astra": 4, "gpt-6.2-sol": 3,
               "gpt-6.1-sol": 3, "gpt-6-sol": 3, "gpt-6-luna": 1, "gpt-6.1-terra": 2}
GO_TIERS = {model: tier for model, (tier, _) in GO_MODELS.items()}
GO_TIERS["deepseek-v4.1-flash"] = 1


class SubscriptionUnavailable(ValueError):
    """A failed account or quota check applies to all routes in its pool."""


def routing_role(category):
    return "implementer" if category == "bounded" else LANE_ROLES[category]


def quality_ok(row, category, *, mode):
    if category == "bounded" or (category == "medium" and mode != "recommended"):
        return True
    if category == "medium" and row["provider"] == "opencode_go" and row["model"] == "deepseek-v4.1-flash":
        return True
    tiers = {"codex": CODEX_TIERS, "opencode_go": GO_TIERS}.get(row["provider"], {})
    return tiers.get(row["model"], 0) >= FLOORS[routing_role(category)]


def preset_assignment(preset, category, role):
    return preset["lanes"].get(category) or preset["roles"].get(role)


FREE = {"opencode-free", "openrouter-free"}

SUPPORTED = {"codex", "opencode_go"}


def plan(category, model_settings, settings, primary, *, mode="configured"):
    if category not in LANES:
        raise ValueError("Choose a supported routing category")

    candidates = []
    seen = set()

    def add(route, provider, model, effort=None, boundary="external"):
        identity = (provider, model, effort, boundary)
        if identity not in seen:
            candidates.append({"route":route, "provider":provider, "model":model,
                               "effort":effort, "boundary":boundary})
            seen.add(identity)

    for route in settings["routes"].get(category, []):
        row = settings["route_catalog"][route]
        provider = "opencode_go" if row["provider"] == "opencode-go" else row["provider"]
        model = row["model"].removeprefix("opencode-go/") if provider == "opencode_go" else row["model"]
        add(route, provider, model, row.get("effort", "medium" if provider == "codex" else None), row["boundary"])

    def add_assignment(route, assignment):
        if assignment:
            add(route, assignment["provider"], assignment["model_id"], assignment.get("effort"))

    role = routing_role(category)
    presets = preset_assignments()
    primary_provider = (primary or {}).get("provider")
    primary_preset = presets["opencode-go" if primary_provider == "opencode_go" else "codex"]
    assigned = model_settings["roles"].get(role)
    if not assigned:
        assigned = primary if role == "implementer" else primary_preset["roles"][role]
    lane_assignment = model_settings["lanes"].get(category)
    primary_assignment = lane_assignment or assigned
    overrides = settings["fallbacks"]
    if mode == "recommended":
        # Give each provider's role assignment precedence over incidental lane routes.
        baseline = candidates.copy()
        candidates.clear()
        seen.clear()
        add_assignment("primary:" + role, primary_assignment)
        alternate = []
        for name, preset in presets.items():
            other = preset_assignment(preset, category, role)
            if other["provider"] != primary_assignment["provider"]:
                # A saved category restriction owns the set of eligible providers.
                configured = settings["routes"].get(category)
                if not configured or any(row["provider"] == other["provider"] for row in baseline):
                    add_assignment("recommended:" + name + ":" + role, other)
                    group, key = ("lanes", category) if category in preset["lanes"] else ("roles", role)
                    alternate.extend(effective_fallbacks(group, key, other, overrides))
    else:
        add_assignment("category:" + category, lane_assignment)
        add_assignment("role:" + role, assigned)
    for group, name, assignment in (("lanes", category, primary_assignment), ("roles", role, assigned)):
        for index, entry in enumerate(effective_fallbacks(group, name, assignment, overrides), 1):
            add_assignment(f"fallback:{group}:{name}:{index}", entry)
    if mode == "recommended":
        for index, entry in enumerate(alternate, 1):
            add_assignment(f"recommended:fallback:{index}", entry)
        for row in baseline:
            add(row["route"], row["provider"], row["model"], row["effort"], row["boundary"])
    return [row for row in candidates if quality_ok(row, category, mode=mode)]


def eligible(candidate, project):
    if candidate["provider"] == "mac-omlx":
        evidence=project.get("local_capability") or {}
        return (candidate["boundary"]=="shared_mac" and project.get("shared_mac_allowed") is True
                and evidence.get("model")==candidate["model"]
                and {"read","edit"}.issubset(evidence.get("capabilities") or []))
    if candidate["provider"] in FREE:
        return candidate["boundary"] == "external" and project["external_code_allowed"] is True
    return (candidate["provider"] in SUPPORTED and candidate["boundary"] == "external"
            and project["external_code_allowed"]
            and candidate["provider"] in project.get("automatic_cloud", []))


def go_fallback_candidates(candidates, selected):
    """Return the later saved models on the same subscription."""
    after_selected = False
    for candidate in candidates:
        if (after_selected and candidate["provider"] == "opencode_go"
                and candidate["model"] != selected["model"]
                and not candidate["model"].endswith(("-free", ":free"))):
            yield candidate
        if all(candidate[field] == selected[field] for field in ("route", "provider", "model", "effort")):
            after_selected = True


def choose(candidates, project, observe, *, existing=None, recommended=False, pressure=None):
    """Only the callback's metadata requests are allowed here."""
    if existing:
        keys=("route","provider","model","effort")
        candidates=[row for row in candidates if all(row[k]==existing[k] for k in keys)]
    rejected=[]
    admitted=[]
    unavailable = set()
    for row in candidates:
        provider = row["provider"]
        if provider in unavailable:
            reason = "subscription unavailable"
        elif not eligible(row,project):
            reason="unsupported adapter or project permission"
        else:
            try:
                result = observe(row)
                if not recommended or existing:
                    return row, result, rejected
                usage, score = pressure(row, result)
                if usage < 85:
                    admitted.append((score, row, result))
                    if provider == "mac-omlx":
                        break
                    unavailable.add(provider)  # Keep the first admissible model per subscription.
                    continue
                unavailable.add(provider)
                reason = "subscription reserve"
            except SubscriptionUnavailable:
                unavailable.add(provider)
                reason = "subscription unavailable"
            except (ValueError, OSError, RuntimeError, TimeoutError):
                reason="provider admission or model availability"
        rejected.append({**row,"reason":reason})
    if admitted:
        _, row, result = min(admitted, key=lambda item: item[0])
        return row, result, rejected
    raise ValueError("No admissible route in the saved selection. No model request was sent.")

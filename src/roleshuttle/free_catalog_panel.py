"""Metadata refresh and bounded guest probes for the settings panel."""

import json
from threading import Lock, RLock
import time

from .free_stage import bridge, OpenCodeFreeLimit
from .native_opencode_free import enabled
from .profile import profile_home, write_json

_probe = Lock()
_state_lock = RLock()
_VERIFIED_TTL = 86400


def state_path(kind):
    prefix = "opencode-free-native" if enabled() else "opencode-free"
    return profile_home() / f"{prefix}-{kind}.json"


def verified_guest_observations():
    path = state_path("verified")
    with _state_lock:
        try:
            verified = json.loads(path.read_bytes())
        except (FileNotFoundError, ValueError):
            return {}
        if not isinstance(verified, dict):
            return {}
        now = time.time()
        blocked = retry_deadlines(state_path("retry"))
        return {model: observed for model, observed in verified.items()
                if model.startswith("opencode/") and model not in blocked
                and type(observed) in (int, float) and 0 <= now - observed < _VERIFIED_TTL}


def verified_guest_models():
    return set(verified_guest_observations())


def remember_guest_limit(model, limit):
    with _state_lock:
        path = state_path("retry")
        if limit.retry_at:
            deadlines = retry_deadlines(path)
            write_json(path, {**deadlines, model: limit.retry_at})
        verified = verified_guest_observations()
        verified.pop(model, None)
        write_json(state_path("verified"), verified)


def retry_deadlines(path):
    try:
        deadlines = json.loads(path.read_bytes())
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(deadlines, dict):
        return {}
    return {model: until for model, until in deadlines.items()
            if type(until) in (int, float) and time.time() < until <= time.time() + 7 * 86400}


def action(name, request):
    path = state_path("retry")
    if name == "free-catalog":
        models = bridge("guest_catalog")
        deadlines = retry_deadlines(path)
        return {"models": models, "retry_at": {m: deadlines[m] for m in models if m in deadlines},
                "verified": sorted(verified_guest_models().intersection(models)), "checked_at": time.time(),
                "authorization": "native" if enabled() else "guest"}
    model = request.get("model")
    if not isinstance(model, str) or len(model) > 180 or not model.startswith("opencode/"):
        raise ValueError("Select an OpenCode Free model")
    if not _probe.acquire(blocking=False):
        raise ValueError("An OpenCode Free check is already running")
    try:
        deadlines = retry_deadlines(path)
        if model in deadlines:
            return {"status": "rate_limited", "retry_at": deadlines[model]}
        # The bridge rechecks the exact ID against a fresh isolated catalog.
        try:
            answer = bridge("complete", model=model, prompt="Return exactly OK.")
        except OpenCodeFreeLimit as limit:
            remember_guest_limit(model, limit)
            return {"status": "rate_limited", "retry_at": limit.retry_at}
        if not isinstance(answer, str) or answer.strip() != "OK":
            raise ValueError("OpenCode Free did not return the expected test response")
        with _state_lock:
            verified = {**verified_guest_observations(), model: time.time()}
            write_json(state_path("verified"), verified)
        return {"status": "available", "verified": True}
    finally:
        _probe.release()

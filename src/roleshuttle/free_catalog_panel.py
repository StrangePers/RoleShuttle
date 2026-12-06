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


class CacheAccessError(PermissionError):
    def __init__(self, path, operation):
        super().__init__(
            f"RoleShuttle cannot {operation} the OpenCode Free cache ({path.name}). "
            "Check the file and profile folder permissions for the account that starts RoleShuttle."
        )


def state_path(kind):
    prefix = "opencode-free-native" if enabled() else "opencode-free"
    return profile_home() / f"{prefix}-{kind}.json"


def read_cache(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b"{}"
    except PermissionError as error:
        raise CacheAccessError(path, "read") from error


def check_cache_read_access():
    for kind in ("verified", "retry"):
        read_cache(state_path(kind))


def write_cache(path, value):
    try:
        write_json(path, value)
    except PermissionError as error:
        raise CacheAccessError(path, "update") from error


def verified_guest_observations():
    path = state_path("verified")
    with _state_lock:
        try:
            verified = json.loads(read_cache(path))
        except ValueError:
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
            write_cache(path, {**deadlines, model: limit.retry_at})
        verified = verified_guest_observations()
        verified.pop(model, None)
        write_cache(state_path("verified"), verified)


def retry_deadlines(path):
    try:
        deadlines = json.loads(read_cache(path))
    except ValueError:
        return {}
    if not isinstance(deadlines, dict):
        return {}
    return {model: until for model, until in deadlines.items()
            if type(until) in (int, float) and time.time() < until <= time.time() + 7 * 86400}


def action(name, request):
    path = state_path("retry")
    if name == "free-catalog":
        deadlines = retry_deadlines(path)
        verified = verified_guest_models()
        models = bridge("guest_catalog")
        return {"models": models, "retry_at": {m: deadlines[m] for m in models if m in deadlines},
                "verified": sorted(verified.intersection(models)), "checked_at": time.time(),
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
        check_cache_read_access()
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
            write_cache(state_path("verified"), verified)
        return {"status": "available", "verified": True}
    finally:
        _probe.release()

"""Use the owner's OpenCode integration with strict, per-process free-route policy."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener
from urllib.parse import urlencode
from .go_stage import NoRedirect

from .profile import profile_home

MODEL = re.compile(r"opencode/[a-z0-9][a-z0-9._-]*-free\Z")
POLICIES = [
    {"action": "tool.use", "resource": "*", "effect": "deny"},
    {"action": "integration.use", "resource": "opencode", "effect": "deny"},
    {"action": "provider.use", "resource": "*", "effect": "deny"},
    {"action": "provider.use", "resource": "opencode", "effect": "allow"},
]


def enabled():
    return (profile_home() / "opencode-free-native.enabled").is_file()


def zero_price(row):
    if not isinstance(row, dict) or not {"input", "output"} <= row.keys():
        return False
    for value in row.values():
        if isinstance(value, dict):
            if not value or any(type(price) not in (int, float) or price != 0 for price in value.values()):
                return False
        elif type(value) not in (int, float) or value != 0:
            return False
    return True


def free_models(payload):
    models = []
    for row in payload.get("data", []):
        if not isinstance(row, dict) or row.get("providerID") != "opencode":
            continue
        name = row.get("id")
        if (not isinstance(name, str) or name != row.get("modelID")
                or not MODEL.fullmatch("opencode/" + name)
                or row.get("status") != "active" or row.get("enabled") is not True):
            continue
        cost = row.get("cost")
        capabilities = row.get("capabilities") or {}
        if (isinstance(cost, list) and cost and all(zero_price(tier) for tier in cost)
                and "text" in capabilities.get("input", []) and "text" in capabilities.get("output", [])):
            models.append("opencode/" + name)
    return list(dict.fromkeys(models))


def launch_settings(model=None):
    executable = Path(os.environ.get("ROLESHUTTLE_OPENCODE_BIN", ""))
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError("The configured OpenCode executable is unavailable")
    config = {"policies": POLICIES}
    if model:
        config.update(model=model, small_model=model)
    env = {**os.environ, "OPENCODE_CONFIG_CONTENT": json.dumps(config),
           "AGENT_CONSOLE_EXTRA_USAGE": "0"}
    return str(executable), env


def run(args, directory, model):
    executable, env = launch_settings(model)
    try:
        return subprocess.run([executable, *args], cwd=directory, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Authorized OpenCode Free returned no verifiable response") from None


def catalog():
    executable, env = launch_settings()
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with tempfile.TemporaryDirectory(prefix="rs-opencode-catalog-") as directory:
        path = Path(directory) / "server.log"
        with path.open("wb") as log:
            try:
                server = subprocess.Popen([executable, "serve", "--hostname", "127.0.0.1", "--port", "0"],
                                          cwd=directory, env=env, stdout=log, stderr=subprocess.DEVNULL,
                                          stdin=subprocess.DEVNULL)
            except OSError:
                raise ValueError("Authorized OpenCode Free catalogue is unavailable") from None
            try:
                deadline = time.monotonic() + 15
                query = urlencode({"location[directory]": directory})
                while server.poll() is None and time.monotonic() < deadline:
                    with path.open("rb") as output:
                        started = output.read(8192)
                    port = re.search(rb"server listening on http://127[.]0[.]0[.]1:(\d+)\s", started)
                    password = re.search(rb"server password (\S+)\s", started)
                    if port and password:
                        auth = base64.b64encode(b"opencode:" + password[1]).decode("ascii")
                        url = "http://127.0.0.1:" + port[1].decode("ascii") + "/api/model?" + query
                        try:
                            with opener.open(Request(url, headers={"Authorization": "Basic " + auth}),
                                             timeout=2) as response:
                                models = free_models(json.loads(response.read(2 * 1024 * 1024)))
                            if models:
                                return models
                        except (OSError, ValueError, TypeError, AttributeError):
                            pass
                    time.sleep(0.2)
            finally:
                if server.poll() is None:
                    server.kill()
                server.wait(timeout=5)
    raise ValueError("Authorized OpenCode Free catalogue is unavailable")


def completion_text(result):
    from .free_stage import OpenCodeFreeLimit

    parts = []
    finishes = []
    try:
        for line in result.stdout.splitlines():
            event = json.loads(line)
            kind = event.get("type")
            if kind == "error":
                error = event.get("error") or {}
                if error.get("type") == "provider.free-limit":
                    raise OpenCodeFreeLimit(error.get("retryAfterMs"))
                raise ValueError("Authorized OpenCode Free rejected the request")
            if kind in {"tool_use", "tool-use"}:
                raise ValueError("Authorized OpenCode Free attempted tool use")
            if kind == "text":
                parts.append(event["part"]["text"])
            if kind == "step_finish":
                finishes.append(event["part"])
        if (result.returncode or len(finishes) != 1 or finishes[0].get("reason") != "stop"
                or type(finishes[0].get("cost")) not in (int, float) or finishes[0]["cost"] != 0):
            raise ValueError("Authorized OpenCode Free did not confirm zero cost and a final result")
        text = "".join(parts).strip()
    except (KeyError, TypeError, AttributeError, UnicodeError):
        raise ValueError("Invalid authorized OpenCode Free response") from None
    if not text:
        raise ValueError("Authorized OpenCode Free returned no text")
    return text


def complete(model, prompt):
    if not MODEL.fullmatch(model) or model not in catalog():
        raise ValueError("Exact zero-price OpenCode Free model is unavailable")
    with tempfile.TemporaryDirectory(prefix="rs-opencode-free-") as directory:
        path = Path(directory) / "instructions.txt"
        path.write_text(prompt, encoding="utf-8")
        result = run(["run", "--standalone", "--archived", "-m", model, "--format", "json",
                      "--file", str(path), "Follow the attached instructions. Return only the requested result."],
                     directory, model)
        return completion_text(result)

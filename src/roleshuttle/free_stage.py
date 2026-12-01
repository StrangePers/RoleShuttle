"""Free adapter bridge to the locally preserved Console r28 worker."""
import json
import os
from pathlib import Path
import subprocess
import time

HELPER = r"""
import json, subprocess, sys, tempfile, time
from contextlib import chdir
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from agent_console.free_adapters import (
    observed_sources, opencode_rows, prepare_worker, route_rows, worker_environment,
)
from agent_console.task_support import stamp
from agent_console.runtime.dispatch import cli_prefix


def guest_catalog(args, *, timeout, env):
    # The v2.4 standalone API may return before discovery has loaded.
    import base64
    import re
    from urllib.parse import urlencode
    from urllib.request import Request, build_opener, ProxyHandler
    from agent_console.runtime.wallet import NoRedirect

    if args != ["api", "model.list", "--standalone"]:
        raise ValueError("Unexpected guest metadata request")
    log_path = Path("guest-server-ready.log")
    command = cli_prefix("opencode") + ["serve", "--hostname", "127.0.0.1", "--port", "0"]
    query = urlencode({"location[directory]": str(Path.cwd())})
    opener = build_opener(ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + timeout
    with log_path.open("wb") as log, subprocess.Popen(
        command, env=env, stdout=log, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
    ) as server:
        try:
            while server.poll() is None and time.monotonic() < deadline:
                with log_path.open("rb") as started:
                    output = started.read(8192)
                port = re.search(rb"server listening on http://127[.]0[.]0[.]1:(\d+)\s", output)
                password = re.search(rb"server password (\S+)\s", output)
                if port and password:
                    auth = base64.b64encode(b"opencode:" + password[1]).decode("ascii")
                    url = "http://127.0.0.1:" + port[1].decode("ascii") + "/api/model?" + query
                    request = Request(url, headers={"Authorization": "Basic " + auth})
                    remaining = max(0.1, deadline - time.monotonic())
                    try:
                        with opener.open(request, timeout=min(2, remaining)) as response:
                            catalog = json.loads(response.read(2 * 1024 * 1024))
                    except OSError:
                        pass
                    else:
                        if isinstance(catalog.get("data"), list) and catalog["data"]:
                            return catalog
                time.sleep(0.2)
            raise ValueError("Isolated OpenCode catalog did not load before the deadline")
        finally:
            if server.poll() is None:
                server.kill()
            server.wait(timeout=5)


request = json.load(sys.stdin)
with tempfile.TemporaryDirectory(prefix="roleshuttle-free-") as directory, chdir(directory):
    root = Path(directory)
    model = request.get("model", "")
    if request["action"] == "guest_catalog" or model.startswith("opencode/"):
        env, _ = worker_environment(root, model or "opencode/catalog-probe-free", 16384, "read")
        if request["action"] == "guest_catalog":
            config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            for field in ("model", "small_model", "agents"):
                config.pop(field, None)
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        guest = guest_catalog(["api", "model.list", "--standalone"], timeout=15, env=env)
        free_rows = [row for row in opencode_rows(guest) if row["provider"] == "opencode"]
        safe_ids = {row["id"] for row in free_rows}
        if any((row.get("providerID") != "opencode" or row.get("modelID") not in safe_ids)
               for row in guest["data"] if row.get("enabled") is True and row.get("status") == "active"):
            raise ValueError("Isolated guest catalog contains a non-free route")
        sources = {"opencode": {"state": "ok", "observed_at": stamp(), "models": free_rows}}
    else:
        sources = observed_sources(root, refresh=True)
    if request["action"] in {"catalog", "guest_catalog"}:
        result = [route["model"] for _, route, _ in route_rows(sources, time.time())]
    else:
        model = request["model"]
        if model.startswith("openrouter/"):
            from agent_console import free_adapters
            from urllib.request import Request, build_opener
            from agent_console.runtime.wallet import NoRedirect
            if not sys.argv[2]:
                raise ValueError("OpenRouter workspace BYOK must be confirmed disabled")
            def dedicated_key(key, *, timeout):
                try:
                    if not key:
                        raise ValueError("Missing dedicated OpenRouter key")
                    with build_opener(NoRedirect()).open(
                        Request("https://openrouter.ai/api/v1/key", headers={"Authorization": "Bearer " + key}),
                        timeout=timeout,
                    ) as response:
                        flags = json.loads(response.read(65536))["data"]
                    if flags.get("is_management_key") is not False or flags.get("is_provisioning_key") is not False:
                        raise ValueError("Dedicated OpenRouter inference key required")
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    print(json.dumps({"error": "openrouter_key_unavailable"}))
                    raise SystemExit from None
            free_adapters.free_account = dedicated_key
        if model.startswith("opencode/"):
            from agent_console import cloud_go
            cloud_go.native_json = lambda *args, **kwargs: guest
        environment, native_model = prepare_worker(root, sources, model, "read", timeout=30)
        if model.startswith("openrouter/") and request["action"] == "complete":
            from urllib.error import HTTPError
            payload = {
                "model": model.removeprefix("openrouter/"),
                "messages": [{"role": "user", "content": request["prompt"]}],
                "max_tokens": 1024,
                "provider": {"allow_fallbacks": False, "require_parameters": True,
                             "data_collection": "deny",
                             "max_price": dict.fromkeys(("prompt","completion","image","request"), 0)},
                "plugins": [{"id": name, "enabled": False} for name in
                            ("web","file-parser","response-healing","context-compression")],
            }
            headers = {"Authorization": "Bearer " + free_adapters.openrouter_key(),
                       "Content-Type": "application/json"}
            try:
                with build_opener(NoRedirect()).open(
                    Request("https://openrouter.ai/api/v1/chat/completions",
                            data=json.dumps(payload).encode(), headers=headers), timeout=90,
                ) as response:
                    reply = json.loads(response.read(524288))
            except HTTPError as error:
                print(json.dumps({"error": "openrouter_http", "status": error.code}))
                raise SystemExit
            if reply.get("usage", {}).get("cost") != 0 or reply["usage"].get("is_byok") is not False:
                raise ValueError("OpenRouter receipt must confirm zero cost and no BYOK")
            choice, = reply["choices"]
            text = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(text, str) or not text.strip():
                raise ValueError("Unexpected OpenRouter response")
            print(json.dumps(text.strip()))
            raise SystemExit
        result = True
        if request["action"] == "complete":
            config = json.loads(environment["OPENCODE_CONFIG_CONTENT"])
            deny = [{"action": "*", "resource": "*", "effect": "deny"}]
            config["permissions"] = deny
            for agent in config["agents"].values():
                agent["permissions"] = deny
            environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
            prompt = root / "prompt.txt"
            prompt.write_text(request["prompt"], encoding="utf-8")
            command = cli_prefix("opencode") + [
                "run", "--standalone", "-m", native_model, "--agent", "console-free-worker",
                "--format", "json", "--auto", "--file", str(prompt),
                "Follow the attached instructions. Return only the requested result."
            ]
            run = subprocess.run(command, cwd=root, env=environment, stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=90, check=False)
            messages = []
            for line in run.stdout.decode("utf-8").splitlines():
                event = json.loads(line)
                if event.get("type") == "error" and event.get("error", {}).get("type") == "provider.free-limit":
                    print(json.dumps({"error": "free_limit",
                                      "retry_after_ms": event["error"].get("retryAfterMs")}))
                    raise SystemExit
                if event.get("type") in {"error", "tool_use"}:
                    raise ValueError("Unexpected free worker event")
                if event.get("type") == "text":
                    messages.append(event["part"]["text"])
            result = "".join(messages).strip()
            if run.returncode or not result:
                raise ValueError("Empty free worker result")
    print(json.dumps(result))
"""


class OpenCodeFreeLimit(ValueError):
    def __init__(self, retry_after_ms):
        super().__init__("OpenCode Free returned HTTP 429")
        self.retry_at = (time.time() + retry_after_ms / 1000
                         if type(retry_after_ms) is int and 0 < retry_after_ms <= 7 * 86400000 else None)


def bridge(action, **values):
    from . import native_opencode_free

    if native_opencode_free.enabled():
        if action == "guest_catalog":
            return native_opencode_free.catalog()
        model = values.get("model", "")
        if model.startswith("opencode/"):
            if action == "authorize":
                if model not in native_opencode_free.catalog():
                    raise ValueError("Exact zero-price OpenCode Free model is unavailable")
                return True
            if action == "complete":
                return native_opencode_free.complete(model, values["prompt"])
    release = os.environ.get("ROLESHUTTLE_FREE_ADAPTER_ROOT")
    if not release:
        raise ValueError("The local free adapter bridge is not configured")
    root = Path(release)
    environment = os.environ.copy()
    # The regular OpenRouter key may be used by paid media workflows.
    environment.pop("OPENROUTER_API_KEY", None)
    executable = environment.get("ROLESHUTTLE_OPENCODE_BIN")
    if executable:
        path = Path(executable)
        if not path.is_absolute() or not path.is_file():
            raise ValueError("Configured OpenCode executable is unavailable")
        environment["PATH"] = str(path.parent) + os.pathsep + environment.get("PATH", "")
    try:
        result = subprocess.run(
            [str(root / ".venv/Scripts/python.exe"), "-I", "-B", "-c", HELPER, str(root / "src"),
             "confirmed" if environment.get("ROLESHUTTLE_OPENROUTER_BYOK_DISABLED") == "1" else ""],
            input=json.dumps({"action": action, **values}).encode("utf-8"), capture_output=True,
            env=environment, timeout=140 if action == "complete" else 45, check=True,
        )
        value = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("Free catalog, credential or isolated worker admission failed") from None
    if value == {"error": "openrouter_key_unavailable"}:
        from .launch_routing import SubscriptionUnavailable
        raise SubscriptionUnavailable("The dedicated OpenRouter Free key could not be admitted")
    if isinstance(value, dict) and value.get("error") == "openrouter_http":
        raise ValueError(f"OpenRouter Free rejected the request (HTTP {value['status']})")
    if isinstance(value, dict) and value.get("error") == "free_limit":
        raise OpenCodeFreeLimit(value.get("retry_after_ms"))
    return value


def candidates():
    from .free_catalog_panel import verified_guest_models
    try:
        available = bridge("catalog")
    except ValueError:
        available = []
    verified = ("openrouter/baidu/ernie-5.5-flash-preview:free",
                "openrouter/google/gemma-4-26b-a4b-it:free")
    available = [model for model in verified if model in available] + available
    rows = []
    distinct = dict.fromkeys(model for model in available if model.startswith("openrouter/"))
    for model in list(distinct)[:3]:
        rows.append({"route": "free:" + model, "provider": "openrouter-free",
                     "model": model, "effort": None, "boundary": "external"})
    guest = verified_guest_models()
    if guest:
        try:
            current = bridge("guest_catalog")
        except ValueError:
            current = []
        for model in [model for model in current if model in guest][:2]:
            rows.append({"route": "free:" + model, "provider": "opencode-free",
                         "model": model, "effort": None, "boundary": "external"})
    return rows


class FreeStage:
    def __init__(self, model):
        self.model = model

    def authorize(self):
        if self.model.startswith("opencode/"):
            from .free_catalog_panel import verified_guest_models
            if self.model not in verified_guest_models():
                raise ValueError("OpenCode Free needs a successful guest test before task launches")
        bridge("authorize", model=self.model)

    def complete(self, task_id, model, prompt):
        if model != self.model:
            raise ValueError("Free worker model changed")
        if model.startswith("opencode/"):
            self.authorize()
        try:
            text = bridge("complete", model=model, prompt=prompt)
        except OpenCodeFreeLimit as limit:
            from .free_catalog_panel import remember_guest_limit
            remember_guest_limit(model, limit)
            raise
        status = "needs_input" if text.startswith("QUESTION:") else "returned"
        from . import native_opencode_free
        usage = ({"cost": 0, "auth_source": "native_opencode"}
                 if model.startswith("opencode/") and native_opencode_free.enabled() else None)
        return {"model": model, "effort": None, "status": status, "usage": usage,
                "result": text.removeprefix("QUESTION:").strip() if status == "needs_input" else text}

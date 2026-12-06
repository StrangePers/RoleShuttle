import asyncio
import json
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import Request, urlopen
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from roleshuttle import native_opencode_free
from roleshuttle.local_tasks import database
from roleshuttle.review_pilot import pilot_report
from roleshuttle.settings_server import SettingsServer

source, wheel = map(Path, sys.argv[1:])
with ZipFile(wheel) as archive:
    files = [name for name in archive.namelist() if name.startswith("roleshuttle/")]
    assert all("roleshuttle/" + name in files for name in (
        "task_mcp.py", "review_pilot.py", "native_opencode_free.py",
        "free_catalog_panel.py", "settings_server.py", "benchflock.py", "task_mcp_recovery.py", "opencode-mcp-readiness.mjs"))
    assert all(archive.read(name) == (source / "src" / name).read_bytes() for name in files)

task = "a" * 32
assert version("roleshuttle") == "0.1.0a19+mcp.3.desktop.2.gofallback.1.rs07.6.main.2"
with database(write=True) as db:
    value = {"task_id": task, "revision": "b" * 32, "status": "planned", "phase": "prepared",
             "active": False, "created_at": "2026-12-01T00:00:00Z", "attempts": [],
             "contract": {"title": "Offline fixture", "project_id": "fixture", "mode": "read",
                          "repository": str(Path.cwd()), "allowed_paths": [], "allow_extra_usage": False}}
    db.execute("INSERT INTO tasks VALUES (?, ?, ?)", (task, None, json.dumps(value)))

async def probe(descriptor):
    params = StdioServerParameters(command=sys.executable,
        args=["-I", "-B", "-m", "roleshuttle.task_mcp", "--desktop", str(descriptor), "--task", task])
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        result = await client.call_tool("task_status", {})
        assert not result.is_error
        assert (result.structured_content or json.loads(result.content[0].text))["task_id"] == task

with TemporaryDirectory() as tmp, SettingsServer(0, autonomous_tasks=True) as server:
    descriptor = Path(tmp)/"desktop.json"
    descriptor.write_text(json.dumps({"port": server.server_port}))
    descriptor.with_name("panel.cap").write_text(json.dumps({"token": server.token}))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(server.origin+"/", timeout=5) as response:
            assert response.status == 200 and b"RoleShuttle" in response.read()
        request = Request(server.origin+"/api/local-tasks", headers={"Authorization": "Bearer "+server.token})
        with urlopen(request, timeout=5) as response:
            assert json.load(response)["enabled"]
        asyncio.run(asyncio.wait_for(probe(descriptor), 30))
        assert pilot_report()["observations"] == 0
        assert native_opencode_free.zero_price({"input": 0, "output": 0})
        assert not native_opencode_free.zero_price({"input": 0, "output": 1})
    finally:
        server.shutdown()
        thread.join()
print("Windows VM: desktop HTTP, live task MCP, Review Pilot and zero-price policy passed")

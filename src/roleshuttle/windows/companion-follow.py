"""Publish the desktop companion snapshot from private RoleShuttle data."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread

ROOT = Path(__file__).resolve().parent
config = json.loads((ROOT/"desktop.json").read_bytes())
os.environ.update(ROLESHUTTLE_HOME=config["profile"], ROLESHUTTLE_RUNTIME_ARGV="")
from roleshuttle.companion import desktop_task_row, publish
import sqlite3
from contextlib import closing
from roleshuttle.r28_archive import list_archive
from roleshuttle.stages import stage_items

stop=Event()
Thread(target=lambda:(os.read(sys.stdin.fileno(), 1),stop.set()),daemon=True).start()
while not stop.is_set():
    now=datetime.now(timezone.utc)
    stamp=now.isoformat()
    rows = [row for row in stage_items(now) if row["state"] == "running"]
    # Terminal records keep their transition time. A live publisher heartbeat
    # must not make yesterday's failure active again.
    database = Path(config["profile"]) / "local-tasks.sqlite3"
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
            recent = db.execute("SELECT record FROM tasks ORDER BY rowid DESC LIMIT 200").fetchall()
        for index, (encoded,) in enumerate(recent):
            row = desktop_task_row(json.loads(encoded), index, now)
            if row is not None:
                rows.append(row)
    for record in list_archive()["items"][:3]:
        rows.append({"id":record["task_id"],"source":"agent-console","title":record["title"],
                     "state":"review","updatedAt":stamp})
    priority={"waiting":0,"running":1,"failed":2,"review":3,"idle":4}
    rows.sort(key=lambda row:priority.get(row["state"],5))
    publish(rows[0]["state"] if rows else "idle",rows[:8],observed=stamp)
    stop.wait(2)

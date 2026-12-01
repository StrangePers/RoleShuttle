"""Record explicit operator observations outside the task and financial stores."""

from collections import Counter, defaultdict
from contextlib import closing
from math import isfinite
import re
import sqlite3
from statistics import median

from .profile import profile_home


CLIENTS = ("opencode", "codex", "claude", "t3code")
WEB_REASONS = ("preference", "large_diff", "session_closed", "client_limit", "unknown")
KIND_LENGTHS = {"question": 32, "review": 64}
DB_NAME = "review-pilot.sqlite3"


def add_arguments(commands):
    pilot = commands.add_parser("review-pilot", help="Record or summarize local review observations")
    actions = pilot.add_subparsers(dest="pilot_action", required=True)
    record = actions.add_parser("record", help="Record a completed question or diff review")
    record.add_argument("kind", choices=KIND_LENGTHS)
    record.add_argument("task_id")
    record.add_argument("decision_id", help="Question operation ID or whole-task diff fingerprint")
    record.add_argument("--origin", choices=CLIENTS, required=True)
    record.add_argument("--completed-in", choices=(*CLIENTS, "web", "cli"), required=True)
    record.add_argument("--web-reason", choices=WEB_REASONS, action="append",
                        help="Reason for visiting web, repeat once per observed transition")
    record.add_argument("--seconds", type=float, help="Elapsed time from opening to confirming the decision")
    record.add_argument("--replace", action="store_true", help="Correct this observation explicitly")
    actions.add_parser("report", help="Summarize observations without showing task IDs")


def record_observation(args):
    if not re.fullmatch("[0-9a-f]{32}", args.task_id):
        raise ValueError("Invalid task ID")
    if not re.fullmatch("[0-9a-f]{%d}" % KIND_LENGTHS[args.kind], args.decision_id):
        raise ValueError("Invalid question ID or review fingerprint")
    if args.completed_in == "web" and not args.web_reason:
        raise ValueError("A decision completed in web needs a web reason")
    if args.seconds is not None and (not isfinite(args.seconds) or args.seconds < 0):
        raise ValueError("Elapsed seconds must be finite and non-negative")
    path = profile_home() / DB_NAME
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = (args.kind, args.task_id, args.decision_id)
    web_reasons = ",".join(args.web_reason) if args.web_reason else None
    values = (args.origin, args.completed_in, web_reasons, args.seconds)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            kind TEXT NOT NULL, task_id TEXT NOT NULL, decision_id TEXT NOT NULL,
            origin TEXT NOT NULL, completed_in TEXT NOT NULL, web_reason TEXT, seconds REAL,
            PRIMARY KEY (kind, task_id, decision_id)
        )""")
        existing = db.execute("""SELECT origin, completed_in, web_reason, seconds FROM observations
            WHERE kind = ? AND task_id = ? AND decision_id = ?""", key).fetchone()
        if existing == values:
            return {"status": "already_recorded"}
        if existing is None:
            db.execute("""INSERT INTO observations
                (kind, task_id, decision_id, origin, completed_in, web_reason, seconds)
                VALUES (?, ?, ?, ?, ?, ?, ?)""", (*key, *values))
            return {"status": "recorded"}
        if not args.replace:
            raise ValueError("Observation differs. Use --replace to correct it explicitly.")
        db.execute("""UPDATE observations SET origin = ?, completed_in = ?, web_reason = ?, seconds = ?
            WHERE kind = ? AND task_id = ? AND decision_id = ?""", (*values, *key))
        return {"status": "replaced"}


def pilot_report():
    path = profile_home() / DB_NAME
    rows = []
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'observations'").fetchone():
                rows = db.execute("SELECT kind, origin, completed_in, web_reason, seconds FROM observations").fetchall()
    times = defaultdict(list)
    for _, _, surface, _, seconds in rows:
        if seconds is not None:
            times[surface].append(seconds)
    same_client = sum(origin == surface for _, origin, surface, _, _ in rows)
    return {
        "observations": len(rows),
        "by_kind": dict(Counter(kind for kind, *_ in rows)),
        "completed_in": dict(Counter(surface for _, _, surface, _, _ in rows)),
        "completed_in_original_client": same_client,
        "original_client_share": same_client / len(rows) if rows else None,
        "web_visits": dict(Counter(reason for _, _, _, visits, _ in rows if visits for reason in visits.split(","))),
        "elapsed_seconds": {
            surface: {"samples": len(samples), "median": median(samples)} for surface, samples in times.items()
        },
    }

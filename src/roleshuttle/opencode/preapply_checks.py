"""Verify a RoleShuttle correction on its task worktree before writing the checkout."""
import json
import re
from pathlib import Path
from uuid import uuid4

from . import request_correction as correction
from . import request_review as review
from roleshuttle.check_runner import run_check
from roleshuttle.local_acceptance import current_checks, unchanged
from roleshuttle.local_tasks import database, show_task
from roleshuttle.local_worktrees import _operation_lock, verify_task_worktree
from roleshuttle.profile import profile_home


def candidate_diagnostic(log, target, names):
    """Copy a candidate traceback location and standard type errors, without test source or private paths."""
    frames = re.findall(r'^\s*File "([^"\r\n]+)", line (\d+), in [^\r\n]+', log, re.MULTILINE)
    location = None
    for filename, line in reversed(frames):
        path = Path(filename)
        if path.is_absolute() and path.is_relative_to(target):
            name = path.relative_to(target).as_posix()
            if name in names:
                location = {"file": name, "line": int(line)}
                break
    if location is None:
        return None
    last = log.rstrip().splitlines()[-1]
    match = re.fullmatch(r"(TypeError|ValueError|AssertionError|AttributeError|IndexError|KeyError|ZeroDivisionError)(?::.*)?", last)
    if not match:
        return None
    location["exception"] = match[1]
    operands = re.fullmatch(r"TypeError: '([<>=!]{1,2})' not supported between instances of '([A-Za-z_]\w{0,63})' and '([A-Za-z_]\w{0,63})'", last)
    if operands:
        location.update(operator=operands[1], operand_types=[operands[2], operands[3]])
    return location



def verify(directory, final, change, after, *, for_review=False):
    home = profile_home()
    task_id = change["task_id"]
    fingerprint = change["worktree_fingerprint"]
    with _operation_lock(home, task_id):
        task = show_task(task_id)
        target = verify_task_worktree(home, task, clean=False)
        if target.resolve() == directory or correction.contents(target, list(after)) != after:
            raise ValueError("Check target does not match the approved file contents")
        if not unchanged(home, task, target, fingerprint):
            raise ValueError("Check target does not match the recorded worktree fingerprint")
        with database() as db:
            project, checks = current_checks(db, task, target)
        if (project["id"], project["revision"]) != (final["project"], final["project_revision"]):
            raise ValueError("Project or acceptance contract changed")
        if project.get("acceptance_mode") == "project":
            acceptance = task.get("acceptance") or {}
            if (task.get("status") != "accepted" or not acceptance.get("project_proof")
                    or acceptance.get("fingerprint") != fingerprint):
                raise ValueError("Project workflow proof is required for this fingerprint")
        rows = []
        started = review.now()
        stable = True
        for check in checks:
            row = run_check(check, target)
            result = {k: row[k] for k in ("id", "status", "exit_code")}
            if row["status"] != "passed":
                diagnostic = candidate_diagnostic((row.get("log") or {}).get("text", ""), target, after)
                if diagnostic is not None:
                    result["diagnostic"] = diagnostic
            rows.append(result)
            stable = unchanged(home, task, target, fingerprint)
            if not stable or row["status"] != "passed":
                break
        with database() as db:
            current_checks(db, task, target)
        passed = stable and len(rows) == len(checks) and all(row["status"] == "passed" for row in rows)
        key = review.digest(uuid4().hex)
        path = correction.receipt_path("review-check" if for_review else "preapply-check", key)
        path.parent.mkdir(exist_ok=True)
        record = dict(id=key, passed=passed, started=started, finished=review.now(),
                      review_receipt=final["id"], correction_receipt=change["id"],
                      project=project["id"], project_revision=project["revision"], session=final["session"],
                      task_id=task_id, worktree_fingerprint=fingerprint, diff_sha256=change["diff_sha256"],
                      worktree_unchanged=stable, checks=rows)
        review.save(path, record)
        if for_review:
            if not passed or not rows:
                raise ValueError("Registered checks must pass before issuing review evidence")
            return key
        if not passed:
            failed = [row["id"] for row in rows if row["status"] != "passed"]
            reason = "Registered acceptance checks failed: " + (", ".join(failed) or "worktree changed")
            review.invalidate_source(directory, final["id"], reason, failed_checks=failed, check_receipt=key)
            diagnostic = rows[-1].get("diagnostic") if rows else None
            if diagnostic:
                reason += ". Candidate error: " + json.dumps(diagnostic, ensure_ascii=False)
            raise ValueError(reason + ". Checkout untouched. New review required. Check receipt " + key)
        return key


def check_candidate(directory, session, correction_id):
    _, _, view = correction.corrected_view(directory, session, correction_id)
    change = json.loads(correction.receipt_path("correction", correction_id).read_bytes())
    from .apply_approved import confirm
    confirm(change, "implementer")
    return verify(directory, {**change, "id": None}, change, view["candidate_contents"], for_review=True)


if __name__ == "__main__":
    import sys
    print(check_candidate(Path(sys.argv[1]).resolve(strict=True), sys.argv[2], sys.argv[3]))

"""Apply one independently approved RoleShuttle correction to its registered checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from . import request_correction as correction
from . import request_review as review
from . import preapply_checks
from roleshuttle.local_worktrees import _operation_lock
from roleshuttle.profile import profile_home


def require(ok, message):
    if not ok:
        raise ValueError(message)


def receipt(kind, identity):
    record = json.loads(correction.receipt_path(kind, identity).read_bytes())
    require(record["id"] == identity and record["state"] == "completed", "Incomplete or mismatched receipt")
    return record


def confirm(record, role):
    assigned = record["assigned"]
    fallback = record.get("go_fallback")
    model = assigned["model_id"]
    if fallback is not None:
        failure = record.get("go_failure") or {}
        require(failure.get("model_id") == model and failure.get("finish_reason") == "length"
                and failure.get("response_id") and failure.get("response_id") != record["response_id"]
                and failure.get("billing_source") in {"go", "go-plus", "go-teams"}
                and type(failure.get("balance_cost")) in {int, float} and failure["balance_cost"] == 0
                and fallback["model_id"] != model, "Unverified primary Go failure")
        model = fallback["model_id"]
    require(record["role"] == role and assigned["provider"] == "opencode_go"
            and record["returned_model"] == model and record["provider"] == "opencode_go" and record["response_id"] and record["finish_reason"] == "stop"
            and record["allow_extra_usage"] is False and record["provider_useBalance"] is False
            and record["usage"]["billing_source"] in {"go", "go-plus", "go-teams"}
            and record["usage"]["balance_cost"] == 0, "Unverified provider receipt")


def hashes(texts):
    return {name: review.digest(value) if value is not None else None for name, value in texts.items()}


def git(root, *args, data=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return subprocess.run(["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "apply.ignoreWhitespace=no",
                           *args], input=data, env=env, capture_output=True, check=True).stdout


def apply(directory, session, identity):
    require(re.fullmatch(r"[A-Za-z0-9:._-]{1,200}", session), "Invalid session")
    final = receipt("review", identity)
    decision, body = review.final_decision(final.get("decision_response", ""))
    require(decision == final.get("decision") == "approve" and body == final["review"],
            "Final reviewer approval is required")
    change = receipt("correction", final["correction_receipt"])
    initial = receipt("review", change["source_review"])
    for record, role in ((initial, "reviewer"), (change, "implementer"), (final, "reviewer")):
        confirm(record, role)
        require((record["project"], record["project_revision"], record["base"]) ==
                (final["project"], final["project_revision"], final["base"]), "Project or revision mismatch")
    require(session == final["session"] == change["session"], "Foreign final review or correction session")
    if final.get("go_fallback") or change.get("go_fallback"):
        require(final["returned_model"] != change["returned_model"], "Final review must be independent")
    expected = review.digest(change["diff"])
    require(expected == final["diff_sha256"] == change["diff_sha256"] and change["files"] == final["files"]
            and final["source_review"] == initial["id"] and review.digest(initial["review"]) == final["source_findings_sha256"]
            and final["source_diff_sha256"] == initial["diff_sha256"] == change["source_diff_sha256"],
            "Inconsistent review chain")
    project = review.resolve_project(directory)
    require(Path(project["repository"]).resolve() == directory and project["id"] == final["project"]
            and project["revision"] == final["project_revision"] and review.repository_head(directory) == final["base"],
            "Checkout or project changed")
    require(project["external_code_allowed"] and final["assigned"] == review.model_settings.read_settings()["settings"]["roles"]["reviewer"],
            "Reviewer or project authorization changed")
    fallback = final.get("go_fallback")
    if fallback is not None:
        advanced = review.advanced_settings.read()
        require(advanced["revision"] == fallback["advanced_revision"], "Reviewer fallback settings changed")
        candidates = review.model_settings.effective_fallbacks(
            "roles", "reviewer", final["assigned"], advanced["settings"]["fallbacks"])
        require({"provider": "opencode_go", "model_id": final["returned_model"]} in candidates,
                "Actual reviewer is outside the configured Go fallbacks")
        review.advanced_settings.enforce_go(final["returned_model"], advanced)
    key = review.digest(json.dumps([session, identity, str(directory)]))
    path = correction.receipt_path("application", key)
    path.parent.mkdir(exist_ok=True)
    with _operation_lock(profile_home(), "apply-" + review.digest(str(directory).casefold())):
        def reject_changed_source(reason):
            review.invalidate_source(directory, identity, reason)
            raise review.SourceMismatch("Approval no longer matches the current candidate. A new review is required.")

        names = initial["files"]
        current = correction.contents(directory, names)
        index = hashlib.sha256(git(directory, "ls-files", "--stage", "-z")).hexdigest()
        if path.exists():
            app = json.loads(path.read_bytes())
            require((app["id"], app["session"], app["review_receipt"], app["diff_sha256"], app["index_sha256"]) ==
                    (key, session, identity, expected, index), "Application journal or index changed")
            if hashes(current) == app["after"]:
                if app["state"] == "prepared":
                    app.update(state="completed", finished=review.now())
                    review.save(path, app)
                require(app["state"] == "completed", "Application needs reconciliation")
                return app
            if app["state"] == "completed":
                raise ValueError("Destination diverged from the recorded application")
            require(app["state"] == "prepared", "Application needs reconciliation")
        if initial.get("review_epoch") != review.review_epoch(directory):
            raise review.SourceMismatch("Previous approval is obsolete. A new review of the current candidate is required.")
        if path.exists() and app["before"] != hashes(current):
            reject_changed_source("Destination diverged from prepared application")
        try:
            _, _, view = correction.corrected_view(directory, session, change["id"])
        except review.SourceMismatch as error:
            reject_changed_source(str(error))
        require(view["fingerprint"] == final["snapshot_fingerprint"] and view["diff"] == change["diff"]
                and review.digest(review.recorded_rereview_prompt(final["base"], view, final)) == final["prompt_sha256"],
                "Candidate or approved prompt changed")
        after = (view["candidate_contents"] if change.get("rejected_review")
                 else correction.parse_proposal(change["original_response"], current))
        require(correction.patch(current, after) == change["diff"], "Preimage does not yield the approved patch")
        patch = change["diff"].encode("utf8")
        git(directory, "apply", "--check", "--whitespace=nowarn", "-", data=patch)
        check_receipt = preapply_checks.verify(directory, final, change, after)
        app = dict(id=key, check_receipt=check_receipt, state="prepared", session=session, role="application", review_receipt=identity,
                   correction_receipt=change["id"], source_review=initial["id"], task_id=change["task_id"],
                   diff_sha256=expected, files=change["files"], base=final["base"], project=project["id"],
                   index_sha256=index, before=hashes(current), after=hashes(after), started=review.now())
        review.save(path, app)
        if (correction.contents(directory, names) != current or review.repository_head(directory) != final["base"]
                or hashlib.sha256(git(directory, "ls-files", "--stage", "-z")).hexdigest() != index):
            reject_changed_source("Checkout changed before apply")
        git(directory, "apply", "--whitespace=nowarn", "-", data=patch)
        actual = correction.contents(directory, names)
        require(actual == after and correction.patch(current, actual) == change["diff"], "Post-apply verification failed")
        app.update(state="completed", finished=review.now())
        review.save(path, app)
        return app


if __name__ == "__main__":
    try:
        print(json.dumps(apply(Path(sys.argv[1]).resolve(strict=True), sys.argv[2], sys.argv[3])))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))

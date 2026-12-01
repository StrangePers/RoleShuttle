# Optional integrations

## AgentWhisker

Install [AgentWhisker](https://github.com/StrangePers/agentwhisker) separately. In a local shell:

```sh
roleshuttle companion --state running
```

Choose the printed JSON file in AgentWhisker's status-file settings. Each invocation atomically updates the same file for the selected profile. The manual state command writes a fixed state and generic title. A controller can update the file from a trusted local compact task report:

```sh
roleshuttle companion --report <report.json>
roleshuttle companion --state idle
```

Valid states are idle, running, waiting and failed. Call after task transitions. The file holds its last update when the controller exits. Multiple controllers writing to it share the last update. Actual task text, repository paths, usage limits and credentials are outside this format.

For a task runtime with the Agent Console report format, publish a complete snapshot from the registered task IDs:

```sh
roleshuttle companion --task-id <first-id> --task-id <second-id>
```

You can also supply one `--report` per task instead. Both modes preserve the runtime's IDs and the status of each task. Wait states appear first. RoleShuttle replaces the file only after it has read and validated the complete snapshot. Run one publisher for the set of tasks you want to show. The generic JSON source can display these rows. Opening a runtime card requires the corresponding trusted AgentWhisker integration.

To track standalone runs, add `--record` to `delegate`, `consult` or `codex-stage`. The returned `stage_id` also identifies the on-disk result. Use `roleshuttle stage <stage-id>` to read it after a restart. A recorded result can contain sensitive text. Store the profile outside your repositories and keep its access local.

```sh
roleshuttle companion --snapshot
roleshuttle companion --follow --runtime-status <absolute-path-to-console-bridge-status.json>
```

The first command prints the output path. Point AgentWhisker at that file. The second refreshes it every two seconds from recorded stages and, if supplied, the existing Console bridge. Run it in one local process. It closes on Ctrl+C. Stale Console samples stop contributing task rows. The output contains task IDs, source, generic titles, states and timestamps. Results and decision text remain in the originating profile. Standalone stages use their own IDs. Use the `stage` command to open those results.

With a compatible AgentWhisker build, select the **RoleShuttle** source and click a finished stage to open its recorded result. The default source is `~/.roleshuttle/agentwhisker-status.json`. For a separate profile, set `AGENTWHISKER_ROLESHUTTLE_STATUS_FILE` to the absolute snapshot path before launching the pet. Console rows continue to use the pet's configured Console launcher to open their task cards.

## Private runtime configuration

The default profile directory is `~/.roleshuttle`. Set `ROLESHUTTLE_HOME` to an absolute directory to isolate a candidate build. In that directory, store `runtime.json` as a JSON object with `schema_version` set to `1` and `argv` set to the trusted runtime executable and any fixed arguments. Keep that file outside project repositories. `ROLESHUTTLE_RUNTIME_ARGV` overrides the file when set. Configure the runtime's own data directory separately when running on test data.

If the configured runtime supports the Agent Console `serve` command, run `roleshuttle dashboard` to open its existing model settings and task console. Run `roleshuttle dashboard --task-id <id>` to open a specific task. Use `--port` to select a separate test listener. The dashboard is supplied by the configured runtime and uses its local profile and authentication.

## Standalone model settings

Run `roleshuttle models serve` to open the local RoleShuttle panel. The panel saves role and category assignments, including Codex effort, in a versioned database under the private profile directory. Load a bundled preset as a draft or edit the fields, then save. If another window changed the settings, reload before saving. Use the **Reload saved settings** button to keep the current panel session.

`codex-stage --use-profile` uses a saved Codex role subject to the same native checks as an explicit model selection. The existing invocation keeps using its bundled defaults and explicit flags. Go assignments and category overrides can be saved for migration. Guarded tasks sent to Agent Console continue using their runtime's own routing policy.

```sh
roleshuttle models preview-console <path-to-console-config>
roleshuttle models import-console <path-to-console-config> --source-revision <console-revision> --target-revision <target-revision>
```

Review the differences and warnings before applying. The import merges supported assignments into the RoleShuttle profile. Existing local assignments absent from the source are preserved. Ordered lists with multiple choices and unsupported providers are reported in the preview. The source preset is reported for reference. Its rules, including how Agent Console computes `recommended`, remain in the Console runtime.

## Offline Recommended preview

```sh
roleshuttle recommend <snapshot.json>
```

Provide a JSON object with the following fields:

| Field | Contents |
| --- | --- |
| `task` | First-attempt task classification, required tools, context estimate, data and Extra Usage permissions, optional role, priority and dependencies |
| `policy` | Materialized r28-compatible routing policy with routes, current lane lists, model enrollment, freshness and admission rules |
| `baseline_routing` | Default lane lists for the corresponding policy version, used to detect explicitly narrowed lanes |
| `availability` | Saved route, subscription and optional free-catalog observations |
| `now` | The comparison time as Unix seconds. Observations carry their original timestamps |

The JSON output includes the chosen route, alternatives, quota pressure and decision reasons. `execution_admissible` mirrors the decision **in the supplied snapshot**. The command runs in `plan-only` mode and grants no authority to launch. Use synthetic snapshots for shared examples. Operational snapshots can describe private infrastructure and should stay local. Existing tasks with prior attempts still use the runtime's own retry and reconciliation logic.

The same calculation is available under **Recommended preview** in `roleshuttle models serve`. Select the snapshot JSON file and click **Preview route**. The authenticated loopback panel processes the snapshot in memory. It shows the selected model and effort, the decision based on the recorded checks, and expandable reasons for each candidate. Previewing leaves the saved assignments intact. Project authorization must already be reflected in the snapshot, as it is after r28 has prepared a task.

## Migrating private projects from Agent Console r28

Run the preview and import against a private profile copy outside the repository.
The source is a directory containing the r28 `projects/` files. The destination
is selected by `ROLESHUTTLE_HOME`.

```sh
roleshuttle local-project preview-console <r28-copy>
roleshuttle local-project import-console <r28-copy> --source-revision <source> --target-revision <target>
roleshuttle local-project resolve <checkout>
roleshuttle local-project audit
roleshuttle recommend <snapshot.json> --project <project-id>
```

The import disables both Extra Usage flags in the destination and preserves the
saved executable hashes. It imports profiles as a single registry update, rejects
conflicting local registrations and leaves an identical retry unchanged.
The report lists checkout and source binding issues separately from check
executables whose saved hashes no longer match. The audit reads these files
without running the registered commands. `ready` counts valid checkouts.
`ready_for_checks` also requires registered checks and matching executable hashes. After verifying a replacement tool,
update its registration with the current project revision. Model assignments use the separate `models import-console` flow.

A registered source must opt in to adding linked worktrees. RoleShuttle checks
Git's worktree registry, the shared Git directory and the source profile
revision. After a source change, resolve an authorized linked checkout again.
Any existing task retains its original project revision.

Project-scoped Recommended previews apply project cloud permissions, the data
boundary and exact local capability evidence. They read observations and return
a plan without contacting a provider. Model availability and quota still depend
on the observations supplied. Paths to installed tools, checkouts and operator
evidence refer to files on the local machine.

## Running baseline checks from the panel

Install the RoleShuttle wheel with `python -m pip install <wheel-file>`.
Use an absolute `ROLESHUTTLE_HOME` directory to start with a separate private
profile. The default profile is `~/.roleshuttle`.

Save a project configuration outside the repository. Replace the example paths
with the absolute paths to a Git checkout and a Python environment with pytest
installed.

```json
{
  "id": "example",
  "repository": "/absolute/path/to/project",
  "allowed_paths": ["tests/"],
  "checks": [
    {"id": "python-unit", "argv": ["/absolute/path/to/python", "-B", "-m", "pytest", "-q", "tests"]}
  ]
}
```

```sh
roleshuttle local-project register /absolute/path/to/project-profile.json
roleshuttle models serve --local-tasks
```

In the loopback panel, select the project, then choose **Prepare baseline
checks** and **Run baseline checks**. Preparation pins the project's current
commit. RoleShuttle creates a clean, detached worktree there and runs the
registered checks locally with Extra Usage disabled. For a failing check,
**Open failed check log** opens the last 32 KiB of stdout and stderr. Project
profiles, task receipts and check logs stay in the private profile.

## Preparing local tasks

```sh
roleshuttle local-project register <project.json>
roleshuttle local-task prepare <task.json> --request-id example-request
roleshuttle local-task show <task-id>
```

The project file has an `id`, an absolute path to the Git worktree root in `repository`, and an `allowed_paths` list. Use a trailing slash for a directory. Optional boolean fields `external_code_allowed`, `shared_mac_allowed`, and `extra_usage_allowed` default to false. Use `local-project show <id>` to read the current revision and pass it as `--revision` when updating a registration.

The task file has `project_id`, `title`, `mode` (`read` or `write`), and an `allowed_paths` list within the project scope. Optional `allow_extra_usage` defaults to false and requires project permission. Preparation pins the full base commit and project revision and stores the task under a stable ID. Repeating a preparation with the same request ID and contract returns the original record. The private RoleShuttle profile must be outside the registered repository. Prepared local records can be inspected across process restarts.

### Creating and recovering the worktree

```sh
roleshuttle local-task worktree <task-id>
roleshuttle local-task show <task-id>
```

RoleShuttle checks the project revision and source HEAD before creating one detached worktree in the private profile. The worktree starts from the full pinned commit. Uncommitted changes in the source tree stay there. The `worktree_ready` record gives the destination. A repeated call returns the same record.

After an interruption, the task records `creating_worktree`. Confirm that the interrupted Git process has stopped, then run:

```sh
roleshuttle local-task reconcile-worktree <task-id> --confirm-git-stopped
```

A clean worktree registered to the right repository and pinned commit is attached to the same task. If neither the path nor a Git worktree registration exists, the task returns to `prepared` and creation can be retried. A dirty, partial or inconsistent tree stays in place and requires inspection.

## Proposing a patch with a native subscription model

Supply a recent Recommended snapshot for the pinned project and a text file
containing the operator-approved instructions and excerpts. The first
standalone route supports a low-risk Codex implementer with Extra Usage off.
The native client checks ordinary subscription quota and zero usable extra
credits before starting a turn. The model receives the approved text in an
ephemeral read-only stage and returns a patch proposal.

```sh
roleshuttle local-task propose-patch <task-id> --prompt <approved.txt> --snapshot <routing.json>
roleshuttle local-task apply-model-patch <task-id>
```

The model operation is recorded before the request. Repeating the same prompt
after a saved result returns that result. A request with an uncertain outcome
remains in the task for inspection without an automatic retry. Apply uses the
existing scoped patch executor. Git checks the proposal against the clean pinned
base, including proposals without context lines. Review, check, and accept use its saved
fingerprint. A model question is saved with the task.

To answer a saved model question, read its ID from the private task record.
Use the original approved prompt, an answer file, and a fresh snapshot that
still admits the pinned model and effort.

```sh
roleshuttle local-task answer-model-question <task-id> --question-id <question-id> --prompt <approved.txt> --answer <answer.txt> --snapshot <routing.json>
```

Each answer starts a new ephemeral stage under the same RoleShuttle task.
It carries the approved prompt and the saved clarifications. A repeated answer
only reads the saved result. The question history stays in the private profile.

To send an unaccepted model result for correction, use its saved review
fingerprint and a file containing the operator's comment.

```sh
roleshuttle local-task revise-model-patch <task-id> --fingerprint <reviewed-fingerprint> --prompt <approved.txt> --comment <comment.txt> --snapshot <routing.json>
roleshuttle local-task apply-model-patch <task-id>
```

The correction is an incremental patch against the reviewed worktree, with a
new attempt under the same task ID. The existing check receipt is kept with
the earlier attempt. Review and run checks against the new fingerprint before
acceptance.

To stop a running model operation, read its ID from the private task record
after an active provider response has been observed.

```sh
roleshuttle local-task cancel-model <task-id> --operation-id <model-operation-id>
roleshuttle local-task show <task-id>
```

The cancellation request is saved once. RoleShuttle waits for the native turn
to terminate as interrupted and confirms that the provider closed the specific
open response. The final task record contains this receipt. If confirmation is
missing, the task requires reconciliation before it can proceed.

## Applying and reviewing a local patch

```sh
roleshuttle local-task execute <task-id> --patch <changes.patch>
roleshuttle local-task review <task-id>
```

The local executor applies an operator-supplied UTF-8 text patch of up to 2 MiB. It requires a writable task, the current project revision, and a clean pinned worktree. Run it on trusted repositories. The executor checks the patch paths and saves the attempt before Git writes. It makes no commit and adds nothing to the index. Binary patches, renames, copies and mode changes are outside this executor's supported format.

The saved receipt has a patch digest, changed paths and a review fingerprint. A repeated invocation with the same patch returns the original receipt. `local-task review` reads the current worktree and reports whether its fingerprint still matches.

If execution stops in `applying_patch`, inspect the existing diff and confirm Git has stopped. Then run `local-task reconcile-execution <task-id> --fingerprint <reviewed-fingerprint> --confirm-git-stopped`. This records the operator-reviewed result if its paths match the recorded attempt. A verified clean tree can return to `worktree_ready`, with the interrupted attempt retained. Reconciliation never reapplies the patch.

### Running checks and accepting a local result

Before preparing a task, register the project's trusted checks in its profile as a `checks` array. Each item has an `id`, an `argv` array starting with an absolute executable path and, optionally, a `timeout` from 1 to 300 seconds. Register updates using the current project revision.

```sh
roleshuttle local-task review <task-id>
roleshuttle local-task check <task-id> --fingerprint <reviewed-fingerprint>
roleshuttle local-task accept <task-id> --fingerprint <reviewed-fingerprint>
```

Review the diff before authorizing check commands, including any scripts they execute in the worktree. Checks run locally with a time limit and process-tree cleanup. Their receipt records exit codes and is bound to the exact attempt, project revision and fingerprint. Acceptance requires all registered checks to pass and the worktree to match the reviewed result. Acceptance records a local decision and leaves integration or committing to the operator.

Profiles using `acceptance_mode: project` also require
`local-task accept <task-id> --fingerprint <fingerprint> --project-proof <proof.json>`.
The proof contains `task_id`, the checked task `revision`, the `attempt` ID,
`fingerprint` and ordered `checks`. Each check has the exact registered
requirement as `id`, `status: passed`, an absolute `evidence` file outside the
task worktree, and its `evidence_sha256`. RoleShuttle validates the evidence
bytes and the passing local-check receipt for that result. Registered
`review_paths` are included in the review fingerprint.

If the checker stops before recording a receipt, confirm its processes have ended and use `local-task reconcile-checks <task-id> --fingerprint <reviewed-fingerprint> --confirm-checks-stopped`. A matching worktree can run the checks again. Model-backed workers continue to use the configured `roleshuttle task` runtime.

## Project Fieldnotes

Follow the [public setup guide](https://github.com/StrangePers/project-fieldnotes#start-a-notebook-for-your-project) to choose a notebook in the appropriate project. The skill can consult its start page before asking a repeated question. When a human answer changes a lasting requirement, the controller can propose a decision with a reason, a source and a revisit condition. Link that decision from the start page. Explicitly select the notebook and what is safe to share. Keep operational receipts and sensitive evidence in their original private location.

The [fictional example](../examples/project-notes/START-HERE.md) contains an original decision, a source and a follow-up condition. No account connection, notebook upload or automatic export is involved.

### OpenCode Go stream failures

OpenCode Go uses a 4 MiB response limit and a default request timeout of 150 seconds.
RoleShuttle records which limit stopped the stream. For a stopped request with a
saved provider response ID, **Check Go outcome** performs a read-only lookup.
HTTP 404 leaves the provider outcome unknown. If the original stream delivered
both the finish reason and zero-cost Go subscription usage for the same response
before reaching a limit, RoleShuttle saves that confirmation directly. A terminal
result confirms completion. RoleShuttle also confirms when connection setup failed
before it began sending the model request. A failure during or after sending
requires completion evidence. **Retry Go request** explicitly repeats the same
approved operation on the same task, after rechecking the project, worktree,
route and subscription admission. **Close Go task locally** also works when
there is no provider response ID. When the provider outcome is unknown, the
operator acknowledges that OpenCode Go may still be generating and that a new
run could use more subscription quota. Closing records the comment and the
known outcome at that time, preserves the original request and check history,
and leaves the closed task available for inspection.

## OpenCode review tools on Windows

Install the RoleShuttle wheel into the Python environment used by the RoleShuttle desktop runtime. Then run the installer with the absolute path to that runtime's `desktop.json`.

```powershell
python -m roleshuttle.opencode.install 'C:\path\to\desktop.json'
```

Restart OpenCode to load the plugin. The installer updates `plugins/roleshuttle-review.js` and `roleshuttle-review.runtime.json` in the OpenCode user configuration directory. To switch to an updated RoleShuttle environment, run the installer again with the updated desktop descriptor. Review, correction and application use the configured private profile and keep Extra Usage disabled.

A review that fails before transmission can be retried with the same tool inputs in the same dialogue. If delivery is uncertain and the receipt has a provider completion ID, the adapter attempts a read-only lookup. It only recovers a complete response with verified model and subscription billing. Otherwise the receipt remains unconfirmed and the adapter prevents a second submission. Only a verified final approval can authorize application.

### Keep the task-scoped MCP connected in OpenCode V2

For a native OpenCode chat in Orca, run the recovery command once before opening
or restoring the chat. Use the Python and private `desktop.json` from the
RoleShuttle installation. The descriptor must name the local OpenCode executable.
Pass the registered source checkout of the task.

```powershell
python -I -B -m roleshuttle.task_mcp_recovery --desktop 'C:\RoleShuttle\desktop.json' --task '<task-id>' --checkout 'D:\work\example' --watch-seconds 1800 --orca-project-config
```

Orca's private OpenCode server loads the task entry from
`.opencode/opencode.jsonc` at that checkout. The command pins the MCP protocol
to `2026-07-28` and checks that it can create the file without replacing an
existing configuration. Keep it running through chat restoration. Stop it with
Ctrl+C or let the watch window end to remove its temporary file. Global
configuration stays unchanged.

The watcher also loads a checkout-scoped readiness plugin. On prompt admission
it waits for the task's status and diff tools inside the private OpenCode
server, then reads that task's status under the session's permissions. The
probe retries only the read-only status call within 15 seconds and records the
result on the admitted message. It runs before the first normal request in a
restored chat and uses no extra model turn. If readiness cannot be confirmed,
the scoped RoleShuttle tools are withheld for that turn.

For OpenCode's shared background server, omit `--orca-project-config`. The
command checks that exact checkout's runtime catalog, restores a missing
registration and removes its own entry on exit.

Request approval with the checked fingerprint. If the native client cannot
display the confirmation form, RoleShuttle opens the task's review card in the
browser. Review the diff there and use **Accept result** to record a decision.
If the fingerprint changed in the meantime, the card asks for a fresh review.

## RoleShuttle MCP for Codex, Qwen Code and other clients

RoleShuttle exposes the guarded review, correction and apply tools through one local
stdio MCP server. Configure it in the agent runtime that owns the conversation.
A desktop client such as Orca can launch that runtime with its MCP configuration.

Install the wheel with its optional `mcp` extra in the trusted Python environment
named by the RoleShuttle desktop descriptor. For a local wheel, pass its path
with `[mcp]` appended to `python -m pip install`. Use a descriptor outside the
checkout. Its `python` and `profile` fields must point to the installed Python
and existing private profile. The descriptor's sibling `desktop.py` supplies
the existing trusted Go credential loader, just as in the OpenCode integration.

Each configured server is bound to one authorized checkout and private profile
through absolute command-line paths. Register the checkout in that profile with
the intended file scope, checks and route permissions before dispatching. Use
separate MCP configurations with distinct server names for separate checkouts.

For **Codex**, add this entry to the Codex configuration used by the client:

```toml
[mcp_servers.roleshuttle]
command = "C:/RoleShuttle/venv/Scripts/python.exe"
args = ["-I", "-B", "-m", "roleshuttle.mcp_tools", "--workspace", "D:/work/example", "--desktop-descriptor", "C:/RoleShuttle/desktop.json"]
tool_timeout_sec = 310
```

For **Qwen Code**, add this entry under `mcpServers` in the settings used for the
workspace:

```json
{
  "mcpServers": {
    "roleshuttle": {
      "command": "C:/RoleShuttle/venv/Scripts/python.exe",
      "args": ["-I", "-B", "-m", "roleshuttle.mcp_tools", "--workspace", "D:/work/example", "--desktop-descriptor", "C:/RoleShuttle/desktop.json"],
      "timeout": 310000
    }
  }
}
```

Select the conversation model in Codex, Qwen Code or the host application. Edit
the implementer and reviewer assignments in the bound private RoleShuttle profile.
This workflow uses the existing guarded OpenCode Go backend for those two roles
and requires subscription-only billing with Extra Usage off.

Interactive clients can ask for approval when an MCP tool is called. For a
headless run, authorize the four named RoleShuttle tools in the test client's
permission configuration. Qwen Code 1.0.0-preview.2 accepted these as
`mcp__roleshuttle__<tool-name>` entries in its allowlist. Codex 0.166.0 accepted
`default_tools_approval_mode = "approve"` on the dedicated
`[mcp_servers.roleshuttle]` entry in an isolated test profile. This setting covers
every tool on that server. Use it only for a server and checkout you authorize.

With a custom Responses provider, the provider also has to expose Codex's MCP
tools to the model and return each call with its original `namespace`. oMLX
0.8.3 was verified with Codex 0.166.0 and local GLM 5.3 Flash over an existing SSH
forward. Set the Codex model provider's `base_url` to the forwarded oMLX `/v1`
endpoint and use `wire_api = "responses"`.
[oMLX namespace support](https://github.com/jundot/omlx/pull/3664)

`roleshuttle_begin_workflow` allocates an ID without sending anything to a model.
Pass that ID to review, correction and apply. Keep it with the receipts when
switching clients or reconnecting. If an operation times out, resume with the
same workflow and inputs so the existing receipt and its retry guards still
apply. The server refuses receipts from another workflow.

When a registered check rejects application, request a new review of the
current checkout in the same workflow. Pass that new review's receipt ID to
`roleshuttle_request_correction`. RoleShuttle attaches the verified check failure
to the correction and final review.

When the final reviewer returns `request_changes`, pass that final review
receipt to `roleshuttle_request_correction` in the same workflow. The implementer
receives the rejected candidate and the latest findings. Review the resulting
correction in the same workflow and apply it using the new approval receipt.

For a trusted candidate that the operator authorizes for local testing, run
`python -I -m roleshuttle.opencode.preapply_checks <checkout> <workflow-id> <correction-id>`.
Pass the resulting ID as `check_receipt` to the MCP final review or as
`--check-receipt` to `roleshuttle.opencode.request_review`. A receipt from
another workflow is rejected. A receipt from another candidate within the same
workflow is rejected even when its checks passed. The reviewer receives the registered
check results for that exact candidate. Application still
requires independent approval and reruns the registered checks.

In the Windows OpenCode plugin, an operator can explicitly set
`allow_candidate_checks: true` in the trusted desktop descriptor to let the
client call `roleshuttle_check_candidate`. Use this setting for check commands
and candidate code the operator authorizes to execute on that machine. The
tool returns the receipt ID to pass to `roleshuttle_request_review`.

The Windows candidate was discovered by the installed Codex app server and Qwen
Code. A separate test ran the complete refusal and recovery cycle over stdio on
the installed wheel with an offline provider fixture, including replay from a
new MCP process and exact application of the approved patch.

### Import a BenchFlock manager result

Prepare a writable task at the exact source commit of a BenchFlock agent
request, then create its detached worktree. Use the installed BenchFlock
manager environment and the config that owns the original request.

```text
roleshuttle local-task import-benchflock <task-id> --manager-config <manager.toml> --request-id <request-uuid>
roleshuttle local-task review <task-id>
roleshuttle local-task check <task-id> --fingerprint <fingerprint>
roleshuttle local-task accept <task-id> --fingerprint <fingerprint>
```

The import reads the durable manager journal and looks up the same
request on its original executor. It requires a successful write-mode
agent job for the same source path and Git base. It downloads one
size- and SHA-256-verified `result.bundle`, checks that it contains exactly
one commit on that base, and derives the patch in a temporary Git
repository. The local patch attempt retains the request, store, job,
payload and artifact identities before it applies the scoped diff.
Importing the exact same result returns the same attempt. The import
does not submit work, land a branch or approve the result. Normal
RoleShuttle check, review and acceptance rules apply.

import { readFile, realpath } from "node:fs/promises";
import { dirname, isAbsolute, join, relative } from "node:path";

const digest = { type: "string", pattern: "^[0-9a-f]{64}$" };

async function panel(sessionID, directory) {
  const file = process.env.ROLESHUTTLE_SESSION_BINDING;
  if (!file || !isAbsolute(file)) throw new Error("Configure a private RoleShuttle session binding");
  const binding = JSON.parse(await readFile(file, "utf8"));
  const automatic = binding.task_id === undefined;
  if (((!automatic || binding.session !== undefined) && binding.session !== sessionID) || !directory || !isAbsolute(binding.checkout) ||
      relative(await realpath(binding.checkout), await realpath(directory)) !== "" ||
      (!automatic && !/^[0-9a-f]{32}$/.test(binding.task_id)) || !isAbsolute(binding.desktop)) {
    throw new Error("No RoleShuttle task bound to this session and checkout");
  }
  const descriptor = JSON.parse((await readFile(binding.desktop, "utf8")).replace(/^\uFEFF/, ""));
  if (!Number.isInteger(descriptor.port) || descriptor.port < 1 || descriptor.port > 65535)
    throw new Error("Invalid local RoleShuttle port");
  const origin = "http://127.0.0.1:" + descriptor.port;
  const capability = JSON.parse(await readFile(join(dirname(binding.desktop), "panel.cap"), "utf8"));
  async function post(action, args, signal) {
    let response;
    try {
      response = await fetch(origin + "/api/local/" + action, {
        method: "POST", redirect: "error", signal,
        headers: {Origin: origin, Authorization: "Bearer " + capability.token, "Content-Type": "application/json"},
        body: JSON.stringify(args),
      });
      if (response.ok) {
        const result = await response.json();
        if (!/^[0-9a-f]{32}$/.test(result.task_id) || (args.task_id && result.task_id !== args.task_id)) throw new Error("Task identity mismatch");
        return result;
      }
    } catch {
      throw new Error(!["diff", "status", "session-task"].includes(action) ? "Decision delivery unconfirmed. Read task status before retrying." :
        "Unable to verify the local task response");
    }
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "Local RoleShuttle request failed");
  }
  return async (action, args, signal) => {
    const identity = {session:sessionID, checkout:binding.checkout};
    if (action === "session-prepare") {
      if (!automatic || !binding.prepare) throw new Error("Task preparation unavailable in this binding");
      const prepare = {...binding.prepare};
      if (binding.orca_from_environment === true) {
        if (binding.session !== sessionID || prepare.orca_session_id !== undefined)
          throw new Error("Orca context requires a binding for this OpenCode session and no explicit Orca ID");
        const contextId = process.env.ORCA_AGENT_SESSION_ID?.replace(/^orca_session_id:/, "");
        if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(contextId || ""))
          throw new Error("No valid Orca session in this OpenCode process");
        prepare.orca_session_id = contextId;
        prepare.verify_orca_context = true;
      }
      return post(action, {...prepare, title:args.title, prompt:args.prompt, ...identity}, signal);
    }
    if (["launch", "apply", "check"].includes(action) && (!automatic || !binding.prepare))
      throw new Error("Execution is available only for tasks prepared by this client");
    const id = automatic ? (await post("session-task", identity, signal)).task_id : binding.task_id;
    return post(action, {...args, task_id:id}, signal);
  };
}

export default {
  id: "roleshuttle-local-task",
  async setup(ctx) {
    await ctx.tool.transform(editor => {
      function add(name, description, properties, action, project) {
        editor.add({name, description,
          input: {type: "object", properties, required: Object.keys(properties), additionalProperties: false},
          options: {codemode: false},
          async execute(args, context) {
            const session = await ctx.session.get({sessionID: context.sessionID});
            const call = await panel(context.sessionID, session.location?.directory);
            return {content: JSON.stringify(project(await call(action, args, context.signal)))};
          },
        });
      }
      const status = task => ({task_id:task.task_id, revision:task.revision, phase:task.phase,
        status:task.status, check:task.check_receipt && {id:task.check_receipt.id, passed:task.check_receipt.passed,
          fingerprint:task.check_receipt.fingerprint}, acceptance:task.acceptance && {fingerprint:task.acceptance.fingerprint,
          check_run_id:task.acceptance.check_run_id, accepted_at:task.acceptance.accepted_at}, operation_id:task.model_operation?.id,
        question:task.phase === "waiting_model_input" ? task.model_operation?.question : undefined});
      add("roleshuttle_local_prepare", "Prepare a task for this session using the controller's configured scope and route.",
        {title:{type:"string"}, prompt:{type:"string",maxLength:16384}}, "session-prepare", status);
      add("roleshuttle_local_launch", "Launch the prepared task under its existing project and model policy.", {}, "launch", status);
      add("roleshuttle_local_apply_patch", "Apply the returned model patch in the isolated task worktree.", {}, "apply", status);
      add("roleshuttle_local_check", "Run registered project checks against the displayed fingerprint.",
        {fingerprint:digest}, "check", status);
      add("roleshuttle_local_status", "Read the bound task state before resuming a review.", {}, "status", status);
      add("roleshuttle_local_answer", "Return the user's answer to the displayed question.",
        {operation_id:{type:"string"}, message:{type:"string",minLength:1,maxLength:4096}}, "answer", status);
      add("roleshuttle_local_diff", "Read the exact changes and fingerprint for the bound task.", {}, "diff",
        result => ({task_id:result.task_id, files:result.files, truncated:result.truncated, diff:result.diff, fingerprint:result.fingerprint,
          reviewable:result.reviewable, matches_receipt:result.matches_receipt}));
      add("roleshuttle_local_file_diff", "Read one changed file from the existing task diff.",
        {path:{type:"string"}}, "diff", result => ({task_id:result.task_id, diff:result.diff,
          fingerprint:result.fingerprint, truncated:result.truncated, violations:result.violations}));
      add("roleshuttle_local_revise", "Send a correction for the displayed fingerprint to the assigned implementer.",
        {fingerprint:digest, message:{type:"string",minLength:1,maxLength:4096}}, "revise", status);
    });
  },
};

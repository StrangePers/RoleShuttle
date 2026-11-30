import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";
import { promisify } from "node:util";

const exec = promisify(execFile);
const receiptID = { type: "string", pattern: "^[0-9a-f]{64}$" };

async function invoke(kind, directory, sessionID, receiptID, signal) {
  if (typeof directory !== "string" || !isAbsolute(directory)) throw new Error("Missing session checkout");
  const args = [directory, sessionID];
  const env = { ...process.env, AGENT_CONSOLE_EXTRA_USAGE: "0", PYTHONIOENCODING: "utf-8" };
  delete env.ROLESHUTTLE_OPENCODE_GO_KEY;
  const applying = kind === "apply";
  let executable = applying ? "/usr/local/bin/roleshuttle-apply-approved" : "/usr/local/bin/roleshuttle-request-" + kind;
  if (receiptID !== undefined) {
    if (kind === "review") args.push("--correction-receipt");
    args.push(receiptID);
  }
  if (process.platform === "win32") {
    const configDir = join(process.env.XDG_CONFIG_HOME || join(homedir(), ".config"), "opencode");
    const runtime = JSON.parse(await readFile(join(configDir, "roleshuttle-review.runtime.json"), "utf8"));
    const descriptor = runtime.desktop;
    if (typeof descriptor !== "string" || !isAbsolute(descriptor)) throw new Error("Invalid RoleShuttle descriptor");
    const config = JSON.parse((await readFile(descriptor, "utf8")).replace(/^\uFEFF/, ""));
    if (!isAbsolute(config.python) || !isAbsolute(config.profile)) throw new Error("Invalid RoleShuttle runtime");
    executable = config.python;
    env.ROLESHUTTLE_HOME = config.profile;
    env.ROLESHUTTLE_DESKTOP_DESCRIPTOR = descriptor;
    const module = applying ? "apply_approved" : "request_" + kind;
    args.unshift("-I", "-B", "-m", "roleshuttle.opencode." + module);
  }
  try {
    const { stdout } = await exec(executable, args, { env, windowsHide: true, signal, timeout: 300000, maxBuffer: 524288 });
    const r = JSON.parse(stdout);
    if (applying) {
      if (r.state !== "completed" || r.session !== sessionID || r.review_receipt !== receiptID ||
          r.role !== "application" || !/^[0-9a-f]{64}$/.test(r.id) || !/^[0-9a-f]{64}$/.test(r.diff_sha256))
        throw new Error("Unverified RoleShuttle application receipt");
      return r;
    }
    if (r.state !== "completed" || r.session !== sessionID || !r.response_id ||
        r.provider !== "opencode_go" || r.provider !== r.assigned?.provider || r.returned_model !== r.assigned.model_id ||
        r.allow_extra_usage !== false || r.provider_useBalance !== false || r.usage?.balance_cost !== 0 ||
        !["go","go-plus","go-teams"].includes(r.usage.billing_source) || r.finish_reason !== "stop" ||
        r.role !== (kind === "review" ? "reviewer" : "implementer") ||
        (kind === "correction" && (r.rejected_review ?? r.source_review) !== receiptID) ||
        (kind === "review" && receiptID && r.correction_receipt !== receiptID)) throw new Error("Unverified RoleShuttle receipt");
    return r;
  } catch (error) {
    throw new Error(String(error.stderr || error.message).trim().slice(-900));
  }
}
export default {
  id: "roleshuttle-review",
  async setup(ctx) {
    await ctx.tool.transform(editor => {
      editor.add({
        name: "roleshuttle_apply_approved",
        description: "Apply the exact correction approved by the assigned RoleShuttle reviewer to the current checkout. Requires its final review receipt and returns a local application receipt.",
        input: {type: "object", properties: {review_receipt: {...receiptID, description: "ID of the approving final review receipt"}}, required: ["review_receipt"], additionalProperties: false},
        options: {codemode: false},
        async execute({review_receipt}, context) {
          const session = await ctx.session.get({sessionID: context.sessionID});
          return {content: JSON.stringify(await invoke("apply", session.location?.directory, context.sessionID, review_receipt, context.signal))};
        },
      });
      editor.add({
        name: "roleshuttle_request_correction",
        description: "Send a current source review or a final request_changes receipt to the assigned implementer. The tool attaches any linked acceptance failure and returns the corrected diff and its receipt for independent review. The candidate stays in a separate worktree.",
        input: {type: "object", properties: {review_receipt: {...receiptID, description: "ID of the source review or final request_changes receipt"}}, required: ["review_receipt"], additionalProperties: false},
        options: {codemode: false},
        async execute({review_receipt}, context) {
          const session = await ctx.session.get({sessionID: context.sessionID});
          return {content: JSON.stringify(await invoke("correction", session.location?.directory, context.sessionID, review_receipt, context.signal))};
        },
      });
      editor.add({
        name: "roleshuttle_request_review",
        description: "Request independent review by the assigned RoleShuttle reviewer. With no arguments, review the working checkout and bind its active acceptance failure, if any. With a correction receipt, review that corrected diff.",
        input: {type: "object", properties: {correction_receipt: {...receiptID, description: "ID of the implementer's correction receipt"}}, additionalProperties: false},
        options: {codemode: false},
        async execute({correction_receipt}, context) {
          const session = await ctx.session.get({sessionID: context.sessionID});
          return {content: JSON.stringify(await invoke("review", session.location?.directory, context.sessionID, correction_receipt, context.signal))};
        },
      });
    });
  },
};

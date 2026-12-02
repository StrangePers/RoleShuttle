import { randomUUID } from "node:crypto";
import { realpath } from "node:fs/promises";
import { relative } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const KEY = "roleshuttle_mcp_readiness";

async function bounded(promise, signal) {
  signal.throwIfAborted();
  let onAbort;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        onAbort = () => reject(signal.reason);
        signal.addEventListener("abort", onAbort, { once: true });
      }),
    ]);
  } finally {
    signal.removeEventListener("abort", onAbort);
  }
}

function taskRecord(result) {
  const content = Array.isArray(result?.content) ? result.content : [result?.content];
  for (let item of [result?.output, ...content]) {
    if (item?.type === "text") item = item.text;
    if (typeof item === "string") {
      try {
        item = JSON.parse(item);
      } catch {
        continue;
      }
    }
    if (typeof item?.task_id === "string" && /^[0-9a-f]{32}$/.test(item?.revision || "")) {
      return item;
    }
  }
}

async function waitForStatus(ctx, session, event, prefix, taskId, signal, intervalMs) {
  const toolId = prefix + "task_status";
  let attempts = 0;
  let authorized = false;
  try {
    while (!signal.aborted) {
      let list;
      try {
        list = await bounded(ctx.tool.list(), signal);
        if (!Array.isArray(list) || list.some(entry => typeof entry?.id !== "string")) {
          throw new Error("Malformed private tool catalog");
        }
      } catch {
        // The private tool registry may still be starting after restore, or it
        // returned a malformed catalog; retry within this abortable interval.
        await delay(intervalMs, null, { signal });
        continue;
      }
      const tool = list.find(entry => entry.id === toolId);
      if (typeof tool?.execute === "function" && list.some(entry => entry.id === prefix + "task_diff")) {
        if (!authorized) {
          try {
            await bounded(ctx.permission.assert({
              sessionID: event.sessionID, agent: session.agent, action: toolId, resources: ["*"],
            }, { signal }), signal);
          } catch {
            return { state: signal.aborted ? "timeout" : "blocked", attempts };
          }
          authorized = true;
        }
        attempts += 1;
        try {
          const result = await bounded(tool.execute({}, {
            sessionID: event.sessionID, messageID: event.messageID, id: randomUUID(),
            agent: session.agent, signal, progress: async () => {},
          }), signal);
          const task = taskRecord(result);
          if (task?.task_id === taskId) {
            return { state: "ready", revision: task.revision, attempts };
          }
          if (task) return { state: "identity_mismatch", attempts };
        } catch {
          // Only this read-only operation may be repeated during startup.
        }
      }
      await delay(intervalMs, null, { signal });
    }
  } catch {
    // Timeout and a disposed private server both leave the task unready.
  }
  return { state: "timeout", attempts };
}

export function createReadinessPlugin({ taskId, checkout, timeoutMs = 15000, intervalMs = 400 }) {
  const prefix = "rs_task_" + taskId + "_";
  return {
    id: "roleshuttle-mcp-readiness",
    async setup(ctx) {
      if (relative(await realpath(checkout), await realpath(ctx.location.directory)) !== "") return;
      const generation = randomUUID();
      const probes = new Map();
      await ctx.session.hook("prompt", async event => {
        const controller = new AbortController();
        const { signal } = controller;
        const deadline = setTimeout(() => controller.abort(), timeoutMs);
        let probe;
        try {
          const session = await bounded(ctx.session.get({ sessionID: event.sessionID }, { signal }), signal);
          if (!session.location?.directory ||
              relative(await realpath(checkout), await realpath(session.location.directory)) !== "") return;
          probe = await waitForStatus(ctx, session, event, prefix, taskId, signal, intervalMs);
        } catch {
          probe = { state: signal.aborted ? "timeout" : "blocked", attempts: 0 };
        } finally {
          clearTimeout(deadline);
        }
        const receipt = {
          ...probe, task_id: taskId, session_id: event.sessionID, server_pid: process.pid, generation,
        };
        event.metadata = { ...event.metadata, [KEY]: receipt };
        // The model-facing context keeps message IDs but may omit stored metadata.
        probes.set(event.messageID, receipt);
        if (probes.size > 64) probes.delete(probes.keys().next().value);
      });

      await ctx.session.hook("context", event => {
        const prompt = event.messages.findLast(message => message.role === "user");
        const probe = probes.get(prompt?.id);
        const sameTask = probe?.task_id === taskId && probe.session_id === event.sessionID;
        if (sameTask && probe.state === "ready" && probe.generation === generation) return;
        const names = Object.keys(event.tools).filter(name => name.startsWith(prefix));
        if (!sameTask && !names.length) return;
        for (const name of names) delete event.tools[name];
        event.system.push({
          type: "text",
          text: "RoleShuttle MCP is unavailable for this turn. Report that status if the user requested a RoleShuttle action. Keep pending decisions unapplied.",
        });
      });
    },
  };
}

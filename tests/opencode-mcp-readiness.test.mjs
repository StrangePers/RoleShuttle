import assert from "node:assert/strict";
import test from "node:test";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createReadinessPlugin } from "../src/roleshuttle/opencode-mcp-readiness.mjs";

const task = "a".repeat(32);
const revision = "b".repeat(32);
const toolId = "rs_task_" + task + "_task_status";
const metadataKey = "roleshuttle_mcp_readiness";
const dir = fileURLToPath(new URL("..", import.meta.url));

async function fixture({ list, authorize, sessionDirectory = dir, timeoutMs = 100, hasDiff = true }) {
  const hooks = new Map();
  const ctx = {
    location: { directory: dir },
    tool: { list: async () => {
      const entries = await list();
      if (!Array.isArray(entries)) return entries;
      return [...entries, ...(hasDiff ? [{ id: "rs_task_" + task + "_task_diff" }] : [])];
    } },
    permission: { assert: authorize ?? (async () => {}) },
    session: {
      get: async () => ({ agent: "build", location: { directory: sessionDirectory } }),
      hook: async (stage, hook) => hooks.set(stage, hook),
    },
  };
  await createReadinessPlugin({ taskId: task, checkout: dir, timeoutMs, intervalMs: 5 }).setup(ctx);
  const prompt = { sessionID: "ses_bound", messageID: "msg_original", prompt: { text: "Read my diff" },
    metadata: { unrelated: true } };
  const modelContext = {
    sessionID: prompt.sessionID,
    tools: { [toolId]: {}, ["rs_task_" + task + "_request_acceptance"]: {}, unrelated: {} },
    messages: [{ role: "user", id: prompt.messageID }],
    system: [],
  };
  return { hooks, prompt, modelContext };
}

const statusResult = (taskId = task) => ({
  content: [{ type: "text", text: JSON.stringify({ task_id: taskId, revision }) }],
});

test("waits for the private registry and retries only a read-only task status", async () => {
  let reads = 0;
  let catalogs = 0;
  const approvals = [];
  const { hooks, prompt, modelContext } = await fixture({
    authorize: async input => approvals.push(input),
    list: async () => {
      if (++catalogs === 1) return [];
      return [{ id: toolId, execute: async (input, context) => {
        assert.deepEqual(input, {});
        assert.equal(context.sessionID, "ses_bound");
        assert.equal(context.messageID, "msg_original");
        if (++reads === 1) throw new Error("No tool named task_status");
        return statusResult();
      } }, { id: "other_tool", execute: () => assert.fail("unexpected tool") }];
    },
  });

  await hooks.get("prompt")(prompt);
  assert.equal(prompt.prompt.text, "Read my diff");
  assert.equal(prompt.metadata.unrelated, true);
  const { generation, ...receipt } = prompt.metadata[metadataKey];
  assert.match(generation, /^[0-9a-f-]{36}$/);
  assert.deepEqual(receipt, {
    state: "ready", revision, attempts: 2, task_id: task, session_id: "ses_bound", server_pid: process.pid,
  });
  assert.equal(approvals.length, 1);
  assert.equal(approvals[0].action, toolId);
  hooks.get("context")(modelContext);
  assert.equal(Object.keys(modelContext.tools).length, 3);
  assert.equal(modelContext.system.length, 0);
});

test("after permission denial, does not execute and removes only the task's tools", async () => {
  const { hooks, prompt, modelContext } = await fixture({
    authorize: async () => { throw new Error("denied"); },
    list: async () => [{ id: toolId, execute: () => assert.fail("policy bypass") }],
  });
  await hooks.get("prompt")(prompt);
  assert.equal(prompt.metadata[metadataKey].state, "blocked");
  assert.equal(prompt.metadata[metadataKey].attempts, 0);
  hooks.get("context")(modelContext);
  assert.deepEqual(Object.keys(modelContext.tools), ["unrelated"]);
  assert.match(modelContext.system[0].text, /unavailable/);
});

test("a different checkout has no readiness side effects", async () => {
  const { hooks, prompt } = await fixture({
    sessionDirectory: join(dir, "tests"),
    list: async () => assert.fail("cross-checkout probe"),
  });
  await hooks.get("prompt")(prompt);
  assert.deepEqual(prompt.metadata, { unrelated: true });
});

test("a stalled catalog is bounded and unavailable tools are withheld", async () => {
  const { hooks, prompt, modelContext } = await fixture({
    list: () => new Promise(() => {}),
    timeoutMs: 15,
  });
  await hooks.get("prompt")(prompt);
  assert.equal(prompt.metadata[metadataKey].state, "timeout");
  hooks.get("context")(modelContext);
  assert.deepEqual(Object.keys(modelContext.tools), ["unrelated"]);
});

test("a status for another task fails immediately without retry", async () => {
  const { hooks, prompt } = await fixture({
    list: async () => [{ id: toolId, execute: () => statusResult("c".repeat(32)) }],
  });
  await hooks.get("prompt")(prompt);
  assert.equal(prompt.metadata[metadataKey].state, "identity_mismatch");
  assert.equal(prompt.metadata[metadataKey].attempts, 1);
});

test("a receipt from an earlier plugin instance cannot enable current tools", async () => {
  const old = await fixture({
    list: async () => [{ id: toolId, execute: () => statusResult() }],
  });
  await old.hooks.get("prompt")(old.prompt);
  const refreshed = await fixture({ list: async () => [] });
  refreshed.hooks.get("context")(old.modelContext);
  assert.deepEqual(Object.keys(old.modelContext.tools), ["unrelated"]);
});

test("the exact admitted message determines readiness within the same session", async () => {
  const { hooks, prompt, modelContext } = await fixture({
    list: async () => [{ id: toolId, execute: () => statusResult() }],
  });
  await hooks.get("prompt")(prompt);
  modelContext.messages.push({ role: "user", id: "msg_other" });
  hooks.get("context")(modelContext);
  assert.deepEqual(Object.keys(modelContext.tools), ["unrelated"]);
});

test("status alone does not make a partially loaded registry ready", async () => {
  const { hooks, prompt } = await fixture({
    list: async () => [{ id: toolId, execute: () => assert.fail("diff is missing") }],
    hasDiff: false, timeoutMs: 15,
  });
  await hooks.get("prompt")(prompt);
  assert.equal(prompt.metadata[metadataKey].state, "timeout");
});

test("recovers when the private registry throws once during restore", async () => {
  let catalogs = 0;
  let reads = 0;
  const { hooks, prompt, modelContext } = await fixture({
    timeoutMs: 500,
    list: async () => {
      if (++catalogs === 1) throw new Error("Registry starting");
      return [{ id: toolId, execute: () => { reads += 1; return statusResult(); } }];
    },
  });
  await hooks.get("prompt")(prompt);
  hooks.get("context")(modelContext);
  assert.equal(prompt.metadata[metadataKey].state, "ready");
  assert.equal(catalogs, 2);
  assert.equal(reads, 1);
  assert.ok(modelContext.tools[toolId]);
});

test("a transient malformed catalog is retried before permission and status", async () => {
  let catalogs = 0;
  let reads = 0;
  const approvals = [];
  const { hooks, prompt, modelContext } = await fixture({
    timeoutMs: 500,
    authorize: async input => approvals.push(input),
    list: async () => {
      // First a non-array catalog, then an array whose entry has no string id.
      if (++catalogs === 1) return null;
      if (catalogs === 2) return [null];
      return [{ id: toolId, execute: () => { reads += 1; return statusResult(); } }];
    },
  });
  await hooks.get("prompt")(prompt);
  assert.equal(prompt.metadata[metadataKey].state, "ready");
  assert.equal(prompt.metadata[metadataKey].revision, revision);
  assert.equal(prompt.metadata[metadataKey].attempts, 1);
  assert.equal(catalogs, 3);
  assert.equal(reads, 1);
  assert.equal(approvals.length, 1);
  assert.equal(approvals[0].action, toolId);
  hooks.get("context")(modelContext);
  assert.ok(modelContext.tools[toolId]);
});

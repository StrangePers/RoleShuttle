import assert from "node:assert/strict";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import plugin from "../src/roleshuttle/opencode-local-task.mjs";

test("session binding scopes the diff and correction to the configured checkout and task", async t => {
  const root = await mkdtemp(join(tmpdir(), "rs-bound-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const desktop = join(root, "desktop.json");
  const binding = join(root, "binding.json");
  const id = "a".repeat(32);
  const fingerprint = "b".repeat(64);
  await writeFile(desktop, JSON.stringify({ port: 18779 }));
  await writeFile(join(root, "panel.cap"), JSON.stringify({ token: "fixture" }));
  await writeFile(binding, JSON.stringify({ checkout: root, session: "owner", task_id: id, desktop }));
  const previous = process.env.ROLESHUTTLE_SESSION_BINDING;
  process.env.ROLESHUTTLE_SESSION_BINDING = binding;
  t.after(() => {
    if (previous === undefined) delete process.env.ROLESHUTTLE_SESSION_BINDING;
    else process.env.ROLESHUTTLE_SESSION_BINDING = previous;
  });
  const tools = {};
  let directory = root;
  await plugin.setup({
    tool: { transform: cb => cb({ add: tool => { tools[tool.name] = tool; } }) },
    session: { get: async () => ({ location: { directory } }) },
  });
  const calls = [];
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return Response.json({ task_id: id, fingerprint, diff: "+hello" });
  });
  const read = sessionID => tools.roleshuttle_local_diff.execute({}, { sessionID });
  await assert.rejects(read("stranger"), /No RoleShuttle task bound/);
  directory = tmpdir();
  await assert.rejects(read("owner"), /No RoleShuttle task bound/);
  assert.equal(calls.length, 0);
  directory = root;
  const diff = JSON.parse((await read("owner")).content);
  assert.equal(diff.fingerprint, fingerprint);
  await tools.roleshuttle_local_revise.execute({ fingerprint, message: "Fix the title" }, { sessionID: "owner" });
  assert.deepEqual(calls.at(-1), ["http://127.0.0.1:18779/api/local/revise",
    { fingerprint, message: "Fix the title", task_id: id }]);
  fetch.mock.mockImplementation(async () => { throw new Error("response lost"); });
  await assert.rejects(tools.roleshuttle_local_revise.execute({fingerprint, message: "Again"}, {sessionID:"owner"}),
    /unconfirmed/);
  assert.equal(fetch.mock.callCount(), 3);
});

test("opt-in derives the Orca ID only from a pinned native OpenCode session", async t => {
  const root = await mkdtemp(join(tmpdir(), "rs-orca-binding-"));
  t.after(() => rm(root, {recursive:true, force:true}));
  const desktop = join(root, "desktop.json");
  const binding = join(root, "binding.json");
  const task = "a".repeat(32);
  const orca = "12345678-1234-4234-8234-123456789012";
  await writeFile(desktop, JSON.stringify({port:18779}));
  await writeFile(join(root, "panel.cap"), JSON.stringify({token:"fixture"}));
  const config = {checkout:root, desktop, session:"owner", orca_from_environment:true, prepare:{project_id:"demo"}};
  const env = {ROLESHUTTLE_SESSION_BINDING:binding, ORCA_AGENT_SESSION_ID:"orca_session_id:"+orca};
  const previous = Object.fromEntries(Object.keys(env).map(key => [key,process.env[key]]));
  Object.assign(process.env,env);
  t.after(() => {
    for (const [key,value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });
  const tools = {};
  await plugin.setup({
    tool:{transform: cb => cb({add: tool => {tools[tool.name] = tool;}})},
    session:{get: async () => ({location:{directory:root}})},
  });
  const calls = [];
  t.mock.method(globalThis,"fetch",async (_url,options) => {
    calls.push(JSON.parse(options.body));
    return Response.json({task_id:task});
  });
  const prepare = () => tools.roleshuttle_local_prepare.execute({title:"Review",prompt:"Fixture"}, {sessionID:"owner"});
  await writeFile(binding, JSON.stringify(config));
  await prepare();
  assert.equal(calls[0].orca_session_id,orca);
  assert.equal(calls[0].verify_orca_context,true);
  await writeFile(binding, JSON.stringify({...config,session:undefined}));
  await assert.rejects(prepare(), /binding for this OpenCode session/);
  await writeFile(binding, JSON.stringify(config));
  delete process.env.ORCA_AGENT_SESSION_ID;
  await assert.rejects(prepare(), /No valid Orca session/);
  assert.equal(calls.length,1);
});

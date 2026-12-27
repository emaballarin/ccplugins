import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { allowSite, dropUnstarted, type Manager, noteRefusal, runningNow, type Shared, startScript, tidy } from "../lib/shared.ts";

const folder = mkdtempSync(join(tmpdir(), "it's shared-"));
after(() => rmSync(folder, { recursive: true, force: true }));
const write = (name: string, wrapped: string) => {
  const script = join(folder, name);
  writeFileSync(script, startScript(wrapped, script));
  return script;
};
const state = (...scripts: string[]) => {
  const counted = { back: 0 };
  const manager = { cleanupAfterCommand: () => counted.back++, unregisterCommandNetworkLists: () => {} } as unknown as Manager;
  return { counted, shared: { enabled: true, running: new Set(scripts), manager: Promise.resolve(manager) } as Shared };
};

test("a wrapped command keeps its exit code and is given back once", async () => {
  const script = write("a.sh", "exit_with() { return 7; }; exit_with");
  const { counted, shared } = state(script);
  await tidy(shared);
  assert.equal(counted.back, 0, "not started yet");
  assert.equal(spawnSync("bash", [script]).status, 7);
  await tidy(shared);
  await tidy(shared);
  assert.equal(counted.back, 1);
});

test("nothing is given back while a job runs, whatever else ends; a killed one is", async () => {
  const job = write("job.sh", "sleep 20");
  const quick = write("quick.sh", "true");
  const { counted, shared } = state(job, quick);
  const child = spawn("bash", [job], { detached: true, stdio: "ignore" });
  await new Promise((r) => setTimeout(r, 200));
  spawnSync("bash", [quick]);
  await tidy(shared);
  assert.deepEqual([counted.back, shared.running.has(job)], [1, true]);
  const gone = new Promise((r) => child.on("close", r));
  process.kill(-(child.pid as number), "SIGKILL");
  await gone;
  await tidy(shared);
  assert.deepEqual([counted.back, shared.running.size], [2, 0]);
});

test("a command that waits for another call of its turn keeps its place; at the end of the turn it goes", async () => {
  const script = write("never.sh", "true");
  const { counted, shared } = state(script);
  shared.commands = new Map([[script, { id: "a", command: "true", sites: [], session: "s" }]]);
  utimesSync(script, new Date(), new Date(Date.now() - 60_000));
  await tidy(shared);
  assert.deepEqual([counted.back, runningNow(shared).length], [0, 1], "a person may take a minute to answer the other call");
  dropUnstarted("another session", shared);
  await tidy(shared);
  assert.equal(counted.back, 0);
  dropUnstarted("s", shared);
  await tidy(shared);
  assert.deepEqual([counted.back, runningNow(shared).length], [1, 0]);
});

test("a job that was started a moment ago is not taken for one that never will be", async () => {
  const script = write("young.sh", "true");
  const { counted, shared } = state(script);
  shared.commands = new Map([[script, { id: "a", command: "true", sites: [], session: "s" }]]);
  dropUnstarted("s", shared);
  await tidy(shared);
  assert.equal(counted.back, 0);
});

test("the sites allowed to a command go with it, and one that cannot be listed spoils no other", async () => {
  const script = write("sites.sh", "true");
  const { shared } = state(script);
  shared.commands = new Map([[script, { id: "a", command: "true", sites: [] }]]);
  const lists: Record<string, string[] | undefined> = {};
  const manager = {
    registerCommandNetworkLists: (id: string, { allowedDomains }: { allowedDomains: string[] }) => {
      if (allowedDomains.some((d) => !d.includes("."))) throw new Error("not a domain");
      lists[id] = allowedDomains;
    },
    unregisterCommandNetworkLists: (id: string) => void delete lists[id],
    cleanupAfterCommand: () => {},
  } as unknown as Manager;
  shared.manager = Promise.resolve(manager);
  for (const site of ["x.org:443", "intranet:443", "y.org:443", "x.org:443"]) allowSite(manager, "a", site, shared);
  assert.deepEqual(lists, { a: ["x.org:443", "y.org:443"] });
  writeFileSync(`${script}.state`, "done");
  await tidy(shared);
  assert.deepEqual(lists, {}, "its id opens nothing any more");
});

test("a refusal is kept for the tool call that runs the command, once", () => {
  const { shared } = state("/x/one.sh");
  shared.commands = new Map([["/x/one.sh", { id: "a", command: "true", sites: [] }]]);
  for (const id of ["a", "a", "gone"]) noteRefusal(id, "a paste site", shared);
  assert.deepEqual([...(shared.refusals ?? [])], [["/x/one.sh", ["a paste site"]]]);
});

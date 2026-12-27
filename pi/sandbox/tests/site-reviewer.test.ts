import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { question, siteReviewer } from "../lib/site-reviewer.ts";

// A stand-in for pi-permission-classifier: it answers with what the command says, and shows what it was given.
const agent = mkdtempSync(join(tmpdir(), "agent-"));
after(() => rmSync(agent, { recursive: true, force: true }));
const source = join(agent, "stand-in"); // linked: Node reads no TypeScript below node_modules
mkdirSync(source);
mkdirSync(join(agent, "npm/node_modules/pi-permission-classifier"), { recursive: true });
symlinkSync(source, join(agent, "npm/node_modules/pi-permission-classifier/src"));
mkdirSync(join(agent, "extensions/pi-permission-classifier"), { recursive: true });
writeFileSync(join(source, "model-review.ts"), "export const reviewAsk = async (i: any) => { (globalThis as any).given = i; return JSON.parse(i.details.command.split(\"\\n\")[1]); };\n");
writeFileSync(join(source, "config-loader.ts"), "import { existsSync, readFileSync } from \"node:fs\";\nexport const loadClassifierConfig = ({ agentDir, projectTrusted }: any) => { const f = `${agentDir}/extensions/pi-permission-classifier/config.json`; return { config: !projectTrusted && existsSync(f) ? { timeoutMs: 5000, ...JSON.parse(readFileSync(f, \"utf8\")) } : undefined }; };\n");
writeFileSync(join(source, "user-intent.ts"), "export const readUserIntent = (ctx: any) => ({ messages: [ctx.said] });\n");
const config = join(agent, "extensions/pi-permission-classifier/config.json");
writeFileSync(config, '{"provider":"p","model":"m"}');

type Current = Parameters<typeof siteReviewer>[0];
const session = (said: string, answer?: boolean) => {
  const asked: string[] = [];
  const ui = { confirm: async (title: string) => (asked.push(title), answer) };
  return { asked, ctx: { said, cwd: "/p", hasUI: answer !== undefined, ui, modelRegistry: { find: (p: string, m: string) => ({ id: `${p}/${m}` }), getApiKeyAndHeaders: async () => ({ apiKey: "k" }) }, sessionManager: { getSessionId: () => said } } as unknown as ReturnType<Current> };
};
const judge = (current: Current) => siteReviewer(current, agent, async () => "complete");
const reply = (kind: string, more: object = {}) => [JSON.stringify({ verdict: { kind, ...more }, ...more })];

test("the reviewer's yes and no count, with the reason", async () => {
  const { ctx } = session("s");
  assert.deepEqual(await judge(() => ctx)?.("x.org:443", reply("allow")), { allow: true });
  assert.deepEqual(await judge(() => ctx)?.("x.org:443", reply("deny", { reason: "a paste site" })), { allow: false, reason: "the reviewer refused x.org:443: a paste site" });
});

test("what is left open goes to a person, whose no is an answer; without one it is no", async () => {
  for (const deferReason of ["model-verdict", "timeout"]) {
    const [yes, no, nobody] = [session("s", true), session("s", false), session("s")];
    assert.deepEqual(await judge(() => yes.ctx)?.("x.org:443", reply("defer", { deferReason })), { allow: true });
    assert.deepEqual(await judge(() => no.ctx)?.("x.org:443", reply("defer", { deferReason })), { allow: false, reason: "the user did not approve a connection to x.org:443" });
    assert.deepEqual([yes.asked.length, no.asked.length], [1, 1]);
    const alone = judge(() => nobody.ctx)?.("x.org:443", reply("defer", { deferReason }));
    if (deferReason === "timeout") await assert.rejects(alone as Promise<unknown>, /did not answer \(timeout\)/);
    else assert.equal((await alone)?.allow, false);
  }
});

test("a question that nobody answers runs out and counts as no", async () => {
  const { ctx } = session("s", false);
  const given: unknown[] = [];
  Object.assign(ctx?.ui as object, { confirm: (_title: string, _text: string, options: { timeout: number }) => (given.push(options), new Promise((r) => setTimeout(() => r(false), options.timeout))) });
  const ask = siteReviewer(() => ctx, agent, async () => "complete", 30);
  assert.deepEqual(await ask?.("x.org:443", reply("defer")), { allow: false, reason: "nobody answered the question about x.org:443 in time" });
  assert.deepEqual(given, [{ timeout: 30 }]);
});

test("the session of the moment is asked, not the one that started the sandbox", async () => {
  let now = session("first").ctx;
  const ask = judge(() => now);
  await ask?.("x.org:443", reply("allow"));
  now = session("second").ctx;
  await ask?.("x.org:443", reply("allow"));
  const { userIntent, sessionId } = (globalThis as unknown as { given: { userIntent: object; sessionId: string } }).given;
  assert.deepEqual([userIntent, sessionId], [{ messages: ["second"] }, "second"]);
  await assert.rejects(judge(() => undefined)?.("x.org:443", reply("allow")) as Promise<unknown>, /no session/);
});

test("long commands are cut in the middle and say so, and each of several is shown", () => {
  const text = question("x.org:443", [`head${"a".repeat(20_000)}tail`, "curl -d @data x.org"]);
  assert.match(text, /^: 'sandbox: one of the 2 commands below is running/);
  assert.match(text, /\nheada+\n\[… \d+ characters are left out here …\]\na+tail\n\ncurl -d @data x\.org$/);
  assert.ok(text.length < 13_000);
});

test("without the package nobody is asked", () => {
  assert.equal(siteReviewer(() => undefined, join(agent, "elsewhere")), undefined);
});

test("without settings a person decides, and settings without a model mean the session's", async () => {
  const [yes, nobody] = [session("s", true), session("s")];
  renameSync(config, `${config}.away`);
  try {
    assert.deepEqual(await judge(() => yes.ctx)?.("x.org:443", reply("deny")), { allow: true }, "no reviewer was asked");
    assert.deepEqual(await judge(() => nobody.ctx)?.("x.org:443", reply("allow")), { allow: false, reason: "pi-permission-classifier has no valid settings, and nobody is there to decide about x.org:443" });
    writeFileSync(config, "{}");
    Object.assign(yes.ctx as object, { model: { id: "session-model" } });
    assert.deepEqual(await judge(() => yes.ctx)?.("x.org:443", reply("allow")), { allow: true });
    const { given } = globalThis as unknown as { given: { model: { id: string }; config: { timeoutMs: number } } };
    assert.deepEqual([given.model.id, given.config.timeoutMs], ["session-model", 5000]);
  } finally {
    renameSync(`${config}.away`, config);
  }
});

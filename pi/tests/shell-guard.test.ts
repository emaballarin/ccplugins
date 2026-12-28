import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { before, test } from "node:test";
import type { Ask, gateSetup, Permissions } from "../lib/gate.ts";
import { commandOf } from "../lib/commands.ts";
import { shared } from "../sandbox/lib/shared.ts";
import guard, { answer } from "../shell-guard.ts";
import { shellParser } from "../lib/shell-tree.ts";

before(() => shellParser(process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi/agent")));

type Handler = (event: object, ctx: object) => Promise<{ block?: boolean } | undefined>;

/** The guard with a stand-in gate that, like the real one, allows a chain when each of its pieces is allowed. */
async function load(rule: (piece: string) => boolean = (p) => /^(?:ls|cat|echo)\b/.test(p), { reachable = true, announced = true, setup = { state: "ready" } as Awaited<ReturnType<typeof gateSetup>>, denies = /^$/ } = {}) {
  const handlers: Record<string, Handler> = {};
  let ready: (data: unknown) => Promise<void> = async () => {};
  const links: Record<string, (ask: Ask) => Promise<{ kind: string }>> = {};
  const gate: Permissions = {
    checkPermission: (_surface, value = "") => ({ state: value !== "" && denies.test(value) ? "deny" : value === "true;true" || value.split(/;|\n/).every((p) => rule(p.trim())) ? "allow" : "ask" }),
    registerAuthorizer: (name, link) => {
      links[name] = link;
      return () => {};
    },
  };
  const pi = { exec: async () => ({ code: 1, stdout: "" }), on: (name: string, h: Handler) => (handlers[name] = h), events: { on: (_: string, h: typeof ready) => (ready = h) } };
  guard(pi as unknown as ExtensionAPI, async () => (reachable ? gate : undefined), async () => setup);
  if (announced) await ready({ sessionId: "s" });
  const call = async (command: string, toolCallId = "c1", toolName = "bash", cwd?: string) => {
    const input = { command, ...(cwd === undefined ? {} : { cwd }) };
    const result = await handlers.tool_call?.({ toolName, toolCallId, input }, { cwd: "/home/me/work", sessionManager: { getSessionId: () => "s" } });
    return { command: input.command, blocked: result?.block === true, name: (input as { name?: string }).name };
  };
  return { call, links };
}
const ask = (toolCallId: string | undefined, ...pieces: string[]): Ask => ({ toolCallId, accessIntent: { surface: "bash", askingUnits: pieces.map((command) => ({ command })) } });

test("a command that the rules allow but that cannot be read in full gets a line that makes the gate ask", async () => {
  const { call } = await load();
  assert.deepEqual(await call("ls -la"), { command: "ls -la", blocked: false, name: undefined });
  for (const tool of ["bash", "bg_run"]) assert.equal((await call("cat x > $f", "c1", tool)).command, ": 'shell-guard: this command uses variables or substitutions'\ncat x > $f");
  assert.equal((await call("python3 x.py")).command, "python3 x.py", "the gate asks by itself");
  assert.equal((await call("cat x > $f", "c1", "read")).command, "cat x > $f", "not a shell tool");
});

test("without a way to make the gate ask, the command is refused", async () => {
  const { call } = await load(() => true);
  assert.equal((await call("cat x > $f")).blocked, true);
  assert.equal((await (await load(undefined, { reachable: false })).call("ls")).blocked, true, "the gate cannot be reached");
  assert.equal((await (await load(undefined, { announced: false })).call("ls")).blocked, true, "the gate is installed and has not loaded");
  assert.equal((await (await load(undefined, { announced: false, setup: { state: "none" } })).call("ls")).blocked, false, "there is no gate");
  assert.equal((await (await load(undefined, { setup: { state: "wrong", why: "the order is wrong" } })).call("ls")).blocked, true, "the gate loads first");
});

test("the link approves only a settled command, and only the pieces that were read", async () => {
  const { call, links } = await load();
  const link = links["read-only-forms"];
  assert.ok(link);
  await call("ls | sort  -u", "a");
  assert.deepEqual(await link(ask("a", "sort -u")), { kind: "allow" });
  assert.deepEqual(await link(ask("a", "sort -u", "rm x")), { kind: "defer" }, "the gate saw a piece that was not read");
  assert.deepEqual(answer({ toolCallId: "a", accessIntent: { surface: "bash", askingUnits: [{ command: "sort -u", floor: "<unparsed-bash-subtree>" }] } }), { kind: "defer" });
  assert.deepEqual(answer({ toolCallId: "a", accessIntent: { surface: "path_write", askingUnits: [{ command: "sort -u" }] } }), { kind: "defer" });
  assert.deepEqual(answer(ask("a")), { kind: "defer" });
  await call("ls; rm x", "b");
  assert.deepEqual(answer(ask("b", "rm x")), { kind: "defer" });
  assert.deepEqual(answer(ask(undefined, "sort -u")), { kind: "defer" }, "forwarded from a subagent");
  assert.deepEqual(answer(ask("unknown", "sort -u")), { kind: "defer" });
});

test("a folder argument counts for background jobs only, and elsewhere nothing is settled", async () => {
  const { call, links } = await load();
  await call("sort a", "job", "bg_run", "sub");
  assert.deepEqual(await links["read-only-forms"]?.(ask("job", "sort a")), { kind: "defer" });
  await call("sort a", "here", "bg_run", "/home/me/work");
  assert.deepEqual(await links["read-only-forms"]?.(ask("here", "sort a")), { kind: "allow" });
  await call("sort a", "shell", "bash", "sub");
  assert.deepEqual(await links["read-only-forms"]?.(ask("shell", "sort a")), { kind: "allow" }, "bash ignores it");
});

test("a command that may write another project's memory is reviewed, its own is not", async () => {
  const { call } = await load((p) => /^(?:ls|cat|tree)\b/.test(p));
  const memory = (project: string) => `${homedir()}/.claude/projects/${project}/memory`;
  for (const c of [`cat x > ${memory("-other")}/a.md`, "cat x >> ~/.claude/projects/-other/memory/a.md", `tree -o ${memory("-other")}/a.md`]) assert.match((await call(c)).command, /shell-guard: this command may write the memory of another project/, c);
  for (const c of [`cat x > ${memory("-home-me-work")}/a.md`, `cat ${memory("-other")}/a.md`, "ls ~/.claude/projects/-other/memory"]) assert.equal((await call(c)).command, c);
});

test("with the sandbox on, a command that starts a script which deletes files says so to the reviewer", async () => {
  const folder = mkdtempSync(join(tmpdir(), "guard-"));
  const script = join(folder, "clean.py");
  writeFileSync(script, "shutil.rmtree('out')\n");
  const said = (name: string) => `# shell-guard: this command starts a script that deletes files: ${name}:1 shutil.rmtree("out")\n`;
  try {
    const { call } = await load();
    assert.match((await call(`python3 ${script}`, "off")).command, /^# shell-guard: this command runs, outside the sandbox, a script that deletes files: [^\n]*:1-1 shutil\.rmtree\("out"\)\npython3 /);
    assert.equal(commandOf("off")?.deletes, undefined, "that note is for the sandbox alone");
    shared().enabled = true;
    assert.equal((await call(`python3 ${script}`, "del")).command, `${said(script)}python3 ${script}`);
    assert.equal(commandOf("del")?.deletes, `${script}:1 shutil.rmtree('out')`);
    assert.equal(commandOf("del")?.command, `python3 ${script}`, "what runs is the command as the model wrote it");
    assert.equal((await call(`cat ${script}`, "read")).command, `cat ${script}`);
    assert.equal(commandOf("read")?.deletes, undefined);
    assert.equal((await call(`ssh host python3 ${script}`, "far")).command, `ssh host python3 ${script}`, "it runs elsewhere");
    assert.equal((await call("python3 clean.py", "job", "bg_run", folder)).command, `${said("clean.py")}python3 clean.py`, "in the job's own folder");
    const open = await load(() => true).then((g) => g.call(`python3 ${script} $x`));
    assert.equal(open.blocked, true, "no way to make the gate ask");
    const lax = await load((p) => /^(?:python3|true)\b/.test(p));
    assert.equal((await lax.call(`python3 ${script} $x`)).command, `: 'shell-guard: this command uses variables or substitutions, and starts a script that deletes files: ${script}:1 shutil.rmtree("out")'\npython3 ${script} $x`, "both reasons, in a form that makes the gate ask");
    const quoted = await load((p) => /^(?:python3|true)\b/.test(p), { denies: /rmtree/ });
    assert.match((await quoted.call(`python3 ${script} $x`)).command, /^: 'shell-guard: this command uses variables or substitutions, and starts a script that deletes files; details are not shown[^\n]*\npython3 /, "a rule that refuses the quoted line does not refuse the command");
    for (const loose of [await load((p) => !p.startsWith("python3")), await load(undefined, { denies: /^:/ })])
      assert.equal((await loose.call(`python3 ${script}`)).command, `${said(script)}python3 ${script}`, "rules about `:` do not matter to what is reviewed anyway");
    const partly = await load((p) => /^python3|^true\b|rmtree/.test(p));
    assert.match((await partly.call(`python3 ${script} $x`)).command, /details are not shown/, "a rule that allows the quoted line does not let the command by");
    const denied = await load(undefined, { denies: /python3/ });
    assert.equal((await denied.call(`python3 ${script}`)).command, `python3 ${script}`, "a refused command stays as it is");
  } finally {
    shared().enabled = false;
    rmSync(folder, { recursive: true });
  }
});

test("in a folder that the sandbox cannot protect, a command counts as one outside it", async () => {
  const folder = mkdtempSync(join(tmpdir(), "guard-"));
  writeFileSync(join(folder, "clean.py"), "shutil.rmtree('out')\n");
  try {
    const { call } = await load();
    shared().enabled = true;
    shared().fits = () => false;
    assert.match((await call(`python3 ${folder}/clean.py`)).command, /this command runs, outside the sandbox, a script/);
  } finally {
    shared().enabled = false;
    delete shared().fits;
    rmSync(folder, { recursive: true });
  }
});

test("where a rule refuses root rights, they are refused behind other programs as well", async () => {
  const { call } = await load(undefined, { denies: /^sudo\b/ });
  for (const command of ["sudo ls", "env sudo ls", "bash -c 'sudo ls'", "ls | xargs sudo rm"]) assert.equal((await call(command)).blocked, true, command);
  for (const command of ["echo sudo", "command -v sudo >/dev/null && echo yes", "if command -v sudo; then echo yes; fi", "cat > n.md <<E\nsudo ls\nE", "doas ls"]) assert.equal((await call(command)).blocked, false, command);
  assert.equal((await (await load()).call("sudo ls")).blocked, false, "without such a rule, the gate decides");
});

test("what is added to a command that is reviewed anyway is no command itself, is not too long, and a job keeps its name", async () => {
  const folder = mkdtempSync(join(tmpdir(), "guard-"));
  writeFileSync(join(folder, "clean.py"), `shutil.rmtree('${"o".repeat(80)}')\n`);
  try {
    const { call } = await load();
    const { command } = await call(`python3 ${folder}/clean.py`);
    assert.equal(command.split("\n").filter((line) => !line.startsWith("#")).join("\n"), `python3 ${folder}/clean.py`, "an answer for the session covers the command alone");
    const long = `python3 ${folder}/clean.py ${"x".repeat(7800)}`;
    const short = (await call(long)).command;
    assert.match(short, /^# shell-guard: this command runs, outside the sandbox, a script that deletes files; the command is too long to show details\n/);
    assert.ok(Buffer.byteLength(short) < 8192);
    assert.match((await call(`${long}${"x".repeat(300)}`)).command, /^# shell-guard: this command runs, outside the sandbox, a script that deletes files: /, "one that is too long for the classifier comes to a person, with everything");
    assert.equal((await call("python3 clean.py", "job", "bg_run", folder)).name, "python3 clean.py");
  } finally {
    rmSync(folder, { recursive: true });
  }
});

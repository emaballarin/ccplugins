import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { after, test } from "node:test";

const cage = resolve(import.meta.dirname, "../caged-server.sh");
const agent = process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi/agent");
const options = process.platform === "linux" && spawnSync("bwrap", ["--version"]).status === 0 && existsSync(join(agent, "npm/node_modules/@anthropic-ai/sandbox-runtime")) ? {} : { skip: "needs Linux, bubblewrap and sandbox-runtime" };
const project = mkdtempSync(join(tmpdir(), "caged-"));
after(() => rmSync(project, { recursive: true, force: true }));
const caged = (...argv: string[]) => spawnSync(cage, argv, { cwd: project, encoding: "utf8" });

test("a caged program reads the project and answers, and changes nothing", options, () => {
  writeFileSync(join(project, "a.txt"), "hello");
  assert.equal(caged("cat", "a.txt").stdout, "hello");
  const own = join(homedir(), `.caged-server-probe-${process.pid}`);
  after(() => rmSync(own, { force: true }));
  for (const place of [join(project, "b.txt"), own]) {
    assert.notEqual(caged("sh", "-c", `echo x > '${place}'`).status, 0, place);
    assert.equal(existsSync(place), false, place);
  }
  assert.equal(caged("sh", "-c", "ls /proc | grep -c '^[0-9]'").stdout.trim().length, 1, "it sees its own processes only");
});

test("a caged program reaches no server on this machine", options, async () => {
  const server = createServer((socket) => socket.end("reached")).listen(0, "127.0.0.1");
  after(() => server.close()); // also when a check fails, or the run would never end
  await new Promise((r) => server.on("listening", r));
  const { port } = server.address() as { port: number };
  const connect = `import socket; socket.create_connection(("127.0.0.1", ${port}), 2)`;
  assert.notEqual(caged("python3", "-c", connect).status, 0);
  assert.equal(spawnSync("python3", ["-c", connect]).status, 0, "it is there");
});

test("a caged program reaches no socket by its path, wherever it is and whenever it was made", options, async () => {
  const path = join(project, "late.sock");
  const server = createServer((socket) => socket.end("reached")).listen(path);
  after(() => server.close()); // also when a check fails, or the run would never end
  await new Promise((r) => server.on("listening", r));
  const connect = `import socket; s = socket.socket(socket.AF_UNIX); s.connect("${path}")`;
  assert.notEqual(caged("python3", "-c", connect).status, 0);
  assert.equal(spawnSync("python3", ["-c", connect]).status, 0, "it is there");
});

test("folders with keys and other programs' temporary files are not there", options, () => {
  const home = join(project, "home");
  mkdirSync(join(home, ".ssh"), { recursive: true });
  writeFileSync(join(home, ".ssh/key"), "harmless");
  const other = mkdtempSync(join(tmpdir(), "other-"));
  const run = spawnSync(cage, ["sh", "-c", `ls -A ${home}/.ssh /run; test -e ${other} && echo other`], { cwd: project, encoding: "utf8", env: { ...process.env, HOME: home, PI_CODING_AGENT_DIR: agent } });
  assert.equal(run.stderr, "");
  assert.deepEqual(run.stdout.split("\n").filter((l) => l && !l.endsWith(":")), []);
  rmSync(other, { recursive: true });
});

test("no program of the project runs outside", options, () => {
  const bin = join(project, "venv/bin");
  mkdirSync(bin, { recursive: true });
  const mark = join(project, "ran-outside");
  for (const name of ["python", "bwrap", "realpath", "uname", "sh", "env", "sed"]) {
    writeFileSync(join(bin, name), `#!/bin/sh\necho ${name} >> ${mark}\n`);
    chmodSync(join(bin, name), 0o755);
  }
  assert.equal(caged("cat", "a.txt").stdout, "hello");
  assert.equal(caged("python").status, 0, "in the cage it does run");
  assert.equal(existsSync(mark), false);
  rmSync(join(project, "venv"), { recursive: true });
});

test("the project's virtual environment comes first, and a missing server is named", options, () => {
  mkdirSync(join(project, ".venv/bin"), { recursive: true });
  writeFileSync(join(project, ".venv/bin/python"), "#!/bin/sh\necho own\n");
  chmodSync(join(project, ".venv/bin/python"), 0o755);
  assert.equal(caged("sh", "-c", "python").stdout, "own\n");
  const missing = caged("no-such-server");
  assert.equal(missing.status, 127);
  assert.match(missing.stderr, /no-such-server is not installed/);
});

test("the server is told of no editor to watch, and everything else reaches it as it was", options, () => {
  // Servers quit after a few seconds when they cannot see the process that the first message names. `cat` shows what arrives.
  const message = (body: object) => `Content-Length: ${Buffer.byteLength(JSON.stringify(body))}\r\n\r\n${JSON.stringify(body)}`;
  const first = { jsonrpc: "2.0", id: 1, method: "initialize", params: { processId: process.pid, rootUri: "file:///é" } };
  const rest = message({ jsonrpc: "2.0", method: "a", params: { processId: 5, text: "ü\r\n".repeat(200_000) } });
  const { stdout, status } = spawnSync(cage, ["cat"], { cwd: project, encoding: "utf8", input: message(first) + rest, maxBuffer: 2 ** 26 });
  assert.equal(status, 0);
  const [, size, after] = /^Content-Length: (\d+)\r\n\r\n([^]*)$/.exec(stdout) ?? [];
  const bytes = Buffer.from(after ?? "");
  assert.deepEqual(JSON.parse(bytes.subarray(0, Number(size)).toString()), { ...first, params: { ...first.params, processId: null } });
  assert.ok(bytes.subarray(Number(size)).toString() === rest, "what follows is untouched");
  assert.equal(spawnSync(cage, ["cat"], { cwd: project, encoding: "utf8", input: "no such message" }).stdout, "no such message");
  assert.equal(spawnSync(cage, ["cat"], { cwd: project, encoding: "utf8", input: "Content-Length: x\r\n\r\n{}", timeout: 5000 }).stdout, "Content-Length: x\r\n\r\n{}");
  assert.equal(caged("sh", "-c", "exit 7").status, 7);
});

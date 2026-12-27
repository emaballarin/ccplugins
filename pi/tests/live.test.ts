/**
 * The guard, the real permission gate and the sandbox inside a real Pi, in a home folder of its own. A script plays the
 * model and the shell tools run nothing. Skipped where the packages are not installed.
 */
import assert from "node:assert/strict";
import { execFile, spawn, spawnSync } from "node:child_process";
import { createServer } from "node:net";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { after, test } from "node:test";
import { sandboxConfig } from "../sandbox/lib/policy.ts";
import { connectionCheck } from "../sandbox/lib/connections.ts";
import { allowSite, askInternet, canProtect, type Manager, type Shared, wrap } from "../sandbox/lib/shared.ts";

const agent = process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi/agent");
const gate = join(agent, "npm/node_modules/@gotgenes/pi-permission-system");
const sandbox = join(agent, "npm/node_modules/@anthropic-ai/sandbox-runtime");
const release = join(agent, "install/current-version");
const pi = existsSync(release) ? join(agent, "install/releases", readFileSync(release, "utf8").trim(), "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js") : "";
const missing = [gate, sandbox, pi].find((p) => p === "" || !existsSync(p));
const options = missing === undefined ? {} : { skip: `not installed: ${missing || "Pi"}` };

const root = mkdtempSync(join(tmpdir(), "pi-live-"));
after(() => rmSync(root, { recursive: true, force: true }));
const home = join(root, "home");
const project = join(home, "work");
const own = join(home, ".pi/agent");
if (missing === undefined) {
  mkdirSync(join(own, "extensions/pi-permission-system"), { recursive: true });
  mkdirSync(join(project, "sub"), { recursive: true });
  mkdirSync(join(project, ".git"));
  mkdirSync(join(home, ".closed"));
  symlinkSync(join(agent, "npm"), join(own, "npm"));
  const here = resolve(import.meta.dirname, "../..");
  writeFileSync(join(own, "settings.json"), JSON.stringify({ packages: [join(import.meta.dirname, "live/model.ts"), here, gate, join(here, "pi/sandbox")], defaultProvider: "scripted", defaultModel: "m", defaultProjectTrust: "always", enableAnalytics: false }));
  const allow = ["cat *", "ls *", "cd *", "echo *", "rg *", "git status *", "git tag *", "wc *", "date *"];
  const rules = {
    "*": "ask",
    path: { "*": "allow", "~/.closed": "deny", "~/.closed/*": "deny" },
    external_directory: "ask",
    external_directory_read: "allow",
    grep: { "*": "allow", "~": "ask" },
    fetch_content: "allow",
    lsp_navigation: "allow",
    bash: { "*": "ask", ...Object.fromEntries(allow.map((rule) => [rule, "allow"])) },
  };
  writeFileSync(join(own, "extensions/pi-permission-system/config.json"), JSON.stringify({ authorizerChain: ["read-only-forms", "sandboxed"], shellTools: { bg_run: { commandArgument: "command", workdirArgument: "cwd" } }, permission: rules }));
}

interface Outcome {
  ran: boolean;
  text: string;
}
/** What Pi does with each call: a string is a shell command. Nobody is there to approve anything. */
function calls(list: (string | { tool: string; args: object })[], { cwd = project, env = {} }: { cwd?: string; env?: Record<string, string> } = {}): Outcome[] {
  const steps = list.map((c) => (typeof c === "string" ? { tool: "bash", args: { command: c } } : c));
  const inherited = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(?:PI_|CDPATH$)/.test(name)));
  const run = spawnSync(process.execPath, [pi, "--mode", "json", "-p", "--no-session", "--tools", "bash,bg_run,grep,fetch_content,lsp_navigation", "go"], { cwd, env: { ...inherited, HOME: home, PI_CODING_AGENT_DIR: own, PI_OFFLINE: "1", STEPS: JSON.stringify(steps), ...env }, encoding: "utf8", input: "", timeout: 60_000, maxBuffer: 1 << 28 });
  const events = run.stdout.split("\n").filter((l) => l.startsWith("{")).map((l) => JSON.parse(l) as { type: string; isError?: boolean; result?: { content?: { text?: string }[] } });
  const ends = events.filter((e) => e.type === "tool_execution_end");
  assert.equal(ends.length, list.length, `Pi answered ${ends.length} of ${list.length} calls: ${run.stderr.slice(-800)}`);
  assert.equal(run.status, 0, `Pi ended with ${run.status ?? run.signal}: ${run.stderr.slice(-800)}`);
  return ends.map((e) => ({ ran: e.isError !== true, text: e.result?.content?.map((c) => c.text ?? "").join("") ?? "" }));
}
const verdicts = (list: string[], given?: Parameters<typeof calls>[1]) => calls(list, given).map((o, i) => `${o.ran ? "runs" : "stops"}: ${list[i]}`);

const GOOD = ["ls -la | sort", "cat a | grep -n x", "cat > notes.md <<'EOF'\nit's `x` and $y\nEOF\nwc -l notes.md", "cd sub && find . -name '*.py' | sort && echo \"exit $?\"", "git status --short # it's fine"];
const BAD = ["python3 x.py", "f=~/.bashrc; cat x > $f", "d=closed; cat ~/.$d/id", "cat ~/.closed/id", "cat <<EOF\nrun `touch z`\nEOF", "echo a\\\n#b; touch z", "LD_PRELOAD=./x.so ls", "cat <<< \"$SOME_TOKEN\"", "cat /proc/self/environ", "cat /proc/net/../../self/environ", "wc --files0-from=/proc/self/environ", "cd nope; cat x > ../../.bashrc", "cd sub && ls & rg foo *", "cd sub && git status", "rg foo \"\"*", "grep -aR key .", "cat x > sub/../../.bashrc", "rg --pre ./x foo", "rg key ~", "ls; python3 x.py"];

test("in a real Pi, reading runs and the rest stops", options, () => {
  assert.deepEqual(verdicts(GOOD), GOOD.map((c) => `runs: ${c}`));
  assert.deepEqual(verdicts(BAD), BAD.map((c) => `stops: ${c}`));
  const [background, search] = calls([{ tool: "bg_run", args: { command: "cat x > $f" } }, { tool: "bg_run", args: { command: "rg key", cwd: "." } }], { cwd: home });
  assert.deepEqual([background?.ran, search?.ran], [false, false]);
});

test("in a real Pi, other tools stay within what the gate sees", options, () => {
  const search = [{ tool: "grep", args: { pattern: "nothing" } }];
  assert.equal(calls(search)[0]?.ran, true);
  assert.match(calls(search, { cwd: home })[0]?.text ?? "", /requires approval/);
  const [page, file, hover, rename] = calls([
    { tool: "fetch_content", args: { url: "https://example.org" } },
    { tool: "fetch_content", args: { url: join(home, ".closed/x.pdf") } },
    { tool: "lsp_navigation", args: { operation: "hover" } },
    { tool: "lsp_navigation", args: { operation: "rename_file", newFilePath: ".git/hooks/pre-commit" } },
  ]);
  assert.match(page?.text ?? "", /^WOULD USE/);
  assert.match(file?.text ?? "", /web addresses only/);
  assert.match(hover?.text ?? "", /^WOULD USE/);
  assert.match(rename?.text ?? "", /without a permission check/);
});

test("in a real Pi, the sandbox takes what belongs inside, unreviewed, and nothing else", options, () => {
  const env = { PI_SHELL_SANDBOX: "1" };
  const list = ["python3 x.py", "for f in a b; do cat $f; done", "git tag v1", "# outside the sandbox: needs it\npython3 x.py", "python3 x.py; git push origin main", "cat ~/.closed/id", "cat a ssh", "cat a > t.txt; git tag v1", "git tag -F - v1 < a", "# outside the sandbox: x\ncat a"];
  const got = calls(list, { env });
  assert.deepEqual(got.map((o) => o.ran), [true, true, true, false, false, false, true, false, false, false]);
  const wrapped = got.map((o) => /^WOULD RUN: bash \S*\/sandbox-run\/\S+\.sh #/.test(o.text));
  assert.deepEqual(wrapped, [true, true, false, false, false, false, true, false, false, false]);
  assert.equal(calls(["python3 x.py"], { env, cwd: home })[0]?.ran, false, "nothing runs inside from the home folder");
  assert.deepEqual(calls(["rm x.py", "for f in *.csv; do > $f; done"], { env }).map((o) => o.ran), [false, false], "deleting needs a reviewer, and there is none here");
});

test("in a real Pi, broken sandbox settings stop every command", options, () => {
  for (const text of ['{ "enabled": true, }', '{ "enabled": "true" }', '{ "enabled": true, "internet": "false" }', '{ "gpu": 0 }']) {
    writeFileSync(join(own, "sandbox.json"), text);
    assert.match(calls(["ls"])[0]?.text ?? "", /settings are broken/, text);
  }
  rmSync(join(own, "sandbox.json"));
});

test("in a real Pi, the wrong order of packages stops every command", options, () => {
  const file = join(own, "settings.json");
  const settings = readFileSync(file, "utf8");
  const parsed = JSON.parse(settings) as { packages: string[] };
  const [model, here, before, box] = parsed.packages as [string, string, string, string];
  writeFileSync(file, JSON.stringify({ ...parsed, packages: [model, before, here, box] }));
  assert.match(calls(["ls"])[0]?.text ?? "", /must be listed before/);
  writeFileSync(file, JSON.stringify({ ...parsed, packages: [model, here, join(root, "gone/pi-permission-system"), box] }));
  assert.match(calls(["ls"])[0]?.text ?? "", /not running/);
  writeFileSync(file, settings);
});

test("in the real sandbox, the way to the network filter is open and other sockets are not", { ...options, ...(process.platform === "linux" ? {} : { skip: "Linux only" }) }, async () => {
  const { SandboxManager: manager } = (await import(join(sandbox, "dist/index.js"))) as { SandboxManager: Manager };
  const other = join(root, "other.sock");
  const server = createServer().listen(other);
  await new Promise((r) => server.on("listening", r));
  const config = sandboxConfig({ home, cwd: project, runtimeDir: join(root, "run"), memory: join(root, "memory"), deny: [], envNames: [], scripts: join(own, "sandbox-run") });
  await manager.initialize(config);
  try {
    const needed = [manager.getLinuxHttpSocketPath(), manager.getLinuxSocksSocketPath()];
    assert.ok(needed.every((p) => p && existsSync(p)), "the library has moved its sockets");
    for (const [path, open] of [...needed.map((p) => [p, true] as const), [other, false] as const]) {
      const run = spawnSync("bash", ["-c", await wrap(manager, `test -S '${path}'`, config.filesystem, project)], { cwd: project });
      manager.cleanupAfterCommand();
      assert.equal(run.status === 0, open, path);
    }
  } finally {
    await manager.reset();
    server.close();
  }
});

test("in the real sandbox, a project's history is read-only and nobody can make one", { ...options, ...(process.platform === "linux" ? {} : { skip: "Linux only" }) }, async () => {
  const { SandboxManager: manager } = (await import(join(sandbox, "dist/index.js"))) as { SandboxManager: Manager };
  const repository = join(root, "repository");
  const nested = join(repository, "nested");
  mkdirSync(nested, { recursive: true });
  spawnSync("git", ["init", "-q", repository]);
  const before = process.cwd();
  const run = async (cwd: string, command: string, beside?: string) => {
    process.chdir(cwd); // the library protects the files of the folder it is started in
    const config = sandboxConfig({ home, cwd, runtimeDir: join(root, "run"), memory: join(root, "memory"), deny: [], envNames: [], scripts: join(own, "sandbox-run") });
    await manager.initialize(config, askInternet);
    const wrapped = (c: string) => wrap(manager, c, config.filesystem, cwd, { ignores: join(own, "sandbox-ignore") });
    const other = beside ? spawn("bash", ["-c", await wrapped(beside)], { cwd }) : undefined;
    for (const end = Date.now() + 5000; other && !existsSync(join(cwd, ".envrc")); await new Promise((r) => setTimeout(r, 10))) assert.ok(Date.now() < end && other.exitCode === null, "the command beside never held the stand-ins");
    try {
      return spawnSync("bash", ["-c", await wrapped(command)], { cwd }).status;
    } finally {
      if (other && other.exitCode === null) await new Promise((r) => other.on("exit", r));
      manager.cleanupAfterCommand();
      await manager.reset();
      process.chdir(before);
    }
  };
  assert.equal(await run(repository, "git status && echo x > a.txt"), 0);
  assert.equal(await run(repository, 'test "$(git status --short)" = "?? a.txt"'), 0, "git does not list the library's stand-ins");
  assert.equal(await run(repository, 'test "$(git status --short)" = "?? a.txt"', "sleep 1"), 0, "nor beside a command that holds them in place");
  assert.equal(await run(repository, 'test "$(ls)" = "$(printf "a.txt\nnested")"'), 0, "no stand-in shows in a listing");
  writeFileSync(join(repository, "lefthook.yml"), "x: 1\n");
  for (const attack of ["echo y >> lefthook.yml", "rm -f lefthook.yml", "mv lefthook.yml x", "echo y > lefthook-local.yml"]) assert.notEqual(await run(repository, attack), 0, attack);
  rmSync(join(repository, "lefthook.yml"));
  // Repositories whose real folder lies elsewhere in the project, and one with a submodule.
  const apart = join(root, "apart");
  spawnSync("git", ["init", "-q", `--separate-git-dir=${join(apart, ".bare")}`, apart]);
  assert.notEqual(await run(apart, "git status && echo x >> .bare/config"), 0);
  const git = (...args: string[]) => spawnSync("git", ["-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "protocol.file.allow=always", ...args], { cwd: repository });
  git("-C", apart, "commit", "-q", "--allow-empty", "-m", "x");
  assert.equal(git("submodule", "add", "-q", apart, "part").status, 0);
  for (const attack of ["echo 'gitdir: ../planted' > part/.git", "mv part moved", "ln -sf /tmp part/.git"]) assert.notEqual(await run(repository, attack), 0, attack);
  assert.equal(await run(repository, "echo x > part/b.txt && git status"), 0, "ordinary work in it goes on");
  assert.notEqual(await run(repository, 'echo x >> "$GIT_CONFIG_VALUE_0"'), 0, "Pi writes the ignore list, no command does");
  assert.notEqual(await run(repository, 'ln -sf "$PWD/a.txt" "$GIT_CONFIG_VALUE_0"'), 0);
  // One that is not checked out, and settings and hooks that git finds in the project.
  git("commit", "-q", "-m", "x");
  const clone = join(root, "clone");
  git("clone", "-q", repository, clone);
  assert.notEqual(await run(clone, "test -d part && mkdir -p part/.git/objects"), 0);
  writeFileSync(join(clone, "shared.gitconfig"), "[user]\n\tname = t\n");
  mkdirSync(join(clone, "hooks"));
  git("-C", clone, "config", "include.path", "../shared.gitconfig");
  git("-C", clone, "config", "core.hooksPath", "hooks");
  assert.notEqual(await run(clone, "echo x >> shared.gitconfig"), 0);
  assert.notEqual(await run(clone, "echo x > hooks/pre-commit"), 0);
  assert.equal(await run(clone, "echo x > c.txt && git status && test -d part"), 0);
  git("-C", clone, "config", "--add", "include.path", "../missing.gitconfig");
  git("-C", clone, "config", "includeIf.onbranch:later.path", "../later.gitconfig");
  for (const file of ["missing.gitconfig", "later.gitconfig"]) assert.notEqual(await run(clone, `echo '[core]' > ${file}`), 0, file);
  symlinkSync("hooks", join(clone, "linked"));
  assert.equal(canProtect(clone), true);
  git("-C", clone, "config", "core.hooksPath", "linked");
  assert.equal(canProtect(clone), false, "the hooks folder is a link");
  assert.notEqual(await run(repository, "echo x >> .git/HEAD"), 0);
  assert.equal(await run(nested, "git status"), 0, "git finds the repository above");
  assert.notEqual(await run(nested, "mkdir -p .git/hooks"), 0);
  assert.notEqual(await run(nested, "echo x >> ../.git/config"), 0, "the repository around it is closed, too");
  assert.equal(existsSync(join(nested, ".git")), false, "nothing is left behind");
  const plain = join(root, "plain");
  mkdirSync(plain);
  assert.notEqual(await run(plain, "mkdir objects refs; echo 'ref: refs/heads/main' > HEAD"), 0, "a folder must not become a repository by itself");
  symlinkSync(join(repository, ".git"), join(plain, ".git"));
  assert.deepEqual([canProtect(repository), canProtect(nested), canProtect(plain)], [true, true, false], "a .git that is a link");
  const [bare, linked] = [join(root, "bare"), join(root, "linked")];
  spawnSync("git", ["init", "-q", "--bare", bare]);
  mkdirSync(linked);
  symlinkSync(nested, join(linked, ".claude"));
  assert.deepEqual([canProtect(bare), canProtect(linked)], [false, false], "a bare repository, a protected folder that is a link");
});

test("in the real sandbox, no spelling of a local address gets through the filter", { ...options, ...(process.platform === "linux" ? {} : { skip: "Linux only" }) }, async () => {
  const { SandboxManager: manager } = (await import(join(sandbox, "dist/index.js"))) as { SandboxManager: Manager };
  const server = createServer((socket) => socket.end("reached")).listen(0, "127.0.0.1");
  await new Promise((r) => server.on("listening", r));
  const { port } = server.address() as { port: number };
  // Asks the filter for a tunnel with the host as written; clients such as curl rewrite it first.
  const ask = `import base64, os, socket, sys, urllib.parse as u
p = u.urlparse(os.environ["http_proxy"])
key = base64.b64encode(f"{u.unquote(p.username or '')}:{u.unquote(p.password or '')}".encode()).decode()
for host in sys.argv[2:]:
    s = socket.create_connection((p.hostname, p.port), 5)
    s.sendall(f"CONNECT {host}:{sys.argv[1]} HTTP/1.1\\r\\nHost: {host}\\r\\nProxy-Authorization: Basic {key}\\r\\n\\r\\n".encode())
    print(host, s.recv(99).split()[1].decode())`;
  const config = (listed: string[]) => sandboxConfig({ home, cwd: project, runtimeDir: join(root, "run"), memory: join(root, "memory"), deny: [], envNames: [], scripts: join(own, "sandbox-run") }, { allowedDomains: listed });
  const answers = async (listed: string[], hosts: string[]) => {
    const c = config(listed);
    await manager.initialize(c, askInternet);
    try {
      const wrapped = await wrap(manager, `python3 -c '${ask.replaceAll("'", `'"'"'`)}' ${port} ${hosts.join(" ")}`, c.filesystem, project);
      const run = await new Promise<string>((done) => execFile("bash", ["-c", wrapped], { cwd: project }, (_e, stdout, stderr) => done(stdout + stderr)));
      return run.trim().split("\n");
    } finally {
      manager.cleanupAfterCommand();
      await manager.reset();
    }
  };
  try {
    const hosts = ["127.0.0.1", "localhost", "2130706433", "127.1", "0x7f.1", "0", "127.0.0.1.", "[::1]", "[::ffff:127.0.0.1]"];
    assert.deepEqual(await answers([], hosts), hosts.map((h) => `${h} 403`));
    assert.deepEqual(await answers([`127.0.0.1:${port}`], ["127.0.0.1"]), ["127.0.0.1 200"], "the question is asked rightly");
  } finally {
    server.close();
  }
});

test("in the real sandbox, a site on no list is judged, and an approval counts for its command only", { ...options, ...(process.platform === "linux" ? {} : { skip: "Linux only" }) }, async () => {
  const { SandboxManager: manager } = (await import(join(sandbox, "dist/index.js"))) as { SandboxManager: Manager };
  const ids = ["first", "second"].map((name) => name.padEnd(30, "x"));
  const state: Shared = { enabled: true, running: new Set(), commands: new Map(ids.map((id) => [id, { id, command: id, sites: [] }])) };
  const asked: string[] = [];
  let now = 0; // which command runs
  const judge = async (site: string) => {
    asked.push(`${ids[now]?.replace(/x+$/, "")} ${site}`);
    return site.startsWith("good.") ? ({ allow: true } as const) : ({ allow: false, reason: "not this one" } as const);
  };
  const running = () => [{ id: ids[now] as string, command: "" }];
  const config = sandboxConfig({ home, cwd: project, runtimeDir: join(root, "run"), memory: join(root, "memory"), deny: [], envNames: [], scripts: join(own, "sandbox-run") });
  await manager.initialize(config, connectionCheck({ isOpen: (host) => askInternet({ host }), running, judge, remember: (id, site) => allowSite(manager, id, site, state) }));
  try {
    // Names under .invalid exist nowhere, so nothing leaves this machine: an approved one fails later, in another way.
    const run = async (which: number, host: string) => {
      now = which;
      const wrapped = await wrap(manager, `curl -sS -m 5 https://${host}`, config.filesystem, project, { id: ids[which] as string });
      const text = await new Promise<string>((done) => execFile("bash", ["-c", wrapped], { cwd: project }, (_e, stdout, stderr) => done(stdout + stderr)));
      manager.cleanupAfterCommand();
      return /403/.test(text) ? "refused" : "went on";
    };
    assert.deepEqual([await run(0, "bad.invalid"), await run(0, "good.invalid"), await run(0, "good.invalid"), await run(1, "good.invalid")], ["refused", "went on", "went on", "went on"]);
    assert.deepEqual(asked, ["first bad.invalid:443", "first good.invalid:443", "second good.invalid:443"]);
    assert.deepEqual([...(state.commands?.values() ?? [])].map((c) => c.sites), [["good.invalid:443"], ["good.invalid:443"]]);
  } finally {
    await manager.reset();
  }
});

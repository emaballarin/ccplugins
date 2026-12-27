import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { postToolUseHooks, readJson, runHook } from "../lib/claude-hooks.ts";

const dir = mkdtempSync(join(tmpdir(), "pi-hooks-"));
after(() => rmSync(dir, { recursive: true }));
const settings = {
  hooks: {
    PostToolUse: [
      { matcher: "Write|Edit", hooks: [{ type: "command", command: "fmt" }, { type: "prompt" }, { type: "command", command: "lint", timeout: 5 }] },
      { matcher: "Bash", hooks: [{ type: "command", command: "never" }] },
    ],
  },
};

test("hooks come in order, for the matched tool only", () => {
  assert.deepEqual(postToolUseHooks(settings, "Edit"), [
    { command: "fmt", timeoutMs: 60_000 },
    { command: "lint", timeoutMs: 5_000 },
  ]);
  assert.deepEqual(postToolUseHooks(settings, "MultiEdit"), [], "a matcher covers the whole name");
  assert.deepEqual(postToolUseHooks(undefined, "Edit"), []);
});

test("a malformed settings file is an error, not an empty list", () => {
  writeFileSync(join(dir, "bad.json"), "{");
  assert.throws(() => readJson(join(dir, "bad.json")));
  assert.equal(readJson(join(dir, "none.json")), undefined);
});

test("a hook gets the event on stdin, and its exit code and stderr come back", async () => {
  const out = join(dir, "seen.json");
  const ok = await runHook({ command: `cat > '${out}'`, timeoutMs: 5000 }, { tool_input: { file_path: "/x.py" } }, dir);
  assert.equal(ok.code, 0);
  assert.equal(JSON.parse(readFileSync(out, "utf8")).tool_input.file_path, "/x.py");
  assert.deepEqual(await runHook({ command: "echo bad >&2; exit 2", timeoutMs: 5000 }, {}, dir), { code: 2, stderr: "bad\n" });
  assert.equal((await runHook({ command: "sleep 5", timeoutMs: 100 }, {}, dir)).code, null, "a timeout is a failure");
});

test("the time limit ends a hook's children too, and the hook knows the project", async () => {
  const start = Date.now();
  await runHook({ command: "sleep 5; true", timeoutMs: 150 }, {}, process.cwd());
  assert.ok(Date.now() - start < 2000);
  const { stderr } = await runHook({ command: 'printf %s "$CLAUDE_PROJECT_DIR" >&2', timeoutMs: 5000 }, {}, "/tmp");
  assert.equal(stderr, "/tmp");
});

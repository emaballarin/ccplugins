import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";
import { claimMainSession, releaseMainSession } from "../../../../pi/lib/main-session.ts";
import adapter from "../index.ts";
import { clipIndex, isForeignMemory, memoryDir, memoryText } from "../lib/memory.ts";

test("the folder is the one Claude Code uses", () => {
  const home = mkdtempSync(join(tmpdir(), "mf-"));
  assert.equal(memoryDir("/home/me/work/2026-01-02-a_b.c", {}, home), `${home}/.claude/projects/-home-me-work-2026-01-02-a-b-c/memory`);
  assert.equal(memoryDir("/x", { CLAUDE_CODE_PROJECT_DIR_NAME: "given" }, home), `${home}/.claude/projects/given/memory`);
  mkdirSync(join(home, ".claude"));
  writeFileSync(join(home, ".claude", "settings.json"), '{"autoMemoryDirectory":"~/notes"}');
  assert.equal(memoryDir("/x", {}, home), `${home}/notes`);
});

test("a long index is cut at a line and says so", () => {
  assert.equal(clipIndex("a\nb\n"), "a\nb");
  const cut = clipIndex(Array.from({ length: 230 }, (_, i) => `- ${i}`).join("\n"));
  assert.match(cut, /- 199\n\(30 more lines/);
  assert.ok(Buffer.byteLength(clipIndex(Array.from({ length: 100 }, () => "é".repeat(400)).join("\n"))) < 25_200);
});

test("a project without memory is told so", () => {
  assert.match(memoryText("/m", undefined), /no memory for this project yet/);
  assert.match(memoryText("/m", "- [A](a.md) — b"), /as this session finds it:\n\n- \[A\]\(a\.md\) — b$/);
});

test("the first session of the process is the main one, until it ends", () => {
  assert.equal(claimMainSession("main"), true);
  assert.equal(claimMainSession("child"), false);
  releaseMainSession("child");
  assert.equal(claimMainSession("main"), true);
  releaseMainSession("main");
  assert.equal(claimMainSession("next"), true);
  releaseMainSession("next");
});

test("another project's memory is told from one's own", () => {
  const own = "/h/.claude/projects/-a/memory";
  for (const p of ["/h/.claude/projects/-b/memory/x.md", "/h/.claude/projects/-b/memory", "/h/.claude/projects/-a-b/memory/x.md", "/h/.claude/projects/-a/memory2/../../-b/memory"]) assert.equal(isForeignMemory(resolve(p), own, "/h"), true, p);
  for (const p of [`${own}/x.md`, own, "/h/.claude/projects/-b/session.jsonl", "/h/work/memory/x.md", "/h/.claude/projects"]) assert.equal(isForeignMemory(p, own, "/h"), false, p);
});

test("write and edit change another project's memory only when a person agrees", async () => {
  type Call = (event: object, ctx: object) => Promise<{ block?: boolean } | undefined>;
  const handlers: Record<string, Call> = {};
  adapter({ exec: async () => ({ code: 1, stdout: "" }), on: (name: string, h: Call) => (handlers[name] = h) } as never);
  const asked: string[] = [];
  const call = async (toolName: string, path: string, answer?: boolean) => {
    const ui = { confirm: async (_: string, text: string) => (asked.push(text), answer) };
    return (await handlers.tool_call?.({ toolName, input: { path } }, { cwd: "/work/a", hasUI: answer !== undefined, ui }))?.block === true;
  };
  const other = `${homedir()}/.claude/projects/-work-b/memory/x.md`;
  assert.deepEqual([await call("write", other, true), await call("edit", other, false), await call("write", other)], [false, true, true]);
  for (const tool of ["write", "edit"]) for (const path of ["~/.claude/projects/-work-b/memory/x.md", `file://${other}`, `file://${other.replace("memory", "%6demory")}`]) assert.equal(await call(tool, path), true, path);
  assert.equal(await call("write", "file://%"), false, "left to the tool, which refuses it");
  assert.deepEqual(asked, [other, other]);
  assert.equal(await call("write", `${homedir()}/.claude/projects/-work-a/memory/x.md`), false);
  assert.equal(await call("read", other), false);
  const folder = mkdtempSync(join(tmpdir(), "mf-"));
  if (existsSync(join(homedir(), ".claude", "projects"))) {
    symlinkSync(join(homedir(), ".claude", "projects"), join(folder, "link"));
    assert.equal(await call("write", join(folder, "link/-work-b/memory/x.md")), true, "through a link");
  }
  assert.deepEqual(asked, [other, other]);
});

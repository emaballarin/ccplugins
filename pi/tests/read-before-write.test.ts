import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";
import adapter from "../read-before-write.ts";

const cwd = realpathSync(mkdtempSync(join(tmpdir(), "seen: ")));
after(() => rmSync(cwd, { recursive: true, force: true }));
const put = (name: string, text = "old") => writeFileSync(join(cwd, name), text);

/** A session of its own: `did` reports a finished call, `write` says why a write is refused. */
function session() {
  const on: Record<string, (event: object, ctx: object) => { block: boolean; reason: string } | undefined> = {};
  adapter({ on: (name: string, h: never) => (on[name] = h) } as never);
  return {
    did: (toolName: string, input: object, isError = false) => on.tool_result?.({ toolName, input, isError }, { cwd }),
    write: (path: string) => on.tool_call?.({ toolName: "write", input: { path } }, { cwd })?.reason,
    happens: (event: string) => on[event]?.({}, { cwd }),
  };
}

test("a file that was never seen is not written over, however its path is spelt", () => {
  put("a.txt");
  mkdirSync(join(cwd, "sub"));
  put("sub/a.txt");
  const s = session();
  s.did("read", { path: "sub/a.txt" });
  s.did("read", { path: "a.txt" }, true);
  s.did("bash", { command: "python3 a.txt" });
  for (const path of ["a.txt", "./sub/../a.txt", join(cwd, "a.txt"), pathToFileURL(join(cwd, "a.txt")).href]) assert.match(s.write(path) ?? "", /you have not read it/, path);
  assert.equal(s.write("sub/a.txt"), undefined);
});

test("a new or empty file may be written, and one that was read, written or edited, under any of its names", () => {
  put("empty.txt", "");
  put("b.txt");
  symlinkSync("b.txt", join(cwd, "link.txt"));
  const s = session();
  for (const path of ["new.txt", "no/such/folder.txt", "empty.txt"]) assert.equal(s.write(path), undefined, path);
  for (const [tool, path] of [["read", "link.txt"], ["write", "b.txt"], ["edit", "b.txt"]] as const) {
    s.happens("session_compact");
    assert.match(s.write("b.txt") ?? "", /not read/, "after a compaction");
    s.did(tool, { path });
    assert.equal(s.write("b.txt"), undefined, tool);
    assert.equal(s.write("link.txt"), undefined, tool);
  }
});

test("a file that somebody else changed since has to be read again", () => {
  put("c.txt");
  const s = session();
  s.did("read", { path: "c.txt" });
  put("c.txt", "newer");
  assert.match(s.write("c.txt") ?? "", /changed since/);
  s.did("read", { path: "c.txt" });
  assert.equal(s.write("c.txt"), undefined);
  assert.match(session().write("c.txt") ?? "", /not read/, "what another session saw does not count");
});

import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import adapter, { decide } from "../project-trust.ts";

/** A person who gives one answer, and what they were asked. */
function person(answer: string | undefined, hasUI = true) {
  const asked: string[] = [];
  const ui = { select: async (title: string, options: string[]) => (asked.push(`${title} [${options[0]}]`), options.find((o) => answer !== undefined && o.startsWith(answer))) };
  return { asked, ctx: { hasUI, ui } as unknown as Parameters<typeof decide>[1] };
}
const general = async () => ({ path: "/", decision: false });

test("a project that nobody has decided about is asked about, and the answer is kept", async () => {
  for (const [answer, want] of [["Yes", { trusted: "yes", remember: true }], ["No,", { trusted: "no", remember: true }], ["Not now", { trusted: "no" }], [undefined, { trusted: "no" }]] as const) {
    const { asked, ctx } = person(answer);
    assert.deepEqual(await decide("/p", ctx, general), want, String(answer));
    assert.equal(asked.length, 1);
    assert.match(asked[0] ?? "", /\/p\?.*every folder below it, too\. \[Not now\]$/, "a hasty Enter trusts nothing");
  }
});

test("a saved decision holds, Pi asks by itself where there is no general one, and nobody is asked who is not there", async () => {
  for (const entry of [{ path: "/p", decision: false }, { path: "/p", decision: true }, { path: "/home/me/work", decision: true }, { path: "/", decision: true }, null]) {
    const { asked, ctx } = person("Yes");
    assert.deepEqual(await decide("/p", ctx, async () => entry), { trusted: "undecided" });
    assert.deepEqual(asked, []);
  }
  const { asked, ctx } = person("Yes", false);
  assert.deepEqual(await decide("/p", ctx, general), { trusted: "undecided" });
  assert.deepEqual(asked, []);
});

test("settings for pi-lens that are left out are mentioned, unless somebody has decided", async () => {
  const folder = mkdtempSync(join(tmpdir(), "trust-"));
  after(() => rmSync(folder, { recursive: true, force: true }));
  const notes: string[] = [];
  const start = async (entry: { path: string; decision: boolean }) => {
    const on: Record<string, (event: object, ctx: object) => Promise<void>> = {};
    adapter({ on: (name: string, h: never) => (on[name] = h) } as never, async () => entry);
    await on.session_start?.({}, { cwd: folder, sessionManager: { getSessionId: () => "s" }, ui: { notify: (text: string) => notes.push(text) } });
    return notes.splice(0).length;
  };
  assert.equal(await start({ path: "/", decision: false }), 0, "there are none");
  writeFileSync(join(folder, ".pi-lens.json"), "{}");
  assert.equal(await start({ path: "/", decision: false }), 1);
  assert.equal(await start({ path: folder, decision: false }), 0);
  const below = join(folder, "a/b");
  mkdirSync(below, { recursive: true });
  const on: Record<string, (event: object, ctx: object) => Promise<void>> = {};
  adapter({ on: (name: string, h: never) => (on[name] = h) } as never, general);
  await on.session_start?.({}, { cwd: below, sessionManager: { getSessionId: () => "s" }, ui: { notify: (text: string) => notes.push(text) } });
  assert.match(notes.splice(0).join(), new RegExp(`^${folder}/\\.pi-lens\\.json is left out`), "also from a folder below");
});

test("the two notices about trust are dropped only where a folder brings nothing", async () => {
  const start = async (files: string[]) => {
    const folder = mkdtempSync(join(tmpdir(), "trust-"));
    after(() => rmSync(folder, { recursive: true, force: true }));
    for (const name of files) mkdirSync(join(folder, name), { recursive: true });
    const shown: string[] = [];
    const ui = { notify: (text: string) => void shown.push(text) };
    const on: Record<string, (event: object, ctx: object) => Promise<void>> = {};
    adapter({ on: (name: string, h: never) => (on[name] = h) } as never, general);
    for (let i = 0; i < 2; i++) await on.session_start?.({}, { cwd: folder, sessionManager: { getSessionId: () => "s" }, ui });
    for (const text of ["pi-permission-system: project is not trusted — skipping", "pi-lens: pi has not trusted this project, so", "pi-lens: something else", "project is not trusted"]) ui.notify(text);
    return shown.length;
  };
  assert.equal(await start([]), 2);
  assert.equal(await start([".pi"]), 4);
  assert.equal(await start([".pi-lens"]), 6, "a settings folder is mentioned, at each start");
});

test("what is dropped follows the folder of the session, and an empty stand-in is not called an invalid file", async () => {
  const folders = ["", ".pi"].map((name) => {
    const folder = mkdtempSync(join(tmpdir(), "trust: "));
    after(() => rmSync(folder, { recursive: true, force: true }));
    if (name) mkdirSync(join(folder, name));
    return folder;
  }) as [string, string];
  const shown: string[] = [];
  const ui = { notify: (text: string) => void shown.push(text) };
  const on: Record<string, (event: object, ctx: object) => Promise<void>> = {};
  adapter({ on: (name: string, h: never) => (on[name] = h) } as never, general);
  const count = async (cwd: string, text: string) => {
    await on.session_start?.({}, { cwd, sessionManager: { getSessionId: () => "s" }, ui });
    ui.notify(text);
    return shown.splice(0).length;
  };
  const untrusted = "pi-lens: pi has not trusted this project, so";
  assert.deepEqual([await count(folders[0], untrusted), await count(folders[1], untrusted), await count(folders[0], untrusted)], [0, 1, 0]);
  const invalid = (file: string) => `pi-lens: ignoring invalid project config ${file}: Unexpected end of JSON input`;
  const file = join(folders[1], ".pi-lens.json");
  assert.equal(await count(folders[1], invalid(file)), 0, "gone again");
  writeFileSync(file, "");
  assert.equal(await count(folders[0], invalid(file)), 0);
  writeFileSync(file, "{ broken");
  assert.equal(await count(folders[0], invalid(file)), 1, "one that somebody wrote");
});

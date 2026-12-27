import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { isRepository, leadsElsewhere, toolPath } from "../lib/folders.ts";

const root = realpathSync(mkdtempSync(join(tmpdir(), "folders-")));
after(() => rmSync(root, { recursive: true, force: true }));
for (const folder of ["plain/below", "repo/.git", "repo/sub", "bare/objects", "bare/refs", "bare/sub"]) mkdirSync(join(root, folder), { recursive: true });
for (const file of ["file", "bare/HEAD"]) writeFileSync(join(root, file), "");
symlinkSync(join(root, "plain"), join(root, "link"));
symlinkSync(join(root, "nowhere"), join(root, "dangling"));
const at = (path: string) => join(root, path);

test("a file that a link takes elsewhere is told, whether it exists or not", () => {
  for (const path of ["link", "link/new", "link/new/deep", "dangling"]) assert.equal(leadsElsewhere(at(path)), true, path);
  for (const path of ["file", "new", "plain/new/deep"]) assert.equal(leadsElsewhere(at(path)), false, path);
});

test("a repository is a folder with its own .git, not one that poses as one", () => {
  assert.deepEqual(["repo", "repo/sub", "bare", "plain"].map((p) => isRepository(at(p))), [true, false, false, false]);
});

test("a tool's path may be relative, below the home folder or an address", () => {
  assert.equal(toolPath("a/b.py", "/p"), "/p/a/b.py");
  assert.equal(toolPath("/a b.py", "/p"), "/a b.py");
  assert.equal(toolPath("~/x", "/p"), `${homedir()}/x`);
  assert.equal(toolPath("file:///p/a%20b.py", "/q"), "/p/a b.py");
  assert.equal(toolPath("file://%", "/p"), "file://%", "a broken one is left to the tool");
});

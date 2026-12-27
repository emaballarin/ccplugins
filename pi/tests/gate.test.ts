import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { gateSetup } from "../lib/gate.ts";

const agent = realpathSync(mkdtempSync(join(tmpdir(), "gate-")));
after(() => rmSync(agent, { recursive: true, force: true }));
const gate = "npm:@gotgenes/pi-permission-system@1.0.0";
const make = (path: string) => (mkdirSync(join(agent, path), { recursive: true }), join(agent, path));
const local = make("elsewhere/ccplugins");
const clone = make("git/github.com/me/ccplugins");
const state = async (here: string, ...packages: (string | object)[]) => {
  writeFileSync(join(agent, "settings.json"), JSON.stringify({ packages }));
  return (await gateSetup(here, agent)).state;
};

test("the package has to come before the gate, whether Pi has it as a folder or as a clone", async () => {
  const sources = ["git:github.com/me/ccplugins", "git:github.com/me/ccplugins@v1", "https://github.com/me/ccplugins.git", "git:git@github.com:me/ccplugins.git@main", "ssh://git@github.com/me/ccplugins"];
  for (const [here, own] of [[local, "elsewhere/ccplugins"], [local, local], [clone, "./git/github.com/me/ccplugins"], ...sources.map((s) => [clone, s])] as [string, string][]) {
    assert.equal(await state(here, "npm:x", own, gate), "ready", own);
    assert.equal(await state(here, { source: own }, { source: gate }), "ready", own);
    assert.equal(await state(here, gate, own), "wrong", own);
  }
});

test("a package that is not listed, or only one like it, is not taken for ready; without a gate nothing is expected", async () => {
  for (const other of ["npm:me/ccplugins", "git:github.com/me/ccplugins-other", "git:github.com/you/not-me/ccplugins2", "git:github.com/some/ccplugins", "./git/github.com/me/ccplugins/pi/sandbox"]) assert.equal(await state(clone, other, gate), "wrong", other);
  assert.equal(await state(local, "git:github.com/me/ccplugins", gate), "wrong", "the clone is another copy");
  assert.equal(await state(local, "npm:x"), "none");
});

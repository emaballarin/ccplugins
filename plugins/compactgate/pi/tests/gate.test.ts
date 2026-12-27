import assert from "node:assert/strict";
import { test } from "node:test";
import { askText, decide, endsWithMarker, forceAt, gapEntries, isSignal, REMIND_EVERY, spinupText, type Spoken, typedDump } from "../lib/gate.ts";

const M = 1_000_000;

test("a compaction waits for a dump, and goes ahead right after one", () => {
  assert.equal(decide(750_000, M, undefined, undefined), "ask");
  assert.equal(decide(760_000, M, undefined, { held: 0 }), "hold");
  assert.equal(decide(780_000, M, 0, undefined), "allow");
});

test("work after the dump asks for a top-up instead of slipping into the summary", () => {
  assert.equal(decide(780_000, M, 3, undefined), "ask");
});

test("near the end of the window it is never held, whatever the model's size", () => {
  assert.equal(decide(forceAt(M), M, undefined, { held: 5 }), "force");
  assert.equal(forceAt(M), 940_000);
  assert.equal(decide(243_000, 272_000, undefined, undefined), "force");
  assert.equal(decide(200_000, 272_000, undefined, undefined), "ask");
});

test("a held dump is brought up again now and then", () => {
  assert.equal(decide(760_000, M, undefined, { held: REMIND_EVERY - 1 }), "remind");
  assert.equal(decide(760_000, M, undefined, { held: REMIND_EVERY }), "hold");
});

test("a compaction that frees nothing does not start the next round at once", () => {
  assert.equal(decide(66_000, 128_000, undefined, undefined, 65_000), "hold");
  assert.equal(decide(85_000, 128_000, undefined, undefined, 65_000), "ask");
  assert.equal(decide(98_000, 128_000, undefined, undefined, 97_000), "force");
});

const branch = [
  { id: "a", type: "message" },
  { id: "d", type: "message" },
  { id: "s", type: "custom" },
  { id: "b", type: "message" },
  { id: "c", type: "message" },
];

test("the gap counts the messages past the dump's end that the summary covers", () => {
  assert.equal(gapEntries(branch, "d", "b"), 0);
  assert.equal(gapEntries(branch, "d", "a"), 0, "kept from before the dump's end");
  assert.equal(gapEntries(branch, "d", "c"), 1);
  assert.equal(gapEntries(branch, "d", "gone"), 2, "an unknown start of the kept part counts everything");
  assert.equal(gapEntries(branch, undefined, "b"), undefined);
  assert.equal(gapEntries(branch, "other-branch", "b"), undefined);
});

test("only the agreed command, alone, reports a dump", () => {
  for (const c of ['echo "compact-gate: dump complete"', " echo 'compact-gate: dump complete' ", "echo compact-gate: dump complete"]) assert.equal(isSignal(c), true, c);
  for (const c of ['true && echo "compact-gate: dump complete"', 'echo "compact-gate: dump complete"; ls', 'grep "compact-gate: dump complete" a', "echo \"compact-gate: dump complete'"]) assert.equal(isSignal(c), false, c);
});

test("a closing line counts, a mention does not", () => {
  assert.equal(endsWithMarker("Saved.\n\n`compact-gate: dump complete`\n"), true);
  assert.equal(endsWithMarker("I will write compact-gate: dump complete later."), false);
});

test("the texts carry the skill and say what happens next", () => {
  assert.match(askText(751_234, "dump", true, "SKILL"), /~751K tokens[\s\S]*carry on with what was in progress[\s\S]*\n\nSKILL$/);
  assert.match(askText(1, "dump", false, "SKILL"), /The task itself had ended/);
  assert.match(askText(1, "dump", true, "S"), /could not be written, do not run it/);
  assert.match(askText(1, "top-up", true, "S"), /short top-up/);
  assert.match(spinupText("forced", "SKILL"), /WITHOUT a fresh mf:dump[\s\S]*\n\nSKILL$/);
});

test("a typed dump counts once its run has come to its end", () => {
  const user = (content: string): Spoken => ({ type: "message", message: { role: "user", content } });
  const reply = (stopReason: string): Spoken => ({ type: "message", message: { role: "assistant", content: [], stopReason } });
  const dump = user('<skill name="dump" location="x">');
  assert.equal(typedDump([user("hi"), reply("stop")]), false);
  assert.equal(typedDump([dump, reply("toolUse"), reply("stop")]), true);
  assert.equal(typedDump([dump, reply("toolUse"), reply("aborted")]), false, "broken off");
  assert.equal(typedDump([dump]), false, "not begun");
  assert.equal(typedDump([dump, reply("error"), reply("toolUse"), reply("stop")]), true, "tried again after an error");
  assert.equal(typedDump([dump, reply("aborted"), user("go on"), reply("stop")]), false, "a later prompt does not finish it");
  assert.equal(typedDump([dump, reply("toolUse"), user("also note x"), reply("toolUse"), reply("stop")]), true, "typed while it ran");
  assert.equal(typedDump([dump, reply("stop"), user("next"), reply("aborted")]), true, "what comes later does not undo it");
  assert.equal(typedDump([dump, reply("stop"), { type: "compaction" }]), false, "used up");
});

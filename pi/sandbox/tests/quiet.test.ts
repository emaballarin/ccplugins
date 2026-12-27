import assert from "node:assert/strict";
import { test } from "node:test";
import adapter, { without } from "../quiet.ts";

const remark = "⚠ BLIND WRITE — editing `/p/a b.py` without reading in the last 5 tool calls. Read the file first to avoid assumptions.";

test("the remark goes, whatever stands around it, and nothing else does", () => {
  const clean = { type: "text", text: "✓ Python clean · 262ms" };
  assert.deepEqual(without([{ type: "text", text: "Successfully wrote to a.py" }, { type: "text", text: `${clean.text}\n\n${remark}` }]), [{ type: "text", text: "Successfully wrote to a.py" }, clean]);
  assert.deepEqual(without([clean, { type: "text", text: `\n\n${remark}` }]), [clean], "a part that was only the remark");
  assert.deepEqual(without([{ type: "text", text: `${remark}\n🔴 STOP — 1 issue(s)` }]), [{ type: "text", text: "\n🔴 STOP — 1 issue(s)" }]);
  const image = { type: "image", data: "x" };
  assert.deepEqual(without([image, { type: "text", text: remark }]), [image]);
  assert.equal(without([clean]), undefined, "an ordinary result is not touched");
});

test("only results of writes and edits are looked at", () => {
  let handler: ((event: object) => unknown) | undefined;
  adapter({ on: (_name: string, h: never) => (handler = h) } as never);
  const content = [{ type: "text", text: "x" }, { type: "text", text: remark }];
  for (const toolName of ["write", "edit"]) assert.deepEqual(handler?.({ toolName, content }), { content: [content[0]] });
  assert.equal(handler?.({ toolName: "read", content }), undefined, "a file may quote it");
  assert.equal(handler?.({ toolName: "write", content: content.slice(0, 1) }), undefined);
});

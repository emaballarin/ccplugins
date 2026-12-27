import assert from "node:assert/strict";
import { test } from "node:test";
import { answerFormat, readArguments } from "../lib/forced-tool.ts";

const tool = {
  name: "report_verdict",
  parameters: {
    type: "object",
    properties: { verdict: { type: "string", enum: ["allow", "deny", "defer"] }, reason: { type: "string" } },
    required: ["verdict"],
  },
};

test("a reply that is exactly the object is read, fenced or not", () => {
  assert.deepEqual(readArguments(' {"verdict":"deny","reason":"no"}\n', tool), { verdict: "deny", reason: "no" });
  assert.deepEqual(readArguments('```json\n{"verdict":"allow"}\n```', tool), { verdict: "allow" });
});

test("anything else is no answer, so the reviewer defers", () => {
  for (const reply of [
    "",
    "allow",
    'Sure: {"verdict":"allow"}',
    '{"verdict":"allow"} {"verdict":"deny"}',
    '{"verdict":"yes"}',
    '{"reason":"fine"}',
    '{"verdict":"allow","sudo":true}',
    '{"verdict":["allow"]}',
    '["allow"]',
    "null",
  ])
    assert.equal(readArguments(reply, tool), undefined, reply);
});

test("the request names the tool and carries its schema", () => {
  const text = answerFormat(tool);
  assert.ok(text.includes("report_verdict") && text.includes('"enum":["allow","deny","defer"]'));
});

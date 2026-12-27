import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import assert from "node:assert/strict";
import { test } from "node:test";
import limits, { beyond } from "../tool-limits.ts";

test("a language server may read and preview, not change files", () => {
  for (const input of [{ operation: "hover" }, { operation: "references", apply: true }, { operation: "rename", apply: false }]) assert.equal(beyond("lsp_navigation", input), undefined, input.operation);
  for (const input of [{ operation: "rename_file", newFilePath: ".git/hooks/x" }, { operation: "rename", apply: true }, { operation: "codeAction", apply: "false" }, { operation: "executeCommand" }, {}]) assert.match(beyond("lsp_navigation", input) ?? "", /without a permission check/);
});

test("fetch_content opens web addresses, no files", () => {
  for (const input of [{ url: "https://a.org/x.pdf" }, { urls: ["http://a.org", "https://b.org/?q=1"] }]) assert.equal(beyond("fetch_content", input), undefined);
  for (const input of [{ url: "/home/me/x.pdf" }, { url: "file:///x.pdf" }, { urls: ["https://a.org", "~/x.pdf"] }, { url: "https://a.org ~/x.pdf" }, { urls: '["/x.pdf"]' }, { url: "https://a.org", urls: "x.pdf" }, { url: 3 }]) assert.match(beyond("fetch_content", input) ?? "", /web addresses only/);
});

test("a search without a path names the current folder, and other tools are left alone", () => {
  let handler: (event: object) => unknown = () => {};
  limits({ on: (_: string, h: typeof handler) => (handler = h) } as unknown as ExtensionAPI);
  const run = (toolName: string, input: object) => [handler({ toolName, input }), input];
  assert.deepEqual(run("grep", { pattern: "x" }), [undefined, { pattern: "x", path: "." }]);
  assert.deepEqual(run("find", { pattern: "x", path: "" }), [undefined, { pattern: "x", path: "." }]);
  assert.deepEqual(run("grep", { pattern: "x", path: "src" }), [undefined, { pattern: "x", path: "src" }]);
  assert.deepEqual(run("ls", {}), [undefined, {}]);
});

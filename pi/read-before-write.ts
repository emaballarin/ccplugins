/**
 * Refuses a `write` over a file that the model has not seen as it is now. Pi itself cannot rewind files as Claude Code can, so
 * what such a write replaces would be lost. pi-lens has a similar rule for `edit` (`readGuard` in `~/.pi-lens/config.json`).
 *
 * Seen means: read, written or edited in this session since the last compaction, and not changed by anybody else since.
 * List this file after `claude-hooks.ts`, so that a formatter's change counts as part of the edit. What the shell shows
 * does not count; the price is one more read.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { realpathSync, statSync } from "node:fs";
import { toolPath } from "./lib/folders.ts";

const FILE_TOOLS = new Set(["read", "write", "edit"]);

/** The file that a tool's `path` names, as Pi's own tools take it, and the state it is in. Undefined if there is none. */
function look(path: unknown, cwd: string): { file: string; state: string; empty: boolean } | undefined {
  try {
    const file = realpathSync(toolPath(String(path), cwd));
    const { mtimeNs, size } = statSync(file, { bigint: true });
    return { file, state: `${mtimeNs} ${size}`, empty: size === 0n };
  } catch {
    return undefined;
  }
}

export default function (pi: ExtensionAPI) {
  const seen = new Map<string, string>();
  pi.on("session_start", () => seen.clear());
  pi.on("session_compact", () => seen.clear());
  pi.on("tool_result", (event, ctx) => {
    const now = FILE_TOOLS.has(event.toolName) && !event.isError ? look((event.input as { path?: unknown }).path, ctx.cwd) : undefined;
    if (now) seen.set(now.file, now.state);
  });
  pi.on("tool_call", (event, ctx) => {
    if (event.toolName !== "write") return;
    const now = look((event.input as { path?: unknown }).path, ctx.cwd);
    if (!now || now.empty || seen.get(now.file) === now.state) return;
    return { block: true, reason: `${now.file} exists, and ${seen.has(now.file) ? "it has changed since you last saw it" : "you have not read it in this conversation"}. Read it first, then write it, or change it with edit.` };
  });
}

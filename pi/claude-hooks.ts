/**
 * Runs the user's own Claude Code edit hooks (PostToolUse in ~/.claude/settings.json: formatters, linters)
 * after Pi's edit and write, so that file stays the only place they are listed.
 */
import { type ExtensionAPI, withFileMutationQueue } from "@earendil-works/pi-coding-agent";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { toolPath } from "./lib/folders.ts";
import { CLAUDE_TOOL, postToolUseHooks, readJson, runHook } from "./lib/claude-hooks.ts";

const digest = async (path: string) => createHash("sha256").update(await readFile(path)).digest("hex");

export default function (pi: ExtensionAPI) {
  const settings = join(process.env.CLAUDE_CONFIG_DIR ?? join(homedir(), ".claude"), "settings.json");

  pi.on("tool_result", async (event, ctx) => {
    const tool = CLAUDE_TOOL[event.toolName];
    if (!tool || event.isError) return;
    const hooks = postToolUseHooks(readJson(settings), tool);
    if (hooks.length === 0) return;
    const path = toolPath((event.input as { path: string }).path, ctx.cwd);
    const notes = await withFileMutationQueue(path, async () => {
      const before = await digest(path);
      const out: string[] = [];
      for (const hook of hooks) {
        const payload = { hook_event_name: "PostToolUse", tool_name: tool, tool_input: { file_path: path }, cwd: ctx.cwd };
        const { code, stderr } = await runHook(hook, payload, ctx.cwd, ctx.signal);
        // Exit 2 is feedback for the model; any other failure is the hook's own, and is said, not hidden.
        if (code === 2) out.push(stderr.trim());
        else if (code !== 0) out.push(`Edit hook failed (exit ${code}): ${hook.command}\n${stderr.trim()}`);
      }
      if ((await digest(path)) !== before) out.push("An edit hook (formatter) changed this file after the edit: read it again before matching its text.");
      return out;
    });
    if (notes.length) return { content: [...event.content, { type: "text" as const, text: notes.join("\n\n") }] };
  });
}

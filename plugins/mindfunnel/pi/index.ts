/**
 * Project memory in Pi: gives a session what Claude Code gives its own, the place, the file format and the index of
 * `~/.claude/projects/<slug>/memory`. It is a message saved in the session, sent once and again after a compaction
 * has summarised it away, so the system prompt never changes and its cache holds. Subagents start without it.
 *
 * The permission rules let every project's memory be written, since they cannot tell which project a session is in. This
 * adapter can: it asks a person before write or edit changes another project's, and refuses where nobody can be asked.
 * For shell commands, pi/shell-guard.ts and the sandbox see to it.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { realPath, toolPath } from "../../../pi/lib/folders.ts";
import { claimMainSession, releaseMainSession } from "../../../pi/lib/main-session.ts";
import { isForeignMemory, memoryText, projectMemory } from "./lib/memory.ts";

const TYPE = "mf-memory";

export default function (pi: ExtensionAPI) {
  pi.on("session_shutdown", (_event, ctx) => releaseMainSession(ctx.sessionManager.getSessionId()));

  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== "write" && event.toolName !== "edit") return;
    const path = toolPath(String((event.input as { path?: unknown }).path ?? ""), ctx.cwd);
    const own = await projectMemory(pi, ctx.cwd);
    // As written and where links lead: either may be the one that names a memory folder.
    if (!isForeignMemory(path, own) && !isForeignMemory(realPath(path), realPath(own), realPath(homedir()))) return;
    if (ctx.hasUI && (await ctx.ui.confirm("Write to the memory of another project?", path))) return;
    return { block: true, reason: "This is the memory of another project. A session writes only its own project's, unless the person at the keyboard agrees." };
  });

  pi.on("before_agent_start", async (_event, ctx) => {
    if (!claimMainSession(ctx.sessionManager.getSessionId())) return;
    const present = ctx.sessionManager.buildSessionProjection().entries.some((e) => e.sourceEntry.type === "custom_message" && e.sourceEntry.customType === TYPE);
    if (present) return;
    const dir = await projectMemory(pi, ctx.cwd);
    mkdirSync(dir, { recursive: true }); // as Claude Code does, so that a first memory needs no approval
    const index = join(dir, "MEMORY.md");
    return { message: { customType: TYPE, content: memoryText(dir, existsSync(index) ? readFileSync(index, "utf8") : undefined), display: false } };
  });
}

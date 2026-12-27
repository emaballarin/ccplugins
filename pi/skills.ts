/**
 * Claude Code plugin skills in Pi: fills in `${CLAUDE_PLUGIN_ROOT}` / `${CLAUDE_SKILL_DIR}`, which Pi leaves
 * as text, and adds the `/plugin:skill` names. The SKILL.md files stay the ones Claude Code loads.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { toolPath } from "./lib/folders.ts";
import { fillPaths, parseSkillCommand, pluginName, skillBlock, type SkillRef } from "./lib/skills.ts";

export default function (pi: ExtensionAPI) {
  const byName = new Map<string, SkillRef>();
  const byPath = new Map<string, SkillRef>();

  pi.on("session_start", () => {
    byName.clear();
    byPath.clear();
    for (const c of pi.getCommands()) {
      if (c.source !== "skill") continue;
      const skill = { name: c.name.replace(/^skill:/, ""), path: c.sourceInfo.path };
      byName.set(skill.name, skill);
      byPath.set(skill.path, skill);
      const alias = pluginName(skill);
      if (!alias) continue;
      pi.registerCommand(alias, {
        description: c.description ?? skill.name,
        handler: async (args, ctx) => {
          pi.sendUserMessage(skillBlock(skill, args), ctx.isIdle() ? undefined : { deliverAs: "steer" });
        },
      });
    }
  });

  // Typed or sent as /skill:<name>: expand it here, before Pi would with the variables unfilled.
  pi.on("input", (event) => {
    const command = parseSkillCommand(event.text);
    const skill = command && byName.get(command.name);
    if (!skill) return { action: "continue" };
    return { action: "transform", text: skillBlock(skill, command.args), images: event.images };
  });

  // Loaded by the model itself, with read or a shell command that names one advertised SKILL.md.
  pi.on("tool_result", (event, ctx) => {
    const input = event.input as { path?: string; command?: string };
    const expand = (p: string) => toolPath(p, ctx.cwd);
    let skill: SkillRef | undefined;
    if (event.toolName === "read" && input.path) skill = byPath.get(expand(input.path));
    else if (event.toolName === "bash" && input.command?.includes("SKILL.md")) {
      const named = (input.command.match(/[^\s'"`;|&<>()]+\/SKILL\.md/g) ?? []).map((p) => byPath.get(expand(p)));
      if (named.length === 1) skill = named[0];
    }
    if (!skill) return;
    const path = skill.path;
    return { content: event.content.map((c) => (c.type === "text" ? { ...c, text: fillPaths(c.text, path) } : c)) };
  });
}

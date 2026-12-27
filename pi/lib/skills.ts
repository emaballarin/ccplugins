/** Pure helpers that make Claude Code plugin skills work, unchanged, in Pi. */
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { basename, dirname, join } from "node:path";

export interface SkillRef {
  /** Frontmatter name, as Pi registers it. */
  name: string;
  /** The SKILL.md path Pi advertises (may run through a symlink). */
  path: string;
}

/** The plugin directory that holds `file`: its nearest ancestor with a `.claude-plugin/plugin.json`. */
export function pluginRoot(file: string): string | undefined {
  let dir = dirname(realpathSync(file));
  for (;;) {
    if (existsSync(join(dir, ".claude-plugin", "plugin.json"))) return dir;
    const parent = dirname(dir);
    if (parent === dir) return undefined;
    dir = parent;
  }
}

/** Fill in the two path variables Claude Code substitutes in a SKILL.md; others are left as they are. */
export function fillPaths(text: string, skillFile: string): string {
  if (!text.includes("${CLAUDE_")) return text;
  const root = pluginRoot(skillFile);
  const filled = text.replaceAll("${CLAUDE_SKILL_DIR}", dirname(realpathSync(skillFile)));
  return root ? filled.replaceAll("${CLAUDE_PLUGIN_ROOT}", root) : filled;
}

/** Claude Code's name for a skill (`mf:dump`), from its `<plugin>-<skill>` link or its plugin.json. */
export function pluginName(skill: SkillRef): string | undefined {
  const link = basename(dirname(skill.path));
  if (link.endsWith(`-${skill.name}`)) return `${link.slice(0, -skill.name.length - 1)}:${skill.name}`;
  const root = pluginRoot(skill.path);
  if (!root) return undefined;
  const { name } = JSON.parse(readFileSync(join(root, ".claude-plugin", "plugin.json"), "utf8")) as { name?: string };
  return name ? `${name}:${skill.name}` : undefined;
}

/** The message Pi builds for `/skill:<name> <args>`, with the paths filled in. Pi renders and parses this shape. */
export function skillBlock(skill: SkillRef, args = ""): string {
  const raw = readFileSync(skill.path, "utf8");
  const body = raw.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, "").trim();
  const block = `<skill name="${skill.name}" location="${skill.path}">\nReferences are relative to ${dirname(skill.path)}.\n\n${fillPaths(body, skill.path)}\n</skill>`;
  return args.trim() ? `${block}\n\n${args.trim()}` : block;
}

/** Split `/skill:name rest`, or undefined when `text` is something else. */
export function parseSkillCommand(text: string): { name: string; args: string } | undefined {
  const m = /^\/skill:(\S+)(?:\s+([\s\S]*))?$/.exec(text);
  return m ? { name: m[1]!, args: m[2] ?? "" } : undefined;
}

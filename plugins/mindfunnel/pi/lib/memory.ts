/** Where Claude Code keeps a project's memory, and what a session is told about it. Pure except for reading files. */
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

/** Claude Code loads this much of the index at session start. */
const MAX_LINES = 200;
const MAX_BYTES = 25_000;

/** `~/.claude/projects/<slug>/memory`, the slug being the repository root with every other character turned into `-`. */
export function memoryDir(root: string, env: Record<string, string | undefined> = process.env, home = homedir()): string {
  const settings = join(home, ".claude", "settings.json");
  const own = existsSync(settings) ? (JSON.parse(readFileSync(settings, "utf8")) as { autoMemoryDirectory?: string }).autoMemoryDirectory : undefined;
  if (own) return own.replace(/^~(?=\/)/, home);
  return join(home, ".claude", "projects", env.CLAUDE_CODE_PROJECT_DIR_NAME ?? root.replace(/[^A-Za-z0-9]/g, "-"), "memory");
}

interface Runs {
  exec(command: string, args: string[], options: { cwd: string }): Promise<{ code: number; stdout: string }>;
}
const known = new Map<string, Promise<string>>();
/** The memory folder of the project that `cwd` lies in: that of its repository, shared by worktrees, or its own. */
export function projectMemory(pi: Runs, cwd: string): Promise<string> {
  const find = async () => {
    const git = await pi.exec("git", ["rev-parse", "--path-format=absolute", "--git-common-dir"], { cwd });
    return memoryDir(git.code === 0 ? dirname(git.stdout.trim()) : cwd);
  };
  const folder = known.get(cwd) ?? find();
  known.set(cwd, folder);
  folder.catch(() => known.delete(cwd));
  return folder;
}

/** Whether a path lies in the memory of a project other than the one whose memory folder is `own`. */
export function isForeignMemory(path: string, own: string, home = homedir()): boolean {
  const [project, folder] = path.startsWith(`${home}/.claude/projects/`) ? path.slice(`${home}/.claude/projects/`.length).split("/") : [];
  return Boolean(project) && folder === "memory" && !`${path}/`.startsWith(`${own}/`);
}

/** The index as a session sees it: cut at whole lines, with a note when something is left out. */
export function clipIndex(text: string): string {
  const lines = text.trimEnd().split("\n");
  let bytes = 0;
  const kept = lines.slice(0, MAX_LINES).filter((l) => (bytes += Buffer.byteLength(l) + 1) <= MAX_BYTES);
  return kept.length === lines.length ? kept.join("\n") : `${kept.join("\n")}\n(${lines.length - kept.length} more lines in MEMORY.md, not shown)`;
}

/** What a session is told: where memory is, how to write it, and its index. */
export function memoryText(dir: string, index: string | undefined): string {
  return `# Memory

You have a persistent, file-based memory for this project at \`${dir}/\`, shared with Claude Code. Each memory is one Markdown file holding one topic:

\`\`\`markdown
---
name: <short-kebab-case-slug>
description: <one line; it decides relevance at recall>
metadata:
    type: user | feedback | project | reference
---

<the content; for feedback and project, follow with **Why:** and **How to apply:** lines. Link related memories with [[their-name]].>
\`\`\`

\`user\`: who the user is. \`feedback\`: how to work, with the reason. \`project\`: ongoing work, goals and constraints; write dates in full. \`reference\`: pointers to outside resources.

- Update the file that already covers a topic instead of adding another; delete what turns out to be wrong.
- \`MEMORY.md\` is the index: one line per memory, \`- [Title](file.md) — hook\`, without frontmatter. Change it together with the files.
- Do not save what the repository already records, nor what an MCP server returned: a pointer to it is enough.
- A memory says what was true when it was written. Check that a file, function or flag it names still exists before relying on it.

${index?.trim() ? `The index, \`MEMORY.md\`, as this session finds it:\n\n${clipIndex(index)}` : "There is no memory for this project yet. The folder exists."}`;
}

/** Pure helpers around the PostToolUse command hooks in Claude Code's user settings. */
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";

interface HookEntry {
  type?: string;
  command?: string;
  timeout?: number;
}
interface HookGroup {
  matcher?: string;
  hooks?: HookEntry[];
}
export interface CommandHook {
  command: string;
  timeoutMs: number;
}
export interface HookOutcome {
  code: number | null;
  stderr: string;
}

/** Claude Code's names for the Pi tools whose hooks are bridged. */
export const CLAUDE_TOOL: Readonly<Record<string, string>> = { edit: "Edit", write: "Write" };

/** The command hooks `settings` runs after Claude Code tool `tool`, in order. */
export function postToolUseHooks(settings: unknown, tool: string): CommandHook[] {
  const groups = (settings as { hooks?: { PostToolUse?: HookGroup[] } })?.hooks?.PostToolUse ?? [];
  return groups
    .filter((g) => !g.matcher || g.matcher === "*" || new RegExp(`^(?:${g.matcher})$`).test(tool))
    .flatMap((g) => g.hooks ?? [])
    .filter((h) => h.type === "command" && h.command)
    .map((h) => ({ command: h.command!, timeoutMs: (h.timeout ?? 60) * 1000 }));
}

/** Read a JSON file, or undefined when it is absent. A malformed file throws: it must not read as "no hooks". */
export function readJson(path: string): unknown {
  return existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : undefined;
}

/**
 * Run one hook as Claude Code runs it, as far as a formatter or linter notices: through a shell, the event as JSON on
 * stdin, the project in CLAUDE_PROJECT_DIR. Its standard output, where a hook may answer in JSON, is not read.
 */
export function runHook(hook: CommandHook, payload: object, cwd: string, signal?: AbortSignal): Promise<HookOutcome> {
  return new Promise((done) => {
    // A process group of its own, so that the time limit also ends what the hook has started.
    const child = spawn("bash", ["-c", hook.command], { cwd, detached: true, env: { ...process.env, CLAUDE_PROJECT_DIR: cwd }, stdio: ["pipe", "ignore", "pipe"] });
    let stderr = "";
    const finish = (code: number | null, text = stderr) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", stop);
      done({ code, stderr: text });
    };
    const stop = () => {
      try {
        process.kill(-(child.pid as number), "SIGKILL");
      } catch {
        // It has ended by itself.
      }
    };
    const timer = setTimeout(stop, hook.timeoutMs);
    signal?.addEventListener("abort", stop, { once: true });
    child.stderr.setEncoding("utf8").on("data", (d: string) => (stderr += d));
    child.on("error", (e) => finish(null, stderr || e.message));
    child.on("close", (code) => finish(code));
    child.stdin.on("error", () => {}); // a hook may exit without reading its input
    child.stdin.end(JSON.stringify(payload));
    if (signal?.aborted) stop();
  });
}

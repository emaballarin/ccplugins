/**
 * Runs Pi's shell commands, background jobs and subagents' commands included, inside Anthropic's sandbox-runtime
 * (bubblewrap on Linux). Off until `~/.pi/agent/sandbox.json` says `{"enabled": true}`, `/sandbox on` for a
 * session, or PI_SHELL_SANDBOX=1 (0 to force it off).
 *
 * A command inside needs no review (one from a subagent still gets it): it can write only the project, /tmp, the caches
 * and this project's memory, sees none of the listed credential stores, and reaches the internet but not the local
 * network; the reviewer is asked the first time that it connects to a site on no list. It may use the graphics card. A command that visibly deletes files, itself or in a script that it starts, or sends data away is reviewed all the same, and then runs inside. One
 * that names a program from the "outside" list, or that starts with `# outside the sandbox: <reason>`, runs as without a
 * sandbox and gets the ordinary approval.
 *
 * List this package after @gotgenes/pi-permission-system: the gate must judge the command as the model wrote it, and
 * this handler replaces it afterwards. In the wrong order the gate sees a wrapped command and asks. If the sandbox
 * cannot start, or its settings cannot be read, commands are refused, never run without it. Pi's read, write and edit tools are not affected.
 */
import { type ExtensionAPI, type ExtensionContext, getAgentDir } from "@earendil-works/pi-coding-agent";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { join } from "node:path";
import { projectMemory } from "../../plugins/mindfunnel/pi/lib/memory.ts";
import { commandOf, type Noted } from "../lib/commands.ts";
import { realPath } from "../lib/folders.ts";
import { type Ask, permissions } from "../lib/gate.ts";
import { claimMainSession } from "../lib/main-session.ts";
import { harmlessInside, MARKER, runLine, runsInside, sandboxConfig, type SandboxSettings, scriptOf, tooWide } from "./lib/policy.ts";
import { connectionCheck } from "./lib/connections.ts";
import { siteReviewer } from "./lib/site-reviewer.ts";
import { allowSite, askInternet, canProtect, dropUnstarted, gpuDevices, noteRefusal, type Manager, runningNow, shared, startScript, tidy, wrap } from "./lib/shared.ts";

const LINK = "sandboxed";
const SHELL_TOOLS = new Set(["bash", "bg_run"]);
/** How long to wait at the end of a session for commands that were told to stop. */
const STOPPING_MS = 2000;

/** Why nothing runs inside in this folder, or undefined. The library protects `.git/hooks`, `.bashrc` and the like in
 * the folder that Pi was started in, so a session that works elsewhere (`/resume`, a worktree) stays outside. */
function unfit(cwd: string): string | undefined {
  if (cwd !== process.cwd()) return "this session works in another folder than Pi was started in";
  if (tooWide(cwd, homedir(), realPath(getAgentDir()))) return "this folder holds the home folder or a coding agent's own files";
  return canProtect(cwd) ? undefined : "this folder is a bare repository, or one of its protected files is a link";
}
/** Whether the sandbox is on and `command` belongs inside. */
function inside(command: string, cwd: string, noted: Noted | undefined): boolean {
  return shared().enabled && unfit(cwd) === undefined && runsInside(command, settings(), noted?.settled ? noted.pieces : undefined);
}

function settings(): SandboxSettings {
  const file = join(getAgentDir(), "sandbox.json");
  const saved = existsSync(file) ? (JSON.parse(readFileSync(file, "utf8")) as SandboxSettings) : {};
  for (const key of ["enabled", "internet", "gpu"] as const) if (!["boolean", "undefined"].includes(typeof saved[key])) throw new Error(`"${key}" must be true or false`);
  for (const key of ["allowedDomains", "allowWrite", "denyRead", "outside", "wrappers"] as const) {
    const list: unknown = saved[key] ?? [];
    if (!Array.isArray(list) || list.some((v) => typeof v !== "string")) throw new Error(`"${key}" must be a list of texts`);
  }
  return (shared().settings = process.env.PI_SHELL_SANDBOX ? { ...saved, enabled: process.env.PI_SHELL_SANDBOX === "1" } : saved);
}

/** Holds the scripts that start the wrapped commands; no command inside can read or write it. */
const scriptsRoot = () => join(getAgentDir(), "sandbox-run");
function scriptFolder(): string {
  const parent = scriptsRoot();
  mkdirSync(parent, { recursive: true, mode: 0o700 });
  return mkdtempSync(join(parent, "s-"));
}

/** Approve a command that will run inside, unless it needs a reviewer all the same. */
function answer(ask: Ask): { kind: "allow" | "defer" } {
  const noted = commandOf(ask.toolCallId);
  if (!noted || shared().broken || ask.accessIntent?.surface !== "bash" || !inside(noted.command, noted.cwd, noted)) return { kind: "defer" };
  return { kind: harmlessInside(noted) ? "allow" : "defer" };
}

export default function (pi: ExtensionAPI) {
  let config: ReturnType<typeof sandboxConfig> | undefined;
  let dispose: (() => void) | undefined;

  const build = async (ctx: ExtensionContext) => {
    const home = homedir();
    const claude = join(home, ".claude", "settings.json");
    const deny = existsSync(claude) ? ((JSON.parse(readFileSync(claude, "utf8")) as { permissions?: { deny?: string[] } }).permissions?.deny ?? []) : [];
    const memory = await projectMemory(pi, ctx.cwd);
    return sandboxConfig({ home, cwd: ctx.cwd, runtimeDir: process.env.XDG_RUNTIME_DIR ?? `/run/user/${userInfo().uid}`, memory, deny, envNames: Object.keys(process.env), scripts: scriptsRoot() }, settings());
  };
  const start = async (ctx: ExtensionContext): Promise<Manager> => {
    mkdirSync(scriptsRoot(), { recursive: true, mode: 0o700 }); // closed inside, and what is closed must exist
    const library = join(getAgentDir(), "npm/node_modules/@anthropic-ai/sandbox-runtime/dist/index.js");
    const { SandboxManager } = (await import(library)) as { SandboxManager: Manager };
    const { errors } = SandboxManager.checkDependencies();
    if (errors.length > 0) throw new Error(errors.join("; "));
    const check = connectionCheck({ closed: () => settings().internet === false, isOpen: (host) => askInternet({ host }), running: runningNow, judge: siteReviewer(() => shared().main, getAgentDir()), remember: (id, site) => allowSite(SandboxManager, id, site), refused: noteRefusal });
    await SandboxManager.initialize((config ??= await build(ctx)), check);
    return SandboxManager;
  };
  const status = (ctx: ExtensionContext) => ctx.ui.setStatus("sandbox", !shared().enabled ? undefined : unfit(ctx.cwd) ? "no sandbox here" : "sandbox");

  shared().fits = (cwd) => unfit(cwd) === undefined;
  let main = false;
  pi.on("session_start", async (_event, ctx) => {
    config = undefined;
    main = claimMainSession(ctx.sessionManager.getSessionId());
    if (main) {
      const state = shared();
      state.main = ctx;
      state.broken = undefined;
      try {
        state.enabled = settings().enabled === true;
      } catch (e) {
        state.broken = `${join(getAgentDir(), "sandbox.json")} cannot be read (${e instanceof Error ? e.message : String(e)})`;
        ctx.ui.notify(`Shell sandbox: ${state.broken}. Shell commands are refused until it is fixed.`, "error");
      }
    }
    status(ctx);
  });

  // Approval: a command that will run inside needs no reviewer. Deny rules have already been applied. The whole command
  // decides, as it does below; a link is told only its first asking piece.
  pi.events.on("permissions:ready", async (data) => {
    const { sessionId } = data as { sessionId?: string };
    if (!sessionId || dispose) return;
    const service = await permissions(sessionId);
    dispose ??= service?.registerAuthorizer(LINK, async (ask) => answer(ask));
  });
  pi.on("session_shutdown", async (event) => {
    dispose?.();
    dispose = undefined;
    // Background jobs outlive a /reload, and so must their sandbox.
    if (!main || event.reason === "reload") return;
    const state = shared();
    for (const end = Date.now() + STOPPING_MS; state.running.size > 0 && Date.now() < end; await tidy()) await new Promise((r) => setTimeout(r, 50));
    const manager = await state.manager?.catch(() => undefined);
    state.manager = undefined;
    state.running.clear();
    state.commands?.clear();
    state.refusals?.clear();
    await manager?.reset();
    if (state.scripts) rmSync(state.scripts, { recursive: true, force: true });
    state.scripts = undefined;
  });

  pi.on("tool_call", async (event, ctx) => {
    const state = shared();
    const input = event.input as { command?: string; name?: string };
    if (!SHELL_TOOLS.has(event.toolName) || !input.command) return;
    if (state.broken) return { block: true, reason: `The shell sandbox's settings are broken: ${state.broken}. Nothing was run.` };
    if (!state.enabled) return;
    // shell-guard may have put a line in front for the gate; what runs is the command as the model wrote it.
    const noted = commandOf(event.toolCallId);
    const command = noted?.command ?? input.command;
    try {
      if (!inside(command, ctx.cwd, noted)) return;
      state.manager ??= start(ctx);
      const manager = await state.manager.catch((e: unknown) => {
        state.manager = undefined; // the next command tries again
        throw e;
      });
      config ??= await build(ctx);
      const short = command.replace(/\s+/g, " ").trim().slice(0, 60);
      if (event.toolName === "bg_run") input.name ??= short;
      // The folders are given per command: a subagent may work in another one than the session that started the sandbox.
      const id = randomBytes(16).toString("base64url");
      const wrapped = await wrap(manager, command, config.filesystem, ctx.cwd, { devices: settings().gpu === false ? [] : gpuDevices(), ignores: join(getAgentDir(), "sandbox-ignore"), id });
      // Run it from a file: the wrapped text is long and holds the filter's password, and tools repeat the command they
      // are given. The folder is one no sandboxed command can read or write, or one could change what the next one runs.
      const script = join((state.scripts ??= scriptFolder()), `${event.toolCallId.replace(/\W/g, "_")}.sh`);
      writeFileSync(script, startScript(wrapped, script), { mode: 0o600 });
      state.running.add(script);
      (state.commands ??= new Map()).set(script, { id, command, sites: [], session: ctx.sessionManager.getSessionId() });
      input.command = runLine(script, short);
    } catch (e) {
      return { block: true, reason: `The shell sandbox is on but could not start: ${e instanceof Error ? e.message : String(e)}. Nothing was run.` };
    }
  });

  pi.on("turn_end", async (_event, ctx) => {
    dropUnstarted(ctx.sessionManager.getSessionId());
    await tidy();
  });

  pi.on("tool_result", (event) => {
    const script = scriptOf((event.input as { command?: string }).command);
    const refusals = script === undefined ? undefined : shared().refusals?.get(script);
    if (refusals) {
      shared().refusals?.delete(script as string);
      return { content: [...event.content, { type: "text", text: `The shell sandbox stopped a connection: ${refusals.join("; ")}. Do not look for another way there. If the task needs it, say so to the user.` }] };
    }
    if (event.toolName !== "bash" || !event.isError || !shared().manager || !shared().scripts || !script?.startsWith(`${shared().scripts}/`)) return;
    const text = event.content.map((c) => (c.type === "text" ? c.text : "")).join("\n");
    if (!/Read-only file system|Permission denied|Operation not permitted|Could not resolve host|name resolution|EAI_AGAIN|ENOTFOUND|Connection refused|ECONNREFUSED|Could not connect to server|blocked by|Network is unreachable|403/i.test(text)) return;
    return { content: [...event.content, { type: "text", text: `This ran in the shell sandbox: it can write only the project (not its .git), /tmp, caches and this project's memory, sees no credentials, and does not reach the local network, nor a server on localhost that another command started. If the task needs more, run the command again with a first line \`${MARKER} <reason>\`; it then needs approval.` }] };
  });

  pi.registerCommand("sandbox", {
    description: "Run shell commands in a sandbox, for this session: /sandbox on, /sandbox off, /sandbox",
    handler: async (args, ctx) => {
      const want = args.trim();
      if (want === "on" || want === "off") shared().enabled = want === "on";
      status(ctx);
      ctx.ui.notify(`Shell sandbox: ${shared().enabled ? "on" : "off"}${shared().enabled && unfit(ctx.cwd) ? `, but not in use: ${unfit(ctx.cwd)}` : ""} (for good: "enabled" in ${join(getAgentDir(), "sandbox.json")})`);
    },
  });
}

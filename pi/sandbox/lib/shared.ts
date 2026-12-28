/** The one sandbox of the process. Subagents run in the same process, so all sessions read its state here. */
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { homedir, networkInterfaces } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { leadsElsewhere } from "../../lib/folders.ts";
import type { Running } from "./connections.ts";
import { CLOSED_BY_LIBRARY, isGpuDevice, isPublic, LATER, laterIfThere, openSockets, type SandboxSettings, standIns, withDevices, withVariables } from "./policy.ts";

export interface Manager {
  /** `ask` decides about a host that no list names. */
  initialize(config: object, ask?: (to: { host: string; port?: number | undefined }) => Promise<boolean | { allow: false; reason: string }>): Promise<void>;
  checkDependencies(): { errors: string[] };
  wrapWithSandbox(command: string, shell?: string, config?: object, signal?: AbortSignal, options?: { commandId?: string }): Promise<string>;
  /** Sites that one command may reach besides the configured ones, by the `commandId` it was wrapped with. */
  registerCommandNetworkLists(commandId: string, lists: { allowedDomains: string[] }): void;
  unregisterCommandNetworkLists(commandId: string): void;
  /**
   * Gives back one wrapped command. After the last one it removes the empty stand-ins that bubblewrap leaves in the
   * project for protected files that do not exist; done earlier, it would open those files to a command still running.
   */
  cleanupAfterCommand(): void;
  /** The sockets through which a wrapped command reaches the network filter, on Linux. */
  getLinuxHttpSocketPath(): string | undefined;
  getLinuxSocksSocketPath(): string | undefined;
  /** Stops the network filter, which would otherwise keep Pi from exiting. */
  reset(): Promise<void>;
}
export interface Shared {
  enabled: boolean;
  /** From sandbox.json, for shell-guard. */
  settings?: SandboxSettings;
  /** Whether the sandbox can be used in a folder; elsewhere commands run as without one. */
  fits?: (cwd: string) => boolean;
  /** Why the settings cannot be read: then every command is refused. */
  broken?: string;
  manager?: Promise<Manager>;
  /** Folder of the scripts that start the wrapped commands. */
  scripts?: string;
  /** Scripts whose command may still be running. */
  running: Set<string>;
  /** What those scripts run, in which session, and which sites each command has been allowed. */
  commands?: Map<string, Running & { sites: string[]; session?: string }>;
  /** By script: the connections that were refused, until its tool call has reported them. */
  refusals?: Map<string, string[]>;
  /** The session that a person works in, as it is now. */
  main?: ExtensionContext;
}

const KEY = Symbol.for("ccplugins.sandbox");
const holder = globalThis as unknown as Record<symbol, Shared | undefined>;

export function shared(): Shared {
  return (holder[KEY] ??= { enabled: false, running: new Set() });
}

/** What `initialize` needs to open the internet: a host that no list names is reached if it is public. */
export async function askInternet({ host }: { host: string }): Promise<boolean> {
  const own = Object.values(networkInterfaces()).flatMap((addresses) => (addresses ?? []).map((a) => a.address.replace(/%.*$/, "")));
  return isPublic(host, own);
}

/** The graphics card's devices on this machine. */
export function gpuDevices(): string[] {
  const list = (folder: string) => (existsSync(folder) ? readdirSync(folder).map((name) => join(folder, name)) : []);
  return [...list("/dev"), ...list("/dev/dri")].filter(isGpuDevice).sort();
}

/**
 * Set inside, before the command. The library tells programs to go straight to private addresses, which lead nowhere in
 * there; through the filter they are refused with a reason, or reached if listed. Node ignores the filter unless told.
 */
const THROUGH_THE_FILTER = "export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 NODE_USE_ENV_PROXY=1\n";

/** Whether a folder has a `.git` of its own. An empty one is a stand-in that a command still running holds in place. */
function hasGit(folder: string): boolean {
  const info = statSync(join(folder, ".git"), { throwIfNoEntry: false });
  return info !== undefined && (info.isDirectory() ? readdirSync(join(folder, ".git")).length > 0 : info.size > 0);
}

/** Ask git, without letting it start a program that the repository names. The answer comes in parts ended by NUL. */
function askGit(cwd: string, ...args: string[]): string[] {
  const run = spawnSync("git", ["-c", "core.fsmonitor=false", ...args], { cwd, encoding: "utf8", maxBuffer: 2 ** 30 });
  if (run.status !== 0) throw new Error(`git ${args[0]} failed in ${cwd}: ${run.error?.message ?? run.stderr.trim()}`);
  return run.stdout.split("\0");
}

/** The folder that holds the repository of `cwd`, or undefined. */
function repositoryOf(cwd: string): string | undefined {
  for (let top = cwd; ; top = dirname(top)) {
    if (hasGit(top)) return top;
    if (dirname(top) === top) return undefined;
  }
}

/** The files that git's settings come from, and those they include, which may be empty, missing or not in use yet. */
function settingsFiles(top: string): string[] {
  const parts = askGit(top, "config", "--show-origin", "--list", "-z"); // where from, then name and value, in turn
  const files: string[] = [];
  for (let i = 0; i + 1 < parts.length; i += 2) {
    if (!parts[i]?.startsWith("file:")) continue;
    const file = resolve(top, parts[i]?.slice("file:".length) ?? "");
    const included = /^include(?:if\..*)?\.path\n(.+)$/is.exec(parts[i + 1] ?? "")?.[1];
    files.push(file, ...(included ? [resolve(dirname(file), included.replace(/^~(?=\/)/, homedir()))] : []));
  }
  return files;
}

/**
 * What to close so that no command changes what git obeys later. Git itself names it: its folders, the files its settings
 * come from, the folder of its hooks, and the submodules; one that is not checked out is an empty folder and stays so.
 *
 * Where `cwd` has no `.git`, a path inside it makes the library put an empty one there, which git passes over. A folder
 * with a HEAD, objects and refs is a repository too, and without a HEAD it is none.
 */
export function history(cwd: string): string[] {
  const closed = hasGit(cwd) ? [] : [join(cwd, ".git/info"), join(cwd, "HEAD")];
  const top = repositoryOf(cwd);
  if (!top) return closed;
  const places = askGit(top, "rev-parse", "--absolute-git-dir", "--git-common-dir", "--git-path", "hooks").join("").split("\n").filter(Boolean);
  const settings = settingsFiles(top);
  const submodules = askGit(top, "ls-files", "-s", "-z").filter((line) => line.startsWith("160000 ")).map((line) => line.slice(line.indexOf("\t") + 1));
  const inside = submodules.map((path) => join(path, existsSync(join(top, path, ".git")) ? ".git" : "."));
  return [...new Set([...closed, ...[".git", ...places, ...settings, ...inside].map((path) => resolve(top, path))])];
}

/**
 * Whether the sandbox can protect this project. Of a protected file or folder that is a link, only the target would be,
 * a folder that is a repository without a `.git` has more to protect than can be named, and git may not answer. Such
 * projects stay outside.
 */
export function canProtect(cwd: string): boolean {
  const link = (name: string) => lstatSync(join(cwd, name), { throwIfNoEntry: false })?.isSymbolicLink() === true;
  if ([".git", ...LATER, ...laterIfThere(() => true), ...CLOSED_BY_LIBRARY].some(link)) return false;
  if (!hasGit(cwd) && statSync(join(cwd, "HEAD"), { throwIfNoEntry: false })?.size) return false;
  try {
    return !history(cwd).some((path) => path.startsWith(`${cwd}/`) && leadsElsewhere(path));
  } catch {
    return false;
  }
}

/** The user's own ignore list for git, which the sandbox's replaces. */
function ownIgnores(cwd: string): string {
  const named = askGit(cwd, "config", "--type=path", "-z", "--default", "", "--get", "core.excludesFile")[0];
  const file = named || join(process.env.XDG_CONFIG_HOME ?? join(homedir(), ".config"), "git/ignore");
  return existsSync(file) ? readFileSync(file, "utf8") : "";
}
/** Stand-ins that were in place at some time. Beside a command that still runs they exist, as empty files or folders. */
const seen = new Set<string>();
const isEmpty = (path: string): boolean => {
  const info = statSync(path, { throwIfNoEntry: false });
  return info !== undefined && (info.isDirectory() ? readdirSync(path).length === 0 : info.size === 0);
};
/** Hide the library's stand-ins from git, which would list them as untracked files. `folder` keeps the list. */
function withIgnores(wrapped: string, cwd: string, folder: string): string {
  const top = repositoryOf(cwd);
  const now = standIns(wrapped, cwd);
  const held = [...seen].filter((path) => path.startsWith(`${cwd}/`) && isEmpty(path));
  for (const path of now) seen.add(path);
  const names = [...new Set([...now, ...held])].map((path) => `/${relative(top ?? cwd, path)}`).sort();
  if (!top || names.length === 0) return wrapped;
  const text = `${ownIgnores(cwd).trimEnd()}\n${names.join("\n")}\n`;
  const file = join(folder, createHash("sha256").update(text).digest("hex").slice(0, 16));
  mkdirSync(folder, { recursive: true, mode: 0o700 });
  if (!existsSync(file)) writeFileSync(file, text);
  const n = Number(process.env.GIT_CONFIG_COUNT) || 0; // after those that are set already
  return withVariables(wrapped, { GIT_CONFIG_COUNT: String(n + 1), [`GIT_CONFIG_KEY_${n}`]: "core.excludesFile", [`GIT_CONFIG_VALUE_${n}`]: file });
}

/**
 * Wrap a command as things stand right now: with the sockets in use hidden from it (none are listed where there is no
 * /proc), what git obeys read-only, and the given devices. `ignores` is a folder for git's ignore lists; Pi writes there, so
 * it is closed inside. `id` is what the network filter shall know the command by: 22 random characters or more.
 */
export async function wrap(
  manager: Manager,
  command: string,
  filesystem: { denyRead: string[]; denyWrite: string[] },
  cwd: string,
  { devices = [], ignores, id }: { devices?: readonly string[]; ignores?: string; id?: string } = {},
): Promise<string> {
  const table = "/proc/net/unix";
  const needed = [manager.getLinuxHttpSocketPath(), manager.getLinuxSocksSocketPath()];
  const sockets = existsSync(table) ? openSockets(readFileSync(table, "utf8"), cwd, needed).filter((p) => existsSync(p)) : [];
  if (ignores) mkdirSync(ignores, { recursive: true, mode: 0o700 });
  const closed = { ...filesystem, denyRead: [...filesystem.denyRead, ...sockets], denyWrite: [...filesystem.denyWrite, ...laterIfThere((name) => existsSync(join(cwd, name))).map((name) => join(cwd, name)), ...history(cwd), ...(ignores ? [ignores] : [])] };
  const wrapped = await manager.wrapWithSandbox(THROUGH_THE_FILTER + command, "bash", { filesystem: closed }, undefined, id === undefined ? {} : { commandId: id });
  return withDevices(ignores ? withIgnores(wrapped, cwd, ignores) : wrapped, devices);
}

const DONE = "done";
/** The script for one wrapped command. It says, from outside the sandbox, which process it is and when it has ended. */
export function startScript(wrapped: string, script: string): string {
  const state = `'${script.replaceAll("'", "'\\''")}.state'`;
  return `echo $$ > ${state}\n${wrapped}\ncode=$?\necho ${DONE} > ${state} 2>/dev/null\nexit $code\n`;
}

/** The commands that may be running now. */
export const runningNow = (state: Shared = shared()): Running[] => [...(state.commands ?? [])].filter(([script]) => !ended(script)).map(([, command]) => command);

/** Let one command reach a site for as long as it runs. */
export function allowSite(manager: Manager, id: string, site: string, state: Shared = shared()): void {
  const command = [...(state.commands?.values() ?? [])].find((c) => c.id === id);
  if (!command || command.sites.includes(site)) return;
  try {
    manager.registerCommandNetworkLists(id, { allowedDomains: [...command.sites, site] });
    command.sites.push(site);
  } catch {
    // The library takes no such name into a list, for instance one without a dot. This connection goes ahead all the same.
  }
}

/** Note a refusal for the tool call that runs a command. */
export function noteRefusal(id: string, reason: string, state: Shared = shared()): void {
  const script = [...(state.commands ?? [])].find(([, c]) => c.id === id)?.[0];
  if (!script) return;
  const all = (state.refusals ??= new Map());
  all.set(script, [...new Set([...(all.get(script) ?? []), reason])]);
}

/** A background job may take this long from its tool call to its first line. */
const STARTING_MS = 5000;
/**
 * At the end of a session's turn: a script that has still not started never will, because its call was cancelled. Until
 * then it may be waiting for another call of the same turn, which may be waiting for a person.
 */
export function dropUnstarted(session: string, state: Shared = shared()): void {
  for (const [script, command] of state.commands ?? [])
    if (command.session === session && existsSync(script) && !existsSync(`${script}.state`) && Date.now() - statSync(script).mtimeMs > STARTING_MS) rmSync(script);
}

/** Whether a script's command has ended, by itself or killed. One that has not started counts as running. */
function ended(script: string): boolean {
  const file = `${script}.state`;
  if (!existsSync(file)) return !existsSync(script);
  const state = readFileSync(file, "utf8").trim();
  if (state === DONE) return true;
  if (!/^\d+$/.test(state)) return false;
  try {
    process.kill(Number(state), 0);
    return false;
  } catch {
    return true;
  }
}

/** Give back every wrapped command that has ended. */
export async function tidy(state: Shared = shared()): Promise<void> {
  const over = [...state.running].filter(ended);
  if (over.length === 0) return;
  const ids = over.map((script) => state.commands?.get(script)?.id);
  for (const script of over) {
    state.running.delete(script);
    state.commands?.delete(script);
  }
  const manager = await state.manager?.catch(() => undefined);
  for (const id of ids) {
    if (id) manager?.unregisterCommandNetworkLists(id); // or another command could use its approvals
    manager?.cleanupAfterCommand();
  }
}

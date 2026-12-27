/** The part of @gotgenes/pi-permission-system that these adapters use. */
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join, relative, resolve } from "node:path";

/** One piece of a command that no rule allows. */
export interface AskingUnit {
  command: string;
  /** Set where the gate was unsure of its own reading. */
  floor?: string;
}
export interface Ask {
  /** Absent when a subagent's request was forwarded. */
  toolCallId?: string;
  accessIntent?: { surface?: string; askingUnits?: readonly AskingUnit[] };
}
export interface Permissions {
  checkPermission(surface: string, value?: string): { state: "allow" | "ask" | "deny" };
  registerAuthorizer(name: string, authorize: (ask: Ask) => Promise<{ kind: "allow" | "defer" }>): () => void;
}

/** Pi is loaded here, not above, so that the tests of what uses this file can run without it. */
export const agentFolder = async (): Promise<string> => (await import("@earendil-works/pi-coding-agent")).getAgentDir();

/**
 * How the gate stands to this package: "none" is expected, "ready" comes after this package, or "wrong" in some way.
 * Read from Pi's settings, since a gate that is not installed, or loads first, says nothing itself. A package that is not
 * found there counts as wrong: its place is not known.
 */
export async function gateSetup(here = resolve(import.meta.dirname, "../.."), folder?: string): Promise<{ state: "none" | "ready" } | { state: "wrong"; why: string }> {
  const agent = folder ?? (await agentFolder());
  const settings = join(agent, "settings.json");
  const listed = existsSync(settings) ? ((JSON.parse(readFileSync(settings, "utf8")) as { packages?: (string | { source: string })[] }).packages ?? []) : [];
  const sources = listed.map((p) => (typeof p === "string" ? p : p.source));
  const gate = sources.findIndex((s) => s.includes("pi-permission-system"));
  if (gate < 0) return { state: "none" };
  // Pi keeps the clone of `git:host/user/name@ref` in `git/host/user/name`.
  const [host, ...name] = relative(real(join(agent, "git")), real(here)).split("/");
  const clone = host !== ".." && name.length > 0 ? name.join("/") : undefined;
  const isOwn = (source: string): boolean => {
    if (!/^[a-z]+:/.test(source)) return real(resolve(agent, source.replace(/^~(?=\/)/, homedir()))) === real(here);
    if (clone === undefined || source.startsWith("npm:")) return false;
    const [before, after] = source.split(clone, 2);
    return /[/:]$/.test(before ?? "") && /^(?:\.git)?(?:[@#]|$)/.test(after ?? "-");
  };
  const own = sources.findIndex(isOwn);
  if (own >= 0 && own < gate) return { state: "ready" };
  return { state: "wrong", why: `ccplugins must be listed before pi-permission-system in Pi's settings.json${own < 0 ? ", and it is not listed there" : ""}` };
}
const real = (path: string) => (existsSync(path) ? realpathSync(path) : path);

export async function permissions(sessionId: string): Promise<Permissions | undefined> {
  const service = join(await agentFolder(), "npm/node_modules/@gotgenes/pi-permission-system/src/service.ts");
  const module = (await import(service).catch(() => undefined)) as { getPermissionsService(id: string): Permissions | undefined } | undefined;
  return module?.getPermissionsService(sessionId);
}

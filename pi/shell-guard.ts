/**
 * Decides which shell commands need no reviewer, for @gotgenes/pi-permission-system. List this package before it.
 *
 * The gate allows a command when each piece matches a rule. That is right only while the gate and bash read the command
 * alike and no piece changes what another means: `f=.git/config; cat x > $f` is allowed as `cat x`. So a command runs
 * unreviewed only if lib/shell-reader.ts can read all of it, too.
 *
 * - What it cannot read, or finds worth a look, and the rules would let through, gets a first line `: 'shell-guard: …'`.
 *   It does nothing when run, and no rule allows it, so the gate asks its reviewers, who see the reason.
 * - One that is reviewed in any case comes with what was found about it in a comment, `# shell-guard: …`: the lines that a
 *   script deletes files with (sandbox/lib/scripts.ts), which also keeps the sandbox from running it unreviewed, or, where no
 *   sandbox confines it, the facts of lib/evidence.ts. A comment is no command, so an answer "for this session" covers the
 *   command alone.
 * - Where a rule refuses `sudo` and its like, they are refused behind other programs as well, with word of who can run them.
 * - The chain link `read-only-forms` approves a command that is read in full and whose pieces are allowed by a rule or can
 *   only read and print (`sort`, `sed -n`, `find -name`), which wildcard rules cannot tell from their harmful forms.
 *   Name it first in `authorizerChain`. A request forwarded from a subagent is left to the next link.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { homedir } from "node:os";
import { resolve } from "node:path";
import { commandOf, noteCommand } from "./lib/commands.ts";
import { isForeignMemory, projectMemory } from "../plugins/mindfunnel/pi/lib/memory.ts";
import { endTurn, forgetArrivals, noteEnd, noteStart, noteWritten } from "./lib/arrivals.ts";
import { evidence, rootParts, type Where } from "./lib/evidence.ts";
import { isRepository, leadsElsewhere, toolPath } from "./lib/folders.ts";
import { type Ask, gateSetup, type Permissions, permissions } from "./lib/gate.ts";
import { claimMainSession, noteSessionBegan, sessionBegan } from "./lib/main-session.ts";
import { judge } from "./lib/shell-reader.ts";
import { type Reading, runsOf } from "./lib/shell-tree.ts";
import { runsInside, takesOthersOutside } from "./sandbox/lib/policy.ts";
import { deletions } from "./sandbox/lib/scripts.ts";
import { shared, tidy } from "./sandbox/lib/shared.ts";

const LINK = "read-only-forms";
const SHELL_TOOLS = new Set(["bash", "bg_run"]);

/** The classifier of pi-permission-classifier judges no command above 8192 bytes: the notes must not lift one over that. */
const LONGEST_COMMAND = 8000;
const failed = (e: unknown): string => `could not be looked into, so nothing is known about what it deletes, or where it comes from: ${e instanceof Error ? e.message.slice(0, 100) : "no reason given"}`;
/** What a command starts, and the facts about it; or that they could not be had, which is one as well. */
async function read(command: string, where: Where): Promise<{ runs: Reading["runs"]; facts: () => Promise<string[]> }> {
  try {
    const reading = await runsOf(command, where.cwd, where.wrappers);
    return { runs: reading.runs, facts: () => evidence(reading, where).catch((e: unknown) => [failed(e)]) };
  } catch (e) {
    return { runs: [], facts: async () => [failed(e)] };
  }
}

/** Approve a request about a settled command, if the gate asks about pieces that were read here as well. */
export function answer(ask: Ask): { kind: "allow" | "defer" } {
  const noted = commandOf(ask.toolCallId);
  const units = ask.accessIntent?.askingUnits ?? [];
  if (ask.accessIntent?.surface !== "bash" || !noted?.settled || units.length === 0) return { kind: "defer" };
  const squeeze = (text: string) => text.replace(/\s+/g, " ").trim();
  const read = new Set(noted.pieces.map(squeeze));
  return { kind: units.every((u) => u.floor === undefined && read.has(squeeze(u.command))) ? "allow" : "defer" };
}

export default function (pi: ExtensionAPI, connect: (sessionId: string) => Promise<Permissions | undefined> = permissions, setup: typeof gateSetup = gateSetup) {
  let dispose: (() => void) | undefined;
  let service: Permissions | undefined;
  /** Whether a gate has announced itself. */
  let gated = false;
  let gate: Awaited<ReturnType<typeof gateSetup>> | undefined;

  pi.events.on("permissions:ready", async (data) => {
    const { sessionId } = data as { sessionId?: string };
    if (!sessionId || dispose) return;
    gated = true;
    service = await connect(sessionId);
    dispose ??= service?.registerAuthorizer(LINK, async (ask) => answer(ask));
  });
  pi.on("session_shutdown", () => {
    dispose?.();
    dispose = service = undefined;
    gated = false;
  });

  pi.on("session_start", (event, ctx) => {
    if (!claimMainSession(ctx.sessionManager.getSessionId()) || event.reason === "reload") return;
    noteSessionBegan(ctx.sessionManager.getHeader()?.timestamp);
    forgetArrivals();
  });

  // The sandbox's stand-in files, cleared here because this package loads before those that look at what a command changed.
  pi.on("tool_result", (event, ctx) => {
    const { path } = event.input as { path?: unknown };
    if (event.toolName === "write" && typeof path === "string") noteWritten(toolPath(path, ctx.cwd));
    noteEnd(event.toolCallId, event.toolName === "bg_run");
    return tidy();
  });
  pi.on("turn_end", (_event, ctx) => endTurn(ctx.sessionManager.getSessionId()));

  pi.on("tool_call", async (event, ctx) => {
    const input = event.input as { command?: string; cwd?: string; name?: string };
    if (!SHELL_TOOLS.has(event.toolName) || typeof input.command !== "string") return;
    // Without a gate there is nothing to guard. One that is listed must have loaded, and after this package.
    gate ??= await setup();
    if (gate.state === "none" && !gated) return;
    if (gate.state === "wrong") return { block: true, reason: `${gate.why}, or commands could slip past the permission check. Nothing was run.` };
    if (!service) return { block: true, reason: "The permission system is not running, so nobody can judge this command. Nothing was run." };
    await tidy();
    const allows = (command: string) => service?.checkPermission("bash", command).state === "allow";
    const { wrappers } = shared().settings ?? {};
    const folder = input.cwd === undefined || event.toolName !== "bg_run" ? ctx.cwd : resolve(ctx.cwd, String(input.cwd));
    const { runs, facts } = await read(input.command, { cwd: folder, root: ctx.cwd, since: sessionBegan(), wrappers });
    const root = rootParts(runs).find((part) => service?.checkPermission("bash", part).state === "deny");
    if (root)
      return { block: true, reason: `Commands with root rights (${root.split(" ")[0]}) are for the user alone, here and by any other way. Nothing was run. If the task needs one, give the user the exact command and what it changes, to run in a terminal of their own: a command typed after \`!\` cannot ask for a password.` };
    // Only bg_run has a folder argument. In another folder than the session's, no command is settled.
    const elsewhere = event.toolName === "bg_run" && input.cwd !== undefined && resolve(ctx.cwd, String(input.cwd)) !== ctx.cwd;
    const own = await projectMemory(pi, ctx.cwd);
    const foreignMemory = (path: string) => isForeignMemory(path, own);
    const place = { foreignMemory, cwd: ctx.cwd, home: homedir(), repository: isRepository(ctx.cwd), cdpath: Boolean(process.env.CDPATH), leadsElsewhere };
    let judgement = elsewhere ? { settled: false, pieces: [], why: "runs in another folder" } : judge(input.command, place, allows);
    const sandbox = shared();
    if (sandbox.enabled && judgement.settled && takesOthersOutside(input.command, judgement.pieces, judgement.files === true, sandbox.settings)) judgement = { ...judgement, settled: false, why: "leaves the sandbox together with parts that belong inside" };
    // The sandbox would let a script by that deletes files. Without it, and outside it, a reviewer decides as ever.
    const inside = sandbox.enabled && !judgement.settled && (sandbox.fits?.(ctx.cwd) ?? true) && runsInside(input.command, sandbox.settings);
    const deletes = inside ? deletions(input.command, folder, ctx.cwd, wrappers) : undefined;
    const known = inside || judgement.settled ? [] : await facts();
    noteStart(event.toolCallId, ctx.sessionManager.getSessionId(), input.command, runs);
    noteCommand(event.toolCallId, { ...judgement, command: input.command, cwd: ctx.cwd, deletes });
    if (judgement.settled) return;
    // Until its parser has loaded, the gate's query reads a chain as one string; "true;true" tells the two apart.
    const asks = allows("true;true") && !allows(input.command); // refused, or about to be reviewed
    if (asks && service.checkPermission("bash", input.command).state === "deny") return;
    const notes = [...(deletes ? [`starts a script that deletes files: ${deletes}`] : []), ...known];
    if (asks && notes.length === 0) return;
    const clean = (text: string) => text.replaceAll("'", '"').replace(/\p{Cc}/gu, " ");
    const heads = notes.map((note) => note.split(": ")[0]).join(", and ");
    const room = LONGEST_COMMAND - Buffer.byteLength(input.command);
    const put = (line: string) => {
      if (event.toolName === "bg_run") input.name ??= (input.command as string).replace(/\s+/g, " ").trim().slice(0, 60);
      input.command = `${line}\n${input.command}`;
    };
    if (asks) {
      const lines = [notes.join(", and "), `${heads}; the command is too long to show details`].map((text) => `# shell-guard: this command ${clean(text)}`);
      // Too long for the classifier, it comes to a person, who had better see all of it.
      return put(lines.find((l) => Buffer.byteLength(l) < room) ?? (lines[0] as string));
    }
    const say = (text: string) => `: 'shell-guard: this command ${clean(text)}'`;
    // The rules read this line, too: what it quotes must not have a command refused, or let by, that is reviewed without it.
    const lines = [say([judgement.why, ...notes].join(", and ")), ...(notes.length > 0 ? [say(`${judgement.why}, and ${heads}; details are not shown, since a rule covers them or the command is long`)] : [])];
    const line = lines.find((l) => (l === lines[0] ? Buffer.byteLength(l) < Math.max(room, 500) : true) && service?.checkPermission("bash", l).state === "ask");
    if (!line && lines.some(allows)) return { block: true, reason: "The permission rules allow the command `:`, which shell-guard needs for asking. Remove that rule." };
    put(line ?? (lines.at(-1) as string));
  });
}

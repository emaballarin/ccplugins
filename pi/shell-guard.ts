/**
 * Decides which shell commands need no reviewer, for @gotgenes/pi-permission-system. List this package before it.
 *
 * The gate allows a command when each piece matches a rule. That is right only while the gate and bash read the command
 * alike and no piece changes what another means: `f=.git/config; cat x > $f` is allowed as `cat x`. So a command runs
 * unreviewed only if lib/shell-reader.ts can read all of it, too.
 *
 * - What it cannot read, or finds worth a look, and the rules would let through, gets a first line `: 'shell-guard: …'`.
 *   It does nothing when run, and no rule allows it, so the gate asks its reviewers, who see the reason.
 *   So does one that the sandbox would run unreviewed, if it starts a script that deletes files (sandbox/lib/scripts.ts).
 * - The chain link `read-only-forms` approves a command that is read in full and whose pieces are allowed by a rule or can
 *   only read and print (`sort`, `sed -n`, `find -name`), which wildcard rules cannot tell from their harmful forms.
 *   Name it first in `authorizerChain`. A request forwarded from a subagent is left to the next link.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { homedir } from "node:os";
import { resolve } from "node:path";
import { commandOf, noteCommand } from "./lib/commands.ts";
import { isForeignMemory, projectMemory } from "../plugins/mindfunnel/pi/lib/memory.ts";
import { isRepository, leadsElsewhere } from "./lib/folders.ts";
import { type Ask, gateSetup, type Permissions, permissions } from "./lib/gate.ts";
import { judge } from "./lib/shell-reader.ts";
import { runsInside, takesOthersOutside } from "./sandbox/lib/policy.ts";
import { deletions } from "./sandbox/lib/scripts.ts";
import { shared, tidy } from "./sandbox/lib/shared.ts";

const LINK = "read-only-forms";
const SHELL_TOOLS = new Set(["bash", "bg_run"]);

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

  // The sandbox's stand-in files, cleared here because this package loads before those that look at what a command changed.
  pi.on("tool_result", () => tidy());

  pi.on("tool_call", async (event, ctx) => {
    const input = event.input as { command?: string; cwd?: string };
    if (!SHELL_TOOLS.has(event.toolName) || typeof input.command !== "string") return;
    // Without a gate there is nothing to guard. One that is listed must have loaded, and after this package.
    gate ??= await setup();
    if (gate.state === "none" && !gated) return;
    if (gate.state === "wrong") return { block: true, reason: `${gate.why}, or commands could slip past the permission check. Nothing was run.` };
    if (!service) return { block: true, reason: "The permission system is not running, so nobody can judge this command. Nothing was run." };
    await tidy();
    const allows = (command: string) => service?.checkPermission("bash", command).state === "allow";
    // Only bg_run has a folder argument. In another folder than the session's, no command is settled.
    const elsewhere = event.toolName === "bg_run" && input.cwd !== undefined && resolve(ctx.cwd, String(input.cwd)) !== ctx.cwd;
    const own = await projectMemory(pi, ctx.cwd);
    const foreignMemory = (path: string) => isForeignMemory(path, own);
    const place = { foreignMemory, cwd: ctx.cwd, home: homedir(), repository: isRepository(ctx.cwd), cdpath: Boolean(process.env.CDPATH), leadsElsewhere };
    let judgement = elsewhere ? { settled: false, pieces: [], why: "runs in another folder" } : judge(input.command, place, allows);
    const sandbox = shared();
    if (sandbox.enabled && judgement.settled && takesOthersOutside(input.command, judgement.pieces, judgement.files === true, sandbox.settings)) judgement = { ...judgement, settled: false, why: "leaves the sandbox together with parts that belong inside" };
    // The sandbox would let a script by that deletes files. Without it, and outside it, a reviewer decides as ever.
    const inside = sandbox.enabled && !judgement.settled && runsInside(input.command, sandbox.settings);
    const deletes = inside ? deletions(input.command, elsewhere ? resolve(ctx.cwd, String(input.cwd)) : ctx.cwd, ctx.cwd, sandbox.settings?.wrappers) : undefined;
    noteCommand(event.toolCallId, { ...judgement, command: input.command, cwd: ctx.cwd, deletes });
    if (judgement.settled) return;
    // Until its parser has loaded, the gate's query reads a chain as one string; "true;true" tells the two apart.
    const asks = allows("true;true") && !allows(input.command); // refused, or about to be reviewed
    if (asks && (!deletes || service.checkPermission("bash", input.command).state === "deny")) return;
    const why = [...(asks ? [] : [judgement.why]), ...(deletes ? [`starts a script that deletes files: ${deletes}`] : [])].join(", and ");
    const say = (text: string) => `: 'shell-guard: this command ${text.replaceAll("'", '"').replace(/\p{Cc}/gu, " ")}'`;
    // The rules read this line, too: what it quotes must not have a command refused, or let by, that is reviewed without it.
    const lines = [say(why), ...(deletes ? [say("starts a script that deletes files; its lines are not shown, since a rule covers them")] : [])];
    const line = lines.find((l) => service?.checkPermission("bash", l).state === "ask");
    if (!line && asks) return;
    if (!line && lines.some(allows)) return { block: true, reason: "The permission rules allow the command `:`, which shell-guard needs for asking. Remove that rule." };
    input.command = `${line ?? lines[0]}\n${input.command}`;
  });
}

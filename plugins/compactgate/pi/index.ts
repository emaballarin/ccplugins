/**
 * compact-gate for Pi: /mf:dump before an automatic compaction, /mf:spinup after it.
 *
 * Pi checks the compaction point before every reply and lets an extension refuse. The gate refuses until a dump has
 * ended, asks for one, and lets the next check through, so the summary covers nothing the dump did not see. It never
 * holds /compact or the recovery from an overflow, and it leaves subagents and headless runs alone. It needs room
 * between Pi's compaction point and the end of the window: `compaction.reserveTokens` sets it.
 */
import { type ExtensionAPI, type ExtensionContext, getAgentDir, type SessionEntry } from "@earendil-works/pi-coding-agent";
import { appendFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { claimMainSession, releaseMainSession } from "../../../pi/lib/main-session.ts";
import { pluginName, skillBlock } from "../../../pi/lib/skills.ts";
import { askText, decide, endsWithMarker, gapEntries, type Hold, isSignal, REMINDER, spinupText, typedDump } from "./lib/gate.ts";

const TYPE = "compact-gate";

export default function (pi: ExtensionAPI) {
  let active = false;
  let running = false;
  /** Between runs. Pi also checks just before a new prompt, and that prompt is then the task to carry on with. */
  let waiting = true;
  /** Entry that ends the last dump of this cycle. */
  let dumpEnd: string | undefined;
  /** Set while a dump has been asked for and not finished. */
  let hold: Hold | undefined;
  /** Whether the last request for a dump interrupted work. */
  let midTask = false;
  let how: "dumped" | "forced" | undefined;
  /** Turns since the last compaction. A check this soon after it means the session is still past the point. */
  let turns = Number.POSITIVE_INFINITY;
  let floor: number | undefined;

  const log = (ctx: ExtensionContext, action: string, more: object = {}) => {
    try {
      const dir = join(getAgentDir(), TYPE);
      mkdirSync(dir, { recursive: true });
      appendFileSync(join(dir, "gate.jsonl"), `${JSON.stringify({ ts: new Date().toISOString(), session: ctx.sessionManager.getSessionId(), model: ctx.model && `${ctx.model.provider}/${ctx.model.id}`, action, ...more })}\n`);
    } catch {
      // A log line must never cost the session its compaction.
    }
  };
  const skill = (name: string): string | undefined => {
    const found = pi.getCommands().find((c) => c.source === "skill" && pluginName({ name: c.name.replace(/^skill:/, ""), path: c.sourceInfo.path }) === name);
    return found && skillBlock({ name: found.name.replace(/^skill:/, ""), path: found.sourceInfo.path });
  };
  const say = (content: string, deliverAs: "steer" | "nextTurn") => pi.sendMessage({ customType: TYPE, content, display: true }, { deliverAs });

  pi.on("session_start", (_event, ctx) => {
    const main = claimMainSession(ctx.sessionManager.getSessionId());
    active = main && (ctx.mode === "tui" || ctx.mode === "rpc") && skill("mf:dump") !== undefined && skill("mf:spinup") !== undefined;
    running = false;
    waiting = true;
    hold = how = undefined;
    midTask = false;
    dumpEnd = lastDump(ctx.sessionManager.getBranch());
  });
  pi.on("session_shutdown", (_event, ctx) => releaseMainSession(ctx.sessionManager.getSessionId()));
  pi.on("agent_start", () => {
    running = true;
    waiting = false;
  });
  pi.on("agent_end", () => {
    running = false;
  });

  pi.on("agent_settled", () => {
    waiting = true;
  });

  // The dump has ended: the agreed command ran, or the reply closes with the agreed line.
  pi.on("turn_end", (event, ctx) => {
    turns += 1;
    if (!active || !hold || event.message.role !== "assistant") return;
    const calls = event.message.content.filter((c) => c.type === "toolCall");
    const signalled = event.toolResults.some((r) => !r.isError && calls.some((c) => c.id === r.toolCallId && c.name === "bash" && isSignal(String((c.arguments as { command?: unknown }).command ?? ""))));
    const text = event.message.content.map((c) => (c.type === "text" ? c.text : "")).join("");
    if (!signalled && !(calls.length === 0 && endsWithMarker(text))) return;
    dumpEnd = event.toolResultEntryIds.at(-1) ?? event.messageEntryId;
    pi.appendEntry(TYPE, { dumpEnd });
    log(ctx, "dump-complete", { tokens: ctx.getContextUsage()?.tokens, held: hold.held });
    hold = undefined;
  });

  pi.on("session_before_compact", (event, ctx) => {
    if (!active || event.reason !== "threshold") return;
    const tokens = event.preparation.tokensBefore;
    const window = ctx.getContextUsage()?.contextWindow ?? ctx.model?.contextWindow ?? 0;
    const gap = gapEntries(event.branchEntries, dumpEnd, event.preparation.firstKeptEntryId);
    if (turns <= 2) floor ??= tokens;
    const decision = decide(tokens, window, gap, hold, floor);
    if (decision === "allow" || decision === "force") {
      how = decision === "allow" ? "dumped" : "forced";
      log(ctx, decision, { tokens, window });
      return;
    }
    if (decision === "ask") {
      hold = { held: 0 };
      midTask = running || waiting;
      const kind = gap === undefined ? "dump" : "top-up";
      say(askText(tokens, kind, midTask, skill("mf:dump") ?? ""), "steer");
      log(ctx, "ask", { kind, tokens, window, mid_task: midTask, gap_entries: gap });
    } else if (hold) {
      hold.held += 1;
      if (decision === "remind") say(REMINDER, "steer");
    }
    return { cancel: true };
  });

  pi.on("session_compact", (event, ctx) => {
    if (!active) return;
    const branch = ctx.sessionManager.getBranch();
    const at = branch.findIndex((e) => e.id === event.compactionEntry.id);
    const before = branch.slice(0, at);
    const gap = gapEntries(before, dumpEnd, event.compactionEntry.firstKeptEntryId);
    log(ctx, "gap", { reason: event.reason, how, tokens: event.compactionEntry.tokensBefore, gap_entries: gap ?? "no-dump" });
    const covered = event.reason === "manual" && (dumpEnd !== undefined || typedDump(before));
    const kind = event.reason === "manual" ? (covered ? "manual" : undefined) : (how ?? "forced");
    // Interrupted work goes on by itself; finished work waits for the next prompt, which then brings the spinup along.
    const resume = event.reason !== "manual" && (how === "dumped" ? midTask : running || waiting);
    dumpEnd = hold = how = floor = undefined;
    turns = 0;
    const text = kind && skill("mf:spinup");
    if (text) say(spinupText(kind, text), resume ? "steer" : "nextTurn");
    midTask = false;
  });
}

/** The end of the last dump that no compaction has used up yet. */
function lastDump(branch: readonly SessionEntry[]): string | undefined {
  for (const e of [...branch].reverse()) {
    if (e.type === "compaction") return undefined;
    if (e.type === "custom" && e.customType === TYPE) return (e.data as { dumpEnd?: string } | undefined)?.dumpEnd;
  }
  return undefined;
}

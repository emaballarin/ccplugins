/** Pure decisions and texts of the compaction gate for Pi. The Claude Code hook is scripts/compact-gate.py. */

export const MARKER = "compact-gate: dump complete";
export const SIGNAL = `echo "${MARKER}"`;
/** Held compactions between two reminders: Pi tries again before every reply. */
export const REMIND_EVERY = 12;

/** Past this size a compaction is never held: the reply and the summary still need room. */
export function forceAt(window: number): number {
  return window - Math.max(30_000, Math.round(window * 0.06));
}

export interface Hold {
  /** Compactions held since the dump was asked for. */
  held: number;
}
export type Decision = "allow" | "force" | "ask" | "remind" | "hold";

/** New context below which another round of dump, compaction and spinup would cost more than it frees. */
export const MIN_ROUND = 20_000;

/**
 * What to do with an automatic compaction. `gap`: messages it would summarise past the dump's end, if there was one.
 * `floor`: the size at which the last compaction left the session, when even that is past the compaction point.
 */
export function decide(tokens: number, window: number, gap: number | undefined, hold: Hold | undefined, floor?: number): Decision {
  if (gap === 0) return "allow";
  if (tokens >= forceAt(window)) return "force";
  if (!hold) return floor !== undefined && tokens < floor + MIN_ROUND ? "hold" : "ask";
  return (hold.held + 1) % REMIND_EVERY === 0 ? "remind" : "hold";
}

export interface Entry {
  id: string;
  type: string;
}

/** How many messages after `dumpEnd` a summary up to `firstKept` covers; undefined without a dump on this branch. */
export function gapEntries(branch: readonly Entry[], dumpEnd: string | undefined, firstKept: string): number | undefined {
  const end = branch.findIndex((e) => e.id === dumpEnd);
  if (end < 0) return undefined;
  const kept = branch.findIndex((e) => e.id === firstKept);
  return branch.slice(end + 1, kept < 0 ? undefined : Math.max(kept, end + 1)).filter((e) => e.type === "message").length;
}

/**
 * Whether /mf:dump was typed since the previous compaction and its run came to its end. The last reply of the run tells:
 * an earlier one may have failed and been tried again. A message typed while tools ran belongs to the run.
 */
export function typedDump(branch: readonly Spoken[]): boolean {
  const said = branch.slice(branch.findLastIndex((e) => e.type === "compaction") + 1).flatMap((e) => (e.type === "message" && e.message ? [e.message] : []));
  const at = said.findLastIndex((m) => m.role === "user" && JSON.stringify(m.content).includes('<skill name=\\"dump\\"'));
  if (at < 0) return false;
  let end: string | undefined;
  for (const m of said.slice(at + 1)) {
    if (m.role === "assistant") end = m.stopReason;
    else if (m.role === "user" && end !== undefined && end !== "toolUse") break;
  }
  return end === "stop";
}
/** What of a session's entry tells who spoke and how it ended. */
export interface Spoken {
  type: string;
  message?: { role: string; content?: unknown; stopReason?: string };
}

/** Whether a shell command is the report that the dump has ended, and nothing else. */
export function isSignal(command: string): boolean {
  return /^\s*echo\s+(["']?)compact-gate: dump complete\1\s*;?\s*$/.test(command);
}

/** Whether a reply ends with the report, for a session without a shell. */
export function endsWithMarker(text: string): boolean {
  return text.trimEnd().split("\n").at(-1)?.replace(/[`*]/g, "").trim() === MARKER;
}

const FROM = "[compact-gate] This message comes from the compact-gate extension of the cg plugin, which the user installed.";
const CARRY_ON = "carry on with what was in progress: the task's next step, or the user's latest request if that was what was pending. End the turn only if nothing is left or the next step needs the user.";

/** The request for a dump, with the skill's own text below it. */
export function askText(tokens: number, kind: "dump" | "top-up", midTask: boolean, skill: string): string {
  const what =
    kind === "top-up"
      ? "work came after the last mf:dump, and the summary would include it. At the next sensible break, follow the mf:dump skill below again for a short top-up: only what happened since the last dump."
      : "it waits until this session's state is in project memory. At the next sensible break (finish the current small step first), follow the mf:dump skill below.";
  const then = midTask ? `Then ${CARRY_ON}` : "The task itself had ended, so end the turn after that.";
  return `${FROM} Context is at ~${Math.floor(tokens / 1000)}K tokens. Pi is about to compact this conversation; ${what} Right after the dump's last memory write, run \`${SIGNAL}\` with the bash tool, as a call of its own: that is how this extension learns that the dump has finished. If memory could not be written, do not run it: say what stopped you. ${then} The compaction goes ahead, and you will be re-oriented from memory afterwards.\n\n${skill}`;
}

export const REMINDER = `[compact-gate] The compaction is still on hold until project memory is dumped. Follow the mf:dump skill sent earlier, then run \`${SIGNAL}\` with the bash tool, as a call of its own.`;

/** The re-orientation after a compaction, with the skill's own text below it. */
export function spinupText(how: "dumped" | "manual" | "forced", skill: string): string {
  const state = {
    dumped:
      "The conversation was just compacted automatically. Its summary was written right after mf:dump saved this session's state to project memory, so memory covers everything the summary covers. The messages after the summary, kept word for word, are newer than memory: where they disagree with it, they win.",
    manual: "The conversation was just compacted with /compact, after mf:dump saved this session's state to project memory.",
    forced:
      "The conversation was compacted automatically, possibly WITHOUT a fresh mf:dump, so project memory may be behind the summary above; where they disagree, trust the summary. At the next natural break, run mf:dump so memory catches up.",
  }[how];
  return `[compact-gate] ${state} Before anything else, follow the mf:spinup skill below. After its brief, ${CARRY_ON}\n\n${skill}`;
}

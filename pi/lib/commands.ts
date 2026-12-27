/**
 * The whole shell command of each tool call and what was made of it, noted before the permission gate judges it. A link
 * in the gate's chain is told only the first piece that asks, which is too little to approve anything on. A request
 * forwarded from a subagent has no call number, so nothing is known about it here and no link approves it.
 */
import type { Judgement } from "./shell-reader.ts";

export interface Noted extends Judgement {
  /** As the model wrote it. */
  command: string;
  /** The folder of the session that sent it. */
  cwd: string;
  /** What the script files that it starts delete, if anything. */
  deletes?: string | undefined;
}
const KEY = Symbol.for("ccplugins.shell-commands");
const KEPT = 500;
const holder = globalThis as unknown as Record<symbol, Map<string, Noted> | undefined>;

export function noteCommand(toolCallId: string, noted: Noted): void {
  const all = (holder[KEY] ??= new Map());
  all.delete(toolCallId);
  all.set(toolCallId, noted);
  if (all.size > KEPT) all.delete(all.keys().next().value as string);
}

export function commandOf(toolCallId: string | undefined): Noted | undefined {
  return toolCallId === undefined ? undefined : holder[KEY]?.get(toolCallId);
}

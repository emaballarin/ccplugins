/**
 * Tells the session a person works in from a subagent's. Subagents run in the same process and load the same
 * extensions, so the first session of the process is the main one until it ends.
 */
const KEY = Symbol.for("ccplugins.main-session");
const holder = globalThis as unknown as Record<symbol, string | undefined>;
const BEGAN = Symbol.for("ccplugins.session-began");
const times = globalThis as unknown as Record<symbol, number | undefined>;

/** When the main session began; a subagent's counts from there as well. Without word of it, when Pi started. */
export const sessionBegan = (): number => times[BEGAN] ?? performance.timeOrigin;
export function noteSessionBegan(timestamp: string | undefined): void {
  const at = Date.parse(timestamp ?? "");
  times[BEGAN] = Number.isNaN(at) ? undefined : at;
}

/** Whether `id` is the main session; the first caller becomes it. */
export function claimMainSession(id: string): boolean {
  holder[KEY] ??= id;
  return holder[KEY] === id;
}

/** Free the place when the main session ends (/new, /resume, /reload, quit). */
export function releaseMainSession(id: string): void {
  if (holder[KEY] === id) holder[KEY] = undefined;
}

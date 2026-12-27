/** Pure: the usage windows of a Claude or ChatGPT plan, read from a reply and written as ccbar writes them. */

export interface Window {
  plan: "Claude" | "ChatGPT";
  label: string;
  /** Share used, 0 to 1 (more when over). */
  used: number;
  /** Unix time in seconds. */
  resets?: number;
}

const WINDOWS = [
  ["5h", "Session"],
  ["7d", "Weekly"],
  ["overage", "Extra"],
] as const;

/** A ChatGPT window: its share in percent, its length in minutes. */
function chatGptWindow(percent: unknown, minutes: unknown, resets: unknown): Window[] {
  const [used, length, end] = [percent, minutes, resets].map((v) => (v === undefined || v === null || v === "" ? Number.NaN : Number(v))) as [number, number, number];
  if (!Number.isFinite(used) || !(length > 0)) return [];
  const label = length === 300 ? "Session" : length === 10_080 ? "Weekly" : length < 1440 ? `${Math.round(length / 60)}h` : `${Math.round(length / 1440)}d`;
  return [{ plan: "ChatGPT", label, used: used / 100, ...(Number.isFinite(end) ? { resets: end } : {}) }];
}

/** The windows in ChatGPT's own event, which comes with each reply over a WebSocket; empty for any other event. */
export function readEvent(data: unknown): Window[] {
  type Limit = { used_percent?: unknown; window_minutes?: unknown; reset_at?: unknown } | null;
  const event = data as { type?: unknown; rate_limits?: { primary?: Limit; secondary?: Limit } | null } | null | undefined;
  if (event?.type !== "codex.rate_limits") return [];
  return [event.rate_limits?.primary, event.rate_limits?.secondary].flatMap((w) => chatGptWindow(w?.used_percent, w?.window_minutes, w?.reset_at));
}

/** The windows in one response's headers; empty when it carries none. */
export function readWindows(headers: Record<string, string | undefined>): Window[] {
  const chatGpt = ["primary", "secondary"].flatMap((w) => chatGptWindow(headers[`x-codex-${w}-used-percent`], headers[`x-codex-${w}-window-minutes`], headers[`x-codex-${w}-reset-at`]));
  if (chatGpt.length > 0) return chatGpt;
  return WINDOWS.flatMap(([key, label]) => {
    const used = Number.parseFloat(headers[`anthropic-ratelimit-unified-${key}-utilization`] ?? "");
    const resets = Number.parseFloat(headers[`anthropic-ratelimit-unified-${key}-reset`] ?? "");
    return Number.isFinite(used) ? [{ plan: "Claude" as const, label, used, ...(Number.isFinite(resets) ? { resets } : {}) }] : [];
  });
}

/** `2d 3h`, `4h 21m` or `7m`, from now to `resets`; empty once it has passed. */
export function timeLeft(resets: number, now: number): string {
  const minutes = Math.ceil((resets - now) / 60);
  if (minutes <= 0) return "";
  const [d, h, m] = [Math.floor(minutes / 1440), Math.floor((minutes % 1440) / 60), minutes % 60];
  return d > 0 ? `${d}d ${h}h` : h > 0 ? `${h}h ${m}m` : `${m}m`;
}

/** `Claude: Session 9% (4h 21m) · Weekly 27% (2d 3h)`. All windows are those of one plan. */
export function limitsText(windows: readonly Window[], now: number): string {
  const text = windows
    .map(({ label, used, resets }) => {
      const left = resets === undefined ? "" : timeLeft(resets, now);
      return `${label} ${Math.round(used * 100)}%${left && ` (${left})`}`;
    })
    .join(" · ");
  return windows[0] ? `${windows[0].plan}: ${text}` : "";
}

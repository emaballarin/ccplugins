/**
 * Drops a remark from tool results that helps nobody. It is in this package because this one loads last, so that the results
 * have all their parts by then.
 *
 * pi-lens adds "BLIND WRITE … Read the file first" to the third of several writes in a row, new files included, and after
 * the fact. Its read guard and `../read-before-write.ts` enforce that rule before a file is changed. There is no setting for
 * the remark.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const REMARK = /\s*⚠ BLIND WRITE — editing `[^`\n]*` without reading in the last \d+ tool calls\. Read the file first to avoid assumptions\./g;

/** The parts of a result without the remark, or undefined if it is not there. */
export function without<T extends { type: string; text?: string }>(parts: readonly T[]): T[] | undefined {
  if (!parts.some((p) => p.text?.includes("BLIND WRITE"))) return undefined;
  return parts.map((p) => (p.text === undefined ? p : { ...p, text: p.text.replace(REMARK, "") })).filter((p) => p.text === undefined || p.text.trim() !== "");
}

export default function (pi: ExtensionAPI) {
  pi.on("tool_result", (event) => {
    if (event.toolName !== "edit" && event.toolName !== "write") return;
    const content = without(event.content);
    return content && { content };
  });
}

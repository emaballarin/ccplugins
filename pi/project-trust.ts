/**
 * Asks once whether a project may bring its own Pi settings, as Claude Code asks about a folder that it does not know.
 *
 * Pi asks by itself only while no decision is saved. But without one it trusts a project that has nothing to ask about,
 * and pi-lens then follows its `.pi-lens.json`, commands included. So `~/.pi/agent/trust.json` should say `{"/": false}`,
 * which would also silence the question. This adapter brings it back: where only that general decision applies and the
 * project has a `.pi` or `.agents/skills`, it asks and remembers. Without a person at hand, the general decision holds.
 * In a folder that brings nothing of the kind, two packages would still announce at every start that it is not trusted;
 * nothing is left out there, so these two notices are dropped.
 */
import type { ExtensionAPI, ProjectTrustContext } from "@earendil-works/pi-coding-agent";
import { existsSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { claimMainSession } from "./lib/main-session.ts";

/** The nearest saved decision for a folder: its own, or that of a folder above. */
export type Saved = (cwd: string) => Promise<{ path: string; decision: boolean } | null>;
const saved: Saved = async (cwd) => {
  const { getAgentDir, ProjectTrustStore } = await import("@earendil-works/pi-coding-agent");
  return new ProjectTrustStore(getAgentDir()).getEntry(cwd);
};

const YES = "Yes, and remember it";
const NO = "No, and remember it";
const LATER = "Not now";

const NOTICES = [/^pi-permission-system: project is not trusted/, /^pi-lens: pi has not trusted this project/];
const LENS = [".pi-lens.json", ".pi-lens", "pi-lens.json", "pi-lsp.json", ".pi-lsp.json"];
/** Which of these a project has, in its folder or one above it, short of the home folder. */
function has(names: readonly string[], cwd: string, home = homedir()): string | undefined {
  for (let folder = cwd; folder !== home; folder = dirname(folder)) {
    const found = names.map((name) => join(folder, name)).find((path) => existsSync(path));
    if (found || dirname(folder) === folder) return found;
  }
  return undefined;
}
const QUIET = Symbol.for("ccplugins.quiet-trust-notices");
/** While a sandboxed command runs, an empty stand-in keeps it from making a `.pi-lens.json`, and pi-lens calls that invalid. */
function isStandIn(text: string): boolean {
  const file = /^pi-lens: ignoring invalid project config (.+?\.json): /.exec(text)?.[1];
  return file !== undefined && !statSync(file, { throwIfNoEntry: false })?.size;
}
type Ui = { notify: (text: string, kind?: "info" | "warning" | "error") => void; [QUIET]?: { plain: boolean } };
/** All extensions of a session show their notices through this one object. `plain`: the folder brings nothing. */
function withoutNotices(ui: Ui, plain: boolean): void {
  if (ui[QUIET]) {
    ui[QUIET].plain = plain; // another session, perhaps in another folder
    return;
  }
  const state = (ui[QUIET] = { plain });
  const show = ui.notify.bind(ui);
  ui.notify = (text, kind) => (isStandIn(text) || (state.plain && NOTICES.some((n) => n.test(text))) ? undefined : show(text, kind));
}

/** Whether nobody has decided about this project yet: only the decision for all folders applies. */
const isOpen = (entry: Awaited<ReturnType<Saved>>): boolean => entry?.path === "/" && !entry.decision;

export async function decide(cwd: string, ctx: Pick<ProjectTrustContext, "hasUI" | "ui">, find: Saved = saved): Promise<{ trusted: "yes" | "no" | "undecided"; remember?: boolean }> {
  if (!isOpen(await find(cwd)) || !ctx.hasUI) return { trusted: "undecided" };
  const answer = await ctx.ui.select(`Do you trust the project in ${cwd}? It brings its own Pi settings or skills. With a yes, they are loaded, and its extensions, checkers and language servers can run without a question. That goes for every folder below it, too.`, [LATER, YES, NO]);
  if (answer === YES) return { trusted: "yes", remember: true };
  return answer === NO ? { trusted: "no", remember: true } : { trusted: "no" };
}

export default function (pi: ExtensionAPI, find: Saved = saved) {
  pi.on("project_trust", (event, ctx) => decide(event.cwd, ctx, find));

  // Pi does not ask about a project with nothing but settings for pi-lens. They are left out, which should be known.
  pi.on("session_start", async (_event, ctx) => {
    if (!claimMainSession(ctx.sessionManager.getSessionId())) return;
    const open = isOpen(await find(ctx.cwd));
    const settings = open ? has(LENS, ctx.cwd) : undefined;
    withoutNotices(ctx.ui as Ui, open && !settings && !has([".pi", ".agents/skills"], ctx.cwd));
    if (settings) ctx.ui.notify(`${settings} is left out, because it can start programs. If you trust this project, run /trust and start Pi again.`);
  });
}

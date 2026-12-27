/**
 * Chooses a subagent's model and effort when its session starts.
 *
 * - A type that `~/.mindfunnel/subagents.json` pins runs on that model at that effort, as with the plugin `pin` in Claude
 *   Code, whose code this uses. By default that is `deep-researcher`, on Opus at xhigh.
 * - Any other subagent on another model than the session that started it gets that model's own effort.
 *   @tintinweb/pi-subagents hands down that session's, so that Sonnet under Opus at xhigh would run at xhigh, too. The
 *   levels are those of `modelThinkingLevels` in Pi's settings.json, and `defaultThinkingLevel` for a model not listed.
 *
 * What an agent's file or its caller chose stays: another model or level than that of the session that started it (the
 * main one, or a subagent's). A level that was given and equals the session's cannot be told from one handed down, nor one that Pi lowered or raised, because the model lacks
 * the session's, from one that was given. A file that says `model: inherit` keeps its caller from choosing; that is
 * pi-subagents' own rule, and a pin still applies.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { type Effort, FILE, isModel, type Pin, pinFor, readPins } from "../plugins/subagentpins/hooks/pins.ts";
import { agentFolder } from "./lib/gate.ts";
import { claimMainSession, releaseMainSession } from "./lib/main-session.ts";

type Level = ReturnType<ExtensionAPI["getThinkingLevel"]>;
type Model = NonNullable<ExtensionContext["model"]>;
export interface Levels {
    defaultThinkingLevel?: Level;
    modelThinkingLevels?: Record<string, Level>;
}
interface State {
    model: string | undefined;
    level: Level;
}

/** The level a subagent should change to, or undefined to leave it. */
export function ownLevel(parent: State | undefined, sub: State, settings: Levels): Level | undefined {
    if (!parent || !sub.model || sub.model === parent.model || sub.level !== parent.level) return undefined;
    const own = settings.modelThinkingLevels?.[sub.model] ?? settings.defaultThinkingLevel ?? "medium";
    return own === sub.level ? undefined : own;
}

/**
 * The model that a pin names: `provider/id` or an id as it is, or an alias such as `opus`, which means the newest of that
 * family, from the main session's provider if it has one.
 */
export function pinnedModel<M extends { provider: string; id: string }>(
    pinned: string,
    available: readonly M[],
    provider: string | undefined
): M | undefined {
    pinned = pinned.replace(/\[1m\]$/i, ""); // how Claude Code writes the long context
    available = available.filter((m) => m.provider !== "claude-reviewer"); // it answers one forced call, no agent
    const named = available.filter((m) => m.id === pinned);
    const exact =
        available.find((m) => `${m.provider}/${m.id}` === pinned) ??
        named.find((m) => m.provider === provider) ??
        named[0];
    if (exact || pinned.includes("/")) return exact;
    const version = (m: M): number[] | undefined =>
        new RegExp(`(?:^|-)${pinned.replace(/[^\w-]/g, "\\$&")}((?:-\\d{1,2})*)$`, "i")
            .exec(m.id)?.[1]
            ?.split("-")
            .slice(1)
            .map(Number);
    const family = available.flatMap((m) => (version(m) ? [{ m, v: version(m) as number[] }] : []));
    const near = family.filter(({ m }) => m.provider === provider);
    const newer = (a: number[], b: number[]): number => (b[0] ?? 0) - (a[0] ?? 0) || (b[1] ?? 0) - (a[1] ?? 0);
    return (near.length > 0 ? near : family).sort((a, b) => newer(a.v, b.v))[0]?.m;
}

const KEY = Symbol.for("ccplugins.main-effort");
const holder = globalThis as unknown as Record<symbol, (() => State) | undefined>;
/** The subagents that run now, by session id. */
const RUNNING = Symbol.for("ccplugins.subagent-states");
const running = ((globalThis as unknown as Record<symbol, Map<string, () => State> | undefined>)[RUNNING] ??=
    new Map());
const fullName = (model: { provider: string; id: string } | undefined): string | undefined =>
    model && `${model.provider}/${model.id}`;

export default function (
    pi: ExtensionAPI,
    settings: () => Promise<Levels> = read,
    pinFile: () => string | undefined = readPinFile
) {
    pi.on("session_start", async (_event, ctx) => {
        const state = (): State => ({ model: fullName(ctx.model), level: pi.getThinkingLevel() });
        if (claimMainSession(ctx.sessionManager.getSessionId())) {
            holder[KEY] = state;
            const { problem } = readPins(pinFile(), "pi");
            if (problem) ctx.ui.notify(problem, "warning");
            return;
        }
        const before = state();
        // A nested subagent has no session file and does not say who started it: any that runs on what it was given may have.
        const others = ctx.sessionManager.getSessionFile() ? [] : [...running.values()];
        const starters = [holder[KEY], ...others].flatMap((s) => (s ? [s()] : []));
        const sameModel = starters.filter((s) => s.model === before.model);
        const parent = sameModel.find((s) => s.level === before.level) ?? sameModel[0] ?? starters[0];
        running.set(ctx.sessionManager.getSessionId(), state);
        const pin = pinOf(ctx, pinFile());
        const model =
            pin?.model !== undefined && before.model === parent?.model ?
                pinnedModel(pin.model, ctx.modelRegistry.getAvailable() as Model[], ctx.model?.provider)
            :   undefined;
        if (model && fullName(model) !== before.model) await pi.setModel(model);
        // Setting a model sets that model's level as well, so the level is settled afterwards, from what it was before.
        const now = fullName(ctx.model);
        const fits = pin?.model === undefined || (now !== undefined && isModel(now, pin.model));
        const free = parent === undefined || before.level === parent.level;
        const level =
            !free ? before.level
            : fits && pin?.effort ? (pin.effort satisfies Effort as Level)
            : (ownLevel(parent, { model: now, level: before.level }, await settings()) ?? before.level);
        if (level !== pi.getThinkingLevel()) pi.setThinkingLevel(level);
    });
    pi.on("session_shutdown", (_event, ctx) => {
        const id = ctx.sessionManager.getSessionId();
        running.delete(id);
        if (!claimMainSession(id)) return;
        holder[KEY] = undefined;
        releaseMainSession(id);
    });
}

/** pi-subagents names the session of a subagent `type#id` before it starts. */
function pinOf(ctx: ExtensionContext, text: string | undefined): Pin | undefined {
    const type = ctx.sessionManager.getSessionName()?.replace(/#[^#]*$/, "");
    return type ? pinFor(readPins(text, "pi").pins, type) : undefined;
}

function readPinFile(): string | undefined {
    const file = join(homedir(), FILE);
    return existsSync(file) ? readFileSync(file, "utf8") : undefined;
}

async function read(): Promise<Levels> {
    const file = join(await agentFolder(), "settings.json");
    return existsSync(file) ? (JSON.parse(readFileSync(file, "utf8")) as Levels) : {};
}

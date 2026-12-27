/**
 * Asks the model of pi-permission-classifier whether a running command may connect to a site, with the same settings and
 * instructions as for commands. Where it leaves the matter open, or has no settings, a person is asked; without one, the
 * answer is no.
 */
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { existsSync } from "node:fs";
import { join } from "node:path";
import type { Judge } from "./connections.ts";

/** A question that nobody answers counts as no after two minutes, as in Claude Code's auto mode, so that work goes on. */
const PATIENCE_MS = 120_000;
/** For all commands together. */
const LONGEST = 12_000;

/** Keep the head and the tail of a long text, and say what is missing. */
function clip(text: string, longest: number): string {
    if (text.length <= longest) return text;
    const half = Math.floor(longest / 2);
    return `${text.slice(0, half)}\n[… ${text.length - 2 * half} characters are left out here …]\n${text.slice(-half)}`;
}
const listed = (commands: readonly string[]) =>
    commands.map((command) => clip(command, Math.floor(LONGEST / commands.length))).join("\n\n");

/** What the reviewer reads as the command: a first line in the manner of shell-guard, then the commands. */
export function question(site: string, commands: readonly string[]): string {
    const which = commands.length === 1 ? "the command below" : `one of the ${commands.length} commands below`;
    return `: 'sandbox: ${which} is running and asks to connect to ${site.replaceAll("'", "")}'\n${listed(commands)}`;
}

const NO_SETTINGS = "pi-permission-classifier has no valid settings";

const packaged = async () => (await import("@earendil-works/pi-ai/compat")).complete as unknown;

/**
 * Undefined where that package is not installed: then nobody is asked. `current` gives the session that a person works in as
 * it is at that moment; the one that started the sandbox may have ended, or be a subagent's.
 */
export function siteReviewer(
    current: () => ExtensionContext | undefined,
    agent: string,
    completion: () => Promise<unknown> = packaged,
    patience = PATIENCE_MS
): Judge | undefined {
    const source = join(agent, "npm/node_modules/pi-permission-classifier/src");
    if (!existsSync(source)) return undefined;
    return async (site, commands) => {
        const ctx = current();
        if (!ctx) throw new Error("there is no session to ask in");
        const [{ loadClassifierConfig }, { reviewAsk }, { readUserIntent }, complete] = await Promise.all([
            import(join(source, "config-loader.ts")),
            import(join(source, "model-review.ts")),
            import(join(source, "user-intent.ts")),
            completion(),
        ]);
        const value = question(site, commands);
        const request = {
            requester: { forwarded: false, agentName: null, sessionId: null },
            surface: "bash",
            toolName: "bash",
            invokedToolName: null,
            matchedPattern: "*",
            commandContext: null,
            value,
            executedUnit: null,
        };
        const details = {
            requestId: "sandbox",
            source: "tool_call",
            agentName: null,
            payload: { kind: "bash", request, evidence: [], annotations: [] },
            toolName: "bash",
            command: value,
            surface: "bash",
            value,
        };
        const judge = async (): Promise<{ verdict: { kind: string; reason?: string }; deferReason?: string }> => {
            // The user's own settings only: a project must not choose who judges its connections.
            const { config } = loadClassifierConfig({ cwd: ctx.cwd, agentDir: agent, projectTrusted: false });
            if (!config) return { verdict: { kind: "defer" }, deferReason: NO_SETTINGS };
            const named = config.provider !== undefined && config.model !== undefined;
            const model = named ? ctx.modelRegistry.find(config.provider, config.model) : ctx.model;
            if (!model)
                throw new Error(named ? `there is no model ${config.provider}/${config.model}` : "no model is chosen");
            const auth = (await ctx.modelRegistry.getApiKeyAndHeaders(model)) as {
                apiKey?: string;
                headers?: Record<string, string>;
            };
            return reviewAsk({
                details,
                config,
                model,
                complete,
                apiKey: auth.apiKey,
                headers: auth.headers,
                sessionId: ctx.sessionManager.getSessionId(),
                userIntent: readUserIntent(ctx, false),
                promptFacts: { cwd: ctx.cwd },
            });
        };
        const { verdict, deferReason } = await judge();
        if (verdict.kind === "allow") return { allow: true };
        if (verdict.kind === "deny")
            return { allow: false, reason: `the reviewer refused ${site}: ${verdict.reason ?? "no reason given"}` };
        if (ctx.hasUI) {
            const asked = Date.now();
            const title = `Let a sandboxed command connect to ${site}?`;
            if (await ctx.ui.confirm(title, listed(commands), { timeout: patience })) return { allow: true };
            const answered = Date.now() - asked < patience - 5; // a timer may end a tick early
            return {
                allow: false,
                reason:
                    answered ?
                        `the user did not approve a connection to ${site}`
                    :   `nobody answered the question about ${site} in time`,
            };
        }
        // A reviewer that failed may answer the next time; one that left the matter open has answered.
        if (deferReason === NO_SETTINGS)
            return { allow: false, reason: `${NO_SETTINGS}, and nobody is there to decide about ${site}` };
        if (deferReason && deferReason !== "model-verdict")
            throw new Error(`the reviewer did not answer (${deferReason})`);
        return { allow: false, reason: `the reviewer left ${site} for a person to decide, and nobody is there` };
    };
}

/** pin: starts a pinned type of subagent on its model, and sends its requests at its effort. */
import type { EngineInterface, Register } from "claude-code";

import { asksNoEffort, FILE, isModel, pinFor, readPins } from "./pins";
import type { Effort, Pin } from "./pins";

/** What of a call of the Workflow tool matters here. */
type WorkflowCall = { tool_use_id?: string; name?: string; script?: string; scriptPath?: string; args?: unknown };

/** What one loaded copy of the module remembers. */
type Memory = {
    // Per subagent, the effort to send and the model it belongs to; undefined when there is none.
    efforts: Map<string, Pin | undefined>;
    // The Workflow calls whose script leaves the effort of its agents open.
    open: Set<string>;
    lastProblem?: string;
};

/** The pin of a type, read anew each time: subagents start rarely, and an edit then counts at once. */
async function pinOf($: EngineInterface, memory: Memory, type: string): Promise<Pin | undefined> {
    const home = await $.env.get("HOME");
    const text = home === undefined ? undefined : await $.fs.read(`${home}/${FILE}`).catch(() => undefined);
    const { pins, problem } = readPins(typeof text === "string" ? text : undefined, "claude-code");
    if (problem !== undefined && problem !== memory.lastProblem) $.ui.log(`pin: ${problem}`);
    memory.lastProblem = problem;
    return pinFor(pins, type);
}

/** The effort for a step of a subagent, unless its call or its definition chose one, or it runs on another model. */
async function effortOf($: EngineInterface, memory: Memory, id: string, model: string): Promise<Effort | undefined> {
    if (!memory.efforts.has(id)) {
        const agent = (await $.agent.list()).find((a) => a.id === id);
        if (agent === undefined) return undefined;
        const isFree = agent.effort === undefined && agent.kind === "local_agent" && agent.type !== "fork";
        memory.efforts.set(id, isFree ? await pinOf($, memory, agent.type) : undefined);
    }
    const pin = memory.efforts.get(id);
    return pin?.model === undefined || isModel(model, pin.model) ? pin?.effort : undefined;
}

export const register: Register = (on) => {
    const memory: Memory = { efforts: new Map(), open: new Set() };

    // No list names a workflow's agents, so whether one asked for an effort has to be read from the script.
    on("tool.call", { tool: "Workflow" }, async ($, e, next) => {
        const { tool_use_id: id, name, script, scriptPath, args } = e as WorkflowCall;
        // Of a call that gives several, the file runs, else the saved workflow of that name, which cannot be read here.
        const inline = name === undefined ? script : undefined;
        const text = scriptPath === undefined ? inline : await $.fs.read(scriptPath).catch(() => undefined);
        if (id !== undefined && typeof text === "string" && asksNoEffort(text, args)) memory.open.add(id);
        return next(e);
    });

    on("agent.spawn", async ($, e, next) => {
        if (e.fork || e.isTeammate === true || e.resume !== undefined) return next(e);
        const pin = await pinOf($, memory, e.subagentType);
        const model = e.model === undefined ? pin?.model : undefined;
        let started = await next(model === undefined ? e : { ...e, model });
        if (model !== undefined && "deny" in started) {
            $.ui.log(
                `pin: ${e.subagentType} could not start on ${model}, so it takes its usual model: ${String(started.deny)}`
            );
            started = await next(e);
        }
        const isOpen = e.workflow !== undefined && memory.open.has(e.tool_use_id);
        if (isOpen && !("deny" in started) && started.agentId !== undefined) memory.efforts.set(started.agentId, pin);
        return started;
    }).catch(($, e, next) => {
        $.ui.log(
            `pin: could not choose the model of ${e.subagentType}: ${next.error instanceof Error ? next.error.message : JSON.stringify(next.error)}`
        );
        return next(e);
    });

    on("turn.step", async function* ($, e, next) {
        if (e.agentId === undefined || e.effort === undefined) return yield* next(e);
        const effort = await effortOf($, memory, e.agentId, e.model).catch(() => undefined);
        return yield* next(effort === undefined ? e : { ...e, effort });
    });
};

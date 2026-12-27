import { expect, mock, test } from "claude-code/testing";
import type { Engine } from "claude-code/testing";
import type { Register } from "claude-code";

type Asked = {
    type?: string;
    model?: string;
    fork?: boolean;
    isTeammate?: true;
    resume?: { agentId: string };
    workflow?: { runId: string; agentIndex: number };
    tool_use_id?: string;
};
/** Answers what the module asks of Claude Code; `text` is the settings file, undefined where there is none. */
function answer(
    on: Parameters<Register>[0],
    text: string | undefined,
    agents: object[] = [],
    refused?: string
): { logs: string[]; efforts: unknown[] } {
    const [logs, efforts]: [string[], unknown[]] = [[], []];
    mock.env(on, { HOME: "/home/me" });
    on("fs.read", ($, e) =>
        text !== undefined && e.path === "/home/me/.mindfunnel/subagents.json" ?
            { value: text }
        :   { deny: "no such file" }
    );
    on("ui.log", ($, e) => (logs.push(JSON.stringify(e)), { value: undefined }));
    on("agent.list", () => ({ value: agents as never }));
    on("tool.call", () => ({ result: "started" }) as never);
    on("agent.spawn", ($, e) =>
        refused !== undefined && e.model === refused ?
            { deny: "not allowed here" }
        :   { model: e.model ?? "not chosen", agentId: "a1" }
    );
    on("turn.step", async function* ($, e) {
        efforts.push(e.effort);
        yield { kind: "text", index: 0, text: "ok" };
        return { turnId: e.turnId, index: e.index, answer: "ok", toolUses: [], stopReason: "end_turn", usage: null };
    });
    return { logs, efforts };
}
const spawn = async ($: Engine, { type = "ccsci:deep-researcher", ...rest }: Asked = {}) =>
    ((await $.agent.spawn({ prompt: "p", subagentType: type, ...rest } as never)) as { model: string }).model;
/** Sends one request. */
async function step($: Engine, model: string, agentId?: string, effort = "low"): Promise<void> {
    const stream = $.turn.step({
        turnId: "t",
        index: 0,
        messageCount: 1,
        model,
        effort,
        ...(agentId === undefined ? {} : { agentId }),
    } as never);
    while ((await stream.next()).done !== true);
}
const agent = { id: "a1", type: "ccsci:deep-researcher", kind: "local_agent" };

test("a research subagent starts on Opus; what the call asks for wins, and other types are left alone", async ($, on) => {
    answer(on, undefined);
    expect(await spawn($)).toBe("opus");
    expect(await spawn($, { model: "haiku" })).toBe("haiku");
    expect(await spawn($, { type: "general-purpose" })).toBe("not chosen");
});

test("forks, teammates and resumed runs are left alone", async ($, on) => {
    answer(on, undefined);
    for (const asked of [{ fork: true }, { isTeammate: true }, { resume: { agentId: "a1" } }] as const)
        expect(await spawn($, asked)).toBe("not chosen");
});

test("the file decides, and one that cannot be read is said once", async ($, on) => {
    const { logs } = answer(on, '{"Explore": {"model": "haiku"}, "deep-researcher": {"effort": "huge"}}');
    expect(await spawn($, { type: "Explore" })).toBe("haiku");
    expect(await spawn($)).toBe("opus");
    expect(logs.length).toBe(1);
    expect(logs[0] ?? "").toContain("deep-researcher");
});

test("its requests go out at xhigh, the main conversation's and other models' as they were", async ($, on) => {
    const { efforts } = answer(on, undefined, [agent]);
    await step($, "claude-opus-5-6", "a1");
    await step($, "claude-haiku-5-5", "a1");
    await step($, "claude-opus-5-6");
    await step($, "claude-opus-5-6", "unknown"); // no list names it
    expect(efforts).toEqual(["xhigh", "low", "low", "low"]);
});

test("an effort that the call or the definition chose stays", async ($, on) => {
    const { efforts } = answer(on, undefined, [{ ...agent, effort: "medium" }]);
    await step($, "claude-opus-5-6", "a1", "medium");
    expect(efforts).toEqual(["medium"]);
});

test("where the pinned model is refused, the subagent starts on its usual one", async ($, on) => {
    const { logs } = answer(on, '{"Explore": {"model": "haiku"}}', [], "haiku");
    expect(await spawn($, { type: "Explore" })).toBe("not chosen");
    expect(logs.length).toBe(1);
    expect(logs[0] ?? "").toContain("not allowed");
});

test("a workflow's agents get the effort, too, unless the script may have asked for one", async ($, on) => {
    const { efforts } = answer(on, undefined);
    const workflow = { runId: "wf_1", agentIndex: 1 };
    const run = async (id: string, input: object): Promise<void> => {
        await $.tool.call({ tool: "Workflow", tool_use_id: id, ...input } as never);
        await spawn($, { workflow, tool_use_id: id });
        await step($, "claude-opus-5-6", "a1");
    };
    await run("asks", { script: 'agent("x", { effort: "low" })' });
    await run("saved", { name: "a-saved-one" });
    await run("both", { name: "a-saved-one", script: 'agent("x")' });
    await run("file", { script: 'agent("x")', scriptPath: "/not/there.js" });
    await run("open", { script: 'agent("x")' });
    expect(efforts).toEqual(["low", "low", "low", "low", "xhigh"]);
});

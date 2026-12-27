import assert from "node:assert/strict";
import { test } from "node:test";
import adapter, { ownLevel, pinnedModel } from "../subagent-effort.ts";

const settings = {
    defaultThinkingLevel: "medium",
    modelThinkingLevels: { "a/big": "xhigh", "a/small": "high" },
} as const;

test("a subagent on another model gets that model's level", () => {
    const main = { model: "a/big", level: "xhigh" } as const;
    assert.equal(ownLevel(main, { model: "a/small", level: "xhigh" }, settings), "high");
    assert.equal(ownLevel(main, { model: "b/unlisted", level: "xhigh" }, settings), "medium");
    assert.equal(
        ownLevel(main, { model: "a/small", level: "low" }, settings),
        undefined,
        "its file or its caller chose a level"
    );
    assert.equal(
        ownLevel({ model: "a/big", level: "low" }, { model: "a/big", level: "low" }, settings),
        undefined,
        "the same model follows the session"
    );
    assert.equal(ownLevel(undefined, { model: "a/small", level: "xhigh" }, settings), undefined);
});

const available = [
    "a/big",
    "a/small",
    "c/claude-opus-4-8",
    "c/claude-opus-5",
    "c/claude-opus-5-6",
    "c/claude-opus-5-5",
    "d/claude-opus-6",
    "e/gpt-6.3-astra",
].map((full) => ({ provider: full.split("/")[0] as string, id: full.split("/")[1] as string }));
type Handler = (event: object, ctx: object) => unknown;
/** A session: its name is that of its agent type, as pi-subagents gives it. Setting a model sets the model's own level, as in Pi. */
function session(
    id: string,
    model: string,
    level: string,
    { name, file, nested }: { name?: string; file?: string; nested?: boolean } = {}
) {
    const on: Record<string, Handler> = {};
    const [provider, short] = (model.includes("/") ? model : `a/${model}`).split("/");
    const notes: string[] = [];
    const s = {
        level,
        model: () => `${ctx.model.provider}/${ctx.model.id}`,
        notes,
        start: () => on.session_start?.({}, ctx),
        end: () => on.session_shutdown?.({}, ctx),
    };
    const ctx = {
        model: { provider, id: short },
        modelRegistry: { getAvailable: () => available },
        ui: { notify: (text: string) => notes.push(text) },
        sessionManager: {
            getSessionId: () => id,
            getSessionName: () => name,
            getSessionFile: () => (nested ? undefined : `/sessions/${id}`), // as pi-subagents has it
        },
    };
    const setModel = async (m: typeof ctx.model) => ((ctx.model = m), (s.level = "off"), true);
    adapter(
        {
            on: (event: string, h: Handler) => (on[event] = h),
            getThinkingLevel: () => s.level,
            setThinkingLevel: (l: string) => (s.level = l),
            setModel,
        } as never,
        async () => settings,
        () => file
    );
    return s;
}
/** What a subagent ends up with under a main session on `a/big`. */
async function under(
    mainLevel: string,
    name: string,
    { model = "a/big", level = mainLevel, file }: { model?: string; level?: string; file?: string } = {}
) {
    const main = session("main", "big", mainLevel);
    await main.start();
    const sub = session("sub", model, level, { name, file });
    await sub.start();
    sub.end();
    main.end();
    return [sub.model(), sub.level];
}

test("the main session is left alone, and its present level counts", async () => {
    const main = session("main", "big", "low");
    await main.start();
    assert.equal(main.level, "low");
    main.level = "max"; // changed during the session
    const sub = session("sub", "small", "max", { name: "Explore#1" });
    await sub.start();
    assert.equal(sub.level, "high");
    sub.end();
    const next = session("next", "small", "max");
    await next.start();
    assert.equal(next.level, "high", "the end of a subagent does not end the main session");
    next.end();
    main.end();
});

test("a pinned type runs on its model at its effort, whatever the main session has", async () => {
    assert.deepEqual(await under("low", "deep-researcher#1a2b3c4d"), ["d/claude-opus-6", "xhigh"]);
    assert.deepEqual(await under("low", "Explore#1"), ["a/big", "low"], "no other type");
    assert.deepEqual(
        await under("low", "Explore#1", { file: '{"Explore": {"effort": "high"}}' }),
        ["a/big", "high"],
        "an effort alone"
    );
    assert.deepEqual(
        await under("low", "deep-researcher#1", { file: '{"deep-researcher": {}}' }),
        ["a/big", "low"],
        "switched off"
    );
    assert.deepEqual(
        await under("low", "deep-researcher#1", {
            file: '{"deep-researcher": {"model": "opus", "pi": {"model": "e/gpt-6.3-astra"}}}',
        }),
        ["e/gpt-6.3-astra", "medium"],
        "another model in Pi, at its own level"
    );
});

test("what its file or its caller chose stays", async () => {
    assert.deepEqual(
        await under("low", "deep-researcher#1", { model: "a/small" }),
        ["a/small", "high"],
        "another model, at that model's level"
    );
    assert.deepEqual(
        await under("low", "deep-researcher#1", { level: "medium" }).then(([, level]) => level),
        "medium",
        "another level"
    );
    assert.deepEqual(
        await under("low", "deep-researcher#1", { file: '{"deep-researcher": {"model": "no-such"}}' }),
        ["a/big", "low"],
        "a model that is not there changes nothing"
    );
});

test("an alias means the newest of its family, first from the main session's provider", () => {
    const pick = (name: string, provider?: string) => {
        const m = pinnedModel(name, available, provider);
        return m && `${m.provider}/${m.id}`;
    };
    assert.equal(pick("opus", "c"), "c/claude-opus-5-6");
    assert.equal(pick("opus", "a"), "d/claude-opus-6");
    assert.equal(pick("claude-opus-5-5"), "c/claude-opus-5-5");
    assert.equal(pick("c/claude-opus-5"), "c/claude-opus-5");
    assert.equal(pick("e/claude-opus-5"), undefined);
    assert.equal(pick("astra"), "e/gpt-6.3-astra");
    assert.equal(pick("opus[1m]", "c"), "c/claude-opus-5-6", "as Claude Code writes the long context");
    assert.equal(pick("claude-opus-5-5[1m]"), "c/claude-opus-5-5");
    const twice = [
        { provider: "claude-reviewer", id: "m-1" },
        { provider: "x", id: "m-1" },
        { provider: "y", id: "m-1" },
    ];
    assert.equal(pinnedModel("m-1", twice, "y")?.provider, "y", "the session's provider first");
    assert.equal(
        pinnedModel("m-1", twice, "claude-reviewer")?.provider,
        "x",
        "never the one that only judges commands"
    );
    assert.equal(pick("big.*"), undefined);
});

test("a settings file that cannot be read is said once, in the main session", async () => {
    const main = session("main", "big", "low", { file: "{" });
    await main.start();
    assert.match(main.notes.join(), /subagents\.json is not valid JSON/);
    main.end();
});

test("a nested subagent is pinned, too, and otherwise keeps what its parent handed down", async () => {
    const main = session("main", "big", "xhigh");
    await main.start();
    const outer = session("outer", "small", "xhigh", { name: "general-purpose#1" });
    await outer.start();
    assert.deepEqual([outer.model(), outer.level], ["a/small", "high"]);
    const start = async (id: string, name: string, nested: boolean) => {
        const sub = session(id, "small", "high", { name, nested });
        await sub.start();
        sub.end();
        return [sub.model(), sub.level];
    };
    assert.deepEqual(await start("n1", "deep-researcher#2", true), ["d/claude-opus-6", "xhigh"]);
    assert.deepEqual(await start("n2", "Explore#3", true), ["a/small", "high"]);
    assert.deepEqual(
        await start("n3", "deep-researcher#4", false),
        ["a/small", "high"],
        "not nested: its caller chose the model"
    );
    outer.end();
    assert.deepEqual(
        await start("n4", "deep-researcher#5", true),
        ["a/small", "high"],
        "nobody runs on that model any more"
    );
    main.end();
});

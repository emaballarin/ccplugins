import { describe, expect, test } from "claude-code/testing";
import { asksNoEffort, DEFAULTS, isModel, pinFor, readPins } from "../hooks/pins";

describe("readPins", () => {
    const pins = (text: string | undefined, harness: "claude-code" | "pi" = "claude-code") => readPins(text, harness);
    test("without a file the defaults apply: research on Opus at xhigh", () => {
        expect(pins(undefined)).toEqual({ pins: { "deep-researcher": { model: "opus", effort: "xhigh" } } });
    });
    test("an entry takes the place of the default, an empty one switches it off, others are added", () => {
        expect(pins('{"deep-researcher": {"model": "fable"}, "Explore": {"effort": "low"}}').pins).toEqual({
            "deep-researcher": { model: "fable" },
            Explore: { effort: "low" },
        });
        expect(pins('{"deep-researcher": {}}').pins).toEqual({ "deep-researcher": {} });
        expect(pins('{"Explore": {"model": "haiku"}}').pins["deep-researcher"]).toEqual(DEFAULTS["deep-researcher"]);
    });
    test("what is said for one harness counts there only", () => {
        const text = '{"a": {"model": "opus", "effort": "high", "pi": {"model": "openai-codex/gpt-6.3-astra"}}}';
        expect(pins(text).pins.a).toEqual({ model: "opus", effort: "high" });
        expect(pins(text, "pi").pins.a).toEqual({ model: "openai-codex/gpt-6.3-astra", effort: "high" });
    });
    test("what cannot be read is named, and the rest still counts", () => {
        for (const text of ["{", "[]", "3", "null", ""]) {
            expect(pins(text).pins).toEqual(DEFAULTS);
            expect(pins(text).problem ?? "").toContain("defaults apply");
        }
        const { pins: read, problem } = pins(
            '{"a": {"effort": "huge"}, "b": {"model": 3}, "c": "opus", "d": {"claude-code": 1}, "e": {"model": "haiku"}}'
        );
        expect(read).toEqual({ ...DEFAULTS, e: { model: "haiku" } });
        for (const name of ['"a"', '"b"', '"c"', '"d"']) expect(problem ?? "").toContain(name);
        const slip = pins('{"deep-researcher": {"modle": "opus"}}');
        expect(slip.pins).toEqual(DEFAULTS);
        expect(slip.problem ?? "").toContain("modle");
    });
    test("in Pi, where types carry no plugin's name, a key with one means the type", () => {
        const text = '{"ccsci:deep-researcher": {"model": "haiku"}}';
        expect(pinFor(pins(text, "pi").pins, "deep-researcher")).toEqual({ model: "haiku" });
        expect(pinFor(pins(text).pins, "deep-researcher")).toEqual(DEFAULTS["deep-researcher"]);
        const both = '{"x:Explore": {"effort": "low"}, "Explore": {"effort": "high"}}';
        expect(pinFor(pins(both, "pi").pins, "Explore")).toEqual({ effort: "high" });
    });
    test("a model that only Pi has is not taken for Claude Code", () => {
        const text =
            '{"a": {"model": "openai-codex/gpt-6.3-astra"}, "b": {"model": "opus[1m]"}, "c": {"model": "us.anthropic.claude-opus-5-6"}}';
        expect(Object.keys(pins(text).pins)).toEqual(["deep-researcher", "b", "c"]);
        expect(pins(text).problem ?? "").toContain("goes under");
        expect(pins(text, "pi").pins.a).toEqual({ model: "openai-codex/gpt-6.3-astra" });
    });
});

test("a full name comes before the bare one, and the bare one means it from any plugin", () => {
    const pins = { "deep-researcher": { model: "opus" }, "x:deep-researcher": { model: "haiku" } };
    expect(pinFor(pins, "ccsci:deep-researcher")).toEqual({ model: "opus" });
    expect(pinFor(pins, "x:deep-researcher")).toEqual({ model: "haiku" });
    expect(pinFor(pins, "deep-researcher")).toEqual({ model: "opus" });
    for (const type of ["researcher", "Explore", "toString", "__proto__"]) expect(pinFor(pins, type)).toBeUndefined();
});

test("a model is known by its id or its family", () => {
    for (const [id, pinned] of [
        ["claude-opus-5-6", "opus"],
        ["claude-opus-5-6", "claude-opus-5-6"],
        ["claude-bridge/claude-opus-5-6", "opus"],
        ["gpt-6.3-astra", "openai-codex/gpt-6.3-astra"],
        ["claude-opus-5-6[1m]", "opus[1m]"],
        ["c/claude-opus-5-6", "c/claude-opus-5-6[1m]"],
        ["openrouter/anthropic/claude-opus-5-6", "anthropic/claude-opus-5-6"],
        ["claude-haiku-5-5-20261001", "claude-haiku-5-5"],
    ] as const)
        expect(isModel(id, pinned)).toBe(true);
    for (const [id, pinned] of [
        ["claude-haiku-5-5", "opus"],
        ["claude-opus-5-5", "claude-opus-5-6"],
        ["claude-opus-5-6", "5-6"],
        ["claude-opus-5-6", "claude-opus-5"],
        ["preview/model-1", "prod/model-1"],
    ] as const)
        expect(isModel(id, pinned)).toBe(false);
});

test("a workflow leaves the effort open only if nothing in it names one", () => {
    expect(asksNoEffort('return agent("x", { agentType: "deep-researcher" })', undefined)).toBe(true);
    expect(asksNoEffort("return agent(args.p, { model: args.m })", { p: "x", m: "opus" })).toBe(true);
    expect(asksNoEffort('return agent("x", { effort: "low" })', undefined)).toBe(false);
    expect(asksNoEffort("return agent(args.p, args.o)", { p: "x", o: { effort: "low" } })).toBe(false);
    for (const other of ['workflow("x")', 'pipeline(["x"], workflow)', "names.map(workflow)", 'workflow?.("x")'])
        expect(asksNoEffort(`return ${other}`, undefined)).toBe(false);
});

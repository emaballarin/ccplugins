/** Which model and effort a type of subagent runs at. Shared with Pi (`pi/subagent-effort.ts`), so nothing here needs Claude Code. */

const EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;
export type Effort = (typeof EFFORTS)[number];
export type Pin = { model?: string; effort?: Effort };
export type Pins = Readonly<Record<string, Pin>>;
export type Harness = "claude-code" | "pi";

/** Below the home folder. */
export const FILE = ".mindfunnel/subagents.json";

/**
 * Opus writes the better research reports and resists instructions planted in web pages better (figures:
 * plugins/ccscience/agents/deep-researcher.md). A fixed level, since one taken over from the session would sink with it.
 */
export const DEFAULTS: Pins = { "deep-researcher": { model: "opus", effort: "xhigh" } };

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** One entry of the file, with what it says for this harness on top; a string says what is wrong with it. */
function toPin(value: unknown, harness: Harness): Pin | string {
    if (!isObject(value)) return "is no object";
    const own = value[harness] ?? {};
    if (!isObject(own)) return `has a "${harness}" that is no object`;
    const { model, effort, "claude-code": _, pi: __, ...unknown } = { ...value, ...own };
    if (Object.keys(unknown).length > 0) return `has an unknown "${Object.keys(unknown).join('", "')}"`;
    if (model !== undefined && (typeof model !== "string" || model === "")) return "has a model that is no name";
    // Claude Code starts a subagent on any name, and the subagent then fails.
    if (
        harness === "claude-code" &&
        typeof model === "string" &&
        !/^(?:opus|sonnet|haiku|fable)(?:\[1m\])?$|claude/i.test(model)
    )
        return `has a model that Claude Code does not have (${model}); one for Pi goes under "pi"`;
    if (effort !== undefined && !EFFORTS.includes(effort as Effort))
        return `has an effort other than ${EFFORTS.join(", ")}`;
    return { ...(model === undefined ? {} : { model }), ...(effort === undefined ? {} : { effort: effort as Effort }) };
}

/** The defaults with the file's entries in their place. An entry that cannot be read is left out and named in `problem`. */
export function readPins(text: string | undefined, harness: Harness): { pins: Pins; problem?: string } {
    if (text === undefined) return { pins: DEFAULTS };
    let parsed: unknown;
    try {
        parsed = JSON.parse(text);
    } catch (error) {
        return { pins: DEFAULTS, problem: `~/${FILE} is not valid JSON, so the defaults apply: ${String(error)}` };
    }
    if (!isObject(parsed)) return { pins: DEFAULTS, problem: `~/${FILE} holds no object, so the defaults apply` };
    // In Pi a type carries no plugin's name, so `plugin:name` means `name` there, unless that has an entry of its own.
    const keyOf = (type: string): string => {
        const name = type.slice(type.lastIndexOf(":") + 1);
        return harness === "pi" && !Object.hasOwn(parsed, name) ? name : type;
    };
    const read = Object.entries(parsed).map(([type, value]) => [keyOf(type), toPin(value, harness), type] as const);
    const wrong = read.filter(([, pin]) => typeof pin === "string").map(([, why, type]) => `"${type}" ${String(why)}`);
    const pins = {
        ...DEFAULTS,
        ...Object.fromEntries(read.flatMap(([key, pin]) => (typeof pin === "string" ? [] : [[key, pin]]))),
    };
    return wrong.length === 0 ? { pins } : { pins, problem: `~/${FILE}: ${wrong.join("; ")}` };
}

/** The pin for `plugin:name`, else for `name` from any plugin. */
export function pinFor(pins: Pins, type: string): Pin | undefined {
    const name = type.slice(type.lastIndexOf(":") + 1);
    return [type, name].flatMap((key) => (Object.hasOwn(pins, key) ? [pins[key]] : []))[0];
}

/** Whether `id` (`claude-opus-5-6`) is the pinned model: that id, dated or not, or a version of the family that an alias names. */
export function isModel(id: string, pinned: string): boolean {
    const plain = (m: string): string =>
        m
            .slice(m.lastIndexOf("/") + 1)
            .toLowerCase()
            .replace(/\[1m\]$/, "")
            .replace(/-\d{8}$/, "");
    // Both name a provider: `openrouter/anthropic/x` is `anthropic/x`, `preview/x` is not `prod/x`.
    if (id.includes("/") && pinned.includes("/")) {
        const [full, asked] = [id, pinned].map((m) => m.toLowerCase().replace(/\[1m\]$/, "")) as [string, string];
        return full === asked || full.endsWith(`/${asked}`);
    }
    const [model, wanted] = [plain(id), plain(pinned)];
    return model === wanted || model.split("-").includes(wanted);
}

/** Whether a workflow leaves the effort of its agents open: neither script nor arguments name one, or another workflow. */
export function asksNoEffort(script: string, args: unknown): boolean {
    return !/effort|\bworkflow\b/i.test(`${script}\n${JSON.stringify(args) ?? ""}`);
}

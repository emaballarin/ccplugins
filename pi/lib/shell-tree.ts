/**
 * What a shell command starts, read with the permission system's own parser: each program with its arguments and folder, also
 * behind others (`env X=1 nice make`, `uv run x.py`, `bash -c "…"`, `find -exec`). For facts about a command, never to
 * approve one.
 */
import { createRequire } from "node:module";
import { homedir } from "node:os";
import { basename, join, resolve } from "node:path";
import { agentFolder } from "./gate.ts";

interface Node {
    readonly type: string;
    readonly text: string;
    readonly childCount: number;
    readonly isNamed: boolean;
    readonly hasError: boolean;
    readonly startIndex: number;
    readonly endIndex: number;
    child(index: number): Node | null;
}
export interface Parser {
    parse(text: string): { rootNode: Node; delete(): void } | null;
}

let loaded: Promise<Parser> | undefined;
/** The parser of the permission system, whose package lies in Pi's folder. */
export const shellParser = (agent?: string): Promise<Parser> =>
    (loaded ??= (async () => {
        const folder = agent ?? (await agentFolder());
        const find = createRequire(join(folder, "npm/node_modules/@gotgenes/pi-permission-system/package.json"));
        const tree = (await import(find.resolve("web-tree-sitter"))) as {
            Parser: { new (): Parser & { setLanguage(l: unknown): void }; init(options: object): Promise<void> };
            Language: { load(path: string): Promise<unknown> };
        };
        await tree.Parser.init({ locateFile: () => find.resolve("web-tree-sitter/web-tree-sitter.wasm") });
        const parser = new tree.Parser();
        parser.setLanguage(await tree.Language.load(find.resolve("tree-sitter-bash/tree-sitter-bash.wasm")));
        return parser;
    })().catch((e: unknown) => {
        loaded = undefined;
        throw e;
    }));

export interface Word {
    /** Without quotes, and with `~`, `$HOME`, `$PWD` and the variables that the command itself sets put in. */
    text: string;
    /** False where a variable or a substitution decides what it is. */
    known: boolean;
    /** Holds a pattern that the shell expands. */
    pattern: boolean;
    /** Comes straight from a download: `"$(curl …)"`, `<(curl …)`. */
    fetched?: boolean;
    /** The text as a shell of its own would get it, where a part of it is not known. */
    handed?: string;
    /** Whether it is, or holds, a name from a list that was read: `xargs rm`, `while read x; do rm "$x.pt"`. */
    listed?: "all" | "part";
}
export interface Run {
    /** The program's name, and as it was written. */
    name: string;
    path: string;
    args: Word[];
    /** Where it runs; undefined after a `cd` to a place that cannot be told. */
    folder: string | undefined;
    /** What a here-document gives it to read (`literal`: as it stands, without variables), and the file that `<` does. */
    input?: string;
    literal?: boolean;
    reads?: Word;
    /** Files that it is made to write anew: `> x`. */
    writes: Word[];
    background: boolean;
    /** The program whose output it reads, if that can be told. */
    source?: Run;
    /** Whether its code comes straight from a download: `bash -c "$(curl …)"`, `source <(curl …)`, `curl … | sh`. */
    fed: boolean;
}
export interface Reading {
    runs: Run[];
    /** False if the parser met something that it could not make out, or if there was too much. */
    whole: boolean;
}

interface Wrapper {
    /** Options that take the next word. */
    values?: RegExp;
    /** How many words come before the command. */
    words?: number;
    /** A word that has to come first: `uv run`. */
    after?: string;
    /** It starts a script by its name alone, as Python does. */
    python?: boolean;
    /** A `cd` behind it moves the shell itself. */
    same?: boolean;
    /** It is worth noting by itself. */
    self?: boolean;
}
/** Programs that start the command after them. */
const WRAPPERS: Record<string, Wrapper> = {
    env: { values: /^-[uS]$|^--unset$/ },
    nohup: {},
    time: { values: /^-[fo]$/, same: true },
    timeout: { values: /^-[sk]$|^--(?:signal|kill-after)$/, words: 1 },
    nice: { values: /^-n$/ },
    ionice: { values: /^-[cn]$/ },
    chrt: { words: 1 },
    taskset: { words: 1 },
    flock: { values: /^-[wE]$/, words: 1 },
    stdbuf: { values: /^-[ioe]$/ },
    setsid: {},
    command: { same: true },
    builtin: { same: true },
    exec: { values: /^-a$/ },
    sudo: { values: /^-[ugpCDhRrtTU]$/, self: true },
    doas: { values: /^-[uC]$/, self: true },
    direnv: { after: "exec", words: 1 },
    xargs: { values: /^-[adEILnPs]$|^--(?:arg-file|delimiter|max-args|max-procs|max-lines|max-chars)$/ },
    parallel: { values: /^-[jaIn]$|^--jobs$/ },
    watch: { values: /^-n$/ },
    entr: {},
    uv: {
        after: "run",
        values: /^(?:-p|--(?:with|with-requirements|with-editable|python|extra|group|package|project|directory|env-file|index|index-url))$/,
        python: true,
    },
    pixi: { after: "run", values: /^(?:-e|--(?:environment|manifest-path))$/ },
    poetry: { after: "run" },
    pdm: { after: "run" },
    conda: { after: "run", values: /^(?:-n|-p|--(?:name|prefix|cwd))$/ },
    mamba: { after: "run", values: /^(?:-n|-p|--(?:name|prefix|cwd))$/ },
    accelerate: {
        after: "launch",
        values: /^--(?!(?:cpu|multi_gpu|tpu|use_deepspeed|use_fsdp|quiet|debug|module|no_python)$)[^=]+$/,
        python: true,
    },
    torchrun: { values: /^--?(?!(?:standalone|module|no.python)$)[^=]+$/, python: true },
    deepspeed: { values: /^--[^=]+$/, python: true },
};
const SHELL = /^(?:ba|z|da|fi|k)?sh$/;
const TAKES_CODE = /^(?:(?:ba|z|da|fi|k)?sh|source|\.|eval|i?python[\d.]*|pypy3?|node|perl|ruby)$/;
const ELSEWHERE = /^(?:ssh|mosh|kubectl|srun|sbatch)$/;
const DOWNLOADS = /^(?:curl|wget)$/;
/** Words read, shells within shells, milliseconds in all, and the length of a variable's value. */
const MOST = 4000;
const DEEPEST = 4;
const PATIENCE_MS = 400;
const LONGEST_VALUE = 4096;

const children = (node: Node): Node[] => {
    const all: Node[] = [];
    for (let i = 0; i < node.childCount; i++) {
        const child = node.child(i);
        if (child) all.push(child);
    }
    return all;
};
/** `$0` to `$9`, and all of them. */
const POSITIONS = [..."0123456789", "@"];
/** Give a text or a function its words: `sh -c 'rm "$1"' _ old`. */
function place({ vars, listed }: State, words: readonly Word[]): void {
    for (const name of POSITIONS) {
        vars.delete(name);
        listed.delete(name);
    }
    words.slice(0, 10).forEach((word, i) => {
        if (word.known && !word.pattern && !/\s/.test(word.text)) vars.set(String(i), word.text);
        if (word.listed === "all") listed.add(String(i)).add("@");
    });
}
/** The names that a node sets or changes by itself, apart from plain assignments: `read x`, `unset x`, `((x++))`. */
function changes(node: Node): string[] {
    const names = (text: string): string[] => text.match(/\b[A-Za-z_]\w*/g) ?? [];
    const parts = children(node);
    const direct = (): string[] => parts.filter((c) => c.type === "variable_name").map((c) => c.text);
    switch (node.type) {
        case "command": {
            const words = parts.filter((c) => c.isNamed && c.type !== "variable_assignment").map((c) => c.text);
            if (/^(?:read|mapfile|readarray|let|getopts|unset)$/.test(words[0] ?? ""))
                return names(words.slice(1).join(" "));
            if (/^(?:shift|set)$/.test(words[0] ?? "")) return POSITIONS;
            return words[0] === "printf" && words[1] === "-v" ? names(words[2] ?? "") : [];
        }
        case "unset_command":
        case "for_statement":
            return direct();
        case "c_style_for_statement":
            return names(
                parts
                    .filter((c) => c.type !== "do_group")
                    .map((c) => c.text)
                    .join(" ")
            );
        case "declaration_command":
            return /^(?:export|readonly)\b/.test(node.text) ? [] : direct();
        case "compound_statement":
        case "arithmetic_expansion":
            return /^\$?\(\(/.test(node.text) ? names(node.text) : [];
        default:
            return [];
    }
}
/** Whether a part only finds something out, so that what follows it after `&&` may well not happen. */
function tests(node: Node): boolean {
    const parts = children(node).filter((c) => c.isNamed);
    if (/^(?:test_command|negated_command)$/.test(node.type)) return true;
    if (node.type === "pipeline") return tests(parts.at(-1) ?? node);
    if (node.type === "redirected_statement") return parts[0] !== undefined && tests(parts[0]);
    if (node.type === "compound_statement") return node.text.startsWith("((");
    const name = /^(?:\[|test|[ef]?grep|rg|diff|cmp|command|type|which|hash|pgrep|false|mountpoint)$/;
    return node.type === "command" && name.test(parts.find((c) => c.type === "command_name")?.text ?? "");
}
const count = (node: Node, type: string): number =>
    (node.type === type ? 1 : 0) + children(node).reduce((sum, c) => sum + count(c, type), 0);

/** A command with its here-documents replaced by their numbers; undefined if one has no end. */
function withoutBodies(text: string): { text: string; bodies: string[] } | undefined {
    const lines = text.split("\n");
    const kept: string[] = [];
    const bodies: string[] = [];
    for (let i = 0; i < lines.length; i++) {
        const line = lines[i] as string;
        kept.push(line);
        for (const [, tabs, quote, name = ""] of line.matchAll(/(?<!<)<<(-?)\s*(\\|["']?)(\w+)/g)) {
            const from = i + 1;
            const end = lines.findIndex((l, j) => j >= from && (tabs ? l.replace(/^\t+/, "") : l) === name);
            if (end < 0) return undefined;
            const body = lines.slice(from, end).map((l) => `${l}\n`);
            kept.push(String(bodies.length), name);
            bodies.push(quote ? body.join("") : body.join("").replace(/\\([$`\\])/g, "$1"));
            i = end;
        }
    }
    return bodies.length > 0 ? { text: kept.join("\n"), bodies } : undefined;
}

interface State {
    folder: string | undefined;
    /** What the command's own assignments say; a name that is not here is not known. */
    vars: Map<string, string>;
    /** Those that the programs it starts see, too; of functions as well. */
    exported: Set<string>;
    /** Variables that `read` has filled. */
    listed: Set<string>;
    functions: Map<string, Own>;
}
/** A function that the command defines: its body, with the here-documents of the text it stands in. */
interface Own {
    name: string;
    body: Node;
    bodies: string[] | undefined;
    called: boolean;
}
const copy = (state: State): State => ({
    folder: state.folder,
    vars: new Map(state.vars),
    exported: new Set(state.exported),
    listed: new Set(state.listed),
    functions: new Map(state.functions),
});
/** The state in which a shell of its own begins. */
const child = ({ folder, vars, exported, functions }: State): State => ({
    folder,
    vars: new Map([...vars].filter(([name]) => exported.has(name))),
    exported: new Set(exported),
    listed: new Set(),
    functions: new Map([...functions].filter(([name]) => exported.has(name))),
});
type Around = Pick<Run, "background">;
type Rest = Omit<Run, "name" | "path" | "args" | "folder" | "fed">;
type Given = Pick<Run, "writes" | "input" | "literal" | "reads">;
/** `HOME` is kept: hardly anything sets it, and much hangs on it. */
function forgetAll({ vars }: State): void {
    const home = vars.get("HOME");
    vars.clear();
    if (home !== undefined) vars.set("HOME", home);
}
/** These stand for what a shell put in before it handed a text on, and for a name from a list. */
const HIDDEN = "$__not_known";
export const LISTED = "$__listed";
const listed: Word = { text: "", known: false, pattern: false, handed: LISTED, listed: "all" };
const PART = /\{(?:|\.|\/\/?|\/\.)\}/;
/** The words of a command that a program starts for each name of a list, which stands where `mark` does, or at the end. */
const withListed = (words: readonly Word[], mark: string | undefined): Word[] =>
    mark === undefined ?
        [...words, listed]
    :   words.map((w) =>
            !w.text.includes(mark) ? w
            : w.text === mark ? listed
            : { ...w, known: false, handed: (w.handed ?? w.text).replaceAll(mark, LISTED), listed: "part" }
        );
const plain = (text: string, known = true, pattern = false): Word => ({ text, known, pattern });
const unknown = (node: Node): Word => ({ ...plain(node.text, false), handed: HIDDEN });
const downloads = (runs: readonly Run[]): boolean => runs.some((r) => DOWNLOADS.test(r.name));
/** A folder or file that `mktemp` has just made: whatever its name, nothing old is in it. */
export const FRESH = "/$(mktemp)-";
/** Where a path leads from a folder; undefined if that cannot be told, as above a folder whose name is not known. */
export function follow(folder: string | undefined, path: string): string | undefined {
    const from = path.startsWith("/") ? path : folder;
    if (from === undefined) return undefined;
    const to = resolve(folder ?? "/", path);
    return from.startsWith(FRESH) && !to.startsWith(FRESH) ? undefined : to;
}
export const INTERPRETER = /^(?:i?python[\d.]*|pypy3?|node|bun|deno|perl|ruby|julia|Rscript|php)$/;
export const READS_SCRIPT = /^(?:(?:ba|z|da|fi|k)?sh|source|\.)$/;
/**
 * Where a shell or an interpreter gets the code that it runs: a word of its own that is the code (`-c`), names a module or
 * a file, or what it reads. What follows is data.
 */
export function codeOfWords(
    name: string,
    args: readonly Word[]
): { by: "text" | "module" | "file" | "input"; word?: Word } {
    const shell = SHELL.test(name);
    const python = /py/.test(name);
    const text =
        shell ? /^-[a-zA-Z]*c[a-zA-Z]*$/
        : python ? /^-[a-zA-Z]*c$/
        : /^(?:-\w*[ec]|-p|--(?:eval|print))$/;
    const takesNext =
        shell ?
            /^[-+][a-zA-Z]*[oO]$|^--(?:rcfile|init-file)$/
        :   /^(?:-[WXr]|--(?:require|import|loader|env-file|conditions|test-name-pattern|test-reporter))$/;
    const from = /^(?:deno|bun)$/.test(name) && args[0]?.text === "run" ? 1 : 0;
    for (let i = from; i < args.length; i++) {
        const word = args[i] as Word;
        const next = args[i + 1];
        if (shell && word.text === "-") continue; // the same as `--`
        if (!/^[-+]./.test(word.text)) return word.text === "-" ? { by: "input" } : { by: "file", word };
        if (text.test(word.text)) return next ? { by: "text", word: next } : { by: "text" };
        if (python && word.text === "-m") return next ? { by: "module", word: next } : { by: "module" };
        if (shell && /^-[a-zA-Z]*s[a-zA-Z]*$/.test(word.text)) return { by: "input" };
        if (takesNext.test(word.text)) i++;
    }
    return { by: "input" };
}

export async function runsOf(command: string, cwd: string, wrappers: readonly string[] = []): Promise<Reading> {
    const parser = await shellParser();
    const runs: Run[] = [];
    /** The here-documents that were taken out of the text being read. */
    let bodies: string[] | undefined;
    const given = (body: string): string => bodies?.[Number(/^\d+/.exec(body)?.[0])] ?? body;
    let left = MOST;
    let whole = true;
    const end = performance.now() + PATIENCE_MS;
    const late = (): boolean => performance.now() > end;
    /** The functions of the text being read. */
    let defined: Own[] = [];
    const inCall = new Set<Node>();
    let fresh = 0;
    /** Every name that a part may set, wherever in it, except in shells of their own. */
    const setBy = (node: Node, state: State, seen: readonly Node[] = []): string[] => {
        if (late()) return ["*"];
        if (/^(?:subshell|\w+_substitution|function_definition)$/.test(node.type)) return [];
        const parts = children(node);
        const own = node.type === "variable_assignment" ? [/^\w+/.exec(node.text)?.[0] ?? ""] : changes(node);
        const command = node.type === "command";
        // Whether a shell of its own sees it is a change as well.
        if (/^export\b/.test(node.text) && node.type === "declaration_command")
            own.push(...parts.filter((c) => c.type === "variable_name").map((c) => c.text));
        // What such code sets is not looked for: it may be any name.
        if (command && /^(?:\S+=\S*\s+)*(?:(?:command|builtin|time)\s+)*(?:eval|source|\.)\s/.test(node.text))
            return ["*"];
        const called =
            command ? state.functions.get(parts.find((c) => c.type === "command_name")?.text ?? "")?.body : undefined;
        const inside = parts.filter((c) => !command || c.type !== "variable_assignment");
        const all = called && !seen.includes(called) ? [...inside, called] : inside;
        return [...own, ...all.flatMap((c) => setBy(c, state, called ? [...seen, called] : seen))];
    };

    const wordOf = (node: Node, state: State): Word => {
        switch (node.type) {
            case "command_name": {
                const [inner] = children(node);
                return inner ? wordOf(inner, state) : plain(node.text);
            }
            case "raw_string":
                return plain(node.text.slice(1, -1));
            case "string_content":
                return plain(node.text.replace(/\\(["\\$`\n])/g, "$1"));
            case "word":
            case "number": {
                const text = node.text.replace(/\\([\s\S])/g, "$1");
                const braces = /\{[^{}]*(?:,|\.\.)[^{}]*\}/.test(node.text);
                const other = /^~[^/]/.test(text);
                const home = state.vars.get("HOME");
                const own = /^~(?=\/|$)/.test(text);
                const known = !braces && !other && !(own && home === undefined);
                return plain(own && home ? home + text.slice(1) : text, known, /(?<!\\)[*?[]/.test(node.text));
            }
            case "simple_expansion":
            case "expansion": {
                const name = /^\$\{?(\w+|[@*])\}?$/.exec(node.text)?.[1]?.replace("*", "@") ?? "";
                if (name === "PWD" && state.folder) return plain(state.folder);
                const value = state.vars.get(name);
                if (value !== undefined) return plain(value);
                if (node.text === LISTED) return { ...listed, text: LISTED };
                return state.listed.has(name) ? { ...listed, text: node.text } : unknown(node);
            }
            case "string":
            case "concatenation": {
                const parts = children(node)
                    .filter((c) => c.type !== '"')
                    .map((c) => wordOf(c, state));
                const braces = node.type === "concatenation" && /\{[^{}]*(?:,|\.\.)[^{}]*\}/.test(node.text);
                const known = !braces && parts.every((p) => p.known);
                const text = parts.map((p) => p.text).join("");
                const word = plain(
                    text,
                    known,
                    parts.some((p) => p.pattern)
                );
                if (known) return word;
                const handed = parts.map((p) => p.handed ?? p.text).join("");
                const by =
                    parts.length === 1 ? parts[0]?.listed
                    : parts.some((p) => p.listed) ? "part"
                    : undefined;
                return { ...word, handed, ...(by ? { listed: by } : {}) };
            }
            case "command_substitution":
                if (/^\$\(\s*mktemp\b[^;|&()`]*\)$/.test(node.text)) return plain(`${FRESH}${++fresh}`);
                return unknown(node);
            default:
                return unknown(node);
        }
    };

    const assign = (node: Node, state: State): void => {
        const name = /^\w+/.exec(node.text)?.[0] ?? "";
        const value = children(node).findLast((c) => c.isNamed && c.type !== "variable_name");
        const word = value ? wordOf(value, state) : plain("");
        // Unquoted, blanks and patterns in it would make it several words.
        const simple =
            word.text.length <= LONGEST_VALUE &&
            word.known &&
            !word.pattern &&
            !/\s/.test(word.text) &&
            !/^\w+(?:\[|\+=)/.test(node.text);
        state.listed.delete(name);
        if (simple) state.vars.set(name, word.text);
        else state.vars.delete(name);
    };

    /** Note what a list of words starts, and look into what that hands on. */
    const note = (words: readonly Word[], state: State, rest: Rest, depth: number): void => {
        left -= words.length;
        if (left < 0) whole = false;
        const [first, ...args] = words;
        if (!first || left < 0) return;
        const { folder } = state;
        if (!first.known) {
            // A whole command that came from elsewhere, as in `bash -c "$X"`
            if (first.text === HIDDEN || first.listed) whole = false;
            return;
        }
        const name = basename(first.text);
        const code = codeOfWords(name, args);
        const fed = TAKES_CODE.test(name) && (name === "eval" ? args : [code.word]).some((a) => a?.fetched);
        const self = (): void => void runs.push({ name, path: first.text, args, folder, ...rest, fed });

        const own = state.functions.get(first.text);
        if (own) {
            own.called = true;
            if (inCall.has(own.body)) return;
            const local = children(own.body).filter((c) => /^(?:local|declare|typeset)\b/.test(c.text));
            const before = local.flatMap((c) => setBy(c, state)).map((n) => [n, state.vars.get(n)] as const);
            const outer = bodies;
            bodies = own.bodies;
            const given = copy(state);
            place(state, [first, ...args]);
            inCall.add(own.body);
            walk(own.body, state, { background: rest.background }, depth);
            inCall.delete(own.body);
            bodies = outer;
            for (const n of POSITIONS) {
                const value = given.vars.get(n);
                if (value === undefined) state.vars.delete(n);
                else state.vars.set(n, value);
                if (given.listed.has(n)) state.listed.add(n);
                else state.listed.delete(n);
            }
            for (const [n, value] of before) value === undefined ? state.vars.delete(n) : state.vars.set(n, value);
            return;
        }

        if (name === "cd" || name === "pushd") {
            const to = args.find((w) => !w.text.startsWith("-"));
            if (args.length === 0 && name === "cd") state.folder = state.vars.get("HOME");
            else if (!to?.known || to.pattern) state.folder = undefined;
            else state.folder = follow(folder, to.text);
            return;
        }
        if (name === "popd") {
            state.folder = undefined;
            return;
        }
        // What a file sets, nobody knows; that of a Python environment only prepares the programs.
        if (/^(?:source|\.)$/.test(name) && !/\/activate(?:\.\w+)?$/.test(args[0]?.text ?? "")) forgetAll(state);
        if (ELSEWHERE.test(name)) return;
        if (/^(?:docker|podman)$/.test(name) && args.some((a) => a.text === "exec")) return;

        const known = Object.hasOwn(WRAPPERS, name) ? WRAPPERS[name] : undefined;
        const wrapper = known ?? (wrappers.includes(name) ? {} : undefined);
        if (name === "command" && /^-\w*[vV]/.test(args[0]?.text ?? "")) return self(); // it only asks where a program is
        if (wrapper && (!wrapper.after || args.some((a) => a.text === wrapper.after))) {
            if (wrapper.after || wrapper.self) self(); // `uv run --with x` says something by itself
            const at = wrapper.after ? args.findIndex((a) => a.text === wrapper.after) + 1 : 0;
            const inner = wrapper.same ? state : copy(state);
            let before = wrapper.words ?? 0;
            const lists = /^(?:xargs|parallel)$/.test(name);
            /** What a name of the list takes the place of. */
            let mark = name === "parallel" && args.some((a) => PART.test(a.text)) ? "{}" : undefined;
            for (let i = at; i < args.length; i++) {
                const { text } = args[i] as Word;
                const next = args[i + 1];
                const hand = (from: number): void => {
                    const own = args.slice(from);
                    if (own.length === 0) return;
                    const python = wrapper.python && /\.pyw?$/.test(own[0]?.text ?? "");
                    // `parallel` also knows parts of a name: `{.}` without its ending, `{/}` without its folder.
                    const parts = (w: Word): Word =>
                        name !== "parallel" || w.text === "{}" ? w : { ...w, text: w.text.replace(PART, "{}x") };
                    const all = lists ? withListed(own.map(parts), mark) : own;
                    note([...(python ? [plain("python")] : []), ...all], inner, rest, depth);
                };
                if (name === "xargs" && /^(?:-I|-i|--replace)/.test(text))
                    mark = /^(?:-I|-i|--replace=)(.+)$/.exec(text)?.[1] ?? (text === "-I" ? next?.text : "{}");
                if (text === "--") return hand(i + 1);
                if (wrapper.python && text === "-")
                    return note([plain("python"), ...args.slice(i)], inner, rest, depth);
                if (name === "flock" && text === "-c")
                    return next?.known ? read(next.text, child(inner), depth + 1) : undefined;
                if (/^(?:env|conda|mamba|uv)$/.test(name) && /^(?:-C|--(?:chdir|cwd|directory))$/.test(text)) {
                    inner.folder = next?.known ? follow(inner.folder, next.text) : undefined;
                    i++;
                } else if (wrapper.python && text === "-m")
                    return note([plain("python"), ...args.slice(i)], inner, rest, depth);
                else if (wrapper.values?.test(text)) i++;
                else if (name === "env" && /^\w+=/.test(text)) {
                    const [variable = "", ...value] = text.split("=");
                    inner.exported.add(variable);
                    if (args[i]?.known) inner.vars.set(variable, value.join("="));
                    else inner.vars.delete(variable);
                } else if (text.startsWith("-")) continue;
                else if (before > 0) before--;
                else if (/^(?:watch|parallel|entr)$/.test(name) && /\s/.test(text) && !next)
                    return read(mark ? text.replaceAll(mark, LISTED) : text, child(inner), depth + 1);
                // Of a program of the user's own, nobody knows which options take a value.
                else if (!known && args[i - 1]?.text.startsWith("-") && !text.includes("/") && next) continue;
                else return hand(i);
            }
            return;
        }
        if (name === "eval") {
            if (args.every((a) => a.known)) return read(args.map((a) => a.text).join(" "), state, depth + 1);
            forgetAll(state);
            // `eval "$(settings)"` shows what it runs, `eval "$X"` does not.
            if (!args.some((a) => a.known || /[$`]\(|`/.test(a.text))) whole = false;
            return self();
        }
        if (SHELL.test(name)) {
            const options = code.word ? args.slice(0, args.indexOf(code.word)) : args;
            if (options.some((a) => /^-[a-z]*n[a-z]*$/.test(a.text))) return; // it only checks the syntax
            if (code.by === "text") {
                if (!code.word?.known) self();
                if (!code.word) return;
                const own = child(state);
                place(own, args.slice(args.indexOf(code.word) + 1));
                read(code.word.handed ?? code.word.text, own, depth + 1);
                return;
            }
            if (code.by === "input" && rest.input !== undefined)
                return read(rest.input, rest.literal ? child(state) : copy(state), depth + 1);
        }
        if (/^fd(?:find)?$/.test(name)) {
            const at = args.findIndex((a) => /^(?:-x|-X|--exec(?:-batch)?)$/.test(a.text));
            const given = args.slice(at + 1);
            const mark = given.some((a) => a.text.includes("{}")) ? "{}" : undefined;
            if (at >= 0) note(withListed(given, mark), copy(state), { ...rest, writes: [] }, depth);
        }
        if (name === "find")
            args.forEach((a, i) => {
                if (!/^-(?:exec|execdir|ok|okdir)$/.test(a.text)) return;
                const end = args.findIndex((b, j) => j > i && /^(?:;|\+)$/.test(b.text));
                const given = args.slice(i + 1, end < 0 ? undefined : end);
                const filled = given.map((w) => (w.text.includes("{}") ? { ...w, known: false } : w));
                note(filled, copy(state), { ...rest, writes: [] }, depth);
            });
        self();
    };

    const walk = (node: Node, state: State, around: Around, depth: number): void => {
        if (left <= 0 || late()) {
            whole = false;
            return;
        }
        const parts = children(node);
        const named = parts.filter((c) => c.isNamed);
        const forget = (names: readonly string[]): void => {
            if (names.includes("*")) forgetAll(state);
            else for (const name of names) state.vars.delete(name);
        };
        /** Ways of which one is taken, or none: afterwards, nothing that one of them changes is known. */
        const either = (ways: readonly (readonly Node[])[]): void => {
            const ends = ways.map((way) => {
                const own = copy(state);
                for (const part of way) walk(part, own, around, depth);
                return own.folder;
            });
            forget(setBy(node, state));
            if (ends.some((folder) => folder !== state.folder)) state.folder = undefined;
        };
        switch (node.type) {
            case "command": {
                const words = named.filter((c) => !/^(?:variable_assignment|\w+_redirect)$/.test(c.type));
                // Substitutions run first, wherever they stand.
                const fetched = new Set<Node>();
                for (const part of parts) {
                    const before = runs.length;
                    if (part.type !== "word") walk(part, copy(state), around, depth);
                    if (downloads(runs.slice(before))) fetched.add(part);
                }
                // `X=1 program` sets it for the program alone.
                const set = named.filter((c) => c.type === "variable_assignment");
                const [last, program] = [set.at(-1), words[0]];
                // The parser takes `A=1 B=2`, a new line and `program` for one command.
                const apart =
                    last !== undefined &&
                    program !== undefined &&
                    /(?<!\\)\n/.test(
                        node.text.slice(last.endIndex - node.startIndex, program.startIndex - node.startIndex)
                    );
                const own = set.length > 0 && !apart ? copy(state) : state;
                for (const one of set) {
                    assign(one, own);
                    if (!apart) own.exported.add(/^\w+/.exec(one.text)?.[0] ?? "");
                }
                const list = words.map((w) =>
                    fetched.has(w) ? { ...wordOf(w, state), fetched: true } : wordOf(w, state)
                );
                forget(changes(node));
                if (/^(?:read|mapfile|readarray)$/.test(list[0]?.text ?? ""))
                    for (const { text } of list.slice(1)) if (/^[A-Za-z_]\w*$/.test(text)) state.listed.add(text);
                note(list, own, { ...around, ...redirected(parts, state) }, depth);
                state.folder = own.folder;
                return;
            }
            case "variable_assignment":
                for (const part of parts) walk(part, copy(state), around, depth);
                return assign(node, state);
            case "unset_command":
                for (const name of changes(node)) state.exported.delete(name);
                return forget(changes(node));
            case "declaration_command": {
                forget(changes(node));
                for (const part of named) walk(part, state, around, depth);
                if (/^(?:export|(?:declare|typeset)\s+-\w*x)\b/.test(node.text))
                    for (const c of named)
                        if (/^variable_/.test(c.type)) state.exported.add(/^\w+/.exec(c.text)?.[0] ?? "");
                return;
            }
            case "list": {
                // `a && b || c`, read as if all went well; what hangs on a test may not have happened.
                const steps: { op: string; step: Node }[] = [];
                for (let at: Node | undefined = node; at;) {
                    const [first, op, second]: Node[] = children(at).filter(
                        (c) => c.isNamed || /^(?:&&|\|\|)$/.test(c.type)
                    );
                    if (at.type !== "list" || !first || !op || !second) {
                        steps.unshift({ op: "", step: at });
                        break;
                    }
                    steps.unshift({ op: op.type, step: second });
                    at = first;
                }
                const start = copy(state);
                const maybe: string[] = [];
                let sure = true;
                let moved = false;
                for (const { op, step } of steps) {
                    const { folder } = op === "||" ? start : state;
                    const own = op === "||" ? copy(start) : state;
                    walk(step, own, around, depth);
                    if (op === "||" || !sure) {
                        maybe.push(...setBy(step, state));
                        moved ||= own.folder !== folder;
                    }
                    if (op === "||") forget(setBy(step, state));
                    if (op === "||" && own.folder !== folder) state.folder = undefined;
                    if (tests(step)) sure = false;
                }
                forget(maybe);
                if (moved) state.folder = undefined;
                return;
            }
            case "redirected_statement": {
                const [body, ...others] = parts;
                const mine = body && !/redirect$/.test(body.type) ? body : undefined;
                const given = redirected(mine ? others : parts, state);
                const first = runs.length;
                for (const other of others) if (other.type === "file_redirect") walk(other, copy(state), around, depth);
                const fetched = downloads(runs.slice(first));
                const before = runs.length;
                if (mine) walk(mine, state, around, depth);
                const last = runs.length > before ? runs.at(-1) : undefined;
                if (last) {
                    last.writes.push(...given.writes);
                    if (given.reads) last.reads = given.reads;
                    if (given.input !== undefined) {
                        last.input = given.input;
                        last.literal = given.literal ?? false;
                    }
                    // What it is given here takes the place of what comes through a pipe.
                    const byInput = TAKES_CODE.test(last.name) && codeOfWords(last.name, last.args).by === "input";
                    if ((given.reads || given.input !== undefined) && byInput) last.fed = false;
                    // `bash < <(curl …)`
                    if (fetched && byInput) last.fed = true;
                    // A shell runs what it reads.
                    if (given.input !== undefined && SHELL.test(last.name)) {
                        runs.pop();
                        const { name: _, path, args, folder, fed: __, ...rest } = last;
                        note([plain(path), ...args], { ...copy(state), folder }, rest, depth);
                    }
                } else if (given.writes.length > 0)
                    runs.push({
                        name: "",
                        path: "",
                        args: [],
                        folder: state.folder,
                        writes: given.writes,
                        fed: false,
                        ...around,
                    });
                // `cat <<E | sh` and `cat <<E && make` hang on the here-document.
                for (const other of others) {
                    if (other.type !== "heredoc_redirect") continue;
                    for (const part of children(other)) {
                        if (part.type === "pipeline" || part.type === "command")
                            stage(part, state, around, depth, last, false);
                        else if (/^(?:list|redirected_statement|subshell)$/.test(part.type))
                            walk(part, state, around, depth);
                    }
                }
                return;
            }
            case "pipeline": {
                const start = runs.length;
                let last: Run | undefined;
                named.forEach((part, i) => {
                    const before = runs.length;
                    if (i === 0) walk(part, copy(state), around, depth);
                    else stage(part, copy(state), around, depth, last, downloads(runs.slice(start)));
                    last = runs.length > before ? runs.at(-1) : undefined;
                });
                return;
            }
            case "subshell":
            case "command_substitution":
            case "process_substitution": {
                const own = copy(state);
                for (const part of parts) if (part.isNamed) walk(part, own, around, depth);
                return;
            }
            case "function_definition": {
                const name = named.find((c) => c.type === "word");
                const body = named.find((c) => !/^word$|_redirect$/.test(c.type));
                if (!name || !body) return;
                const own = { name: name.text, body, bodies, called: false };
                defined.push(own);
                state.functions.set(own.name, own);
                return;
            }
            case "if_statement":
            case "case_statement": {
                const others = named.filter((c) => /^(?:elif_clause|else_clause|case_item)$/.test(c.type));
                return either([named.filter((c) => !others.includes(c)), ...others.map((c) => [c])]);
            }
            case "while_statement":
            case "for_statement":
            case "c_style_for_statement": {
                // From the second round on, they are what the round before made them.
                forget(setBy(node, state));
                const before = { runs: runs.length, folder: state.folder };
                // Of `for ((i = 0; …))`, only the first round begins with what stands there.
                const rounds = named.filter((c) => node.type !== "c_style_for_statement" || c.type === "do_group");
                either([rounds]);
                if (state.folder === before.folder) return;
                // Nor do they begin in the same folder.
                runs.length = before.runs;
                return either([rounds]);
            }
            case "comment":
            case "heredoc_body":
                return;
            default:
                forget(changes(node));
                parts.forEach((part, i) => {
                    if (!part.isNamed) return;
                    const background = parts[i + 1]?.type === "&";
                    walk(
                        part,
                        background ? copy(state) : state,
                        background ? { ...around, background } : around,
                        depth
                    );
                });
        }
    };
    /** A part of a pipeline that reads what the one before writes. */
    const stage = (
        node: Node,
        state: State,
        around: Around,
        depth: number,
        last: Run | undefined,
        fetched: boolean
    ): void => {
        if (node.type === "pipeline") {
            const start = runs.length;
            let before = last;
            for (const part of children(node).filter((p) => p.isNamed)) {
                const at = runs.length;
                stage(part, copy(state), around, depth, before, fetched || downloads(runs.slice(start)));
                before = runs.length > at ? runs.at(-1) : undefined;
            }
            return;
        }
        const at = runs.length;
        walk(node, state, around, depth);
        if (last) for (const run of runs.slice(at)) run.source ??= last;
        const own = runs.slice(at).find((r) => TAKES_CODE.test(r.name));
        if (!own || own.input !== undefined || own.reads) return;
        if (codeOfWords(own.name, own.args).by !== "input") return;
        if (fetched) own.fed = true;
        // What `cat <<E |`, `cat x.sh |` or `echo "…" |` give it to read can be told.
        const [only, more] = last?.args ?? [];
        if (last?.name === "cat" && only && !more) own.reads = only;
        const text =
            last?.name === "cat" && !only ? last.input
            : last?.name === "echo" ?
                last.args
                    .filter((a) => !/^-[neE]+$/.test(a.text))
                    .map((a) => a.handed ?? a.text)
                    .join(" ")
            : last?.name === "printf" && !more && !only?.text.includes("%") ? only?.text.replaceAll("\\n", "\n")
            : undefined;
        if (text === undefined && !own.reads && !fetched) whole = false;
        if (text === undefined) return;
        if (SHELL.test(own.name)) read(text, child(state), depth + 1);
        else own.input = text;
    };
    const redirected = (parts: Node[], state: State): Given => {
        const found: Given = { writes: [] };
        for (const part of parts) {
            if (part.type === "heredoc_redirect") {
                const start = children(part).find((c) => c.type === "heredoc_start")?.text ?? "";
                found.literal = /^\W/.test(start);
                found.input = given(children(part).find((c) => c.type === "heredoc_body")?.text ?? "");
            }
            if (part.type === "herestring_redirect") {
                const word = children(part).findLast((c) => c.isNamed);
                found.literal = true;
                const given = word ? wordOf(word, state) : plain("");
                found.input = given.handed ?? given.text;
            }
            if (part.type !== "file_redirect") continue;
            const inner = children(part);
            const target = inner.findLast((c) => c.isNamed && c.type !== "file_descriptor");
            if (!target) continue;
            if (inner.some((c) => /^(?:>|>\||&>)$/.test(c.type))) found.writes.push(wordOf(target, state));
            else if (inner.some((c) => c.type === "<")) found.reads = wordOf(target, state);
        }
        return found;
    };
    const read = (text: string, state: State, depth: number): void => {
        let tree = depth > DEEPEST ? null : parser.parse(text);
        const outer = bodies;
        bodies = undefined;
        if (tree?.rootNode.hasError) {
            // The parser stumbles over some long here-documents; without them, it may well read the rest.
            const short = withoutBodies(text);
            const again = short && parser.parse(short.text);
            if (again && !again.rootNode.hasError && count(again.rootNode, "heredoc_body") === short.bodies.length) {
                tree.delete();
                tree = again;
                bodies = short.bodies;
            } else {
                if (again) again.delete();
                whole = false;
            }
        }
        if (!tree) {
            whole = false;
            return;
        }
        const around = defined;
        defined = [];
        try {
            walk(tree.rootNode, state, { background: false }, depth);
            // One that is never called may still be: by `trap`, or in a way that was not seen.
            for (const own of defined) {
                if (own.called) continue;
                inCall.add(own.body);
                bodies = own.bodies;
                walk(own.body, copy(state), { background: false }, depth);
                inCall.delete(own.body);
            }
        } finally {
            // They stand in the tree that goes.
            for (const own of defined) if (state.functions.get(own.name) === own) state.functions.delete(own.name);
            defined = around;
            bodies = outer;
            tree.delete();
        }
    };
    read(
        command,
        {
            folder: cwd,
            vars: new Map([["HOME", homedir()]]),
            exported: new Set(["HOME"]),
            listed: new Set(),
            functions: new Map(),
        },
        0
    );
    return { runs, whole };
}

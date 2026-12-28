/**
 * Facts for the reviewer of a command that no sandbox confines: what it would delete for good, what it runs that came from
 * outside, and whether it asks for root rights. They are looked up, not guessed, and each can only add caution: that nothing
 * is said does not mean that a command is safe. Looking must not run anything that a project names, nor take long.
 */
import { existsSync, lstatSync, readdirSync, realpathSync, type Stats } from "node:fs";
import { readdir } from "node:fs/promises";
import { basename, dirname, join, relative, resolve } from "node:path";
import { deletingLines, type Hit, hits, literals, shownPart, surroundings } from "../sandbox/lib/scripts.ts";
import { arrival, brings, puts } from "./arrivals.ts";
import { type Held, heldByGit } from "./git-index.ts";
import {
    codeOfWords,
    follow,
    FRESH,
    INTERPRETER,
    LISTED,
    type Reading,
    READS_SCRIPT,
    type Run,
    type Word,
} from "./shell-tree.ts";

export interface Where {
    /** The folder that the command runs in. */
    cwd: string;
    /** The project. */
    root: string;
    /** When the session began. */
    since: number;
    /** The user's own programs that start the command after them. */
    wrappers?: readonly string[] | undefined;
    /** How long to look, in milliseconds. */
    patience?: number;
}

/** Programs that run the command after them as root or as somebody else. */
export const ROOT = ["sudo", "sudoedit", "doas", "pkexec", "run0", "su", "runuser", "gosu", "su-exec"];
/** The parts of a command that start such a program, as a permission rule would see them: `sudo pacman -Syu`. */
export const rootParts = (runs: readonly Run[]): string[] =>
    runs.filter((run) => ROOT.includes(run.name)).map((run) => [run.name, ...run.args.map((a) => a.text)].join(" "));
/** A script's line that starts one: as a command, or as the first text of a call. */
const ASKS_FOR_ROOT = new RegExp(
    `(?:^\\s|[;&|({\`]\\s*|\\b(?:then|do|else|exec|env)\\s+|["'\`])(?:/\\S*/)?(?:${ROOT.filter((n) => n !== "su").join("|")}|su\\s+-)(?=["'\`\\s])(?!["'\`]?\\s*(?:is|was|to|password|rights|or|and|if)\\b)`
);

/** `token`, `HF_TOKEN`, `X-Api-Key` and `WANDB_KEY`, but neither `tokenizer` nor `max_tokens`. */
const SECRET =
    "(?:(?:token|secret|passw(?:or)?d|passphrase|pwd|credentials?|(?:api|access|private|secret)[_-]?key|authorization|bearer)(?![a-z])|_(?:key|pat|pass)(?![a-z0-9]))";
const VALUE = `(?:[a-zA-Z]{1,2}(?=["']))?(?:"[^"]*"?|'[^']*'?|(?!\\()[^\\s"',)}\\]]+)`;
const LEAVE_OUT: [RegExp, string][] = [
    [/:\/\/(?!git@)[^\s/@"']+@/g, "://…@"],
    [new RegExp(`\\b(bearer|basic|token)\\s+(?=[\\w.~+/=-]*\\d)[\\w.~+/=-]{8,}`, "gi"), "$1 …"],
    [
        new RegExp(
            `(["']?[\\w.-]*${SECRET}[\\w.-]*["']?\\]?\\s*(?::\\s*[\\w.[\\]| ]+=(?!=)|:(?!//)|=>|=(?!=))\\s*(?:\\(\\s*(?:⏎\\s*)?)?)${VALUE}`,
            "gi"
        ),
        "$1…",
    ],
    [new RegExp(`(["'][\\w.-]*${SECRET}[\\w.-]*["']\\s*,\\s*)${VALUE}`, "gi"), "$1…"],
    [/(\bauth\s*=\s*\(\s*(?:"[^"]*"|'[^']*'|\w+)\s*,\s*)(?:"[^"]*"|'[^']*')/gi, "$1…"],
    [/((?:^|\s)(?:-u|--user|--password|--token)[\s=]+)\S+/g, "$1…"],
    [/\b(echo\s+)\S+(?=\s*\|\s*sudo\b)/g, "$1…"],
    [
        /(?<!\w)(?:sk-|gsk_|xai-|[spr]k_(?:live|test)_|hf_|r8_|gh[pousr]_|github_pat_|glpat-|npm_|pypi-|xox[abprs]-|xapp-|tvly-|ctx7sk-|AIza|AKIA|ASIA)(?=[\w-]*\d)[\w-]{6,}/g,
        "…",
    ],
    [/(?<!\w)eyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]+)?/g, "…"],
    [/(?<![\w/.-])(?=\w*\d)(?=\w*[a-z])(?=\w*[A-Z])[A-Za-z0-9]{24,}(?![\w/.-])/g, "…"],
    [/(?<![\w/.-])(?=\w*\d)(?=\w*[a-z])[a-z0-9]{32,}(?![\w/.-])/g, "…"],
];
/** Leaves out what looks like a credential, as far as that can be told: values of such names, logins, known kinds of keys. */
export const mask = (text: string, longest = 2000): string =>
    LEAVE_OUT.reduce((so, [form, instead]) => so.replace(form, instead), text.slice(0, longest));

/** Programs that build or install what a folder holds, and so run what stands in it. */
const BUILDS =
    /^(?:make|cmake|ninja|meson|poetry|pdm|hatch|pixi|uv|npm|pnpm|yarn|bun|cargo|go|docker|podman|pytest|tox|nox|pip3?|pipx|conda|mamba)$/;
/** Of those, the ones that take what they work on from their arguments alone. */
const BY_NAME = /^(?:pip3?|pipx|conda|mamba|docker|podman)$/;
/** Their options that name such a folder or file. */
const NAMES_CODE =
    /^(?:-[CSBrefc]|--(?:directory|prefix|manifest-path|requirement|requirements|editable|file|makefile|source|project|with-requirements|with-editable))$/;

const DELETING = /^(?:rm|unlink|shred|srm|truncate|trash)$/;
const REPLACING = /^(?:mv|cp|install)$/;
/** Made anew by whatever needs it. */
const REMADE = /(?:^|\/)(?:__pycache__|\.(?:pytest|ruff|mypy)_cache|node_modules|\.ipynb_checkpoints)(?:\/|$)|\.pyc$/;

/** How much is looked at: files, and milliseconds in all. */
const MOST_FILES = 3000;
const PATIENCE_MS = 400;
const LONGEST_FACT = 1000;

/** What stands at a path. A word need not be one: it may be too long, or lead through a file. */
function stats(path: string): Stats | undefined {
    try {
        return lstatSync(path, { throwIfNoEntry: false });
    } catch {
        return undefined;
    }
}
/** The names in a folder; none if it is none. */
function names(folder: string): string[] {
    try {
        return readdirSync(folder);
    } catch {
        return [];
    }
}
const shortly = (path: string, cwd: string): string => {
    const near = relative(cwd, path);
    return near === "" || near.startsWith("..") ? path : near;
};

/** A name with `*`, `?` and `[…]` as an expression; undefined if it could take long to try. */
function form(pattern: string, flags = ""): RegExp | undefined {
    const short = pattern.replace(/\*{2,}/g, "*");
    if (short.split("*").length > 6) return undefined;
    const text = short.replace(/\[!?[^\]]+\]|[\s\S]/g, (part) =>
        part === "*" ? ".*"
        : part === "?" ? "."
        : part.length > 1 ? part.replace(/^\[!/, "[^").replace(/\\/g, "\\\\")
        : part.replace(/[.+^${}()|[\]\\]/g, "\\$&")
    );
    try {
        return new RegExp(`^${text}$`, `s${flags}`);
    } catch {
        return undefined;
    }
}

/** A program with those whose output it reads: `ls | tail -n 3 | rm …`. */
const chain = (run: Run): string => {
    const words = run.args.map((a) => (a.text || "…").replace(/\$__(?:listed|not_known)/g, "…"));
    return `${run.source ? `${chain(run.source)} | ` : ""}${[run.name, ...words].join(" ")}`;
};
const isRecursive = (word: string): boolean => /^-[a-zA-Z]*[rR]|^--recursive$/.test(word);

/** Something named for deletion: a file or a folder, and what of it is meant. */
interface Target {
    path: string;
    /** Only what has such a name, and no deeper than so many folders. */
    only?: RegExp | undefined;
    depth?: number | undefined;
    /** Whether a folder goes with all that is in it; else, only the files that are named. */
    whole?: boolean;
    /** Only files, or only links. */
    kind?: "f" | "l" | undefined;
    /** Under conditions that were not looked at. */
    partly?: boolean;
    /** Chosen by `find`, so the folder itself stays. */
    chosen?: boolean;
}

class Lookup {
    /** Commands that delete what a list or another program names. */
    readonly namedElsewhere = new Set<string>();
    /** Patterns that there was no time to look at. */
    readonly unread = new Set<string>();
    readonly #repositories = new Map<string, Map<string, Held> | undefined>();
    readonly #end: number;
    readonly #where: Where;
    constructor(where: Where) {
        this.#where = where;
        this.#end = performance.now() + (where.patience ?? PATIENCE_MS);
    }
    get late(): boolean {
        return performance.now() > this.#end;
    }

    /** The paths that a word means where a program runs. */
    async paths(word: Word, folder: string | undefined): Promise<string[]> {
        if (!word.known || word.text === "" || (folder === undefined && !word.text.startsWith("/"))) return [];
        const from = folder ?? "/";
        if (follow(folder, word.text) === undefined) return [];
        if (!word.pattern) return [resolve(from, word.text)];
        let found = [word.text.startsWith("/") ? "/" : from];
        for (const part of word.text.split("/").filter((x) => x !== "")) {
            if (!/[*?[]/.test(part)) {
                found = found.map((at) => join(at, part));
                continue;
            }
            const name = form(part);
            const next: string[] = [];
            for (const at of found) {
                if (!name || this.late || next.length > MOST_FILES) {
                    this.unread.add(word.text);
                    break;
                }
                for (const one of names(at))
                    if (name.test(one) && (part.startsWith(".") || !one.startsWith("."))) next.push(join(at, one));
            }
            found = next;
        }
        return found;
    }

    /** What a program is told to delete or to write over. */
    async targets(run: Run): Promise<Target[]> {
        const { name, args, folder, writes } = run;
        const words = args.map((a) => a.text);
        const files = args.filter((a) => !a.text.startsWith("-") || !a.known);
        const all = async (list: readonly Word[]): Promise<Target[]> =>
            (await Promise.all(list.map((w) => this.paths(w, folder)))).flat().map((path) => ({ path }));
        if (DELETING.test(name)) {
            // `rm $FLAGS old` may go through folders.
            const recursive =
                name === "trash" ||
                args.some((a) => isRecursive(a.text) || (!a.known && !a.listed && /^\$\w+$/.test(a.text)));
            const named = (await all(name === "truncate" ? files.slice(-1) : files)).filter(
                ({ path }) => recursive || !stats(path)?.isDirectory()
            );
            // `find … | xargs rm` can be told; what `ls | xargs rm`, `while read x; do rm "$x.pt"` or `rm $(…)` mean cannot.
            const listed = args.filter((a) => a.listed || (!a.known && /\$\((?!\()|`/.test(a.text)));
            const { source } = run;
            const told = source?.name === "find" && listed.length > 0 && listed.every((a) => a.listed === "all");
            const found = told ? await this.#found(source, { whole: recursive }) : undefined;
            if (listed.length > 0 && !found) this.namedElsewhere.add(chain(run));
            // In a loop, more may hang on it: `[ -s "$x" ] || rm "$x"`.
            const loops = listed.some((a) => a.text !== "" && a.text !== LISTED);
            return [...named, ...(found ?? []).map((t) => (loops ? { ...t, partly: true } : t))];
        }
        // `> file` and `: > file` empty it.
        if (/^(?:|:|true)$/.test(name)) return all(writes);
        const keeps = /^-\w*[nutTbd]|^--(?:no-clobber|update|target|backup|directory)/;
        if (REPLACING.test(name) && files.length === 2 && !words.some((w) => keeps.test(w))) {
            const [from, to] = await Promise.all(files.map((w) => this.paths(w, folder)));
            if (from?.length !== 1 || to?.length !== 1) return [];
            const [source, end] = [from[0] as string, to[0] as string];
            const hit = stats(end)?.isDirectory() ? join(end, basename(source)) : end;
            return stats(hit)?.isFile() && hit !== source ? [{ path: hit }] : [];
        }
        return name === "find" ? ((await this.#found(run)) ?? []) : [];
    }

    /** What `find` deletes or, if it only lists, what another program deletes that reads its list; undefined if unknown. */
    async #found({ args, folder }: Run, lists?: { whole: boolean }): Promise<Target[] | undefined> {
        const words = args.map((a) => a.text);
        const start = Math.max(
            0,
            words.findIndex((w) => !/^-(?:[HLP]|O\d?|D)$/.test(w))
        );
        const first = words.findIndex((w, i) => i >= start && /^[-(!]/.test(w));
        const at = first < 0 ? words.length : first;
        const tests = words.slice(at);
        const does = tests.findIndex((w) => w === "-delete" || /^-exec(?:dir)?$/.test(w));
        const deletes = tests[does] === "-delete" || (does >= 0 && DELETING.test(basename(tests[does + 1] ?? "")));
        if (lists ? does >= 0 : !deletes) return undefined;
        const before = (lists ? tests : tests.slice(0, does)).filter((w) => !/^-print0?$/.test(w));
        const value = (option: RegExp): string[] => before.filter((_, i) => option.test(before[i - 1] ?? ""));
        const plain = /^-(?:i?name|type|maxdepth)$/;
        const simple =
            before.every((w, i) => plain.test(w) || plain.test(before[i - 1] ?? "")) && !value(/^-type$/).includes("d");
        const named = value(/^-i?name$/);
        const joined = before.some((w) => /^(?:-o|-or|-not|!|\\?\(|,)$/.test(w));
        const type = joined ? "" : value(/^-type$/).join();
        const end = tests.findIndex((w, i) => i > does && /^(?:\\?;|\+)$/.test(w));
        const command = tests[does] === "-delete" ? [] : tests.slice(does + 2, end < 0 ? undefined : end);
        const recursive = lists?.whole ?? command.some(isRecursive);
        // Without that, a folder has to be empty.
        if (type === "d" && !recursive) return [];
        const only =
            !joined && named.length === 1 ? form(named[0] as string, before.includes("-iname") ? "i" : "") : undefined;
        const depth = Number(value(/^-maxdepth$/)[0] ?? Number.NaN);
        const roots = args.slice(start, at);
        const here = [{ text: ".", known: true, pattern: false }];
        const places = await Promise.all((roots.length > 0 ? roots : here).map((w) => this.paths(w, folder)));
        if (places.every((all) => all.length === 0)) return undefined; // no folder that can be told
        return places.flat().map((path) => ({
            path,
            only,
            depth: Number.isNaN(depth) ? undefined : depth,
            whole: recursive && !/^[fl]$/.test(type),
            kind: type === "f" || type === "l" ? type : undefined,
            partly: !simple || (named.length > 0 && !only),
            chosen: true,
        }));
    }

    /** The files at a target that are older than the session, up to a limit. */
    async older(target: Target): Promise<{ files: string[]; more: boolean }> {
        const { path, only, depth = Number.POSITIVE_INFINITY, whole = true, kind } = target;
        const files: string[] = [];
        let seen = 0;
        let more = false;
        const look = async (at: string, down: number, within: boolean): Promise<void> => {
            if (more) return;
            const info = stats(at);
            if (!info || REMADE.test(at)) return;
            if (++seen > MOST_FILES || this.late) {
                more = true;
                return;
            }
            const meant = within || (down <= depth && (only === undefined || only.test(basename(at))));
            if (info.isDirectory()) {
                const goes = within || (meant && whole);
                if (goes || down < depth)
                    for (const name of await readdir(at).catch(() => [])) await look(join(at, name), down + 1, goes);
            } else if (
                meant &&
                ((info.isFile() && kind !== "l") || (info.isSymbolicLink() && kind !== "f")) &&
                (info.birthtimeMs || info.ctimeMs) < this.#where.since
            )
                files.push(at);
        };
        await look(path, 0, false);
        return { files, more };
    }

    /**
     * Those of some files that git holds as they are, by the index of their repository: same size, same time. A repository
     * that goes with the target keeps nothing. Undefined if the index cannot be read.
     */
    kept(files: readonly string[], target: Target): Set<string> | undefined {
        const kept = new Set<string>();
        const folders = new Map<string, { top: string; real: string } | undefined>();
        const place = (folder: string): { top: string; real: string } | undefined => {
            if (folders.has(folder)) return folders.get(folder);
            let real = folder;
            try {
                real = realpathSync(folder);
            } catch {
                // gone meanwhile
            }
            let top = real;
            while (!existsSync(join(top, ".git")) && dirname(top) !== top) top = dirname(top);
            const found = existsSync(join(top, ".git")) ? { top, real } : undefined;
            folders.set(folder, found);
            return found;
        };
        const goes = !target.chosen && stats(target.path)?.isDirectory() ? `${target.path}/` : undefined;
        for (const path of files) {
            const its = place(dirname(path));
            if (!its || (goes && `${its.top}/`.startsWith(goes))) continue;
            if (!this.#repositories.has(its.top)) this.#repositories.set(its.top, heldByGit(its.top));
            const held = this.#repositories.get(its.top);
            if (!held) return undefined;
            const entry = held.get(relative(its.top, join(its.real, basename(path))));
            const info = entry && stats(path);
            if (!info || info.size % 2 ** 32 !== entry.size) continue;
            // Node gives the time as a float, a little off; some programs write whole seconds.
            const off = info.mtimeMs - entry.seconds * 1000 - entry.nanos / 1e6;
            if (entry.nanos === 0 ? off >= 0 && off < 1000 : Math.abs(off) < 0.01) kept.add(path);
        }
        return kept;
    }

    /**
     * Those of `targets` whose loss would be final: older than the session, and git does not hold them as they are; and those
     * with more in them than could be looked at.
     */
    async finalLosses(targets: readonly Target[]): Promise<{ lost?: string; unseen?: string }> {
        const { cwd, root } = this.#where;
        const lost: string[] = [];
        const unseen: string[] = [];
        const key = (t: Target): string => [t.path, t.only, t.depth, t.whole, t.kind, t.chosen].join("\0");
        for (const target of new Map(targets.map((t) => [key(t), t])).values()) {
            if (lost.length === 5) {
                lost.push("and more");
                break;
            }
            const info = stats(target.path);
            if (!info) continue;
            const { files, more } = await this.older(target);
            const kept = this.kept(files, target);
            const left = kept ? files.filter((file) => !kept.has(file)) : [];
            const name = target.path === root ? "the project's folder" : shortly(target.path, cwd);
            if (more || !kept) unseen.push(name);
            if (left.length === 0) continue;
            const count = `${left.length}${more ? " or more" : ""} ${left.length === 1 && !more ? "file" : "files"}`;
            lost.push(
                !info.isDirectory() ? name
                : target.chosen ? `${target.partly ? "up to " : ""}${count} in ${name}`
                : `${name} (${count})`
            );
        }
        unseen.push(...this.unread);
        this.unread.clear();
        return {
            ...(lost.length > 0 ? { lost: lost.join(", ") } : {}),
            ...(unseen.length > 0 ? { unseen: unseen.slice(0, 5).join(", ") } : {}),
        };
    }
}

const isScripted = ({ name, path }: Run): boolean =>
    INTERPRETER.test(name) || READS_SCRIPT.test(name) || path.includes("/");
/** Code of another language that a command holds: `python3 -c "…"`, `node <<E`. */
const codeOf = ({ name, args, input }: Run): string | undefined => {
    if (!INTERPRETER.test(name)) return undefined;
    const { by, word } = codeOfWords(name, args);
    if (by === "text") return word?.known ? word.text : undefined;
    return by === "input" ? input : undefined;
};
/** Python's modules that start the script after them. */
const LAUNCHES =
    /^(?:torch\.distributed\.(?:run|launch)|accelerate\.commands\.launch|cProfile|profile|trace|i?pdb|coverage|debugpy)$/;
/** The words of a program that name its script, for the scanner of scripts. What follows is data. */
function asText({ name, path, args, reads, input }: Run): string {
    const { by, word } = codeOfWords(name, args);
    const code =
        by === "input" ? [input === undefined ? reads : undefined]
        : by === "module" ?
            LAUNCHES.test(word?.text ?? "") ?
                args
            :   [{ text: "-m", known: true }, word]
        : by === "file" ? [word]
        : [];
    const own = INTERPRETER.test(name) || READS_SCRIPT.test(name) ? code : [];
    return [path, ...own.flatMap((w) => (w?.known ? [w.text] : []))]
        .filter((w) => w !== "" && !/[\s;|&()`'"<>$]/.test(w))
        .join(" ");
}
/** The files and folders whose code a run starts; data that it is given is none. */
function codePlaces(run: Run): string[] {
    const { name, path, args, folder } = run;
    if (folder === undefined) return [];
    const at = (text: string): string => follow(folder, text) ?? FRESH;
    if (path.includes("/") && !INTERPRETER.test(name) && !READS_SCRIPT.test(name)) return [at(path)];
    if (INTERPRETER.test(name) || READS_SCRIPT.test(name)) {
        // Python finds modules in the folder it runs in, unless told not to.
        const alone = args.some((a) => /^-[a-zA-Z]*[IP]/.test(a.text));
        const { by, word } = codeOfWords(name, args);
        if (by === "text" || (by === "input" && run.input !== undefined)) return alone ? [] : [folder];
        if (by === "input") return run.reads?.known ? [at(run.reads.text)] : [];
        if (!word?.known) return [];
        if (by === "file") return [at(word.text)];
        const parts = word.text.replaceAll(".", "/");
        return alone ? [] : [at(`${parts}.py`), at(parts)];
    }
    if (!BUILDS.test(name)) return [];
    const words = args.filter((a) => a.known).map((a) => a.text);
    // What follows `uv run x.py` is for the script; it is a run of its own.
    const starts = /^(?:uv|pixi|poetry|pdm|conda|mamba)$/.test(name) && words.includes("run");
    const named = words.filter((w, i) => {
        const before = words[i - 1] ?? "";
        if (w.startsWith("-")) return false;
        return NAMES_CODE.test(before) || (!starts && /[./]/.test(w) && !before.startsWith("-"));
    });
    const joined = words.flatMap((w) => /^--?[\w-]+=(.+)$/.exec(w)?.[1] ?? []).filter((w) => w.includes("/"));
    return [...(BY_NAME.test(name) ? [] : [folder]), ...[...named, ...joined].map(at)];
}

/** What a command runs that arrived in this session, or that it brings in itself. */
function foreign(runs: readonly Run[], cwd: string): string | undefined {
    for (const [i, run] of runs.entries()) {
        const what = (): string => mask(asText(run)).slice(0, 100);
        if (run.fed) return `downloads something and runs it in the same command: ${what()}`;
        const places = codePlaces(run);
        for (const place of places) {
            const from = arrival(place);
            if (!from) continue;
            const how =
                from.background ?
                    "runs what appeared or changed while a download ran in the background"
                :   "runs what arrived from outside in this session";
            return `${how}: ${shortly(from.path, cwd)} (${mask(from.command.replace(/\s+/g, " ").trim()).slice(0, 120)})`;
        }
        // `curl -o $T/i.sh …; bash $T/i.sh`, whatever T is
        const { word } = codeOfWords(run.name, run.args);
        const same = (a: Word): boolean =>
            !a.known && (word?.text === a.text || word?.text.startsWith(`${a.text}/`) === true);
        if (word?.known === false && isScripted(run) && runs.slice(0, i).some((r) => brings(r) && r.args.some(same)))
            return `downloads something and runs it in the same command: ${what()}`;
        const brought = runs.slice(0, i).flatMap((r) => (brings(r) ? (puts(r) ?? []) : []));
        const among = (place: string): boolean =>
            brought.some(({ path, loose }) =>
                loose ? place.startsWith(`${path}/`) && !stats(place) : `${place}/`.startsWith(`${path}/`)
            );
        // A module is looked for in two places, of which one is never there.
        const meant = places.filter((p) => !p.endsWith(".py") || stats(p) || !places.includes(p.slice(0, -3)));
        if (meant.some(among)) return `downloads something and runs it in the same command: ${what()}`;
    }
    return undefined;
}

/** Programs that run another one, and fetch it if it is not there; the group names what. */
const FETCH_AND_RUN = [
    /^(?:npx|bunx|pnpx|uvx|(?:pnpm|yarn) dlx|npm (?:exec|init|create)|bun x|pipx run|uv tool run|pixi exec) (?:-\S+ )*([^-.\s/]\S*)/,
    /^(?:uv|deno) run (?:-\S+ )*((?:https?|npm|jsr):\S+)/,
    /^uv run (?:\S+ ){0,20}?--with[= ](\S+)/,
    /^go run ([^.\s]\S*@\S+)/,
    /^(?:docker|podman) run (?:.{0,500} )?([^-\s]\S*)/,
    /^nix (?:run|shell) ([^.\s]\S*)/,
];
function fetchedAndRun(run: Run): string | undefined {
    const text = [run.name, ...run.args.map((a) => a.text)].join(" ").slice(0, 1000);
    if (/ --(?:no-install|offline|no|help|version)(?: |$)/.test(text)) return undefined;
    for (const form of FETCH_AND_RUN) {
        const what = form.exec(text)?.[1];
        if (what && !(run.folder && existsSync(join(run.folder, "node_modules/.bin", what))))
            return mask(text).slice(0, 100);
    }
    return undefined;
}

/** What a reviewer should know about a command that runs unconfined, as parts of a sentence that begins "this command". */
export async function evidence({ runs, whole }: Reading, where: Where): Promise<string[]> {
    const { cwd, root, wrappers = [] } = where;
    const lookup = new Lookup(where);
    const found: string[] = [];
    const targets = (await Promise.all(runs.map((run) => lookup.targets(run)))).flat();
    const { lost, unseen } = await lookup.finalLosses(targets);
    if (lost) found.push(`deletes or replaces what is older than this session and not safe in git: ${lost}`);
    if (unseen) found.push(`deletes or replaces more than could be looked at: ${unseen}`);
    const elsewhere = [...lookup.namedElsewhere].map((text) => mask(text).slice(0, 150)).slice(0, 3);
    if (elsewhere.length > 0)
        found.push(
            `deletes what a list or another program names, so what goes was not looked at: ${elsewhere.join("; ")}`
        );

    let all = whole;
    const scripts = (pattern?: RegExp): Hit[] =>
        runs.filter(isScripted).flatMap((run) => {
            if (!lookup.late) return hits(asText(run), run.folder ?? "/", root, wrappers, pattern);
            all = false;
            return [];
        });
    const deleting = scripts();
    if (deleting.length > 0)
        found.push(`runs, outside the sandbox, a script that deletes files: ${surroundings(deleting, mask)}`);
    const held = runs.flatMap((run) => deletingLines((codeOf(run) ?? "").split(/\n|;\s*/), run.folder ?? "/"));
    const near = literals([...deleting, ...held])
        .map(({ text, folder }) => resolve(folder, text))
        .filter((path) => path.startsWith(`${root}/`) && path !== cwd && !path.includes("\0"));
    const old = await lookup.finalLosses(near.map((path) => ({ path })));
    if (old.lost)
        found.push(
            `names in its code, near a deletion, what is older than this session and not safe in git: ${old.lost}`
        );
    if (old.unseen)
        found.push(
            `names in its code, near a deletion, folders with more in them than could be looked at: ${old.unseen}`
        );

    const from = foreign(runs, cwd);
    if (from) found.push(from);
    for (const run of runs) {
        const fetched = fetchedAndRun(run);
        if (fetched) found.push(`may fetch a program, and runs it at once: ${fetched}`);
    }
    const asks = scripts(ASKS_FOR_ROOT)[0];
    if (asks)
        found.push(`runs a script that may ask for root rights: ${asks.name}:${asks.at + 1} ${shownPart(asks, mask)}`);

    // Where it cannot be told what a deletion or a script means, say so.
    const isRelative = (word: Word | undefined): boolean => word?.known === true && !/^[-/]/.test(word.text);
    const lostTrack = runs.some(({ name, path, args, folder }) => {
        if (folder !== undefined && !folder.startsWith(FRESH)) return false;
        if (DELETING.test(name)) return folder === undefined && args.some(isRelative);
        if (path.includes("/") && !path.startsWith("/")) return true;
        const { by, word } = codeOfWords(name, args);
        return (INTERPRETER.test(name) || READS_SCRIPT.test(name)) && by === "file" && isRelative(word);
    });
    if (lostTrack)
        found.push(
            "deletes files or starts a script in a folder that cannot be told from the command, so neither was looked at"
        );
    if (!all) found.push("could not be read in full, so there may be more to it than is noted here");
    return found.slice(0, 7).map((fact) => (fact.length > LONGEST_FACT ? `${fact.slice(0, LONGEST_FACT)}…` : fact));
}

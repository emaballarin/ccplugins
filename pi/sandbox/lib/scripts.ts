/** Looks into the script files that a command starts, for calls that delete files. The command's own text does not show them. */
import { homedir, tmpdir } from "node:os";
import { basename, dirname, relative, resolve, sep } from "node:path";
import { readAtMost } from "../../lib/read-at-most.ts";
import { DESTROYS } from "./policy.ts";

/** Programs that run the script file named after them; `uv run` and `accelerate launch` start a Python one. */
const RUNS =
    /^(?:i?python[\d.]*|pypy3?|(?:ba|z|da|fi)?sh|source|\.|node|bun|deno|tsx|perl|ruby|Rscript|julia|php|uv|torchrun|accelerate|deepspeed)$/;
/** Tools that get script files named and do not run them, or run tests, which clear their own files. */
const ONLY_READS =
    /^(?:pytest|unittest|doctest|ruff|black|isort|mypy|pyright|ty|flake8|pylint|py_compile|compileall|json\.tool|pip)$/;
/** Programs that name files and only read them. */
const READS = /^(?:cat|less|head|tail|e?grep|rg|wc|ls|diff|jq|sed|awk|sort|stat|file|git)$/;
/** What may stand in front of the program itself. */
const WRAPS = /^(?:nohup|time|timeout|env|exec|command|nice|setsid|stdbuf|direnv)$/;
const IS_CODE = /\.(?:pyw?|(?:ba|z|da|fi)?sh|[cm]?[jt]sx?|pl|rb|[rR]|jl|php)$/;
const BY_SHELL = /^(?:(?:ba|z|da|fi)?sh|source|\.)$/;
/** `cat x.py | python3 -`: the file, and what reads it. */
const CAT_INTO = /(?<![\w./-])cat[ \t]+["']?([^\s|;&<>()"'`-][^\s|;&<>()"'`]*)["']?[ \t]*\|([^\n|;&<>()`]*)/g;
/** The program itself follows, not a file (`python3 -c`, `node -e`). */
const INLINE = /^-(?:c|e|p|pe|ne)$/;
const IS_SHELL = /\.(?:ba|z|da|fi)?sh$|^#!.*\b(?:ba|z|da|fi)?sh\b/;
/** Calls that delete, in the languages above; as a command only where a string holds it. */
const DELETES =
    /\b(?:rmtree|removedirs|rmSync|rmdirSync|unlinkSync|remove_all|rimraf)\b|\bos\.(?:remove|unlink|rmdir|truncate)\b|\bfs(?:p|\.promises)?\.(?:rm|rmdir|unlink)\b|\.(?:unlink|rmdir)\(|(?<![\w.])(?:rm|file\.remove)\(|\bunlink\s*(?:\(|[$"'])|\bFileUtils\.(?:rm|remove)|\bFile\.(?:delete|unlink)\b|["'`]rm["'`\s]|\srm\s+-/;
/** Values that are not repeated to anybody. */
const SECRET = /key|token|secret|passw|pwd|credential|auth/i;
/** Lines that only bring such a call in, and comments. */
const NO_CALL =
    /^(?:#|\/\/|\*|import\b|from\s+\S+\s+import\b|(?:const|let|var)\s*\{[^}]*\}\s*=\s*(?:await\s+import|require)\()/;
const ASSIGNS =
    /^\s*(?:(?:local|export|readonly|declare|const|let|var|my|our)\s+(?:-\w+\s+)*)?[$@]?([A-Za-z_]\w*)\s*(?::[^=]{1,60})?=(?!=)\s*(\S.*)$/;
/** The folder of a script, as the script itself writes it. */
const OWN_FOLDER = /"?\$\(\s*dirname\s+(?:--\s+)?"?\$(?:0|\{?BASH_SOURCE(?:\[0\])?\}?)"?\s*\)"?/g;
const LARGEST = 1_000_000;
const LONGEST = 2000;
/** How far shell scripts are followed that start others. */
const DEPTH = 3;
const SHOWN = 5;
const WIDTH = 100;

interface Script {
    path: string;
    text: string;
}
/** A script that is started: from which folder, and whether by a shell, which its name may not show. */
interface Start extends Script {
    folder: string;
    byShell: boolean;
}
type Open = (path: string) => Script | undefined;

function readScript(path: string): string | undefined {
    try {
        return readAtMost(path, LARGEST)?.toString();
    } catch {
        return undefined; // no such file; a word need not be a path at all
    }
}

/** `code`, or the part around place `at` of a long line. */
function excerpt(code: string, at: number): string {
    if (code.length <= WIDTH) return code;
    const from = Math.max(0, Math.min(at - 30, code.length - WIDTH));
    return `${from > 0 ? "…" : ""}${code.slice(from, from + WIDTH)}${from + WIDTH < code.length ? "…" : ""}`;
}

/** Where the names in a line get their values, since `rm -rf "$tmp"` alone does not say what goes: ` [tmp=$(mktemp -d)]`. */
function origins(code: string, lines: readonly string[]): string {
    const names = new Set(code.match(/[A-Za-z_]\w*/g));
    const values = new Map<string, Set<string>>();
    for (const line of lines) {
        const [, name = "", value = ""] = (line.length <= LONGEST && ASSIGNS.exec(line)) || [];
        if (names.has(name) && line.trim() !== code)
            values.set(name, (values.get(name) ?? new Set()).add(SECRET.test(name) ? "…" : value.slice(0, 60)));
    }
    const shown = [...values].map(
        ([name, all]) => `${name}=${[...all].slice(0, 2).join(" or ")}${all.size > 2 ? " or others" : ""}`
    );
    return shown.length === 0 ? "" : ` [${shown.slice(0, 4).join(", ")}]`;
}

/** The program that a command runs, behind any wrappers, their options and what those take: `timeout -s KILL 60 ./clean`. */
function program(words: readonly string[], wraps: (word: string) => boolean): string | undefined {
    let wrapped = false;
    for (const [i, word] of words.entries()) {
        const before = words[i - 1] ?? "";
        if (wraps(word)) wrapped = true;
        else if (/^(?:\w+=.*|-.*|\d+(?:\.\d+)?[smhdKMGT]?|\.)$/.test(word) || /^\w+=$/.test(before)) continue;
        else if (wrapped && before === "exec" && words[i - 2] === "direnv") continue;
        else if (ONLY_READS.test(word) || READS.test(word)) return word;
        // Whether an option takes the next word, only the wrapper knows. A word with a slash is taken for the program.
        else if (wrapped && !word.includes("/") && (word.includes("$") || /^-(?!-$)[^=]*$/.test(before))) continue;
        else return word;
    }
    return undefined;
}

/** The words of a command, without quotes; a single `<` stands by itself. */
const split = (command: string): string[] =>
    (command.replace(/(?<!<)<(?!<)|>+/g, " $& ").match(/"[^"]*"|'[^']*'|[^\s"']+/g) ?? []).map((w) =>
        w.replace(/^["']|["']$/g, "")
    );
/** Python's options that take no further word. */
const NO_VALUE = /^-(?:[bBdEiIOPqsSuvx]+|[WX].+)$/;
/**
 * Where a command says that its program reads the code from its input, if it certainly does: `python3 - x`, `uv run - x`,
 * `bash -s x`. What follows is data.
 */
function readsCode(
    words: readonly string[],
    wraps: (word: string) => boolean
): { at: number; byShell: boolean } | undefined {
    let by = "";
    for (const [at, word] of words.entries()) {
        const program = basename(word);
        const starts = /^(?:|uv|accelerate)$/.test(by);
        const byShell = BY_SHELL.test(by);
        const before = words[at - 1] ?? "";
        // What follows an option may be its value: `uv run --with sh`, `python3 -W -`.
        if (starts && RUNS.test(program) && word !== ".") {
            if (before.startsWith("-")) return undefined;
            by = program;
        } else if (/^-[WX]$/.test(before)) continue;
        else if (by === "" ? wraps(word) || /^(?:\w+=.*|-.*|\d+[smhd]?)$/.test(word) : starts && word === "run")
            continue;
        else if (word === "-" && by !== "" && !byShell && (!starts || (by === "uv" && before === "run")))
            return !before.startsWith("-") || (/py/.test(by) && NO_VALUE.test(before)) ? { at, byShell } : undefined;
        else if (byShell && !/^(?:source|\.)$/.test(by) && /^-[abd-z]*s[abd-z]*$/.test(word))
            return !/^-/.test(before) || /^-[aefhikmnptuvx]+$|^--(?:login|norc|noprofile|posix)$/.test(before) ?
                    { at, byShell }
                :   undefined;
        else if (!word.startsWith("-") || /^-(?:[a-zA-Z]*[ce]|m)$/.test(word)) return undefined;
    }
    return /^(?:|uv|accelerate|source|\.)$/.test(by) ? undefined : { at: words.length, byShell: BY_SHELL.test(by) };
}

/** The files that a shell text may start, by the words of each command in it. A guess: too many cost a review, no more. */
function* started(text: string, cwd: string, open: Open, wraps: (word: string) => boolean): Generator<Start> {
    let folder = cwd;
    const place = (word: string, from: string): string =>
        resolve(
            from,
            word.replace(/^(?:~|\$HOME|\$\{HOME\})(?=\/|$)/, homedir()).replace(/^(?:\$PWD|\$\{PWD\})(?=\/|$)/, ".")
        );
    // A `cd` may have been undone since, as in `(cd sub && ls); python3 x.py`.
    const find = (word: string): Script | undefined =>
        open(place(word, folder)) ?? (folder === cwd ? undefined : open(place(word, cwd)));
    for (const command of text
        .replace(/\\\n/g, " ")

        .split(/\n|&&|\|\||[;|&()`]/)) {
        if (/^\s*#/.test(command)) continue;
        const words = split(command);
        if (words[0] === "cd" && words[1] && !/\$(?!HOME\b|PWD\b|\{(?:HOME|PWD)\})/.test(words[1]))
            folder = place(words[1], folder);
        const at = words.findIndex((w, i) => RUNS.test(basename(w)) && (i === 0 || w !== "."));
        const rest = at < 0 ? [] : words.slice(at + 1);
        const byShell = BY_SHELL.test(basename(words[at] ?? ""));
        const reads = readsCode(words, wraps);
        const inline = rest.findIndex((w) => /^-[a-z]*c$/.test(w));
        if (inline >= 0 && byShell) {
            const inner = rest.slice(inline + 1).join(" ");
            if (inner.length < command.length) yield* started(inner, folder, open, wraps);
        }
        // The first file named need not be the script (`accelerate launch --config_file x.yaml train.py`): go on to one of code.
        for (const [i, word] of rest.entries()) {
            if (ONLY_READS.test(word) || (!byShell && INLINE.test(word))) break;
            if (reads && at + 1 + i > reads.at && rest[i - 1] !== "<") continue;
            if (word.startsWith("-") || word === "") continue;
            const module = word.replaceAll(".", "/");
            const names =
                rest[i - 1] === "-m" ?
                    [`${module}.py`, `${module}/__main__.py`, `src/${module}.py`, `src/${module}/__main__.py`]
                :   [word];
            const script = names.map(find).find((s) => s !== undefined);
            if (!script) continue;
            yield { ...script, folder, byShell };
            if (byShell || IS_CODE.test(script.path)) break;
        }
        // A program of the project's own: `./clean`, `.venv/bin/tool`, `nohup ./run`.
        const direct = program(words, wraps);
        const own = at !== 0 && direct?.includes("/") ? find(direct) : undefined;
        // Without a first line that names a program, the shell runs it itself.
        if (own && !own.text.includes("\0")) yield { ...own, folder, byShell: !own.text.startsWith("#!") };
    }
    for (const [, file = "", into = ""] of text.matchAll(CAT_INTO)) {
        const reads = readsCode(split(into), wraps);
        const script = reads && find(file);
        if (script) yield { ...script, folder, byShell: reads.byShell };
    }
}

/** A line of a script that deletes files. */
export interface Hit {
    /** The script, seen from the folder that the command runs in. */
    name: string;
    /** Counted from 0. */
    at: number;
    /** The line, where in it the call stands, and what of it was looked for. */
    code: string;
    column: number;
    call: string;
    /** All lines of the script. */
    all: readonly string[];
    /** Where the script runs. */
    folder: string;
}

/** Where a match stands in a line that was given a blank in front. */
const placed = (match: RegExpExecArray): { column: number; call: string } => ({
    column: Math.max(0, match.index - 1),
    call: match[0].trim(),
});

/**
 * The lines that delete files in the scripts that `command` starts. Only scripts in `root` or the folder for temporary files
 * count: others are tools rather than part of the work. What a script imports, `make` and package scripts are not followed.
 * `pattern` looks for something else instead.
 */
export function hits(
    command: string,
    cwd: string,
    root: string = cwd,
    wrappers: readonly string[] = [],
    pattern?: RegExp
): Hit[] {
    const wraps = (word: string): boolean => WRAPS.test(word) || wrappers.includes(word);
    const files = new Map<string, Script | undefined>(); // each is read once, however often it is named
    const open: Open = (path) => {
        if (![root, tmpdir()].some((folder) => path.startsWith(folder + sep))) return undefined;
        if (!files.has(path)) {
            const text = readScript(path);
            files.set(path, text === undefined ? undefined : { path, text });
        }
        return files.get(path);
    };
    const found: Hit[] = [];
    const seen = new Set<string>();
    const look = (text: string, from: string, depth: number): void => {
        for (const { path, text: content, folder, byShell } of started(text, from, open, wraps)) {
            if (seen.has(path)) continue;
            seen.add(path);
            const shell = byShell || IS_SHELL.test(path) || IS_SHELL.test(content.slice(0, 80).split("\n")[0] ?? "");
            const all = content.split("\n");
            const name = relative(cwd, path).startsWith("..") ? path : relative(cwd, path);
            all.forEach((line, at) => {
                const code = line.trim();
                if (code.length > LONGEST || (shell ? code.startsWith("#") : NO_CALL.test(code))) return;
                const call = (pattern ?? (shell ? DESTROYS : DELETES)).exec(` ${code}`);
                if (call) found.push({ name, at, code, ...placed(call), all, folder });
            });
            if (shell && depth < DEPTH)
                look(
                    content.replace(OWN_FOLDER, () => dirname(path)),
                    folder,
                    depth + 1
                );
        }
    };
    look(command, cwd, 1);
    return found;
}

/** Those lines for a reviewer, `clean.py:12 shutil.rmtree(out)`, or undefined where there are none to be seen. */
export function deletions(
    command: string,
    cwd: string,
    root: string = cwd,
    wrappers: readonly string[] = []
): string | undefined {
    const found = hits(command, cwd, root, wrappers);
    if (found.length === 0) return undefined;
    const lines = found
        .slice(0, SHOWN)
        .map((h) => `${h.name}:${h.at + 1} ${excerpt(h.code, h.column)}${origins(h.code, h.all)}`);
    return lines.join("; ") + (found.length > SHOWN ? `; and ${found.length - SHOWN} more` : "");
}

/** The lines that delete files in code that a command holds itself. */
export const deletingLines = (all: readonly string[], folder: string): Hit[] =>
    all.flatMap((line, at) => {
        const code = line.trim();
        const call = code.length > LONGEST || NO_CALL.test(code) ? null : DELETES.exec(` ${code}`);
        return call ? [{ name: "", at, code, ...placed(call), all, folder }] : [];
    });

/** How many lines before and after a deletion are shown with it, and at how many places. */
const BEFORE = 4;
const AFTER = 1;
const EXCERPTS = 3;
/** The part of a line around its call. It is cut after what must not be shown is out: half a password is not known for one. */
export function shownPart({ code, call }: Hit, mask: (text: string) => string): string {
    const line = mask(code);
    return excerpt(line, Math.max(0, line.indexOf(call)));
}
/** The code around each deletion, since a line alone does not say what it is for: `train.py:5-9 for old in …⏎old.unlink()`. */
export function surroundings(found: readonly Hit[], mask: (text: string) => string): string {
    const parts: { name: string; from: number; to: number; hit: Hit }[] = [];
    for (const hit of found) {
        const from = Math.max(0, hit.at - BEFORE);
        let to = Math.min(hit.all.length - 1, hit.at + AFTER);
        while (to > hit.at && hit.all[to]?.trim() === "") to--;
        const last = parts.at(-1);
        if (last && last.name === hit.name && from <= last.to + 1) last.to = to;
        else parts.push({ name: hit.name, from, to, hit });
    }
    const shown = parts.slice(0, EXCERPTS).map(({ name, from, to, hit }) => {
        const lines = hit.all
            .slice(from, Math.min(to, from + 12) + 1)
            .map((line) => line.trim())
            .filter((line) => line !== "")
            .map((line) => (line === hit.code ? shownPart(hit, mask) : excerpt(mask(line), 0)));
        // Once more as a whole, for values on a line of their own.
        return `${name}:${from + 1}-${to + 1} ${mask(lines.join(" ⏎ "))}${mask(origins(hit.code, hit.all))}`;
    });
    return shown.join("; ") + (parts.length > EXCERPTS ? `; and ${parts.length - EXCERPTS} more places` : "");
}

/** The texts in quotes that the code around the first deletions uses, also by way of a name: `out = Path("runs/a")`. */
export function literals(found: readonly Hit[]): { text: string; folder: string }[] {
    const texts = new Map<string, string>();
    for (const { at, all, folder } of found.slice(0, SHOWN)) {
        const names = new Set<string>();
        const take = (line: string): void => {
            if (line.length > LONGEST) return;
            for (const [, text = ""] of line.matchAll(/["'`]([^"'`\n]{1,200})["'`]/g)) texts.set(text, folder);
            for (const name of line.replace(/["'`][^"'`\n]*["'`]/g, " ").match(/[A-Za-z_]\w*/g) ?? []) names.add(name);
        };
        all.slice(Math.max(0, at - BEFORE), at + 1).forEach(take);
        const assigned = all.slice(0, 5000).filter((line) => line.length <= LONGEST && ASSIGNS.test(line));
        for (let round = 0; round < 2; round++)
            for (const line of assigned) if (names.has(ASSIGNS.exec(line)?.[1] ?? "")) take(line);
    }
    return [...texts].map(([text, folder]) => ({ text, folder }));
}

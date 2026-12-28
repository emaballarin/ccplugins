/**
 * What came from outside in this session. Where a download says what it writes, that is what arrived; where it does not, the
 * time tells: files that appeared or changed while it ran. Subagents' commands count as well.
 */
import { statSync } from "node:fs";
import { basename, dirname, resolve } from "node:path";
import { follow, FRESH, type Run } from "./shell-tree.ts";

/** A download in the background ends unseen; it is taken to run for this long. */
const BACKGROUND_MS = 3_600_000;
const KEPT = 200;

export interface Place {
    path: string;
    /** Somewhere in that folder, as an archive is unpacked, instead of there itself. */
    loose: boolean;
}
interface Arrival {
    command: string;
    session: string;
    from: number;
    to?: number;
    /** Where it puts what it brings; undefined if the command does not say. */
    places: Place[] | undefined;
    /** It makes whole folders of what it brings, so what stands in them later runs among it. */
    tree: boolean;
    /** It may have ended long before the end that is taken for it. */
    background: boolean;
}
interface State {
    arrivals: Map<string, Arrival>;
    /** What the agent wrote itself. */
    written: Set<string>;
}
const KEY = Symbol.for("ccplugins.arrivals");
const holder = globalThis as unknown as Record<symbol, State | undefined>;
const state = (): State => (holder[KEY] ??= { arrivals: new Map(), written: new Set() });

/** Whether a program brings something in, and if so, whether as a folder. */
export function brings({ name, args, writes, source }: Run): "file" | "tree" | undefined {
    const words = args.map((a) => a.text);
    const plain = words.filter((w) => !w.startsWith("-"));
    const has = (form: RegExp): boolean => words.some((w) => form.test(w));
    if (name === "curl")
        return writes.length > 0 || has(/^-(?!-)\w*[oO]|^--(?:output(?:=|$)|remote-name)/) ? "file" : undefined;
    if (name === "wget") return has(/^-(?!-)\w*O-?$/) && has(/^(?:-|-\w*O-)$/) ? undefined : "file";
    if (/^(?:aria2c|axel|gdown)$/.test(name)) return "file";
    // Without a folder of its own, it goes to a cache.
    if (/^(?:hf|huggingface-cli)$/.test(name))
        return words.includes("download") && has(/^--local-dir(?:=|$)/) ? "tree" : undefined;
    if (name === "git") {
        const at = words.findIndex((w, i) => !w.startsWith("-") && !/^-[Cc]$/.test(words[i - 1] ?? ""));
        if (words[at] === "submodule") return has(/^(?:add|update)$/) ? "tree" : undefined;
        // One of a folder on this machine is a copy.
        const remote = args.slice(at + 1).some((a) => !a.known || /^(?!file:)[^\s/]+:/.test(a.text));
        return words[at] === "clone" && remote ? "tree" : undefined;
    }
    if (name === "gh")
        return (
            words.join(" ").includes("repo clone") ? "tree"
            : has(/^download$/) ? "file"
            : undefined
        );
    // A copy made on this machine: `tar c … | tar x`.
    if (/^(?:(?:bsd)?tar|git)$/.test(source?.name ?? "")) return undefined;
    if (/^(?:bsd)?tar$/.test(name))
        return has(/^--(?:extract|get)$/) || /^-?[a-zA-Z]*x/.test(words[0] ?? "") ? "tree" : undefined;
    if (name === "unzip") return has(/^-\w*[ltvZ]/) ? undefined : "tree";
    if (/^(?:7z[ar]?|unrar)$/.test(name)) return /^[ex]$/.test(plain[0] ?? "") ? "tree" : undefined;
    if (/^(?:scp|rsync|rclone)$/.test(name))
        return plain.slice(0, -1).some((w) => /^[^/]*:/.test(w)) ? "tree" : undefined;
    return undefined;
}

/** Where a program puts what it brings, or undefined where its arguments do not say. */
export function puts(run: Run): Place[] | undefined {
    const { name, args, folder } = run;
    if (folder === undefined || args.some((a) => !a.known)) return undefined;
    const words = args.map((a) => a.text);
    const after = (option: RegExp): string | undefined => {
        const at = words.findIndex((w) => option.test(w));
        return at < 0 ? undefined : words[at + 1];
    };
    const at = (path: string, loose = false): Place => ({ path: follow(folder, path) ?? FRESH, loose });
    const some = (places: Place[]): Place[] | undefined => (places.length > 0 ? places : undefined);
    const addresses = words.filter((w) => /^\w+:\/\//.test(w)).map((w) => basename(w.replace(/[?#].*$/, "")));
    if (name === "curl") {
        const named = words.flatMap((w, i) =>
            /^(?:-(?!-)\w*o|--output)$/.test(words[i - 1] ?? "") ? [at(w)]
            : w.startsWith("--output=") ? [at(w.slice(9))]
            : []
        );
        const own = words.some((w) => /^(?:-(?!-)\w*O\w*|--remote-name(?:-all)?)$/.test(w));
        const written = run.writes.flatMap((w) => (w.known ? [at(w.text)] : []));
        return some([...named, ...(own ? addresses.map((w) => at(w)) : []), ...written]);
    }
    if (name === "wget") {
        if (words.some((w) => /^(?:-(?!-)\w*[rmPi]\w*|--(?:recursive|mirror|directory-prefix|input-file).*)$/.test(w)))
            return undefined;
        const named = after(/^(?:-(?!-)\w*O|--output-document)$/);
        return some(named === undefined ? addresses.map((w) => at(w)) : [at(named)]);
    }
    const local = after(/^--local-dir$/);
    if (/^(?:hf|huggingface-cli)$/.test(name)) return local === undefined ? undefined : [at(local)];
    if (name === "git" && words.includes("submodule")) return undefined;
    if (name === "git" || (name === "gh" && words.includes("clone"))) {
        const clone = words.indexOf("clone");
        const from = words.findIndex((w, i) => i > clone && !w.startsWith("-") && /[/:]/.test(w));
        const to = words[from + 1];
        if (from < 0) return undefined;
        const base = words
            .slice(0, clone)
            .reduce((dir, w, i) => (w === "-C" ? resolve(dir, words[i + 1] ?? ".") : dir), folder);
        const name = to && !to.startsWith("-") ? to : basename(words[from] ?? "").replace(/\.git$/, "");
        return [at(resolve(base, name))];
    }
    if (/^(?:(?:bsd)?tar|unzip|unrar)$/.test(name)) return [at(after(/^(?:-C|--directory|-d)$/) ?? ".", true)];
    return undefined;
}

/** Note a command that is about to run, if it brings something in. */
export function noteStart(id: string, session: string, command: string, runs: readonly Run[], now = Date.now()): void {
    const { arrivals, written } = state();
    const bringing = runs.filter((run) => brings(run) !== undefined);
    for (const run of runs)
        if (!bringing.includes(run) && run.folder)
            for (const w of run.writes) if (w.known) written.add(resolve(run.folder, w.text));
    if (bringing.length === 0) return;
    // Under what name `mktemp` makes a folder, only the time can tell.
    const places = bringing.map(puts).map((all) => (all?.some((p) => p.path.startsWith(FRESH)) ? undefined : all));
    // What a download writes over is the agent's own no longer.
    for (const place of places.flat()) if (place) written.delete(place.path);
    arrivals.set(id, {
        command,
        session,
        from: now,
        places: places.includes(undefined) ? undefined : (places.flat() as Place[]),
        tree: bringing.some((run) => brings(run) === "tree"),
        background: bringing.some((run) => run.background),
    });
    if (arrivals.size > KEPT) arrivals.delete(arrivals.keys().next().value as string);
}
/** Note that its call has ended. One in the background goes on. */
export function noteEnd(id: string, background: boolean, now = Date.now()): void {
    const arrival = state().arrivals.get(id);
    if (!arrival || arrival.to !== undefined) return;
    arrival.background ||= background;
    arrival.to = arrival.background ? now + BACKGROUND_MS : now;
}
/** At the end of a session's turn, a call without an answer was refused or broken off. */
export function endTurn(session: string, now = Date.now()): void {
    for (const [id, arrival] of state().arrivals)
        if (arrival.session === session && arrival.to === undefined) noteEnd(id, false, now);
}
export function noteWritten(path: string): void {
    state().written.add(resolve(path));
}
export function forgetArrivals(): void {
    holder[KEY] = undefined;
}

export interface Arrived {
    path: string;
    command: string;
    background: boolean;
}
/** The outermost part of `path` that arrived with a download, and the command that brought it. */
export function arrival(path: string): Arrived | undefined {
    const { arrivals, written } = state();
    if (arrivals.size === 0) return undefined;
    let found: Arrived | undefined;
    for (let at = resolve(path); dirname(at) !== at; at = dirname(at)) {
        try {
            const info = statSync(at, { throwIfNoEntry: false });
            if (!info || (!info.isDirectory() && written.has(at))) continue;
            const times = info.isDirectory() ? [info.birthtimeMs] : [info.birthtimeMs, info.mtimeMs, info.ctimeMs];
            const by = [...arrivals.values()].find(
                (a) =>
                    (a.tree || !info.isDirectory()) &&
                    times.some((t) => t >= a.from && t <= (a.to ?? Date.now())) &&
                    (!a.places ||
                        a.places.some((p) =>
                            p.loose ? at.startsWith(`${p.path}/`) || at === p.path : `${at}/`.startsWith(`${p.path}/`)
                        ))
            );
            if (by) found = { path: at, command: by.command, background: by.background };
        } catch {
            return found; // a word that is no path
        }
    }
    return found;
}

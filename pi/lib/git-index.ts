/**
 * What git holds, read from the index file of a repository. Git itself is not asked: a repository can name programs that it
 * then starts (filters, hooks, a remote for missing objects), and here the repository may be anybody's.
 */
import { statSync } from "node:fs";
import { join, resolve } from "node:path";
import { readAtMost } from "./read-at-most.ts";

export interface Held {
    seconds: number;
    nanos: number;
    size: number;
}
const LARGEST = 64 << 20;

/** The entries of an index whose hashes have `hash` bytes, or undefined if it does not read as one. */
function entries(buffer: Buffer, hash: number): Map<string, Held> | undefined {
    const end = buffer.length - hash;
    if (end < 12 || buffer.toString("latin1", 0, 4) !== "DIRC") return undefined;
    const version = buffer.readUInt32BE(4);
    if (version < 2 || version > 4) return undefined;
    const held = new Map<string, Held>();
    let at = 12;
    let last = "";
    let letters = 0;
    for (let left = buffer.readUInt32BE(8); left > 0; left--) {
        let from = at + 42 + hash;
        if (from + 2 > end) return undefined;
        const flags = buffer.readUInt16BE(from - 2);
        let planned = false; // `git add -N`: the name only
        if (flags & 0x4000) {
            planned = (buffer.readUInt16BE(from) & 0x2000) !== 0;
            from += 2;
        }
        let same = 0;
        if (version === 4) {
            // The name begins as the one before, less so many bytes.
            let byte = buffer[from++] ?? 0;
            let less = byte & 127;
            while (byte & 128) {
                byte = buffer[from++] ?? 0;
                less = (less + 1) * 128 + (byte & 127);
            }
            same = last.length - less;
            if (same < 0) return undefined;
        }
        const stop = buffer.indexOf(0, from);
        if (stop < 0 || stop > end) return undefined;
        const name = last.slice(0, same) + buffer.toString("latin1", from, stop);
        // Names that begin as the one before can grow out of all proportion.
        letters += name.length;
        if (letters > LARGEST) return undefined;
        const kind = buffer.readUInt32BE(at + 24) >>> 12;
        // Files and links; no folders, no repositories within, and nothing in the middle of a merge.
        if (!planned && (kind === 8 || kind === 10) && (flags & 0x3000) === 0)
            held.set(Buffer.from(name, "latin1").toString(), {
                seconds: buffer.readUInt32BE(at + 8),
                nanos: buffer.readUInt32BE(at + 12),
                size: buffer.readUInt32BE(at + 36),
            });
        at = version === 4 ? stop + 1 : at + ((stop - at + 8) & ~7);
        last = version === 4 ? name : "";
    }
    while (at < end) {
        // The rest of a split index stands in another file.
        if (at + 8 > end || buffer.toString("latin1", at, at + 4) === "link") return undefined;
        at += 8 + buffer.readUInt32BE(at + 4);
    }
    return at === end ? held : undefined;
}

/** The files of the repository at `top` as git last saw them, by name, or undefined if that cannot be told. */
export function heldByGit(top: string): Map<string, Held> | undefined {
    try {
        const own = join(top, ".git");
        const link =
            statSync(own).isFile() ? /^gitdir: (.+)$/m.exec(readAtMost(own, 4096)?.toString() ?? "")?.[1] : own;
        if (!link) return undefined;
        const file = join(resolve(top, link), "index");
        if (!statSync(file, { throwIfNoEntry: false })) return new Map();
        const buffer = readAtMost(file, LARGEST);
        if (!buffer) return undefined;
        return entries(buffer, 20) ?? entries(buffer, 32);
    } catch {
        return undefined;
    }
}

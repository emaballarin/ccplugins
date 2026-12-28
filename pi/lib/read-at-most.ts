import { closeSync, constants, fstatSync, openSync, readSync, statSync } from "node:fs";

/**
 * What a regular file holds, or undefined if there is none or it is larger than `most` bytes. It reads no more than the size
 * that the file states: some of the kernel's say 0 and have no end, and any folder can hold a link to one.
 */
export function readAtMost(path: string, most: number): Buffer | undefined {
    if (!statSync(path, { throwIfNoEntry: false })?.isFile()) return undefined;
    const file = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK);
    try {
        const info = fstatSync(file);
        if (!info.isFile() || info.size > most) return undefined;
        const buffer = Buffer.alloc(info.size);
        let at = 0;
        for (let read = 1; read > 0 && at < buffer.length; at += read)
            read = readSync(file, buffer, at, buffer.length - at, null);
        return buffer.subarray(0, at);
    } finally {
        closeSync(file);
    }
}

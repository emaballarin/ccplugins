/** What the shell reader needs to know about folders, asked of the file system. */
import { existsSync, lstatSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const attempt = <T>(f: () => T, otherwise: T): T => {
  try {
    return f();
  } catch {
    return otherwise;
  }
};

/** The file that Pi's file tools take a path for: `~`, a `file://` address, or relative to the session's folder. */
export function toolPath(path: string, cwd: string): string {
  if (path.startsWith("file://")) return attempt(() => fileURLToPath(path), path); // a broken one fails in the tool
  return resolve(cwd, path.replace(/^~(?=\/|$)/, homedir()));
}

/** Whether git, run in this folder, uses the folder's own `.git`. It looks for that before anything else. */
export const isRepository = (folder: string): boolean => existsSync(join(folder, ".git"));

/** Where a file at this path, which need not exist, really lies. */
export function realPath(path: string): string {
  for (let part = path; ; part = dirname(part)) {
    const real = attempt(() => realpathSync(part), undefined);
    if (real !== undefined) return join(real, relative(part, path));
    if (dirname(part) === part) return path;
  }
}

/** Whether a symbolic link takes a file at this path, which need not exist, somewhere else. */
export function leadsElsewhere(path: string): boolean {
  // The deepest part that exists decides. A link that leads nowhere yet exists for lstat only.
  for (let part = path; ; part = dirname(part)) {
    if (attempt(() => lstatSync(part) !== undefined, false)) return attempt(() => realpathSync(part) !== part, true);
    if (dirname(part) === part) return false;
  }
}

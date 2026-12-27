/**
 * Compares the reader with bash on random command lines: whatever bash runs must be what the reader has read, and so must
 * every file it creates. Bash finds no program (PATH leads nowhere), so every command ends in a handler that writes its
 * words down; so do the built-in commands that rules often allow. Each line runs in an empty folder of its own.
 * Not compared: what a pattern matches, and where a path leads. READER_CASES and READER_SEED change the draw.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { readShell } from "../lib/shell-reader.ts";

const COMMON = ["p", "q", "p q", " ", " ", " ", "'", '"', "a b", "'a b'", '"a b"', "\n"];
const RARE = ["\t", "\\", "\\\n", " \\\n", "#", " # ", "$", "`", "|", "||", "&", "&&", ";", ";;", ">", ">>", "<", "<<", "<<-", "<<<", ">&", "&>", "2>", "2>&1", " <<'E'", " <<E", "\nE\n", "E", "=", "+=", "x=", "*", "?", "[", "]", "[a]", "{", "}", "{}", "{a,b}", ",", "(", ")", "!", "~", "~+", "~-", "-", "$HOME", "${HOME}", "$x", "$(q)", "`q`", "$'", "$'\\''", '$"', "%", "^", "\r", "\f", "\u00a0", "é", "if", "then", "fi", "time", "in", "for", "2", "x[0]=", "{x}<", " <<E\n`q`\nE\n", " <<E\nq\nE\n", " <<'E'\nq\n E\nq\nE\n", " <<-'E'\n\tq\n\tE\n", " <<-E\nq\n\t E\n\tE\n", " <<'E' q\n'\nE\n", "\\;", "\\'", '\\"', "\\$", "\\#", "\\ "];
const FIRST = ["p", "p", "p", "q", "echo", "printf", "cd", "true", "[", "", "#", "p > f;", "p >> g 2>&1 |"];
const cases = Number(process.env.READER_CASES ?? 4000);
let seed = Number(process.env.READER_SEED ?? 1);
const random = () => {
  seed = (Math.imul(seed, 1103515245) + 12345) >>> 0;
  return ((seed >>> 8) & 0x7fffff) / 0x800000;
};
const pick = <T>(list: readonly T[]): T => list[Math.floor(random() * list.length)] as T;

const folder = mkdtempSync(join(tmpdir(), "reader-"));
after(() => rmSync(folder, { recursive: true, force: true }));
const HOME = "/H";
const settle = (text: string) => text.replaceAll(/\$\{HOME\}|\$HOME/g, HOME).replace(/^~(?=\/|$)/, HOME);

test("bash runs nothing that was not read", () => {
  const lines: string[] = [];
  while (lines.length < cases) {
    const line = `${pick(FIRST)} ${Array.from({ length: 1 + Math.floor(random() * 9) }, () => (random() < 0.6 ? pick(COMMON) : pick(RARE))).join("")}`;
    if (!line.includes("$?") && "pieces" in readShell(line)) lines.push(line); // the value of `$?` is not known here
  }
  lines.forEach((_, i) => mkdirSync(join(folder, "runs", String(i + 1)), { recursive: true }));
  // One bash runs them all, each in a subshell that starts afresh and parses its own line.
  writeFileSync(join(folder, "lines"), lines.map((l) => `${l}\0`).join(""));
  const driver = `
    for name in echo printf cd true [ test; do builtin eval "$name() { command_not_found_handle $name \\"\\$@\\"; }"; done
    # One write per entry, which a line end would split: the parts of a pipe write at the same time.
    command_not_found_handle() { local out; builtin printf -v out '%s\\1' "$@"; builtin printf '%s\\2' "\${out//$'\\n'/$'\\3'}" >> "$LOG.$N"; }
    N=0
    while IFS= builtin read -r -d '' line; do
      N=$((N + 1)); : > "$LOG.$N"
      ( set -f; builtin cd "$RUNS/$N"; eval "$line"; wait ) < /dev/null > /dev/null 2>&1
    done < "$LINES_FILE"`;
  const run = spawnSync("/bin/bash", ["--norc", "--noprofile", "-c", driver], { cwd: folder, env: { PATH: "/nonexistent", HOME, LOG: join(folder, "log"), LINES_FILE: join(folder, "lines"), RUNS: join(folder, "runs") }, encoding: "utf8", timeout: 600_000 });
  assert.equal(run.status, 0, run.stderr.slice(-500));
  let ran = 0;
  lines.forEach((line, i) => {
    const reading = readShell(line);
    assert.ok("pieces" in reading);
    const read = new Set(reading.pieces.map((p) => p.words.map((w) => settle(w.text)).join("\x01")));
    for (const entry of readFileSync(join(folder, `log.${i + 1}`), "utf8").replaceAll("\x03", "\n").split("\x02").slice(0, -1)) {
      ran++;
      const words = entry.slice(0, -1).split("\x01").map(settle).join("\x01");
      assert.ok(read.has(words), `${JSON.stringify(line)}\n  bash ran ${JSON.stringify(words.split("\x01"))}\n  read ${JSON.stringify([...read].map((r) => r.split("\x01")))}`);
    }
  });
  lines.forEach((line, i) => {
    const reading = readShell(line);
    const files = new Set("pieces" in reading ? reading.pieces.flatMap((p) => p.files.map((f) => f.text)) : []);
    for (const made of readdirSync(join(folder, "runs", String(i + 1)))) assert.ok(files.has(made), `${JSON.stringify(line)}\n  bash made the file ${JSON.stringify(made)}, read ${JSON.stringify([...files])}`);
  });
  assert.ok(ran > cases / 2, `only ${ran} commands ran in ${cases} lines`);
});

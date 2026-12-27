/**
 * Reads the part of bash that can be read with certainty: literal words, pipes and lists, redirections to literal files
 * and heredocs without expansions. Everything else (variables, assignments, substitutions, loops, brace expansion, odd quoting) is
 * not read, and the caller sends the command to a reviewer. The list says what is understood, never what is dangerous,
 * so that something forgotten costs a review and not a wrong approval. Pure.
 */
import { resolve } from "node:path";

export interface Word {
  /** The word as the program receives it; `~`, `$HOME` and `$?` are left as written. */
  text: string;
  /** The word as written. */
  raw: string;
  /** Whether bash replaces it by the names of matching files. */
  glob: boolean;
}
export interface Piece {
  /** What joins it to the piece before; "" for the first. A line end counts as `;`. */
  joint: "" | ";" | "&" | "&&" | "||" | "|" | "|&";
  words: Word[];
  /** Files it redirects from or to. */
  files: Word[];
}
export type Reading = { pieces: Piece[] } | { unread: string };

const RESERVED = new Set("if then else elif fi for while until do done case esac select function time coproc in [[ ]] { } !".split(" "));
/** Longest word that is read, so that no check below takes long. */
const LONGEST = 10_000;
/** Variables that may stand in front of a command: their values can neither load code nor hide anything. */
const HARMLESS = /^(?:LC_[A-Z]+|LANG|LANGUAGE|TZ|NO_COLOR|FORCE_COLOR|COLUMNS|CI|GIT_OPTIONAL_LOCKS|PYTHONDONTWRITEBYTECODE|PYTHONUNBUFFERED)=[\w.,:/@+-]*$|^(?:GIT_|MAN)?PAGER=cat$/;
const PLAIN = /[A-Za-z0-9_./:,+@%^=-]+/y;
const VARIABLE = /\$(?:\?|HOME(?![A-Za-z0-9_])|\{HOME\})/y;
const REDIRECT = /(\d*)(>>|>\||>&|<<<|<<-|<<|>|<)|(&>>?)/y;
const HEREDOC = /[ \t]*(?:'([A-Za-z_]\w*)'|"([A-Za-z_]\w*)"|([A-Za-z_]\w*))(?=[ \t\n;|&>]|$)/y;

class Unread extends Error {}
const stop = (why: string): never => {
  throw new Unread(why);
};

class Reader {
  private at = 0;
  private readonly pieces: Piece[] = [];
  private piece: Piece = { joint: "", words: [], files: [] };
  private heredoc: { end: string; literal: boolean; tabs: boolean } | undefined;
  private readonly source: string;
  constructor(source: string) {
    this.source = source;
  }

  private take(pattern: RegExp): RegExpExecArray | undefined {
    pattern.lastIndex = this.at;
    const m = pattern.exec(this.source);
    if (!m) return undefined;
    this.at += m[0].length;
    return m;
  }

  private close(joint: Piece["joint"]): void {
    const { words, files } = this.piece;
    if (words.length > 0) this.pieces.push(this.piece);
    else if (files.length > 0) stop("redirects without a command");
    // A line end after an operator, or an empty line, changes nothing.
    if (words.length > 0 || this.piece.joint === "") this.piece = { joint: this.pieces.length > 0 ? joint : "", words: [], files: [] };
  }

  read(): Piece[] {
    const s = this.source;
    // biome-ignore lint/suspicious/noControlCharactersInRegex: control characters are what this looks for
    if (/[\x00-\x08\x0b-\x1f\x7f]/.test(s)) stop("holds control characters");
    while (this.at < s.length) {
      if (this.take(/[ \t]+/y)) continue;
      // A line continued between two words. Before a `#`, or inside a word, readers of bash disagree.
      if (this.at > 0 && /[ \t]/.test(s[this.at - 1] as string) && this.take(/\\\n[ \t]*(?![ \t#\\\n]|$)/y)) {
        if (this.heredoc) stop("continues a line that starts a heredoc");
        continue;
      }
      const c = s[this.at];
      if (c === "\n") {
        this.at++;
        this.close(";");
        if (this.heredoc) this.body(this.heredoc);
        continue;
      }
      if (c === "#") {
        if (this.take(/#[^\n]*/y)?.[0].includes("\\")) stop("has a backslash in a comment");
        continue;
      }
      const operator = this.take(/&&|\|\||\|&|\||;(?![;&])|&(?![&>])/y);
      if (operator) {
        if (this.piece.words.length === 0) stop("has an operator without a command");
        this.close(operator[0] as Piece["joint"]);
      } else if (!this.redirect()) this.word();
    }
    this.close(";");
    if (this.heredoc) stop("has an unfinished heredoc");
    return this.pieces;
  }

  private redirect(): boolean {
    const m = this.take(REDIRECT);
    if (!m) return false;
    const operator = m[2] ?? m[3];
    if (operator === ">&") {
      if (!this.take(/[012](?=[ \t\n;|&]|$)/y)) stop("redirects in an unusual way");
    } else if (operator === "<<" || operator === "<<-") {
      if (this.heredoc) stop("has two heredocs on a line");
      const end = this.take(HEREDOC) ?? stop("has an unusual heredoc");
      this.heredoc = { end: (end[1] ?? end[2] ?? end[3]) as string, literal: end[3] === undefined, tabs: operator === "<<-" };
    } else {
      this.take(/[ \t]+/y);
      const file = this.scan();
      if (file.glob || file.text === "") stop("redirects to a pattern");
      if (operator !== "<<<") this.piece.files.push(file);
    }
    return true;
  }

  private body({ end, literal, tabs }: { end: string; literal: boolean; tabs: boolean }): void {
    this.heredoc = undefined;
    for (;;) {
      if (this.at >= this.source.length) stop("has an unfinished heredoc");
      const line = (this.take(/[^\n]*/y) as RegExpExecArray)[0];
      this.at++;
      if ((tabs ? line.replace(/^\t+/, "") : line) === end) return;
      if (!literal && /[$`\\]/.test(line)) stop("has a heredoc that the shell expands");
    }
  }

  private word(): void {
    const word = this.scan();
    const { words } = this.piece;
    if (words.length === 0) {
      if (RESERVED.has(word.raw)) stop("uses shell syntax beyond simple commands");
      if (/^[A-Za-z_]\w*(?:\[|\+?=)/.test(word.raw)) {
        if (!HARMLESS.test(word.raw)) stop("sets variables");
        if (/[ \t]*(?:[\n;|&]|$)/y.test(this.source.slice(this.at))) stop("sets variables");
        return;
      }
      if (word.glob || word.raw.includes("$")) stop("computes the name of a command");
    }
    words.push(word);
  }

  private scan(): Word {
    const s = this.source;
    const start = this.at;
    let text = "";
    let glob = false;
    while (this.at < s.length && !/[ \t\n;|&<>]/.test(s[this.at] as string)) {
      if (this.at - start > LONGEST) stop("has a very long word");
      const c = s[this.at] as string;
      const plain = this.take(PLAIN);
      if (plain) text += plain[0];
      else if (c === "'") text += this.literal(text, (this.take(/'([^']*)'/y) ?? stop("has an open quote"))[1] as string);
      else if (c === '"') text += this.quoted(text);
      else if (c === "$") text += this.variable(text);
      else if (c === "\\") text += this.literal(text, (this.take(/\\([();!*?$"'|&])/y) ?? stop("has unusual backslashes"))[1] as string);
      else if (c === "~") {
        const first = this.at === start;
        if (first ? !/^~(?:\/|(?=[ \t\n;|&<>]|$))/.test(s.slice(this.at)) : text === "" || /[=:]/.test(s[this.at - 1] as string)) stop("uses `~` in an unusual way");
        this.at++;
        text += c;
      } else if (this.at === start && this.take(/\[(?=[ \t])/y)) text += c;
      else if (c === "*" || c === "?" || c === "[") {
        if (/(?:^|\/)\.[^/]*$/.test(text)) stop("has a pattern that reaches hidden files");
        text += (this.take(/[*?]|\[[A-Za-z0-9_.-]+\]/y) ?? stop("has an unusual pattern"))[0];
        glob = true;
      } else if (this.take(/\{\}/y)) text += "{}";
      else if (c === "!" || c === "]") {
        this.at++;
        text += c;
      }
      else stop("uses shell syntax beyond simple commands");
    }
    if (this.at === start) stop("uses shell syntax beyond simple commands");
    if (text.length > LONGEST) stop("has a very long word");
    if (/^\$(?:HOME|\{HOME\})[^/]/.test(text)) stop("uses `$HOME` inside a word");
    if (this.heredoc && s.slice(start, this.at).includes("\n")) stop("continues a line that starts a heredoc");
    return { text, raw: s.slice(start, this.at), glob };
  }

  /** Quoted text. At the start of a word `~` and `$` would look like the home folder below, and are not. */
  private literal(before: string, text: string): string {
    if (before === "" && /^[~$]/.test(text)) stop("quotes a `~` or `$` at the start of a word");
    return text;
  }

  /** `$?` anywhere, `$HOME` only where a path starts. */
  private variable(before: string): string {
    const name = (this.take(VARIABLE) ?? stop("uses variables or substitutions"))[0];
    if (name !== "$?" && before !== "") stop("uses `$HOME` inside a word");
    return name;
  }

  private quoted(before: string): string {
    let text = "";
    this.at++;
    for (;;) {
      const plain = this.take(/(?:[^"$`\\]|\\[^"$`\\\n])+/y);
      if (plain) text += this.literal(before + text, plain[0]);
      else if (this.take(/"/y)) return text;
      else if (this.take(/\$(?=["|) /])/y)) text += "$";
      else {
        const escaped = this.take(/\\(["$`\\])/y);
        text += escaped ? this.literal(before + text, escaped[1] as string) : this.variable(before + text);
      }
    }
  }
}

/** The commands in `source`, or why it could not be read. */
export function readShell(source: string): Reading {
  try {
    return { pieces: new Reader(source).read() };
  } catch (e) {
    if (e instanceof Unread) return { unread: e.message };
    throw e;
  }
}

/** A piece without its redirections, as the permission rules see it. */
export const pieceText = (piece: Piece): string => piece.words.map((w) => w.raw).join(" ");

// ── Pieces that can only read and print ─────────────────────────────────────

const FIND_OPTIONS = new Set(
  "-H -P -name -iname -path -ipath -wholename -iwholename -regex -iregex -regextype -type -xtype -maxdepth -mindepth -depth -newer -mtime -mmin -atime -amin -ctime -cmin -size -empty -not -a -and -o -or -print -print0 -printf -prune -quit -xdev -mount -user -group -links -executable -readable -writable -follow".split(" "),
);
const SORT_OPTION = /^-(?:[bdfgiMhnRrVcCsuz]+|[bdfgiMhnRrVsuz]*k[\d.,bdfgiMhnRrV]*|t.?|-(?:reverse|numeric-sort|unique|human-numeric-sort|version-sort|general-numeric-sort|ignore-case|zero-terminated))$/;
/** Not `-R`, which follows links out of the folder it searches. */
const GREP_OPTION = /^-(?:[abcEFGhHiIlLnoPqrsvwxzZ]+|[abcEFGhHiIlLnoPqrsvwxzZ]*[ABCm]\d*|\d+|-(?:include|exclude|exclude-dir|color|colour|max-count|context|after-context|before-context)=.*|-(?:count|quiet|silent|recursive|line-number|ignore-case|invert-match|word-regexp|files-with-matches|files-without-match|only-matching|no-filename|with-filename|no-messages|fixed-strings|extended-regexp|perl-regexp|text|null|color|colour))$/;
const isOption = (t: string) => t.length > 1 && t.startsWith("-");

function find(args: string[]): boolean {
  return args.every((t) => !isOption(t) || FIND_OPTIONS.has(t) || /^-newer[aBcmt]{2}$/.test(t) || /^-\d+[a-zA-Z]?$/.test(t));
}

function grep(args: string[]): boolean {
  for (let i = 0; i < args.length; i++) {
    const t = args[i] as string;
    if (t === "--") return true;
    if (/^-[abcEFGhHiIlLnoPqrsvwxzZ]*e$|^--(?:include|exclude|exclude-dir|max-count|context|after-context|before-context)$/.test(t)) i++; // its value follows, whatever it looks like
    else if (isOption(t) && !GREP_OPTION.test(t)) return false;
  }
  return true;
}

/** `[ … ]` and `test …` of one to three words, the cases that have one reading only. */
function condition(name: string, args: string[]): boolean {
  let rest = args;
  if (name === "[") {
    if (rest.at(-1) !== "]") return false;
    rest = rest.slice(0, -1);
  }
  if (rest.length > 1 && rest[0] === "!") rest = rest.slice(1);
  if (rest.length === 2) return /^-[abcdefghkLnNOGprsStuwxz]$/.test(rest[0] as string);
  return rest.length === 1 || (rest.length === 3 && /^(?:==?|!=|-nt|-ot|-ef|-eq|-ne|-lt|-le|-gt|-ge)$/.test(rest[1] as string));
}

/** printf with ordinary conversions only: `-v` and `%n` would set a variable. */
function printf([format]: string[]): boolean {
  return format !== undefined && !format.startsWith("-") && !format.replaceAll(/%%|%[-+ #0-9.]*[hlLjzt]*[diouxXeEfFgGcsbq]/g, "").includes("%");
}

const ADDRESS = String.raw`(?:\d+|\$|/(?:\\[^\n]|[^/\\\n])*/)`;
const SED_COMMAND = new RegExp(String.raw`^\s*(?:${ADDRESS}(?:\s*,\s*[+~]?${ADDRESS})?\s*!?\s*)?(?:[pdq=n]|s([/|#,@:!])(?:\\[^\n]|(?!\1)[^\\\n])*\1(?:\\[^\n]|(?!\1)[^\\\n])*\1[gpIi0-9]*)\s*$`);
/** Whether `char` stands between a `[` and a later `]`: sed may take it for a plain character there, and end a command elsewhere. */
function bracketed(script: string, char: string): boolean {
  const open = script.indexOf("[");
  const found = open < 0 ? -1 : script.indexOf(char, open + 1);
  return found >= 0 && found < script.lastIndexOf("]");
}
/** One sed command that prints, deletes or substitutes: no `w`, `r` or `e`, and no `s///w` or `s///e`. */
function tame(command: string): boolean {
  const m = SED_COMMAND.exec(command);
  return m !== null && !bracketed(command, "/") && !(m[1] && bracketed(command, m[1]));
}
function sed(args: string[]): boolean {
  const scripts: string[] = [];
  const operands: string[] = [];
  let explicit = false;
  for (let i = 0; i < args.length; i++) {
    const t = args[i] as string;
    if (t === "-e") {
      explicit = true;
      scripts.push(args[++i] ?? "");
    } else if (!isOption(t)) operands.push(t);
    else if (!/^-[nErsuz]+$/.test(t)) return false;
  }
  if (!explicit) scripts.push(operands[0] ?? "");
  return scripts.every((s) => tame(s) || (s.includes(";") && !bracketed(s, ";") && s.split(";").every((c) => c.trim() === "" || tame(c)) && s.replace(/[;\s]/g, "") !== ""));
}

const FORMS: Readonly<Record<string, (args: string[]) => boolean>> = {
  find,
  sed,
  printf,
  grep,
  egrep: grep,
  fgrep: grep,
  echo: () => true,
  sort: (args) => args.every((t) => !isOption(t) || SORT_OPTION.test(t)),
  test: (args) => condition("test", args),
  "[": (args) => condition("[", args),
};

/** Whether a piece can only read files and print. `concern` has seen to it that no pattern turns into an option. */
export function onlyReads({ words }: Piece): boolean {
  const [name, ...args] = words;
  const form = name && name.raw === name.text ? FORMS[name.text] : undefined;
  if (!form || (name?.text === "sed" && args.find((w) => !isOption(w.text))?.glob)) return false; // a pattern as the script
  return form(args.map((w) => w.text));
}

// ── The whole command ───────────────────────────────────────────────────────

export interface Place {
  /** The session's folder, where the command starts. */
  cwd: string;
  home: string;
  /** Whether git, run there, uses that folder's own `.git`, which nothing writes without a person's consent. */
  repository: boolean;
  /** Whether a path lies in the memory of another project. */
  foreignMemory?(path: string): boolean;
  /** Whether CDPATH is set, so that `cd x` may lead elsewhere. */
  cdpath?: boolean;
  /** Whether a symbolic link takes a file at this path, which need not exist, somewhere else. */
  leadsElsewhere(path: string): boolean;
}

/** Commands that show names, not contents. */
const NAMES_ONLY = new Set("cd ls find tree du df stat file pwd echo printf test [ basename dirname realpath readlink".split(" "));
/** Commands without a harmful option: a pattern may match a file called `-x` or `--y=z`, which they take for one. */
const SAFE_WITH_ANY_OPTION = new Set("ls cat head tail nl stat grep egrep fgrep echo".split(" "));
/** Options that name a file with a list of further files, which no path rule then sees. GNU programs accept them cut short. */
const TAKES_A_LIST: Readonly<Record<string, RegExp>> = { wc: /^--f/, du: /^--f/, file: /^-[A-Za-z0-9]*f|^--f/, tree: /^--fromf/, md5sum: /^-[a-z]*c|^--c/, sha256sum: /^-[a-z]*c|^--c/, git: /^--pathspec-f/ };
const SEARCHES = new Set(["grep", "egrep", "fgrep", "rg", "diff"]);
/** Commands that may name another project's memory: they only read it. `tree -o` and `file -C` write. */
const SHOWS_FILES = new Set([...[...NAMES_ONLY].filter((n) => n !== "tree" && n !== "file"), ...SAFE_WITH_ANY_OPTION, ...SEARCHES, "sed", "sort", "wc", "cut"]);
const PLAIN_PROC = /^\/proc\/(?:cpuinfo|meminfo|loadavg|uptime|version|stat|mounts)$|^\/dev\/(?:null|zero|stdin|stdout|stderr)$/;
const HOME = /^(?:~|\$HOME|\$\{HOME\})(?=\/|$)/;
const within = (path: string, folder: string) => `${path}/`.startsWith(folder.endsWith("/") ? folder : `${folder}/`);

/** Whether a path goes up only at its start. After a name, `..` leads elsewhere when the name is a link. */
function straight(path: string): boolean {
  const parts = path.split("/").filter((part) => part !== "" && part !== ".");
  const named = parts.findIndex((part) => part !== "..");
  return named < 0 || !parts.slice(named).includes("..");
}

/** Why a word of an allowed piece deserves a look, or undefined. A redirection's file comes without a name. */
function wordConcern({ text, raw, glob }: Word, name: string, base: string, place: Place): string | undefined {
  if (glob && !/^[\w./~]/.test(raw) && !SAFE_WITH_ANY_OPTION.has(name)) return "has a pattern that a file name could turn into an option";
  if (name === "echo" || name === "printf") return undefined; // prints its words
  if (isOption(text)) return /[/~]|\$HOME|\$\{HOME\}/.test(text) ? "gives an option a path" : undefined;
  if (!straight(text)) return "has a path that turns back";
  const path = resolve(base, text.replace(HOME, place.home));
  if ((within(path, "/proc") || within(path, "/dev")) && !PLAIN_PROC.test(path)) return "may read the memory or environment of a process, or a device";
  // The folder that a pattern searches: everything before its first component with a wildcard.
  const from = glob ? resolve(base, text.replace(/[^/]*[*?[].*$/, "").replace(HOME, place.home) || ".") : path;
  if (within(place.home, from) && !NAMES_ONLY.has(name) && (glob || path === from)) return "reads a folder that holds the home folder, closed folders included";
  if (glob && /[*?[].*\//.test(text) && !within(from, base)) return "has a pattern for folders outside the project";
  if ((name === "" || SEARCHES.has(name)) && place.leadsElsewhere(from)) return "goes through a link";
  if (!SHOWS_FILES.has(name) && place.foreignMemory?.(from)) return "may write the memory of another project";
  return undefined;
}

/** Why a piece deserves a look although a rule allows it, or undefined. `base`: the folder it runs in. */
function concern({ words, files }: Piece, base: string, place: Place): string | undefined {
  const name = words[0]?.text ?? "";
  const has = (option: RegExp) => words.some((w) => option.test(w.text));
  if (name === "rg" && has(/^--(?:pre|hostname-bin)(?:=|$)/)) return "makes rg run another program";
  if ((name === "rg" && has(/^-[A-Za-z0-9]*L|^--follow$/)) || (name === "diff" && has(/^-[A-Za-z0-9]*r|^--r/))) return "searches through links";
  if (TAKES_A_LIST[name] && has(TAKES_A_LIST[name])) return "reads files that another file lists";
  if (SEARCHES.has(name) && within(place.home, base)) return "searches the home folder, closed folders included";
  if (name === "git" && has(/^(?:branch|tag)$/) && has(/^-[A-Za-z]*[dDfMC]|^--(?:d|forc|mov|cop)/)) return "may delete or overwrite a branch or a tag";
  if (name === "git" && has(/^remote$/) && has(/^(?:update|show|prune)$|^-[a-z]*[af]|^--(?:au|fe)/)) return "makes git contact another machine";
  if (name === "git" && !(place.repository && base === place.cwd)) return "runs git in a folder that may bring its own settings";
  for (const word of words.slice(1)) {
    const why = wordConcern(word, name, base, place);
    if (why) return why;
  }
  for (const file of files) {
    const why = wordConcern(file, "", base, place);
    if (why) return why;
  }
  return undefined;
}

export interface Judgement {
  /** Whether the command may run without a reviewer. */
  settled: boolean;
  /** Its pieces as the permission rules see them; empty when it was not read. */
  pieces: string[];
  /** Whether it was settled and reads or writes a file by a redirection. */
  files?: boolean;
  /** Why it was not settled. */
  why?: string;
}

/** Judge a command: every piece must be read, and be allowed by the rules (`allowed`) or only read and print. */
export function judge(command: string, place: Place, allowed: (piece: string) => boolean): Judgement {
  const reading = readShell(command);
  if ("unread" in reading) return { settled: false, pieces: [], why: reading.unread };
  const pieces = reading.pieces.map(pieceText);
  const no = (why: string): Judgement => ({ settled: false, pieces, why });
  let base = place.cwd;
  /** After a `cd`: everything must hang on its success, so that nothing runs anywhere else. */
  let moved = false;
  for (const [i, piece] of reading.pieces.entries()) {
    const { joint } = piece;
    if (moved && joint !== "&&" && joint !== "|" && joint !== "|&") return no("goes on where a `cd` may have failed");
    if (moved && [...piece.words.slice(1), ...piece.files].some((w) => w.text.startsWith(".."))) return no("goes up from another folder");
    const why = concern(piece, base, place) ?? (onlyReads(piece) || allowed(pieces[i] as string) ? undefined : "runs a command that no rule allows");
    if (why) return no(why);
    if (piece.words[0]?.text !== "cd") continue;
    const to = piece.words[1];
    // To the folder it is in already: it stays there, whether that works or not.
    if (!moved && piece.words.length === 2 && to && /^[~/$]/.test(to.text) && resolve(to.text.replace(HOME, place.home)) === place.cwd) continue;
    // Otherwise only `cd FOLDER && …`, not in a pipe or behind `||`, and only to a folder of the project.
    const next = reading.pieces[i + 1]?.joint ?? "&&";
    if (piece.words.length !== 2 || !to || to.glob || to.text.startsWith("-") || next !== "&&" || ["|", "|&", "||"].includes(joint)) return no("changes folder in a way that cannot be told");
    if (place.cdpath && !/^[~/.$]/.test(to.text)) return no("changes folder in a way that cannot be told");
    base = resolve(base, to.text.replace(HOME, place.home));
    if (!within(base, place.cwd) || place.leadsElsewhere(base)) return no("changes to a folder outside the project");
    moved = true;
  }
  return { settled: true, pieces, files: reading.pieces.some((piece) => piece.files.some((file) => file.text !== "/dev/null")) };
}

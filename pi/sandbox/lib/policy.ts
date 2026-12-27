/** What the shell sandbox allows, and which commands stay outside it. Pure: the paths and settings come in as arguments. */
import { BlockList, isIP } from "node:net";
import { join, resolve } from "node:path";

export interface SandboxSettings {
    /** Off unless this says otherwise. */
    enabled?: boolean;
    /** Whether commands may reach every public address (the default), or only the package and source hosts below. */
    internet?: boolean;
    /**
     * Sites and addresses they may reach in any case, also in the local network: `example.org`, `192.168.1.5:8080`. A
     * name that leads into the local network needs its address listed as well.
     */
    allowedDomains?: string[];
    /** Whether commands may use the graphics card. On by default. */
    gpu?: boolean;
    /** Folders it may write, besides the project, /tmp, the caches and the project's memory. */
    allowWrite?: string[];
    /** Files and folders it may not read, besides the credential stores below. */
    denyRead?: string[];
    /** Programs that run outside, besides those below. */
    outside?: string[];
    /** Your own programs that start the command after them, as `nohup` does: `mywrap ./run`. */
    wrappers?: string[];
}

const DOMAINS =
    `pypi.org files.pythonhosted.org download.pytorch.org conda.anaconda.org repo.anaconda.com prefix.dev repo.prefix.dev
  registry.npmjs.org github.com *.github.com *.githubusercontent.com huggingface.co *.huggingface.co *.hf.co
  crates.io *.crates.io arxiv.org export.arxiv.org api.crossref.org doi.org`.split(/\s+/);

/** The local network and this machine: closed even where every public address is open. */
const LOCAL =
    "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16 127.0.0.0/8 0.0.0.0/8 224.0.0.0/4 fc00::/7 fe80::/10 ff00::/8 ::1/128 ::/128".split(
        " "
    );
/** Addresses that carry an IPv4 one, which some networks unpack. What a name resolves to, the library unpacks by itself. */
const WRAPPED = ["64:ff9b::/96", "2002::/16"];
const local = new BlockList();
for (const range of [...LOCAL, ...WRAPPED]) {
    const [address, bits] = range.split("/") as [string, string];
    local.addSubnet(address, Number(bits), address.includes(":") ? "ipv6" : "ipv4");
}
/** A host in its plain form, or undefined: the library dials `2130706433` and `127.1` as the address they mean. */
export function plainHost(host: string): string | undefined {
    const bare = host.replace(/^\[|\]$/g, "");
    const url = `http://${isIP(bare) === 6 ? `[${bare}]` : bare}`;
    return URL.canParse(url) ?
            new URL(url).hostname.replace(/^\[|\]$/g, "").replace(/\.+$/, "") || undefined
        :   undefined;
}
/**
 * Whether a host that no list names may be reached. `own` holds this machine's addresses, which may be public ones.
 *
 * The library checks what a name resolves to against LOCAL, but not an address given as such, nor `localhost`, once they
 * are allowed.
 */
export function isPublic(host: string, own: readonly string[] = []): boolean {
    const plain = plainHost(host);
    if (plain === undefined) return false;
    const kind = isIP(plain);
    if (kind === 0) return !/(?:^|\.)localhost$/i.test(plain);
    const type = kind === 6 ? "ipv6" : "ipv4";
    const mine = new BlockList();
    for (const address of own) mine.addAddress(address, isIP(address) === 6 ? "ipv6" : "ipv4");
    return !local.check(plain, type) && !mine.check(plain, type);
}

/** The devices of Nvidia and AMD cards that computing needs; the display's own (`card*`) are left out. */
export const isGpuDevice = (path: string): boolean =>
    /^\/dev\/(?:nvidia(?:\d+|ctl|-uvm|-uvm-tools|-caps)|kfd|dri\/renderD\d+)$/.test(path);
/** Add devices to the bubblewrap command that the library has built: it mounts an empty /dev and offers no setting. */
export function withDevices(wrapped: string, devices: readonly string[]): string {
    if (devices.length === 0) return wrapped;
    const mount = " --dev /dev ";
    const at = wrapped.indexOf(mount);
    if (at < 0)
        throw new Error(
            'the graphics card cannot be passed on, because the library builds its command in a new way; `"gpu": false` in sandbox.json does without'
        );
    return (
        wrapped.slice(0, at) +
        mount +
        devices.map((d) => `--dev-bind-try ${d} ${d} `).join("") +
        wrapped.slice(at + mount.length)
    );
}

/** Set variables in the bubblewrap command that the library has built; without its known form, it stays as it is. */
export function withVariables(wrapped: string, variables: Readonly<Record<string, string>>): string {
    const mount = " --dev /dev ";
    const quoted = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`;
    const list = Object.entries(variables)
        .map(([name, value]) => ` --setenv ${name} ${quoted(value)}`)
        .join("");
    return wrapped.replace(mount, () => list + mount);
}

/** The empty files and folders that the library puts at the top of `cwd` in place of protected ones that do not exist. */
export function standIns(wrapped: string, cwd: string): string[] {
    const binds = wrapped.matchAll(/ --ro-bind (?:\/dev\/null|\S*claude-empty-\S+) ('[^']*'|\S+)/g);
    return [...binds].map((m) => (m[1] ?? "").replace(/^'|'$|\\/g, "")).filter((path) => path.startsWith(`${cwd}/`));
}

/** Programs and calls that delete or empty files. A command that names one gets a review, and then runs inside. */
export const DESTROYS =
    /(?<![\w.-])(?:rm|unlink|shred|srm|truncate|dd|wipefs|mkfs[\w.]*)(?![\w.-])|\s-delete\b|--delete\b|--remove-source-files\b|\b(?:rmtree|removedirs|rmSync|rmdirSync|unlinkSync|remove_all|os\.remove|FileUtils\.rm\w*|File\.delete)\b|\.(?:unlink|rm)\(|\b(?:cat|cp)\s+\/dev\/null\b|(?:^|[;|\n({]|&\s|\b(?:do|then|else)\s)\s*(?::|true)?\s*>(?![>&(])/;
export const destroys = (command: string): boolean => DESTROYS.test(command);

const SHELL = String.raw`(?:\S*/)?(?:env\s+)?(?:\S*/)?(?:(?:ba|z|da|fi)?sh|python[\d.]*|node|perl|source)\b`;
/** Commands that visibly send data away, or run what they download. They, too, get a review and then run inside. */
const SENDS = new RegExp(
    [
        String.raw`\bcurl\b[^\n;|]*\s(?:-[A-Za-z]*[dFT](?=[\s'"@]|$)|--(?:data|form|json|upload-file)\b|(?:-X|--request)[\s=]*['"]?(?:POST|PUT|PATCH|DELETE)\b)`,
        String.raw`\bwget\b[^\n;|]*\s--(?:post-|body-|method)`,
        String.raw`(?<![\w./-])(?:nc|ncat|netcat|socat|telnet|ftp|rclone|gsutil|wormhole|croc)(?=\s)`,
        String.raw`\b(?:hf|huggingface-cli)\s+(?:upload|repo)|\b(?:twine|uv|poetry|flit|hatch|npm|pnpm|yarn|cargo)\s+(?:upload|publish)\b|\bwandb\s+(?:sync|artifact\s+put)`,
        String.raw`\b(?:requests|httpx|session|client)\.(?:post|put|patch)\(|\burlopen\([^)]*\bdata\s*=|\bupload_(?:file|folder)\(|\bpush_to_hub\(|\bmethod:\s*['"](?:POST|PUT|PATCH)`,
        String.raw`\b(?:curl|wget)\b[^\n;]*\|\s*(?:sudo\s+)?${SHELL}`,
        String.raw`(?:\beval|\bsource|(?:^|\s)\.|\b(?:ba|z|da)?sh)\s+(?:-c\s+)?["']?(?:\$\(|<\()\s*(?:curl|wget)\b`,
    ].join("|")
);
export const sends = (command: string): boolean => SENDS.test(command.replace(/\\\n/g, " "));

/** Whether a command may run inside without a reviewer: it deletes nothing, itself or in a script it starts, and sends nothing. */
export const harmlessInside = ({ command, deletes }: { command: string; deletes?: string | undefined }): boolean =>
    !destroys(command) && !deletes && !sends(command);

/** Credential stores, and the sockets of agents that act with the user's identity. */
const PRIVATE =
    `.ssh .1password .aws .azure .config/gcloud .config/gh .config/op .docker .gnupg .kube .netrc .npmrc .pypirc .git-credentials
  .claude.json .claude/settings.json .claude/settings.local.json .claude/.credentials.json .codex/auth.json .copilot .pi/agent/auth.json .pi/agent/mcp-auth.json .mcp-auth
  .config/Claude .mozilla .thunderbird .config/google-chrome .config/chromium .password-store
  .local/share/keyrings .cache/huggingface/token .cache/huggingface/stored_tokens`.split(/\s+/);

/** Files and folders of the project that hold what a tool, an agent or git runs later. */
export const LATER =
    ".pi .claude .pi-lens.json .envrc .npmrc .yarnrc.yml .cargo .husky .pre-commit-config.yaml .bash_aliases".split(
        " "
    );
/**
 * The same, but closed only where they exist: a stand-in for one that does not would show in every `ls`. Lefthook runs only
 * where it was set up, and then has its file; Pyright runs in a cage.
 */
const LATER_IF_THERE = ["lefthook.yml", "lefthook.yaml", "pyrightconfig.json"];
/** Those of them that `there` finds, and the file that would overrule Lefthook's own. */
export function laterIfThere(there: (name: string) => boolean): string[] {
    const found = LATER_IF_THERE.filter(there);
    return found.some((name) => name.startsWith("lefthook")) ? [...found, "lefthook-local.yml"] : found;
}

/** What the library closes by itself at the top of the project. */
export const CLOSED_BY_LIBRARY =
    ".gitconfig .gitmodules .bashrc .bash_profile .zshrc .zprofile .profile .ripgreprc .mcp.json .vscode .idea".split(
        " "
    );

/** Programs that need the user's keys, sockets or machines: they run as before, through the rules and the reviewer. */
const OUTSIDE =
    "ssh scp sftp rsync gh op docker podman sudo doas pkexec systemctl pi claude codex copilot herdr xdg-open".split(
        " "
    );
const END = "\\s*(?:$|[;&|)\\n])";
/** `git branch` and `git tag` that only list. */
const LISTS = `(?:\\s+(?:-l|-r|--(?:list|all|remotes|verbose|show-current|merged|no-merged)|--(?:sort|format|contains|points-at)=\\S+))*${END}`;
/** Git subcommands that sign, reach a remote or change the repository: `.git` is read-only inside, so history cannot be lost. */
const OUTSIDE_GIT = `init|add|stash|commit|push|pull|fetch|clone|branch(?!${LISTS}|\\s+-[av]+${END})|tag(?!${LISTS})|checkout|switch|restore|reset|rm|mv|clean|merge|rebase|cherry-pick|revert|am|bisect|worktree|submodule|notes|gc|prune|reflog|update-index|update-ref|symbolic-ref|filter-branch|filter-repo|sparse-checkout|maintenance|lfs|remote\\s+(?:update|show|prune|add|rm|remove|rename|set-\\w+)|ls-remote|config`;

/** The command that starts the script of a wrapped command, and the script that such a command starts. */
export const runLine = (script: string, about: string): string =>
    `bash ${/[^\w@%+=:,./-]/.test(script) ? `'${script.replaceAll("'", `'\\''`)}'` : script} # ${about}`;
export function scriptOf(command: string | undefined): string | undefined {
    const [, quoted, plain] = /^bash (?:'((?:[^']|'\\'')+)'|(\S+)) # /.exec(command ?? "") ?? [];
    return quoted?.replaceAll(`'\\''`, "'") ?? plain;
}

/** The first line by which a command asks to run outside the sandbox. It then needs the ordinary approval. */
export const MARKER = "# outside the sandbox:";

const GIT = `git(?:\\s+-\\S+(?:\\s+[^-\\s]\\S*)?)*\\s+(?:${OUTSIDE_GIT})(?![\\w-])`;
const programs = (settings: SandboxSettings) =>
    [...OUTSIDE, ...(settings.outside ?? [])].map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");

/** Whether one piece of a command that was read in full belongs outside, by the program it starts. */
const leaves = (piece: string, settings: SandboxSettings): boolean =>
    new RegExp(`^(?:\\S*/)?(?:(?:${programs(settings)})(?=\\s|$)|${GIT})`).test(piece);

/**
 * Whether `command` runs inside. `pieces` are those of a command that was read in full. Without them, a word that could
 * start a program from the list is enough to keep it outside, and then the rules and the reviewer judge it as without a
 * sandbox.
 */
export function runsInside(command: string, settings: SandboxSettings = {}, pieces?: readonly string[]): boolean {
    if (command.trimStart().startsWith(MARKER)) return false;
    if (pieces) return !pieces.some((piece) => leaves(piece, settings));
    return !new RegExp(`(?<![\\w.-])(?:${programs(settings)})(?![\\w/.-])|(?<![\\w-])${GIT}`).test(command);
}

/**
 * Whether a command that was read in full leaves the sandbox with more than what has to: `cat x > t; git tag v1`, or
 * `git tag -F - v1 < x`. The rules may allow each part, but outside, it would see what the sandbox hides, so it needs a
 * review.
 */
export function takesOthersOutside(
    command: string,
    pieces: readonly string[],
    files: boolean,
    settings: SandboxSettings = {}
): boolean {
    return (
        !runsInside(command, settings, pieces) &&
        (files || pieces.some((piece) => !leaves(piece, settings) && !/^cd\s/.test(piece)))
    );
}

// Folders that Claude Code's own `Read(...)` deny rules close: `~/x/**`, `//etc/x/**` (absolute) and `//**/x/**`
// (anywhere; here: at the top of the home folder and of the project). Throws on any other form: the sandbox then
// refuses to start, instead of leaving open what the rule closes.
export function closedByClaude(deny: readonly string[], home: string, cwd: string): string[] {
    const out = new Set<string>();
    for (const rule of deny) {
        const body = /^Read(?:\((.*)\))?$/.exec(rule);
        if (!body) continue;
        const path = (body[1] ?? "").replace(/(?:\/\*\*)?\/?$/, "");
        const anywhere = /^\/\/\*\*\/([^*?[]+)$/.exec(path)?.[1];
        const plain = /^(?:~|\/)(\/[^*?[]+)$/.exec(path)?.[1];
        if (anywhere) out.add(join(home, anywhere)).add(join(cwd, anywhere));
        else if (plain) out.add(path.startsWith("~") ? join(home, plain) : plain);
        else throw new Error(`it cannot carry out the Claude Code rule ${rule}`);
    }
    return [...out];
}

const CREDENTIAL =
    /TOKEN(?!IZ)|SECRET|PASSW|PASSPHRASE|CREDENTIAL|KEYS?(?:_|$)|_PWD$|(?:^|_)(?:AUTH|PAT|PASS)(?:_|$)|(?:DATABASE|MONGODB)_UR[IL]/i;
/** Variables that hold a credential, by name. */
export function secretNames(names: readonly string[]): string[] {
    return names.filter((n) => CREDENTIAL.test(n) && !/^GIT_CONFIG_KEY_\d+$/.test(n)).sort();
}

/** Whether `cwd` is the home folder, holds it, or lies in an agent's own. Too much would be writable, so nothing runs inside. */
export function tooWide(cwd: string, home: string, agent: string = join(home, ".pi")): boolean {
    const holds = (outer: string, inner: string): boolean =>
        `${inner}/`.startsWith(outer.endsWith("/") ? outer : `${outer}/`);
    const own = [
        agent.replace(/\/+$/, ""),
        ...[".claude", ".pi", ".codex", ".copilot"].map((name) => `${home}/${name}`),
    ];
    return holds(cwd, home) || own.some((folder) => holds(cwd, folder) || holds(folder, cwd));
}

/**
 * Every named socket in use, from the text of /proc/net/unix: each leads to a program outside, such as the display, the
 * session bus, a terminal multiplexer or an agent's daemon. The project's own are left open, and so are `needed`: the
 * two through which the sandbox reaches its network filter.
 */
export function openSockets(table: string, cwd: string, needed: readonly (string | undefined)[] = []): string[] {
    const paths = table.split("\n").map((line) => /\s(\/\S.*)$/.exec(line)?.[1]);
    return [
        ...new Set(paths.filter((p) => p !== undefined && !p.startsWith(`${cwd}/`) && !needed.includes(p))),
    ] as string[];
}

export interface Place {
    home: string;
    cwd: string;
    /** Holds the sockets of the desktop session, ssh-agent and 1Password among them. */
    runtimeDir: string;
    /** The project's memory folder. */
    memory: string;
    /** Claude Code's deny rules. */
    deny: readonly string[];
    envNames: readonly string[];
    /** Holds the scripts that start the wrapped commands. */
    scripts: string;
}

/** The configuration for Anthropic's sandbox-runtime. */
export function sandboxConfig(place: Place, settings: SandboxSettings = {}) {
    const { home, cwd } = place;
    const at = (p: string) => resolve(cwd, p.replace(/^~(?=\/|$)/, home));
    return {
        network: {
            allowedDomains: [...DOMAINS, ...(settings.allowedDomains ?? [])],
            deniedDomains: [],
            deniedResolvedAddresses: LOCAL,
            // PyTorch's data loaders and Python's process pools need Unix sockets. Named ones in use are hidden command by
            // command (openSockets), and the sandbox has a network of its own, so abstract ones are out of reach.
            allowAllUnixSockets: true,
        },
        filesystem: {
            denyRead: [
                ...new Set([
                    ...closedByClaude(place.deny, home, cwd),
                    ...PRIVATE.map((p) => join(home, p)),
                    place.runtimeDir,
                    place.scripts,
                    "/run/docker.sock",
                    ...(settings.denyRead ?? []).map(at),
                ]),
            ],
            allowWrite: [cwd, "/tmp", join(home, ".cache"), place.memory, ...(settings.allowWrite ?? []).map(at)],
            // The library closes .git/hooks, .bashrc and the like. These hold what runs later outside, too.
            denyWrite: [place.scripts, ...LATER.map((name) => join(cwd, name))],
        },
        credentials: {
            files: [],
            envVars: secretNames(place.envNames).map((name) => ({ name, mode: "deny" as const })),
        },
    };
}

# ccplugins in Pi

Adapters that let [Pi](https://pi.dev) use these plugins as they are. The skills, agents and hooks stay the ones Claude Code loads; nothing here is a second copy of them. Built and tested on Pi 1.12.0, on Linux.

## What each adapter does

| File                              | What it adds                                                                                                                                                                                                                                                                                                                                      | Needs                                                                                      |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `skills.ts`                       | Fills in `${CLAUDE_PLUGIN_ROOT}` and `${CLAUDE_SKILL_DIR}`, and adds the `/plugin:skill` names                                                                                                                                                                                                                                                    | —                                                                                          |
| `claude-hooks.ts`                 | Runs your own `PostToolUse` edit hooks from `~/.claude/settings.json` after Pi's `edit` and `write`                                                                                                                                                                                                                                               | —                                                                                          |
| `claude-reviewer.ts`              | Lets a Claude plan judge risky actions for `pi-permission-classifier`, at the level that `modelThinkingLevels` gives `claude-reviewer/<model>`                                                                                                                                                                                                    | `pi-claude-bridge`                                                                         |
| `shell-guard.ts`                  | Lets a shell command run without a reviewer only if it can read all of it; approves pieces that only read, such as `sort` or `sed -n`; gives the reviewer of any other the facts about it                                                                                                                                                         | `@gotgenes/pi-permission-system`                                                           |
| `plan-limits.ts`                  | Shows the session and weekly use of the plan in the footer, with its name (`Claude: …`, `ChatGPT: …`)                                                                                                                                                                                                                                             | `pi-claude-bridge`                                                                         |
| `tool-limits.ts`                  | Keeps other tools within what the permission gate sees: searches name their folder, language servers do not change files, `fetch_content` opens web addresses only, `pi-lens` downloads nothing                                                                                                                                                   | —                                                                                          |
| `read-before-write.ts`            | Refuses a `write` over a file that the model has not seen as it is now, since Pi itself cannot rewind files                                                                                                                                                                                                                                       | `"readGuard": { "enabled": true }` in `~/.pi-lens/config.json` for the same rule on `edit` |
| `caged-server.sh`                 | Starts a language server that can read and answer, and nothing else                                                                                                                                                                                                                                                                               | `pi-lens`, `bwrap`                                                                         |
| `project-trust.ts`                | Asks once whether a project may bring its own Pi settings, and remembers the answer                                                                                                                                                                                                                                                               | `{ "/": false }` in `~/.pi/agent/trust.json`                                               |
| `subagent-effort.ts`              | Runs a type of subagent that `~/.mindfunnel/subagents.json` names on that model at that effort, by default `deep-researcher` on the newest Opus at `xhigh` (as the plugin [`pin`](../plugins/subagentpins/README.md) in Claude Code). Any other on another model runs at that model's level from `modelThinkingLevels`, not at the main session's | `@tintinweb/pi-subagents`                                                                  |
| `../plugins/mindfunnel/pi`        | Tells a session where its project memory is, how to write it, and its index; asks before another project's memory is written                                                                                                                                                                                                                      | —                                                                                          |
| `../plugins/compactgate/pi`       | `/mf:dump` before an automatic compaction, `/mf:spinup` after it                                                                                                                                                                                                                                                                                  | the `mf` skills; `compaction.reserveTokens` well above Pi's default                        |
| `sandbox/` (a package of its own) | Runs shell commands in Anthropic's `sandbox-runtime`; off by default. Its `quiet.ts` drops a needless remark of `pi-lens` from tool results                                                                                                                                                                                                       | `@anthropic-ai/sandbox-runtime`, and `bwrap` and `socat` on Linux                          |

`APPEND_SYSTEM.md` maps Claude Code's tool names to Pi's; link it to `~/.pi/agent/APPEND_SYSTEM.md`. The package also offers the agents of `ccscience` to `@tintinweb/pi-subagents`. To choose who reviews finished work, make an agent `fresh-reviewer` in `~/.pi/agent/agents/` with a `model:` line; `APPEND_SYSTEM.md` sends such reviews to it. A second one without that line, `fresh-reviewer-main`, reviews on the main model; the description of the first says when.

## Install

In `~/.pi/agent/settings.json`, in this order:

```json
{
    "packages": [
        "npm:pi-claude-bridge@0.13.4",
        "/path/to/ccplugins",
        "npm:pi-permission-classifier@0.7.2",
        "npm:@gotgenes/pi-permission-system@58.1.0",
        "npm:@anthropic-ai/sandbox-runtime@0.0.84",
        "/path/to/ccplugins/pi/sandbox"
    ],
    "compaction": { "reserveTokens": 72000 }
}
```

`reserveTokens` is where Pi compacts, counted from the end of the window. The compaction gate needs it well above 30,000 and 6% of the window: closer to the end it no longer holds a compaction, so nothing would be dumped before. Pi's default, 16,384, is too small. 72,000 fits windows up to 500K; for one of 1M take 250,000, under `modelOverrides`.

The order matters: ccplugins and the classifier must come before the permission system, and the sandbox after it. If the permission system is listed and does not run, or runs before ccplugins, shell commands are refused. In the permission system's config, name the links in this order:

```json
{ "authorizerChain": ["read-only-forms", "sandboxed", "permission-judge"] }
```

No rule may allow the command `:`; the guard puts it in front of a command that needs a look. If a background-shell package is installed, declare its tool under `shellTools` there, or its commands skip the shell rules.

### Which copy Pi runs

Best is a clone that Pi keeps, since it holds published versions only: put `"git:github.com/emaballarin/ccplugins"` in place of the first path, and `"./git/github.com/emaballarin/ccplugins/pi/sandbox"` in place of the second. `pi update --extensions` fetches the latest version (`topgrade` does that by itself); with `@<tag or commit>` it stays at that one. Link `APPEND_SYSTEM.md` and `caged-server.sh` from the clone, `~/.pi/agent/git/github.com/emaballarin/ccplugins/pi/`.

A package given as a path runs from that folder as it is, from Pi's next start or `/reload`. Commits do not matter to it: **uncommitted edits run, too**, and scripts such as `caged-server.sh` change at once. These files include the permission guard, so do not point Pi at the folder you develop in. To try an edit before it is published, start a session in a separate home folder, as `tests/live.test.ts` does.

The package brings the plugins' skills. If other tools find the same skills in `~/.agents/skills`, leave them out there for Pi, or the shared ones win and Pi warns about each: `"skills": ["!skills/mf-*", …]` in `settings.json`, one pattern for each plugin.

## Which shell commands run without a reviewer

Those that match your rules, or can only read and print, **and** that `lib/shell-reader.ts` can read in full: literal words, pipes and lists, redirections and plain heredocs. Variables, loops, substitutions, `git` in another folder, and a `cd` that leaves the project go to the reviewer, even where a rule matches. That is slower and on purpose: `f=.git/config; cat x > $f` matches a rule for `cat`.

It guards against a model that errs or is misled. It does not make a wide rule narrow: with `cat *` allowed, `cat` prints any file that no deny rule closes.

## What the reviewer is told

A command that no sandbox confines comes to the reviewer with what `shell-guard.ts` has looked up about it (`lib/evidence.ts`), in a comment in front: `# shell-guard: this command …`. You see it too, if the question comes to you. An answer "for this session" covers the command, not the comment.

- **Final losses:** what it deletes or replaces that is older than the session, unless git holds it as it is (`rm`, `find -delete`, `find … | xargs rm`, `mv` or `cp` onto a file, `: > file`). Where another program names the files, as in `ls | xargs rm` or `rm $(…)`, it is told that they were not looked at.
- **Scripts that delete files,** with the code around each deletion, and what is old among the paths named there; the same for `python -c "…"`. The code tells a training run that drops its own older checkpoints from a report that also removes them.
- **Code from outside** that is run, built or installed: what a download says that it writes, or else the files that appeared or changed while it ran; and what stands in folders that were unpacked, or cloned from another machine. Also a download that is run in the same command. One in the background counts for an hour. Data that a program is given to read does not count. Programs that may fetch another and run it at once (`npx`, `uvx`, `docker run`) are named as well.
- **Root rights** that a script may ask for.
- **What could not be looked at:** a folder that hangs on an unknown variable, too many files, or a command that could not be read in full.

The command is read with the permission system's own parser, so text in quotes, here-documents and what `ssh` runs elsewhere do not count; variables that the command itself sets do, unless they may have another value by then. Looking starts no program, git included, since a repository can name programs that git then runs. It stops within a second, unless a script of the project is very large; the median is 0.6 ms. What looks like a credential is left out of quoted code, as far as names such as `token` or `password` and well-known kinds of keys give it away. The facts only ever warn. They cover subagents' commands too, whose session counts from the start of yours; a resumed session counts from its first start.

**What to make of them is for the reviewer's instructions to say**: add to `instructions` in the config of `pi-permission-classifier` that old files need a request that names them, that a deletion which belongs to a script's own work may go on, and that code from outside needs a request to run it.

Not noticed: what `make`, imports and package scripts delete; `git clean`, `rsync --delete`, `rm {a,b}`, `rm $X` with a value from elsewhere, what follows a `cd` that fails, and a program's output written over an old file; code that `git pull` brings, that was cloned or unpacked before the session, that was copied out of a download, or that a variable holds (`x=$(curl …); bash -c "$x"`).

To refuse root rights altogether, add deny rules to the permission system's config: `"sudo *": "deny"`, and the same for `doas`, `pkexec`, `run0` and `su`. The guard then refuses them behind other programs as well (`env sudo x`, `bash -c "sudo x"`, `xargs sudo x`), unless a later rule allows that very command, and tells the model to give you the command. Run it in a terminal of your own: a `!` command in Pi has none, so it cannot ask for a password.

## The sandbox

Turn it on with `{ "enabled": true }` in `~/.pi/agent/sandbox.json`, or for one session with `/sandbox on`.

- **Files:** a command can write the project (its `.git` excepted), `/tmp`, `~/.cache` and this project's memory. It sees none of the credential stores in `sandbox/lib/policy.ts`, none of the folders your Claude Code deny rules close (a rule for "anywhere", `//**/x`, counts at the top of the home folder and of the project), none of the sockets in use outside the project, and no variable named like a credential.
- **Network:** public sites, but not the local network, nor this machine's own services. The first time a command connects to a site that is neither a package or source host in `sandbox/lib/policy.ts` nor in `allowedDomains`, the reviewer of `pi-permission-classifier` is asked, with the site, the command and the user's messages; where it leaves the matter open, you are, for two minutes; after that the answer is no. So an upload inside a script does not go unseen. If it has no valid settings, you decide. Without that package every public site is open. `"internet": false` limits commands to the lists.
- **Graphics card:** Nvidia and AMD devices are passed on. `"gpu": false` leaves them out.
- **Review:** a command inside needs none, unless it comes from a subagent, or visibly deletes files (`rm`, `find -delete`, `shutil.rmtree`), sends data (`curl -F`, `hf upload`, `requests.post`) or runs a download (`curl … | sh`). Such a command is reviewed and then runs inside. The same goes for a command that starts a script of the project, or of the folder for temporary files, with such a deletion in it (`sandbox/lib/scripts.ts`: Python, shell, Node and others, shell scripts that start scripts included); the reviewer is shown the lines. This guards against accidents: scripts elsewhere or over 1 MB, imports, `make`, package scripts and test runs are not followed, a command that a rule allows by itself is not looked at, nor are deletions noticed that go by another name. Deny rules still apply first.
- **Outside:** programs that need keys, sockets or other machines (`ssh`, `gh`, …), `git` commands that change the repository, and any command whose first line is `# outside the sandbox: <reason>`. These get the ordinary approval; a command that needs to leave the sandbox for one part only, such as `cat x > t; git tag v1`, is always reviewed.
- **Git:** what git obeys is read-only inside: `.git`, the files its settings come from, its hooks, and the submodules' `.git`. So a command inside can neither lose history nor plant a program that git would run outside.
- **More room:** `allowedDomains` (also for a local address, such as `192.168.1.5:8080`; a local name needs its address listed as well), `allowWrite`, `denyRead` and `outside` in the same file add to the built-in lists. `wrappers` names your own programs that start the command after them, as `nohup` does, so that a script behind one is looked into as well.
- **When it cannot work:** if the sandbox does not start, or `sandbox.json` cannot be read, commands are refused. The same goes for a Claude Code deny rule of a form it cannot carry out. Nothing runs inside from the home folder or one above it, nor from `~/.claude`, `~/.pi`, `~/.codex` or `~/.copilot`, nor in a bare repository, nor where a protected file is a link, nor in a session that works in another folder than Pi was started in.
- **Limits:** a `.env` file in the project is readable. What a command writes in the project may run later outside it, so the likeliest such files (`LATER` in `sandbox/lib/policy.ts`) are closed at the top of the project, not in its subfolders; a few with visible names (`laterIfThere`) only where they exist. It confines shell commands, not Pi's own `read`, `write` and `edit`. Each command has a network of its own: a server started in the background inside cannot be reached by the next command, nor by a browser, so start it outside. Only programs that use a proxy get out: `curl`, `git`, `pip` and Node's `fetch` do, a raw socket does not. Protected files that do not exist, such as `.bashrc` in the project, appear as empty devices while a command runs; stage files by name while a background job is running.

## Language servers in a cage

`pi-lens` takes language servers and checkers from the project (`node_modules/.bin`, `.venv/bin`) before the installed ones, and no permission check sees them start. Two things close that; use both.

**No trust unasked.** Pi takes a project for trusted when it has no `.pi` folder to ask about, and then `pi-lens` follows the project's own `.pi-lens.json`, commands included. Save a decision at the top in `~/.pi/agent/trust.json`, and only projects where you run `/trust` count as trusted:

```json
{ "/": false }
```

In the others, Pi leaves out the project's own settings, skills, permission rules and subagents, too. `project-trust.ts` asks once about a project that brings some, as Claude Code does, and remembers the answer; `/trust` changes it from the next start of Pi. A trusted project may also start its own language servers, outside the cage. A project's `AGENTS.md` is read in any case.

**A cage.** `caged-server.sh` starts an installed server so that it can read the disk and answer, and nothing else: no writing, no network, no sockets, no other processes. Link it to `~/.pi-lens/caged-server.sh` and name it in `~/.pi-lens/config.json`:

```json
{
    "lsp": {
        "serverOverrides": {
            "python": {
                "command": [
                    "/bin/sh",
                    "-c",
                    "exec ~/.pi-lens/caged-server.sh \"$@\"",
                    "caged",
                    "pyright-langserver",
                    "--stdio"
                ]
            }
        }
    }
}
```

Switch the servers you do not use off with `lsp.disabledServers`, and the checkers with `dispatch.disabledRunners`: each looks in the project first. With TypeScript 7, the server is `tsc --lsp --stdio`.

## Check

`./check.sh` type-checks the adapters against the installed Pi and runs their tests. It needs `tsc` and Node 24 or later, installs nothing, and is not part of CI. Some tests run a real Pi with a scripted model and a shell that runs nothing; without the packages above they are skipped.

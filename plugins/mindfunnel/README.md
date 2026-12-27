# mindfunnel

Funnel a messy, high-bandwidth coding-agent session into a narrow, persistent memory channel — then spin it back up at the start of the next session. Seven slash-command skills and a tiny amount of project scaffolding. Nothing else.

Designed for researchers, power users, and anyone running multi-day engagements where context matters more than compute. Works on any project on any machine with Claude Code installed; [`pi/`](pi/index.ts) gives the same project memory to [Pi](https://pi.dev).

## Install

From any Claude Code session:

```
/plugin marketplace add emaballarin/ccplugins
/plugin install mf@ccplugins
```

That's it. After installation, seven skills are available under the `mf` namespace: `/mf:mfsetup`, `/mf:prime`, `/mf:dump`, `/mf:spinup`, `/mf:park`, `/mf:unpark`, `/mf:author`.

## The seven skills

| Skill         | When                                    | What it does                                                                                                                                                                                                                                                                                                                                         |
| ------------- | --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/mf:mfsetup` | Once per machine, again after upgrades  | Seed `~/.mindfunnel/` with editable scaffolding: `AGENTS.md`, `SOUL.md`, `USER.md`, `PROJECT.md.example`, a `CLAUDE.md → AGENTS.md` symlink, plus `~/.claude/{CLAUDE,SOUL,USER}.md`, `~/.codex/{AGENTS,SOUL,USER}.md` and `~/.pi/agent/AGENTS.md` symlinks so all of them load the same baseline and personal files. Never overwrites.               |
| `/mf:prime`   | Once per project                        | In the current project root: stamp a project-scoped `AGENTS.md` from the bundled stub (if absent), create a project-local `CLAUDE.md` symlink to `./AGENTS.md`, touch an empty `PROJECT.md`. All three are committed. Also cleans up legacy symlinks into `~/.mindfunnel/` and strips stale `CLAUDE.md` / `AGENTS.md` entries from `.gitignore`.     |
| `/mf:spinup`  | Start of each session, after compaction | Read auto-memory in priority order and emit a tight "where we are + next action" brief. **Starts nothing new**, then hands back: a task in progress (after a compaction, say) carries on, and with nothing pending the brief is the whole answer.                                                                                                    |
| `/mf:dump`    | End / mid-session                       | Consolidate the session's non-derivable state into `~/.claude/projects/<slug>/memory/`. Updates `MEMORY.md`. Rarely proposes `SOUL.md` / `AGENTS.md` / `USER.md` edits. Then hands back: a task it interrupted carries on after the report.                                                                                                          |
| `/mf:park`    | Before a reboot                         | Copy this project's session scratchpads (under `/tmp`, which a reboot clears) into `./.mf/park/<session-id>/`, triaged — every drop listed with its reason — or whole with `all`. Every file is checked by sha256 and every symlink by its target; `.mf/park/` goes into `.git/info/exclude`.                                                        |
| `/mf:unpark`  | After the reboot                        | Restore this session's snapshot into its scratchpad (the original path when the session was resumed), another session's only on request. An entry that differs is never overwritten: it is listed, or with `--beside` its parked version goes under `PARKED-<session-id>/`. Snapshots are deleted once every entry verifies (`--keep` retains them). |
| `/mf:author`  | Writing for an agent                    | Reference for any document an agent reads — a skill, an `AGENTS.md` / `CLAUDE.md`, a file either points at. Context pointers, the context-load / cognitive-load pair, progressive disclosure, completion criteria, leading words, pruning. Ships `references/skill-mechanics.md` for the skill-specific branch.                                      |

## Typical rhythm

```
Machine setup, upgrades:  /mf:mfsetup
                          then edit ~/.mindfunnel/SOUL.md

New project (once):       cd <project-root>
                          /mf:prime

Day 1:                    /mf:spinup → work → /mf:dump → close
Day 2:                    /mf:spinup → work → /mf:dump → close
Day N:                    /mf:spinup → work → /mf:dump → close

Before a reboot:          /mf:park → reboot → claude --resume → /mf:unpark

Checkpoint on demand:     /mf:dump → /compact → /mf:spinup
```

For long sessions, the companion [`cg`](../compactgate/README.md) plugin (compact-gate) brings the same rhythm to Claude Code's automatic compaction: `/mf:dump` before it, `/mf:spinup` after it. After a `/compact` that a fresh dump covers, it also runs spinup for you.

After the first few cycles the memory stabilises into a compact set of files that make each subsequent `/mf:spinup` fast and reliable.

## What sits where

- **`~/.mindfunnel/`** — shared, machine-wide. Your `SOUL.md` (who you are — private), baseline `AGENTS.md` (project-agnostic engineering guidelines), `USER.md` (per-machine preferences — shell, Python defaults, formatter paths, multi-agent hook bridges), and a `PROJECT.md.example` you can crib from. `/mf:mfsetup` creates this; nothing else touches it. Notes you add there yourself — one per machine in `machines/`, say, or Claude Code rules in `claude-code/rules/` that `~/.claude/rules/` links to — live alongside.
- **`~/.claude/{CLAUDE,SOUL,USER}.md`, `~/.codex/{AGENTS,SOUL,USER}.md` and `~/.pi/agent/AGENTS.md`** — symlinks into the matching files in `~/.mindfunnel/`. Give Claude Code, Codex and Pi a stable pointer to the same user-global baseline and personal content. `/mf:mfsetup` creates these, for each agent installed (`~/.codex/` meaning `$CODEX_HOME` when set, `~/.pi/agent/` `$PI_CODING_AGENT_DIR`); they are the only files the plugin writes outside `~/.mindfunnel/`, the current project root, the session scratchpad (`/mf:unpark`) and the temporary drop lists `/mf:park` writes with `mktemp`.
- **`./.mf/park/`** — snapshots `/mf:park` writes and `/mf:unpark` restores and deletes: the kept files, their sha256 sums and a `MANIFEST.md` of what was kept and dropped, and why. Local only — excluded from git through `.git/info/exclude`. A snapshot stays until it is restored: another session's waits there for that session. The scripts behind both skills are `scripts/park.sh` and `scripts/unpark.sh`.
- **Project root** — a committed project-scoped `AGENTS.md` (real file, stamped from the bundled stub), a committed intra-repo `CLAUDE.md` symlink pointing at `./AGENTS.md`, and a real, project-local `PROJECT.md`. All three are owned by the project and checked into source control. Nothing here points into `~/.mindfunnel/` — the maintainer's user-global engineering style is loaded separately via `~/.claude/CLAUDE.md`. `SOUL.md` and `USER.md` are deliberately **not** stamped into projects — they're user-global.
- **`~/.claude/projects/<slug>/memory/`** — Claude Code's auto-memory directory, one per project. Owned by Claude Code, not by this plugin. `/mf:dump` writes into it; `/mf:spinup` reads from it. The plugin does not manage its lifecycle — memory survives plugin uninstalls and updates. Two layers live here: the **narrative Markdown** (`MEMORY.md` + `*_*.md`, updated in place — the "where we are" prose) and an append-only **`ledger.jsonl`** of atomic claims / decisions / learnings, each tagged with a **trust** level (`guaranteed` → `observed` → `given` → `user-inferred` → `agent-inferred`, plus `opinion`) and its **provenance** (`sources`: paths, commit-pinned `path@sha`, run-ids, URLs). `/mf:dump` appends to the ledger; `/mf:spinup` replays it (latest-wins, `supersedes`-aware), ranks by trust, and flags entries whose sources have gone stale or orphaned. Schema: [`references/ledger.md`](references/ledger.md).

## Customise

### Fill in `SOUL.md`

After `/mf:mfsetup`, open `~/.mindfunnel/SOUL.md` and replace the example scaffolding with real content:

- **Who you are** — name, role, domain.
- **How you work** — fast-iteration vs. deliberate, tolerance for sycophancy, communication preferences.
- **What to avoid** — specific anti-patterns you've hit before.
- **Locale & conventions** — language, date / time format, locale defaults.
- **Technical environment** — a pointer to `USER.md`, which holds the machine facts.

`SOUL.md` is intentionally _not_ stamped into any project by `/mf:prime`. It lives user-global at `~/.mindfunnel/SOUL.md`, reachable via `~/.claude/SOUL.md` and `~/.codex/SOUL.md` (both managed by `/mf:mfsetup`). Your private trait file shapes every session on every project without ever leaving your machine. The maintainer's user-global `~/.mindfunnel/AGENTS.md` (project-agnostic engineering style) is loaded the same way via `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` and `~/.pi/agent/AGENTS.md` — also user-global, never stamped into projects. Each project's own `./AGENTS.md` is a separate, project-scoped file, committed like any other source file.

### Fill in `USER.md`

Also after `/mf:mfsetup`, open `~/.mindfunnel/USER.md` and capture what's specific to this machine and user rather than to you as a collaborator:

- **Memory system usage** — whether you use mindfunnel itself, and the explicit auto-memory path so the agent doesn't have to re-derive it.
- **Shell environment** — shell, any alias quirks that could stall a command.
- **Version control** — signing and push policy, anything an agent must not route around.
- **Language conventions** — default Python version, run flags, preferred layout, formatter / linter paths, personally-preferred libraries.
- **Multi-agent hook bridges** — relevant if you run several agents in parallel and share hooks / instructions between them.
- **Personal libraries and compute** — internal packages, and where work runs: the machines and clusters you use, which of them are handed to agents, and one note per machine in `~/.mindfunnel/machines/`.

`USER.md` complements `SOUL.md`: `SOUL.md` describes _you_, `USER.md` describes _your machine_. Both are user-global and symlinked identically — `/mf:mfsetup` creates `~/.claude/{SOUL,USER}.md` and `~/.codex/{SOUL,USER}.md` pointing at `~/.mindfunnel/`, so both agents reach the same source of truth. Neither is ever stamped into a project by `/mf:prime`.

### Fill in `PROJECT.md` per project

After `/mf:prime`, open the (empty) `PROJECT.md` in the project root and capture project-specific structure, conventions, domain context, and glossary. `PROJECT.md` is checked in alongside the project-scoped `AGENTS.md` stub and the intra-repo `CLAUDE.md` symlink — all three belong to the project and are committed together.

## Uninstall

```
/plugin uninstall mf@ccplugins
```

This removes the plugin skills from Claude Code. It does **not** touch `~/.mindfunnel/`, `~/.claude/projects/*/memory/`, or any project-local files — your memory, your scaffolding, and your `SOUL.md` / `USER.md` edits all survive the uninstall.

To also remove the machine-wide scaffolding — this deletes your `SOUL.md`, `USER.md` and any notes you keep under `~/.mindfunnel/` (such as `machines/`), so copy out what you want first:

```
rm -rf ~/.mindfunnel/
find -H ~/.claude ~/.codex $CODEX_HOME ~/.pi/agent $PI_CODING_AGENT_DIR -maxdepth 1 -type l -lname "$HOME/.mindfunnel/*" -delete 2>/dev/null
```

Per-project files created by `/mf:prime` (the committed `AGENTS.md` stub, the intra-repo `CLAUDE.md` symlink, and `PROJECT.md`) are owned by each project and stay put after uninstall — they're just regular checked-in source files at that point. The per-agent symlinks in `~/.claude/`, `~/.codex/` and `~/.pi/agent/` would otherwise dangle once `~/.mindfunnel/` is gone; the `find` above removes exactly the links that point into `~/.mindfunnel/` — real files and links elsewhere stay — including under `$CODEX_HOME` and `$PI_CODING_AGENT_DIR` and through a symlinked `~/.claude`, and runs unchanged in fish, bash, zsh or sh. Errors for an agent directory that does not exist are silenced.

## Design notes

- **Skills are generic by design.** They reference Claude Code's auto-memory system (which is global) and the `/mf:prime` convention (which ships in this plugin). No domain-specific vocabulary, no single-project assumptions.
- **Personal customisation lives in `SOUL.md` and `USER.md`.** The skills don't need to know who you are or which machine you're on; `SOUL.md` describes _you_ (role, workflow, preferences), `USER.md` describes _your machine_ (shell, toolchain, paths). Both are user-global — never stamped into projects, never committed anywhere.
- **Side-effect skills stay user-only.** `/mf:mfsetup`, `/mf:prime`, `/mf:park` and `/mf:unpark` set `disable-model-invocation: true` — all four mutate the filesystem (writing `~/.mindfunnel/`, creating symlinks in a project root, copying scratchpads into a project and back), and the user always drives them. `/mf:dump`, `/mf:spinup` and `/mf:author` are model-invocable: dump can fire at natural checkpoints or approaching context saturation, spinup has a narrow trigger (explicit resume / catch-up phrasing, or the `cg` plugin's request after a compaction) so it won't bloat trivial asks with a brief, and author fires on the branch that matters — authoring or pruning a `SKILL.md`, `AGENTS.md` or `CLAUDE.md` — rather than on markdown edits generally. `/mf:author` states this reasoning itself, in `references/skill-mechanics.md`.
- **Self-contained.** Templates live inside the plugin at `templates/`. `/mf:mfsetup` copies them to `~/.mindfunnel/` on first run. No separate install script, no cloning, no `chmod`.
- **Idempotent everywhere.** Re-running `/mf:mfsetup` or `/mf:prime` after the fact is safe. Destructive operations (replacing a real file) always ask first.

## Links

- Marketplace: [emaballarin/ccplugins](https://github.com/emaballarin/ccplugins)
- Changelog: [CHANGELOG.md](CHANGELOG.md)

## License

MIT. See [LICENSE](../../LICENSE) at the marketplace root.

`/mf:author` and `references/skill-mechanics.md` are adapted from the
`writing-for-agents` skill in [mattpocock/skills](https://github.com/mattpocock/skills)
(MIT). See [NOTICE](NOTICE). The other six skills are original work.

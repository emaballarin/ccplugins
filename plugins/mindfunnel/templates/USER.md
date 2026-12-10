# USER.md — User-specific preferences

> Copy this to `~/.mindfunnel/USER.md` (the `mindfunnel` installer does
> that automatically if none exists) and fill in the sections you want
> the agent to know about. This file is user-global, not project-
> specific, and not checked into source control. `AGENTS.md` points here
> for anything personal to the current maintainer.
>
> The installer also creates `~/.claude/USER.md` and `~/.codex/USER.md`
> as symlinks to `~/.mindfunnel/USER.md` so the same file is reachable
> from either agent's dotdir.

<!-- Optional guard, for a file that may be copied between machines:
  **"This machine" means the host `<hostname>`.** If `hostname` reports
  anything else, treat every machine-specific claim below as unverified
  and ask rather than assume.
-->

## Memory system usage

<!-- Do you use `mindfunnel` for session-persistent memory? Where does
     per-project memory live? Give the explicit path so the agent
     doesn't have to re-derive it every session. -->

<!-- Example:
  This user relies on `mindfunnel` (`/mf:dump`, `/mf:spinup`,
  `/mf:prime`, `/mf:mfsetup`). Per-project memory lives at
  `~/.claude/projects/<slug>/memory/` where `<slug>` is the repository
  root (the CWD outside git) with every non-alphanumeric character
  replaced by `-`.
-->

## Shell environment

<!-- Shell, alias quirks, anything that could make a plain command hang
     or behave unexpectedly. -->

<!-- Example:
  - Shell is Fish: write commands meant for the maintainer in Fish
    syntax. Claude Code's Bash tool runs only Bash or Zsh (pin one with
    `CLAUDE_CODE_SHELL`), so test Fish-only commands with `fish -c '…'`.
  - `rm` is aliased to interactive mode, deliberately; use `rm -f` in
    scripts so prompts don't stall the session.
  - A pipeline reports its last stage only: `set -o pipefail` before
    piping a build or test into `tail`.
-->

## Version control

<!-- Signing, push policy — anything an agent must not route around. -->

<!-- Example:
  - Commits are always signed. If signing fails (locked signer), stop
    and hand back; never disable or skip it.
-->

## Python conventions

<!-- Default Python version, run flags, preferred layout, formatter /
     linter paths, personally-preferred libraries. -->

<!-- Example:
  - Python 3.14+, typically from `src/`. Experiment runs use `python -O`;
    tests never do — `-O` strips every `assert` pytest doesn't rewrite.
  - Venvs live at `<venv-root>/<name>/.venv`, named by the project's
    `.envrc`. Agent shells skip direnv: run `direnv exec . <cmd>`.
  - PyTorch is the default for tensors / differentiable programming / ML.
  - Modern native type-hint syntax: `tuple[int, float]`, `int | None`,
    `collections.abc` imports.
  - Ruff for formatting and linting.
  - Default libraries: `simple_parsing` for config, `safetensors` for I/O.
-->

<!-- State each convention once. Anything that holds for every project —
     docstring policy, error handling, naming — belongs in `AGENTS.md`;
     repeating it here inflates it and gives it two places to go stale. -->

## Personal libraries and compute

<!-- Internal packages and private indexes, then where work actually
     runs. Both are facts about the machine, so they live here rather
     than in `SOUL.md`. -->

<!-- Example:
  - `<your-lib>`: personal library, at `<private-index-url>`.
  - Cluster you run jobs on yourself: `<hostname>:/<path>`. Use `srun`
    for Python in job scripts.
  - Remote machines and clusters: one note each in
    `~/.mindfunnel/machines/` — policy, access, gotchas. Read a machine's
    note before a session's first job there, and when a call to it fails.
  - Agent box — a standing hand-off: `<ssh alias>`. While it is
    available and usable, long jobs go there and the agent launches,
    watches and collects them itself; what "available and usable" means,
    access, GPU policy and the job recipe in
    `~/.mindfunnel/machines/<box>.md`.
  - Cluster — a standing hand-off through its scheduler only:
    `<ssh alias>`. The agent submits, watches and collects jobs itself,
    with minimal work on the login node; what "available and usable"
    means, partition policy and the hand-off's terms in
    `~/.mindfunnel/machines/<cluster>.md`.
  - Which machine for a long job: `<box>` whenever the job fits there,
    otherwise the handed-off `<cluster>`; a job that needs
    `<large-memory GPU>` goes straight to that cluster.
  - Several agent boxes: choose by the job's shape — `<box A>` for
    GPU-bound work with few processes, `<box B>` for fan-outs of many small
    processes. A large sweep that fits both: a short calibration of one
    cell on each, then the higher measured runs/hour.
  - A series of runs stays on the GPU model that started it: records from
    different GPU models are not comparable.
  - GPUs in `<your order>` where you pick them by hand; a helper's or a
    scheduler's choice stands as given.
  - Which jobs run where is set by cost, not kind — see `AGENTS.md`
    §Important constraints.
-->

## Datasets

<!-- Where large public data comes from, and where it must not be fetched or
     kept. An agent that guesses either wrong costs a long download, or a run
     against the wrong copy. -->

<!-- Example:
  - Public datasets come from `<mirror-url>`, never the original hosts.
  - `<large-dataset>` is on that mirror too, under `<path>`; never download it
    to this machine.
  - File names, label conventions and what not to do are in
    `~/.mindfunnel/<datasets-note>.md`.
-->

## Other agents — how each reaches this baseline

<!-- Only relevant if you run more than one agent against these files.
     One row per agent, naming the path `AGENTS.md` is auto-loaded as.
     Keep it a table: it is the contract, and a wrong row sends an agent
     looking for a file that is not there. -->

<!-- Example:
  | Agent       | `AGENTS.md` is auto-loaded as        |
  | ----------- | ------------------------------------ |
  | Claude Code | `~/.claude/CLAUDE.md`                |
  | Codex       | `~/.codex/AGENTS.md`                 |

  Every entry is a symlink into `~/.mindfunnel/`, so one edit at the real
  file propagates to all of them. Check with `stat -Lc %i` rather than by
  filename if that ever looks doubtful. An agent with no user-global
  instructions file needs a short pointer file instead of a copy — a copy
  goes stale silently.
-->

## Model and effort policy

<!-- Which model runs the main session and which runs subagents, and how
     to switch. Claude Code always loads `~/.claude/rules/*.md`, so a rule
     that must hold for one agent type can live there. -->

<!-- Example:
  - Main model: `"model": "<alias>"` in `~/.claude/settings.json`; for one
    session, `claude --model <alias>`.
  - `general-purpose` subagents run on `<model>` (`CLAUDE_CODE_SUBAGENT_MODEL`
    in settings `env`); agents and skills that declare their own model keep it.
  - A per-agent rule (say, which model a research subagent gets) lives in
    `~/.mindfunnel/claude-code/rules/<name>.md`, with
    `~/.claude/rules/<name>.md` a symlink to it.
  - Long sessions: dump memory before compaction — or let the `cg` plugin
    ask for `/mf:dump` before each automatic one.
-->

## Long-running local jobs

<!-- How this machine treats long runs: sleep behaviour, a launcher that
     caps resources, when a remote box is the better place. -->

<!-- Example:
  - The laptop sleeps mid-run: any job longer than a few minutes must be
    resumable — append each finished unit of work to a JSONL cache with
    `flush()` + `os.fsync()`, so an interruption costs one unit.
  - Inhibit sleep only (`systemd-inhibit --what=sleep …`), not idle or the
    lid switch.
  - Launch any local job that loads the machine through `<launcher>`, which
    caps RAM and CPU — not only the ones that look heavy.
  - Heavy compute never runs here: bulk work (a sweep, many models trained
    or probed) goes to a remote box, and waits for one when all are busy;
    it never falls back to this machine.
-->

## Formatting and linting

<!-- Name the directory holding the hook scripts and let it be the
     authority on what they run. Record only what the scripts cannot say
     themselves: which agent fires them on which event, which agents have
     no bridge at all, and any config path that is secretly a symlink to
     another. Pasting the commands here guarantees they drift. -->

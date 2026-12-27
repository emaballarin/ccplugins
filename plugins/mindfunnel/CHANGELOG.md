# Changelog

All notable changes to the `mf` (mindfunnel) plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## 0.11.0 — 2026-12-27

The same project memory in every harness, [Pi](https://pi.dev) included.

- **`/mf:mfsetup` links Pi.** Where `~/.pi/agent/` (or `$PI_CODING_AGENT_DIR`)
  exists, its `AGENTS.md` becomes a symlink to `~/.mindfunnel/AGENTS.md`, by the
  same rules as the links for Claude Code and Codex: an existing file is never
  replaced. The uninstall command in the README removes it, too.
- **An adapter for Pi** (`pi/`): it gives a session its project's memory folder,
  file format and index, which Claude Code gives its own sessions, and asks
  before another project's memory is changed. Pi loads it through the
  `package.json` at the root of this repository; Claude Code does not read it.
- **The skills speak of "the harness"** where they meant any harness and named
  one. `/mf:park` and `/mf:unpark` say that they are for Claude Code only, whose
  scratchpads they save.
- **Templates.** `AGENTS.md` describes the memory folder as one per project,
  whichever harness reads it. `USER.md` gains a row for Pi and loses the section
  on models and efforts: those stand in each tool's own settings, and prose
  beside them goes stale.

Existing installs: run `/mf:mfsetup` again if Pi is on the machine. Your own
`~/.mindfunnel/` files are never overwritten; copy the new wording of the memory
section in by hand if wanted.

## 0.10.2 — 2026-12-17

The `AGENTS.md` template is byte-identical to the live baseline again. One
bullet joins **Planning & execution**: order a sweep for coverage first,
confidence later, so that a sweep stopped early answers the whole question
coarsely rather than part of it precisely.

`SOUL.md` and `USER.md` are untouched, and no skill logic changed. Installs
seeded before this release keep their own `~/.mindfunnel/AGENTS.md`; copy the
bullet in by hand if wanted.

## 0.10.1 — 2026-12-11

`/mf:dump`'s last step no longer speaks of a closing _line_: when whatever asked
for the dump also asked to be told when it has finished, Claude does exactly what
was asked. `cg` 0.3.1 asks for a command, because a line of text in the middle of
a turn may never reach its hook. No action is needed on existing installs.

## 0.10.0 — 2026-12-10

`/mf:dump` hands back to the work, as `/mf:spinup` has since 0.9.0.

- **A dump is a pause, not an ending.** A dump that interrupted a task (a hook
  asked for it mid-task, as the `cg` plugin's compact-gate does when context
  fills, or Claude took it at a checkpoint of a longer task) now carries on with
  that task right after its report, writing first any closing line the request
  asked for. Its report used to read as the end of the turn: twice on
  2026-12-10 a session stopped there and sat idle until the user came back. A
  dump that was the whole request still ends with its report, and so does any
  `/mf:dump` the user typed, even mid-task: `cg` takes a typed dump's turn as the
  dump, so work done later in that turn would count as saved.

`cg` 0.3.0 adds the deterministic half for its own requests: it blocks, once,
the turn end that follows a dump it asked for mid-task. No action is needed on
existing installs.

## 0.9.5 — 2026-12-10

The `USER.md` template's **Datasets** example follows the live baseline again,
three days after 0.9.4 introduced it. The pattern changed shape: it is no longer
"this set lives on one machine only" but "the big one is on the mirror too —
never download it here", which is the instruction an agent actually needs. The
section's framing comment moves with it, from _which sets live where_ to _where
data comes from and where it must not be fetched or kept_.

Commented examples with placeholders only, as ever; `AGENTS.md` is unchanged and
still byte-identical to the live baseline, `SOUL.md` untouched, and no skill
logic changed.

## 0.9.4 — 2026-12-07

The `USER.md` template is re-synced with the live baseline: two generic patterns
of edits made since 0.9.0's re-sync, as commented examples only, with
placeholders rather than any machine's specifics.

- A **Datasets** section — where large public data comes from, and which sets
  live on one machine only. An agent that guesses either wrong costs a long
  download, or a run against the wrong copy.
- The launcher example now covers **any** local job that loads the machine, not
  only the ones that look heavy.

`AGENTS.md` is unchanged and still byte-identical to the live baseline, `SOUL.md`
untouched, and no skill logic changed. The `/mf:mfsetup` rename shipped in 0.9.3;
this release adds nothing to it.

## 0.9.3 — 2026-12-07

**`/mf:setup` is now `/mf:mfsetup`.** GitHub Copilot addresses a skill by its
frontmatter `name` and keeps only the first of any duplicate, so this plugin's
`setup` and `dm42`'s collided there: `dm42`'s won, and mindfunnel's bootstrap has
been unreachable from Copilot ever since `dm42` landed — 32 of 33 skills arrived,
measured with `copilot skill list`. The skill directory and the frontmatter
`name` both become `mfsetup`, so every harness keys on the same string whichever
of the two it reads. Every reference moved with it: README, NOTICE, the two
templates, `/mf:prime`'s prerequisite message, the plugin description and the
marketplace entry. CHANGELOG history keeps `/mf:setup`, which is what those
releases shipped.

Install impact: the command is `/mf:mfsetup`. Nothing on disk changes — an
existing `~/.mindfunnel/` and its symlinks are untouched by a rename.

## 0.9.2 — 2026-12-02

`/mf:park` with a backslash in a file name is tested only where `sha256sum` is GNU
coreutils'. No skill or script logic changed.

Known limitation: for such a name, `park.sh` and `unpark.sh` write and check an
escaped `SHA256SUMS` line. The uutils `sha256sum`, which Ubuntu 25.10 and later
ship by default (and so CI's `ubuntu-latest`, now 26.04), reports that line as
improperly formatted, so a park whose scratchpad holds such a file stops with
exit 1. Nothing is lost or overwritten. Other names are unaffected.

Tests:

- **The backslash round trip runs with GNU coreutils only.** On another
  `sha256sum` it is skipped, with the reason stated. That makes CI green again on
  Ubuntu 26.04, where that test has failed since 20 November.
- **The general round trip asserts that its tree has no backslash names,** so it
  never comes to depend on GNU's escaping.

## 0.9.1 — 2026-12-02

Housekeeping — coordinated marketplace version alignment across every plugin, in
the same push as 0.9.0 and the new `cg` plugin. Nothing in this plugin changed
since 0.9.0. No skill logic changed.

## 0.9.0 — 2026-12-02

`/mf:spinup` no longer stops to wait after its brief; `AGENTS.md` catches up
with the live baseline, and the `SOUL.md` and `USER.md` examples follow. The new
`cg` plugin (compact-gate) builds on this: it asks Claude to run `/mf:dump`
before Claude Code's automatic compaction, holding the compaction until the dump
is done, and has `/mf:spinup` run after it.

Skills:

- **`/mf:spinup` hands back to the work.** There is no forced "stop and wait for
  direction" any more, not even when memory is empty. Spinup still starts
  nothing new: the memory's next action is reported, not begun. But a task
  already in progress, after a compaction for instance, carries on after the
  brief, and so does one the request named. With nothing pending, the brief
  remains the whole answer. Step 2, Step 3, Step 6, the description and the
  examples say so, and a fourth example covers the post-compaction case.

Templates:

- **`SOUL.md`: four new examples.** How I work gains "I'm not the pipe between
  agents". How to communicate gains "Surface known tensions", "Code is docs"
  and "Advisory notes are hypotheses".
- **`USER.md`: compute and model examples.**
    - Long-running local jobs: heavy compute never falls back to the local
      machine; it waits for a remote box.
    - Compute: choosing among several agent boxes by the job's shape;
      calibrating before a large sweep; keeping a series of runs on one GPU
      model.
    - A new commented-out section, Model and effort policy: the main and
      subagent models, and per-agent rules kept in
      `~/.mindfunnel/claude-code/rules/` and linked from `~/.claude/rules/`.
- **`AGENTS.md` re-synced with the live baseline.** In "Where a job runs is set
  by its cost", when every remote box is busy the job waits for one, queued
  where it will run. The local machine is never the fallback.

Install impact: no manual action is needed. The spinup change reaches every
install. Existing machines keep their `~/.mindfunnel/` files, since `/mf:setup`
never overwrites them. To pick up the `AGENTS.md` rule, copy it across or diff
`templates/AGENTS.md` against your copy. The `SOUL.md` and `USER.md` changes
touch only commented-out examples and need no action.

## 0.8.4 — 2026-11-20

`AGENTS.md` catches up with the live baseline; also part of the coordinated
marketplace version alignment alongside the new `hup` plugin and the `ccsci`
0.10.3 release.

Templates:

- **`AGENTS.md` re-synced with the live baseline.** One new rule under
  Evidence and interpretation: an error estimate must keep the design's
  dependence. Where the compared sides share a unit (data, subjects, seeds),
  redraw or model that unit jointly, never each side alone, and test the
  estimate on a thing against itself: it must never report a difference.

## 0.8.3 — 2026-11-16

Project memory follows Claude Code's own format and keeps project state in
it; `AGENTS.md` catches up with the live baseline, and the `SOUL.md` and
`USER.md` examples follow.

Templates:

- **`SOUL.md`: the "I run experiments myself … defer to me for execution"
  example is gone.** Where a job runs and who launches it is `AGENTS.md`
  §Important constraints and the machine notes `USER.md` points at, so
  `SOUL.md` no longer restates it. The rhythm example loses its "paste results"
  step to match: edit → run → interpret → next.
- **`AGENTS.md` re-synced with the live baseline.** Eight new rules: judge a
  change by everything it moves, not only what it aimed at; a tie in the
  average can hide a difference at the extremes; data that made a choice
  cannot judge it (all three under Evidence and interpretation); a time
  written into a log comes from the clock (Written artifacts and logs); keep
  what later steps depend on outside the session scratchpad (Planning &
  execution); a verified derivation holds only within its assumptions
  (Autonomy and asking); after an edit, re-gate what it touched, not
  everything; call the established rule, don't restate it (both under
  Handling existing code). Four changed rules, two of which reverse earlier
  guidance. Docstrings: any script that will be met again — run by someone
  else, later, or more than a few times — now carries them, and only a
  one-off for the agent's own immediate use goes without; the separate "Leave
  experimental scripts undocumented" bullet, which exempted every
  experimental script, is removed. Progress notes: a note that only shows
  work is going on is now filler, where a one-line progress note was
  explicitly exempt. "Be direct" says that calling a disaster a disaster and
  a provisional signal provisional are the same honesty. "30 seconds of
  verification" becomes "checking the primary source".
- **`AGENTS.md` §Memory system rewritten.** Project memory is the harness's
  own — directory, file format, index — and mindfunnel widens one thing only:
  project state, results and decisions are saved even where the harness's own
  guidance would skip them as status, as a record of finished work, or because
  the project's committed log also holds them. The log is the full record;
  memory carries what a resuming session needs and points to it.
- **`USER.md`: the compute example gains one line** — the order in which to
  take GPUs where you pick them by hand, and that a helper's or a scheduler's
  choice stands as given.

Skills:

- **`/mf:dump` writes the frontmatter Claude Code specifies** — `name`,
  `description`, and the type under `metadata:` — where it used to put `type:`
  at the top level. It leaves any other key Claude Code has added, and moves a
  top-level `type:` under `metadata:` when it next updates that file. A new
  "Important" item states the one deliberate difference from Claude Code's own
  memory guidance: project state is saved.

Existing machines keep their current `~/.mindfunnel/AGENTS.md`, `SOUL.md` and
`USER.md` — `/mf:setup` never overwrites them. To pick the `AGENTS.md` changes
up, copy the eight new rules, the four changed ones and the Memory system
section across by hand, and delete the "Leave experimental scripts
undocumented" bullet; or diff `templates/AGENTS.md` against your copy. The
`SOUL.md` and `USER.md` changes touch only commented-out examples and need no
action. Existing memory files need no migration.

## 0.8.2 — 2026-10-19

`templates/SOUL.md` catches up with the standing hand-off that 0.8.1 added to
`AGENTS.md`.

Templates:

- **`SOUL.md`: the "I run experiments myself" example names its exception.**
  An agent box or cluster that `USER.md` hands to agents is a standing
  hand-off: while it is available and usable, as its note in
  `~/.mindfunnel/machines/` defines it, long runs there are the agent's to
  launch, watch and report. Clusters count as well as single boxes.
- **`SOUL.md`: decision criteria on a handed-off machine.** The agent states
  them and launches; the maintainer challenges them while the run goes.
- **`USER.md` gains the examples `SOUL.md` points at:** one note per remote
  machine or cluster in `~/.mindfunnel/machines/`, read before a session's
  first job there and when a call to it fails, and defining when the machine
  is "available and usable"; a cluster handed off through its scheduler only,
  with minimal work on the login node, kept apart from a cluster you run on
  yourself; a default machine per long job.
- **README:** the `USER.md` checklist gains personal libraries and compute;
  the `SOUL.md` checklist's technical environment is a pointer to `USER.md`;
  the uninstall recipe warns that it deletes your own notes under
  `~/.mindfunnel/`, `machines/` included.

Existing machines keep their current `SOUL.md` and `USER.md` — `/mf:setup`
never overwrites either — and the changed lines are commented-out examples, so
no install needs action.

## 0.8.1 — 2026-10-17

`templates/AGENTS.md` re-synced with the live baseline: standing hand-offs, and
one new rule under "Important constraints".

Templates:

- **`AGENTS.md` re-synced: standing hand-offs.** A machine that `USER.md`
  hands to agents counts as an explicit hand-off while it is available and
  usable: agents launch, watch and collect long jobs there themselves, within
  the policy its notes set, and changes to the machine itself still go to the
  maintainer. §Planning & execution excepts such jobs from plan-and-wait.
- **`AGENTS.md`: a session is not a scheduler.** Work that must follow a long
  job is queued where that job runs, at launch, never left to a session's plan
  to start later: sessions end without warning, and a hand-off that lives only
  in the conversation idles the machine until someone notices.
- **`USER.md`** gains an example line for such an agent box.

Existing machines keep their current baseline — `/mf:setup` never overwrites
`~/.mindfunnel/AGENTS.md` — so copy the changed bullets across by hand to pick
them up.

## 0.8.0 — 2026-10-09

Adds `/mf:park` and `/mf:unpark`, which carry a project's session scratchpads
across a reboot. Scratchpads live under `/tmp`, which a reboot usually clears.

New:

- **`/mf:park`** finds the project's scratchpads — this session's, named in the
  system prompt and checked against `$CLAUDE_CODE_SESSION_ID`, and its sibling
  sessions' — triages them with the person (keep or drop, a reason for each
  drop; `all` keeps every file and symlink) and copies what is kept into
  `<project root>/.mf/park/<session-id>/` with a `MANIFEST.md`. Empty
  directories and special files are never kept. Inside git, `.mf/park/` goes
  into `.git/info/exclude` unless git already ignores it; exit status 3 says
  when it could not be made ignored.
- **`/mf:unpark`** restores a snapshot into the scratchpad (this session's;
  another session's only on request), verifies every entry and deletes the
  snapshot; `--keep` retains it. An entry the target already holds differently
  is never overwritten: it is listed, or with `--beside` its parked version
  goes under `PARKED-<session-id>/`.
- The copying is two scripts, `scripts/park.sh` and `scripts/unpark.sh`: every
  file checked by sha256 and every symlink by its target, a park moved into
  place only once verified, a restore that puts each entry in place under a
  temporary name, and one class of outcome per exit status, each routed by its
  skill.
- Both skills are user-invoked: they write into the project and into `/tmp`.
- `/mf:spinup` notes snapshots still parked, report only.

Changed:

- `templates/AGENTS.md` re-synced with the live baseline: "Fresh-context
  review" covers a results write-up too, checked against its sources — every
  figure recomputed from the raw outputs, every "never" or "every" tested row
  by row.
- NOTICE names the six original skills, and the README counts them.

Install impact: nothing to migrate; the two skills appear on update. The
template reaches new machines only, as `/mf:setup` never overwrites an existing
`~/.mindfunnel/AGENTS.md`: copy the change by hand to have it there.

## 0.7.8 — 2026-10-03

`/mf:dump` and `/mf:spinup` find the memory directory Claude Code actually
uses, and the authoring guide is corrected against current Claude Code and
current models.

Fixed:

- **The memory directory.** Both skills replaced only `/` in `$PWD`. Claude
  Code derives the directory from the repository root — shared by its
  subdirectories and worktrees — and maps every non-alphanumeric character to
  `-`. A path containing `_`, `.` or a space, or a session started in a
  subdirectory, sent dumps to a directory auto-memory never loads and had
  spinup read it back. Both now use the path the system prompt names, else
  derive it as Claude Code does, and name the `autoMemoryDirectory` and
  `CLAUDE_CODE_PROJECT_DIR_NAME` overrides. Memory an earlier version wrote to
  a wrong directory stays there; move it by hand.
- **`/mf:spinup` is read-only throughout.** Two of its passages and
  `references/ledger.md` told it to edit memory; it now flags drift with the
  proposed correction, and `/mf:dump` appends the superseding ledger entry.
- **Staleness check**: `git diff --quiet <sha> -- <path>` replaces the
  `git log -1` comparison, which flagged a `HEAD`-pinned entry stale and missed
  uncommitted edits; `/mf:dump` pins `<sha>` to `HEAD`.
- **File names agree.** Spinup read `user_prefs.md` and `collaboration_style.md`,
  names dump's convention never produces; it now reads `user_*.md`. Dump names
  `results_*` as a `project` dossier.
- **`/mf:spinup` no longer claims "resume"**, which belongs to `/ar:resume`.
- **`references/skill-mechanics.md`**: `allowed-tools` pre-approves tools for
  the invoking turn and restricts nothing; `disallowed-tools` is what removes
  one. Plugin-root material is referenced as `${CLAUDE_PLUGIN_ROOT}/…`, which
  Claude Code substitutes in a `SKILL.md` body.

Changed:

- **`/mf:author`**: a no-op intensifier is deleted or replaced with a checkable
  criterion, not escalated to a stronger word; splitting by sequence waits for
  an observed rush; a prohibition anchors the failure it names; "Done when"
  asks for every rule's reason, stated once at normal volume.
- Numeric caps dropped: the dump, prime, setup and spinup report lengths and
  dump's proposal budget;
  rules restated across Important, Troubleshooting and Anti-patterns are
  stated once.
- Prime, dump and spinup describe legacy state by its shape, not by the plugin
  version that left it; the cleanup logic is unchanged.
- Plugin-root references in skill bodies use `${CLAUDE_PLUGIN_ROOT}/…`.
- `templates/AGENTS.md` re-synced with the live baseline: a one-line progress
  note is not filler; ask when a wrong assumption would compound; an explicit
  hand-off settles where a long job runs; an autonomous loop the maintainer
  started is exempt from per-commit review; the dump cadence lives in
  §Memory system. `templates/USER.md` gains the memory-directory rule, a host
  guard and a long-running-jobs section; `templates/SOUL.md` three more
  generic examples.

## 0.7.7 — 2026-10-03

`/mf:setup` now installs each agent's baseline entry point, and the docs stop
naming a Codex path that Codex never reads. Also carries the coordinated
marketplace version alignment alongside the `ccsci` 0.9.0 release (the new
`bib-audit` skill).

Fixed:

- **`/mf:setup` wires the baseline.** Step 4 also links `~/.claude/CLAUDE.md` →
  `~/.mindfunnel/CLAUDE.md` and `$CODEX_HOME/AGENTS.md` (default `~/.codex/`) →
  `~/.mindfunnel/AGENTS.md`, only for an agent whose dotdir exists. Before this,
  a machine bootstrapped by `/mf:setup` loaded the baseline in neither agent
  unless the links were made by hand. An `AGENTS.override.md` beside the Codex
  link is reported, since Codex reads it instead.
- **`/mf:setup` leaves the user's own targets alone.** Every link — the new two
  and the existing `SOUL.md` / `USER.md` — is created when absent and re-pointed
  only when dangling. A real file, or a live symlink to somewhere else (a
  dotfiles setup), is left as it is and reported; previously a foreign symlink
  was silently re-pointed. Step 4 prints one status line per target.
- **`/mf:setup` re-runs Step 4 on a complete `~/.mindfunnel/`**, so an upgrade
  gains new links instead of stopping at "already set up".
- **Codex reads `~/.codex/AGENTS.md`, not `~/.codex/instructions.md`.**
  Corrected in `/mf:prime`, `/mf:dump`, the README and `templates/USER.md`. An
  `instructions.md` symlink resolves, but Codex never opens it: it looks like
  coverage and provides none.
- **The README uninstall removes only links into `~/.mindfunnel/`.** One `find`
  command, valid in fish, bash, zsh and sh. The previous `rm -f` would also
  have deleted a hand-authored file at those paths.

Changed:

- `templates/AGENTS.md` re-synced with the live baseline: new **Fresh-context
  review before acting on a change**, **Name the unit** and **A check's error
  rate is measured, not assumed** rules; alternatives now carry a concrete
  example each; the per-agent routing-table references are gone.
- `templates/USER.md` examples gain the agent shell (Claude Code's Bash tool
  runs only Bash or Zsh; pin one with `CLAUDE_CODE_SHELL`), `pipefail`, `-O`
  scoped to experiment runs, venvs located through `.envrc`, and a Version
  control section.

Install impact: re-run `/mf:setup` to gain the two baseline links. It never
overwrites `~/.mindfunnel/AGENTS.md` or `USER.md`, so to adopt the three new
baseline rules, the reworded alternatives bullet and the routing-table removal,
copy them from `templates/AGENTS.md` by hand (a `diff` against your live file
shows them). The `templates/USER.md` changes reach new installs only. A
`~/.codex/instructions.md` link made by hand from the old docs is inert and can
be deleted.

## 0.7.6 — 2026-09-26

`templates/AGENTS.md` gains one rule under "Handling existing code", generalised
from the `/ws:test-gate` design in `ws` 0.2.0.

New:

- **Tests ride along additively.** Adding tests leaves every existing test
  running exactly what it ran before: new tests, rows, fixtures and defaulted
  parameters, not restructured shared setup. A bundled test refactor hides which
  change broke and turns discarding an experiment into an un-refactoring. Report
  the duplication; consolidate later, on purpose.

Existing machines keep their current baseline — `/mf:setup` never overwrites
`~/.mindfunnel/AGENTS.md` — so copy the bullet across by hand to pick it up.

## 0.7.5 — 2026-09-26

Housekeeping — coordinated marketplace version alignment alongside the `ws`
0.2.0 release (the new `test-gate`, `test-audit` and `deslop` skills). Nothing
in this plugin was edited. No skill logic changed.

## 0.7.4 — 2026-09-23

Housekeeping — coordinated marketplace version alignment alongside the `ccsci`
0.8.0 release (the new `paper-review` skill). Nothing in this plugin was edited.
No skill logic changed.

## 0.7.3 — 2026-09-03

`templates/AGENTS.md` gains two rules about automated rewriters, generalised from a
session in which a formatter both introduced a latent defect and silently swallowed
several edits.

New:

- **A tool that rewrites your files is making edits you did not review.** Formatters,
  autofixers, import sorters and codemods change code after you reasoned about it, and
  both failure modes are silent. The rewrite can introduce a defect no test can see —
  whenever the language defers evaluation of what was rewritten (type annotations,
  lazily imported names, an unexecuted branch), the broken construct sits inert until
  something introspects it. And it invalidates every later edit that locates its target
  by matching the old text. Run the rewriter and _then_ the tests; a green run from
  before the rewrite says nothing about the file on disk.
- **An edit that finds its target by matching text can silently do nothing.**
  Search-and-replace, `sed` and patch application all report success when they match
  nothing, so a no-op edit is indistinguishable from an applied one until something
  downstream breaks. Assert the match, or confirm the change landed, rather than
  reading the absence of an error as success.

## 0.7.2 — 2026-09-02

`templates/AGENTS.md` gains four rules and absorbs a round of restructuring that
had accumulated in the maintainer's live copy.

New:

- **Never estimate wall-clock effort.** No "~2 hours of careful work", no "a day
  or two", no "quick five-minute fix". There is no clock, no calibration, and no
  view of the reader's interruptions or review speed — but the number reads as
  informative and gets planned around. Scope with what is countable instead:
  files touched, steps, what is reversible, what it blocks, what has to land
  first. A duration only on an outright request, and then keyed to something.
- **`pkill -f` / `pgrep -f` match the command line you launched them from.** The
  pattern sits in the invocation's own `argv`, so any command that both names the
  target and greps for it matches itself. Killing takes out your own shell and
  every later step while looking like it ran; checking reports a finished job as
  alive forever, because an `until ! pgrep -f "…"` loop is waiting on itself.
- **Give alternatives a topology, never a restaurant menu.** Present the space of
  options — the axis of variation, which subsume or exclude which, where the
  branch lies — not a list of disconnected proposals. Replaces the two narrower
  bullets that previously said "suggest one next step" and "a decision is a
  brief".
- **Read the log before re-deriving anything.** Settled decisions, measured
  numbers and rejected approaches are already written down.

Changed:

- **Where a job runs is set by its cost, not its kind** replaces the blanket
  "don't run builds or long-running commands": short and iterative work runs
  locally, long or compute-heavy work is written up for the remote box, and
  anything touching shared infrastructure is printed and asked about.
- Two new top-level sections — **Evidence and interpretation** and **Written
  artifacts and logs** — collect rules that were previously scattered through
  General principles and Planning & execution. No rule was dropped in the move.
- The intro now points at `PROJECT.md`, `~/.mindfunnel/SOUL.md` and
  `~/.mindfunnel/USER.md` explicitly, and says which wins on conflict.
- `templates/USER.md` replaces the single `Codex / multi-agent compatibility`
  section with `Personal libraries and compute`, `Other agents — how each reaches
this baseline`, and `Formatting and linting`. `templates/SOUL.md` gains
  clearer fill-in guidance; its sections are unchanged.

## 0.7.1 — 2026-08-06

`templates/AGENTS.md` gains a **Density, not brevity** rule under Communication
style: cut length by raising signal per line, never by dropping numbers,
mechanisms, decision-changing caveats or the unflattering part, with a concrete
list of filler to remove on sight and a "could a third go with nothing lost?"
check before sending.

The same file also absorbs four rules that had drifted into the maintainer's
live user-global copy without ever reaching the shipped template — _Removing a
limitation can unmask a defect it was hiding_, _Record the investigation behind
a no-op_, _A change of severity class has to reach the summary_, and _Verify the
verifier, when it gates something irreversible_. A machine seeded by `/mf:setup`
now gets the current baseline rather than a stale one.

No skill logic changed.

## 0.7.0 — 2026-08-06

Adds a fifth skill, `/mf:author` — the reference for writing any document an
agent reads: a skill, an `AGENTS.md` / `CLAUDE.md`, or a file either points at.
Covers context pointers and how their wording (not their target) decides
retrieval reliability; the context-load / cognitive-load pair; the information
hierarchy and progressive disclosure; co-location and sprawl; completion
criteria split into clarity and demand, with premature completion as the failure
mode; when to split by sequence; leading words and the negation trap; and a
pruning discipline covering single source of truth, environment-as-source-of-
truth, relevance, sediment and no-ops. Ships `references/skill-mechanics.md` for
the skill-specific branch — frontmatter, the model- versus user-invoked choice,
and router skills.

Model-invocable, with triggers narrowed to authoring or pruning agent-facing
documents. The existing four skills are unchanged.

Adapted from `writing-for-agents` in [mattpocock/skills](https://github.com/mattpocock/skills)
(MIT); see the new [NOTICE](NOTICE). Material specific to that repository was
removed and this marketplace's frontmatter and bundled-resource conventions
added, along with two further invocation tests — side effects, and
interaction-mode blast radius.

## 0.6.2 - 04-08-2026

Housekeeping — coordinated marketplace version alignment. Nothing in this plugin
was edited. No skill logic changed.

## 0.6.1 — 2026-07-30

Housekeeping — coordinated marketplace version alignment, alongside the addition
of the `tml` (tuneml) plugin and the removal of `parml`. Nothing in this plugin
was edited. No skill logic changed.

## 0.6.0 — 2026-07-27

Coordinated marketplace version bump, alongside a repository-wide formatter pass
and the addition of the `parml` (paretoml) plugin. The formatter normalised the
newly added files only — this plugin's were already conformant from the `e8fd3cd`
pass and are byte-unchanged. No skill logic changed.

## 0.5.0 — 2026-07-27

Coordinated marketplace version bump, alongside the `ccsci` 0.4.0 kernel-syntax
fix. No skill logic changed.

## 0.4.2 — 2026-07-23

### AGENTS.md — two universal guidelines

Two more agent-neutral rules carried by `templates/AGENTS.md`: **dose-response is
a result** (judge a mechanism by direction and dose-response, not distance to
target; a sweep that stopped at its largest value is _under-tested_, not
_failed_; "best so far, still unsatisfactory" is a valid verdict) and **never
route around a human-required control** (don't disable, flag-skip, or work around
a signature / auth / review gate / confirmation — a bypassed control is
indistinguishable from a properly attested one). No skill logic changed.

## 0.4.1 — 2026-07-23

### AGENTS.md template sync + universal guidance

Sync the shipped `templates/AGENTS.md` with the current user-global baseline, and
carry two universal, agent-neutral guidelines in it: a **decision-brief** rule
(lead with a recommendation and reason, an honest upside _and_ downside per
option, never silently drop or merge one) and a **completion-status** rule
(`DONE` / `DONE_WITH_CONCERNS` / `BLOCKED` / `NEEDS_CONTEXT`, with a
`STATUS / REASON / ATTEMPTED / RECOMMENDATION` escalation shape). No skill logic
changed.

## 0.4.0 — 2026-07-23

### New — the provenance-and-trust ledger

Memory gains a second layer alongside the narrative Markdown: an append-only
`ledger.jsonl` in the auto-memory dir, holding atomic claims / decisions /
learnings. Each entry carries an **epistemic trust** level — `guaranteed` >
`observed` > `given` > `user-inferred` > `agent-inferred`, plus a non-truth-apt
`opinion` — and its **provenance** in a `sources` array (paths, commit-pinned
`path@sha`, run-ids, URLs). Supersession is a field (`supersedes`), not a
separate log: revisions append, and replay takes latest-wins per `key`.

- `/mf:dump` — new **Step 5b** appends ledger-worthy assertions (honest trust
  rung, real provenance, append-only). Prose state stays in Markdown; no
  double-logging.
- `/mf:spinup` — new **Step 3b** replays the ledger (drop superseded, newest per
  `key`), ranks by trust, and staleness-checks `sources` (`path@sha` changed →
  possibly-stale; missing `path` → orphaned), refusing to cite stale entries as
  current fact.
- Schema, trust ladder, and replay/staleness semantics: bundled
  `references/ledger.md` (single source of truth for both skills).

## 0.3.2 — 2026-07-09

Content patch to `templates/AGENTS.md`. No skill logic changed.

### New guidance — to-do lists for multi-step work

`## Planning & execution` gains a third bullet: any request that
decomposes into a list of tasks, or that is complex enough to carry
intermediate state, is tracked in the agent's native to-do / task-list
mechanism, created up front and kept current as work proceeds. Only
genuinely one-off, single-action tasks are exempt; harnesses exposing
no such tool fall back to an explicit checklist in the reply.

The bullet deliberately names no concrete tool. `AGENTS.md` is
agent-neutral, and harness tool names churn across releases. It also
states outright that a to-do list is in-session working state rather
than persisted memory, so it cannot be misread as contradicting
`/mf:dump`'s standing "don't create TODO lists in memory" anti-pattern.

### Template drift repaired

Two bullets present in a live `~/.mindfunnel/AGENTS.md` had never been
reflected back into the template, so a fresh `/mf:setup` seeded an
incomplete file. Both now ship in `templates/AGENTS.md`:

- **Small-sample signals are hypotheses, not results.**
  (`## Communication style`) — a trend across a handful of seeds or runs
  can reverse at the planned scale. Flag such signals as provisional and
  confirm at full sample size before reframing the narrative.
- **Specs are authoritative — never silently reconcile a spec-vs-reality
  mismatch.** (`## Autonomy and asking`) — when an authoritative source
  conflicts with what is observed, surface the conflict and ask. Do not
  amend the source to fit the observations, and do not quietly adapt the
  work to whatever happens to be there.

### No automatic migration

`/mf:setup` seeds with `cp -n` and never overwrites an existing
`~/.mindfunnel/AGENTS.md`. Machines bootstrapped under any earlier
release keep their current file untouched; merge the three bullets by
hand to pick them up. Fresh machines get them from the template.

## 0.3.1 — 2026-07-07

Formatting-only patch: normalised an emphasis delimiter in
`templates/SOUL.md`. No behavioural change.

## 0.3.0 — 2026-04-24

Major structural refactor: cleanly split user-global content from
project-scoped content. Contributors cloning a primed repo now see
`AGENTS.md`, `CLAUDE.md`, and `PROJECT.md` as committed source files —
no more gitignored symlinks into a per-machine path.

### New scaffolding file: `USER.md`

Captures per-machine, per-user preferences (shell, Python defaults,
formatter paths, multi-agent hook bridges) that used to be mixed into
`AGENTS.md`. Lives user-global at `~/.mindfunnel/USER.md`, reachable
via `~/.claude/USER.md` and `~/.codex/USER.md` symlinks. Never stamped
into a project.

### `SOUL.md` is now user-global only

No longer stamped into project roots. Lives at `~/.mindfunnel/SOUL.md`
with `~/.claude/SOUL.md` + `~/.codex/SOUL.md` symlinks. Same treatment
as the new `USER.md`: shapes every session on every project, but never
leaves the maintainer's machine.

### `AGENTS.md` split — user-global engineering style vs. committed project stub

- `~/.mindfunnel/AGENTS.md` (user-global): the maintainer's
  project-agnostic engineering style. Loaded via `~/.claude/CLAUDE.md`
  and `~/.codex/instructions.md` on every machine. Never stamped into
  a project.
- `./AGENTS.md` (per project): a small, committed, project-scoped stub
  from the new `templates/project-AGENTS.md`. Points at `PROJECT.md`
  for deep context, mentions `/mf:spinup` + `/mf:dump` for
  discoverability. Real file, owned by the project, extended per-project
  as it grows.
- `./CLAUDE.md` (per project): intra-repo symlink to `./AGENTS.md`,
  committed. Explicit Claude Code compatibility; no more symlinking
  into `~/.mindfunnel/`. Intra-repo symlinks track cleanly in git on
  POSIX.

### `/mf:setup`

Seeds `~/.mindfunnel/USER.md` from a bundled template (non-destructive,
same contract as `SOUL.md`) and creates `~/.claude/{SOUL,USER}.md` +
`~/.codex/{SOUL,USER}.md` symlinks idempotently. Skips an agent dotdir
that doesn't exist (Claude-only or Codex-only machines). Never clobbers
a real file in any target.

### `/mf:prime` rewritten

Stamps the project-scoped `AGENTS.md` stub (if absent), creates the
intra-repo `CLAUDE.md` symlink, touches an empty `PROJECT.md`, cleans
up legacy pre-0.3.0 symlinks (`./AGENTS.md`, `./CLAUDE.md`, `./SOUL.md`
pointing into `~/.mindfunnel/`), and strips stale `AGENTS.md` /
`CLAUDE.md` entries from `.gitignore` so the new committed files
actually stage. Hand-authored regular files at those paths are never
overwritten.

### `/mf:spinup` + `/mf:dump`

Priming-detection simplified: the "is this project primed?" check now
looks for `AGENTS.md` + `PROJECT.md` (instead of the old `CLAUDE.md` /
`SOUL.md` / `PROJECT.md` triple). Memory-dir existence under
`~/.claude/projects/<slug>/memory/` remains the authoritative "has this
session been worked on" signal; the two files are the secondary "wired
up for mindfunnel" signal.

`/mf:dump`'s "rare propose user-global edit" step now distinguishes the
user-global `~/.mindfunnel/AGENTS.md` from the per-project `./AGENTS.md`
explicitly, and covers all three user-global files (`SOUL.md`,
`AGENTS.md`, `USER.md`) as candidate targets. Writes go directly to
`~/.mindfunnel/`, never to the symlink aliases.

### Template refreshes

- `templates/AGENTS.md` (user-global): agent-neutral title, new
  Planning & Execution section (plan-first + pre-mortem bullet),
  strengthened code-hygiene guidance for multi-file refactors and
  sub-agent delegations, memory-system section framed conditionally
  so the file reads cleanly on a machine without `mindfunnel`,
  explicit `~/.mindfunnel/` paths for `SOUL.md` and `USER.md`
  references, opening paragraph reflects the user-global-only role.
- `templates/project-AGENTS.md` (new): the per-project stub.
- `templates/SOUL.md`: Locale & conventions section (language / date /
  time), interruption-cue example, "where do heavy commands belong"
  prompt in the Technical environment section, header docstring
  updated for user-global placement.
- `templates/USER.md` (new): skeleton with Memory-system /
  Shell / Python / Codex-compat sections for the maintainer to
  fill in.
- `templates/PROJECT.md`: three new commented-out sections (How to
  run / test / lint, Known pitfalls, What not to touch), External
  systems reordered before Glossary.

### Breaking change — automatically handled on re-prime

Every project primed under any 0.2.x release has `./CLAUDE.md`,
`./AGENTS.md`, `./SOUL.md` as symlinks into `~/.mindfunnel/`, plus the
corresponding `.gitignore` entries. Re-running `/mf:prime` in each
project migrates them:

- `./AGENTS.md` legacy symlink → replaced with the project stub (real file).
- `./CLAUDE.md` legacy symlink → repointed to local `./AGENTS.md`.
- `./SOUL.md` legacy symlink → removed (`SOUL.md` is user-global only now).
- `.gitignore` — `AGENTS.md` and `CLAUDE.md` lines stripped (the new
  committed files would otherwise fail to stage).
- `.gitignore` `SOUL.md` line → left in place (harmless; touching a
  tracked file unprompted is out of scope).

For repos primed under ≤ 0.2.1 (which committed `CLAUDE.md` /
`AGENTS.md` as symlinks because the `.gitignore` coverage was
incomplete at the time), run `git rm --cached CLAUDE.md AGENTS.md`
first to untrack the broken symlinks, then `/mf:prime` to stamp the
real files. See `/mf:prime`'s Troubleshooting section for the full
migration incantation.

## 0.2.2

- `/mf:prime` now adds `SOUL.md`, `CLAUDE.md`, **and** `AGENTS.md` to `.gitignore`. Previously only `SOUL.md` was excluded, which let `CLAUDE.md` and `AGENTS.md` get committed as symlinks pointing into `~/.mindfunnel/` — a per-user, per-machine path that doesn't exist for anyone else's clone. `PROJECT.md` stays committed as before; it's the only real, project-owned file of the four.
- **User migration required** for projects primed with 0.2.0 or 0.2.1. Existing primed repos already have `CLAUDE.md` and `AGENTS.md` tracked. After upgrading, in each such repo:

    ```fish
    # top up .gitignore (or just re-run /mf:prime, which does this now):
    printf 'CLAUDE.md\nAGENTS.md\n' >> .gitignore

    # untrack the committed symlinks without deleting them on disk:
    git rm --cached CLAUDE.md AGENTS.md

    git commit -m "mindfunnel: untrack per-machine symlinks"
    ```

    `git rm --cached` is deliberately NOT automated by `/mf:prime` — untracking already-committed files is a destructive operation on shared history and wants explicit user intent. Re-running `/mf:prime` on a <= 0.2.1 repo is safe: it will top up `.gitignore` with the missing entries, but won't touch the index.

## 0.2.1

- `/mf:dump` and `/mf:spinup` are now model-invocable. `/mf:dump` can fire autonomously at natural checkpoints or approaching context saturation; `/mf:spinup` has a narrow trigger (explicit resume / catch-up / "where were we" phrasing only) to avoid bloating trivial asks with a brief. `/mf:setup` and `/mf:prime` remain user-only — both have side effects that want deliberate invocation.
- `/mf:spinup` step 1 no longer shells out to compute the memory-dir slug. The path is deterministic, so the skill now reads `MEMORY.md` directly at the conventional location and only falls back to dir-probing on ENOENT.

## 0.2.0

- `/mf:prime` no longer touches `~/.claude/`. Removed the legacy global `~/.claude/SOUL.md` convenience symlink; the skill's scope is now strictly the current project root and `~/.mindfunnel/`.

## 0.1.0 — initial release

- `/mf:setup` — one-time bootstrap of `~/.mindfunnel/` from bundled templates.
- `/mf:prime` — prime the current project with symlinks to `~/.mindfunnel/` and a project-local `PROJECT.md`.
- `/mf:dump` — consolidate the current session's non-derivable state into Claude Code's auto-memory dir.
- `/mf:spinup` — read the auto-memory at the start of a new session and emit a tight "where we are + next action" brief.

# Changelog

All notable changes to the `ar` (autoresearch) plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## 0.4.14 — 2026-12-07

Housekeeping — coordinated marketplace version alignment alongside the `setup`
renames in `mf` (`/mf:mfsetup`) and `dm42` (`/dm42:dmsetup`), which free both
from Copilot's frontmatter-name collision. Nothing in this plugin was edited.

## 0.4.13 — 2026-12-02

Housekeeping — coordinated marketplace version alignment alongside the `mf`
0.9.0 release (`/mf:spinup` hands back to the work; templates re-synced) and the
new `cg` plugin (compact-gate: `/mf:dump` before an automatic compaction,
`/mf:spinup` after). Nothing in this plugin was edited. No skill logic changed.

## 0.4.12 — 2026-11-20

Housekeeping — coordinated marketplace version alignment alongside the new
`hup` plugin (the built-in "You should know" heads-ups, piped to Claude), the
`mf` 0.8.4 release (`AGENTS.md` re-synced) and the `ccsci` 0.10.3 release
(four skill descriptions that route). Nothing in this plugin was edited. No
skill logic changed.

## 0.4.11 — 2026-10-19

Housekeeping — coordinated marketplace version alignment alongside the `mf`
0.8.1 and 0.8.2 releases (the `AGENTS.md`, `SOUL.md` and `USER.md` templates)
and the `ccsci` 0.10.2 release (the `paper-review` rules). Nothing in this
plugin was edited. No skill logic changed.

## 0.4.10 — 2026-10-09

Housekeeping — coordinated marketplace version alignment alongside the `mf`
0.8.0 release (the new `park` and `unpark` skills) and the `ccbar` 0.3.0 release
(its `links` and `tokens` settings). Nothing in this plugin was edited. No skill
logic changed.

## 0.4.9 — 2026-10-03

The stop sentinel is now one the driver can see, and natural stops write one.

Fixed:

- **`ar-loop.sh` halts on a `stopped` sentinel however it is spaced.** It
  matched the literal `"status":"stopped"`, while `/ar:stop` documented — and
  `json.dumps` writes — `"status": "stopped"`; such a sentinel never stopped the
  driver, which kept launching passes up to `AR_MAX_PASSES` (200). `/ar:stop`
  and `state-schema.md` now show the compact form, which also halts copies of
  `ar-loop.sh` already in a project's `./.ar/`. The driver looks for a sentinel
  in the active segment (after the last config header): a new segment opened
  after a stop runs, and a result line that a pass in flight appends after
  `/ar:stop`'s sentinel no longer hides it. Existing runs keep their copied
  `./.ar/ar-loop.sh`; re-copy `templates/ar-loop.sh` to get this check.
- **Natural stops write the sentinel; an interrupt does not.** On target,
  `maxRuns` or `maxSeconds`, `/ar:resume` (and protocol §4) appended nothing, so the driver started a
  fresh session for every remaining pass, each rediscovering the stop.
- **`/ar:resume`, `/ar:status`, `/ar:report` and `/ar:stop` read the whole
  `ar.jsonl`.** `tail -50` dropped the segment's config header and early keeps
  once a run passed about 50 lines; `resume-loop.md` §1 reads every line.

Changed:

- Plugin-root references in skill bodies use `${CLAUDE_PLUGIN_ROOT}/…`, which
  Claude Code substitutes; a bare `references/…` token resolves against the
  skill's own directory, where those files are not.

## 0.4.8 — 2026-09-28

Housekeeping — coordinated marketplace version alignment alongside the `ccsci`
0.9.0 release (the new `bib-audit` skill). Nothing in this plugin was edited.
No skill logic changed.

## 0.4.7 — 2026-09-26

Housekeeping — coordinated marketplace version alignment alongside the `ws`
0.2.0 release (the new `test-gate`, `test-audit` and `deslop` skills). Nothing
in this plugin was edited. No skill logic changed.

## 0.4.6 — 2026-09-23

Housekeeping — coordinated marketplace version alignment alongside the `ccsci`
0.8.0 release (the new `paper-review` skill). Nothing in this plugin was edited.
No skill logic changed.

## 0.4.5 — 2026-09-02

Housekeeping — coordinated marketplace version alignment alongside the `mf`
guidance update and the `ccsci` 0.7.0 release. Nothing in this plugin was
edited. No skill logic changed.

## 0.4.4 — 2026-08-06

Housekeeping — coordinated marketplace version alignment alongside the `mf`
guidance update and a repository-wide `hyperformat` pass. Nothing in this plugin
was edited. No skill logic changed.

## 0.4.3 — 2026-08-06

Housekeeping — coordinated marketplace version alignment, alongside the addition
of the `ws` (whetstone) plugin and the new `/mf:author` skill in `mf` 0.7.0.
Nothing in this plugin was edited. No skill logic changed.

## 0.4.2 - 04-08-2026

Housekeeping — coordinated marketplace version alignment. Nothing in this plugin
was edited. No skill logic changed.

## 0.4.1 — 2026-07-30

Housekeeping — coordinated marketplace version alignment, alongside the addition
of the `tml` (tuneml) plugin and the removal of `parml`. Nothing in this plugin
was edited. No skill logic changed.

## 0.4.0 — 2026-07-27

Coordinated marketplace version bump, alongside a repository-wide formatter pass
and the addition of the `parml` (paretoml) plugin. The formatter normalised the
newly added files only — this plugin's were already conformant from the `e8fd3cd`
pass and are byte-unchanged. No skill logic changed.

`parml` sits directly upstream of this plugin: `/parml:plan` reaches an operating
point under an explicit quality floor and then **offers** the `/ar:start` handoff
with its cost stated, sharing this plugin's protocol vocabulary — noise floor,
keep threshold, locked harness — so nothing needs restating across the boundary.
No change to `ar` was required to support it.

## 0.3.0 — 2026-07-27

Coordinated marketplace version bump, alongside the `ccsci` 0.4.0 kernel-syntax
fix. No skill logic changed.

## 0.2.1 — 2026-07-23

Housekeeping — coordinated marketplace version alignment. No skill logic changed.

## 0.2.0 — 2026-07-23

### New — completion-status protocol

The four action skills (`/ar:start`, `/ar:resume`, `/ar:report`, `/ar:stop`) now
end with a terminal status token — `DONE`, `DONE_WITH_CONCERNS`, `BLOCKED`, or
`NEEDS_CONTEXT` — plus a `STATUS / REASON / ATTEMPTED / RECOMMENDATION` shape at
escalation points. This gives a human, or the unattended `ar-loop.sh` driver, a
grep-able outcome for each run without parsing the whole reply; it is additive
and never replaces `ar.jsonl` state or the skill's own output. `/ar:status` is
read-only and exempt. Shared contract: bundled `references/completion-status.md`.

Initial release. A skill-only autonomous experiment loop: propose one change,
measure it, keep it only if it beats the noise floor, repeat.

### Five skills

`/ar:start` opens a run (dedicated branch, `./.ar/` scaffold, baseline noise
floor), `/ar:resume` advances it, `/ar:status` reports read-only, `/ar:report`
writes the summary, `/ar:stop` ends it. One loop plus a small control surface —
no verb sprawl.

### Statistical gating

A change is kept only when its improvement exceeds the measured noise floor.
Baseline and floor are fixed once per segment from `baselineRepeats` repeats of
the unmodified harness. Confidence (`improvement / noiseFloor`) is recorded and
surfaced but never auto-acts beyond the keep threshold. Candidates in the
1.0×–2.0× band are re-run across seeds and compared on means before a verdict.

### Locked harness

`benchmark.sh`, `checks.sh`, `evaluator.py` and the metric-emitting code are
off-limits for the whole run, enforced by rejecting any diff that touches them.
An agent free to redefine the number it is optimising will eventually improve
the number by weakening the measurement. A harness change ends the segment and
forces a fresh baseline, because metrics either side of it are not comparable.

### Branch interlock

Nothing acts on a branch it did not create. `/ar:start` opens `ar/<slug>-<date>`,
carries the incoming working tree across — uncommitted and untracked files
included — and commits it immediately as the revert floor, so the loop's
`git checkout -- . && git clean -fd` can never reach pre-existing work. Reverts
deliberately omit `-x`: `./.ar/` is gitignored, and that is what keeps `clean`
from deleting the run's own state.

### No hooks, no MCP

No hooks, no MCP servers, no settings patching, no daemon. Loop
continuity comes from state on disk being re-read as the first action of every
invocation, which also makes the loop survive compaction and session resets.
Unattended overnight runs use `templates/ar-loop.sh`, an ordinary process run by
hand rather than a registered hook.

### State boundary

Every artefact lives in the target repo's `./.ar/`. Nothing is written outside
it, and no shared or global store is touched — installing `ar` cannot change what
any other plugin sees.

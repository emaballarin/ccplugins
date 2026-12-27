# Changelog

All notable changes to the `cg` (compactgate) plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## 0.5.0 — 2026-12-27

- **An adapter for [Pi](https://pi.dev)** (`pi/`), with the same rhythm: a dump
  before an automatic compaction, a spinup after it, and work that was
  interrupted carries on. Pi checks its compaction point before every reply and
  lets an extension refuse, so the adapter needs no waiting process and shares no
  code with the hook. Pi loads it through the `package.json` at the root of this
  repository; Claude Code does not read it.

The hook for Claude Code is unchanged; existing installs need no action.

## 0.4.3 — 2026-12-22

- **The README's window example covers every model.** It set `autoCompactWindow`
  for one model version, under `modelSettings`, and the next version does not
  inherit that: it starts at Claude Code's own window, and the gate no longer
  acts where it was tuned to. The example is now the top-level
  `autoCompactWindow`, which reaches every model and version without one of its
  own. The gate already read both forms; no hook logic changed. The test
  fixtures name Opus 5.6.

Existing installs need no action. To stop setting the window again for each new
model, move it to the top level of `~/.claude/settings.json` and drop the
per-version ones.

## 0.4.2 — 2026-12-16

- **No note about the Claude Code version.** At the first tool call on each new
  Claude Code release, the gate showed a note that it had been validated on an
  older version: in practice after every update, with nothing to act on. It is
  gone. If an update changes how compaction works, the `gap` line in the log is
  where it shows.

Existing installs need no action; restart running sessions to load it. The old
`version-noticed-*` files in `~/.claude/compact-gate/` are no longer read and can
be deleted.

## 0.4.1 — 2026-12-11

- **No reminder while a precompute waits.** The message "Auto-compaction is on
  hold until project memory is dumped. Run these one at a time…" appeared once
  Claude had let the request pass a few tool calls, also while a precompute was
  waiting for its dump, with ~100K tokens of room left: on 2026-12-11, in the
  very reply in which Claude started the dump. It now appears only when the
  compaction is really held: after the wait has ended without a dump, as before,
  also when the waiting hook was killed before it could answer.

Existing installs need no action; restart running sessions to load it.

## 0.4.0 — 2026-12-11

The dump now comes at the moment a background precompute starts, and the fast
swap is back, in every cycle of a window with room for it (above ~300K). Claude
Code precomputes the summary in the background and swaps it in at the compaction
point, keeping word for word what came after the precompute started. The gate used to refuse a precompute without
a fresh dump; Claude Code tried again only after the context had grown, when the
dump was stale once more, so most compactions ran in full and the session waited
for them.

- **A precompute waits for its dump.** The gate asks for the dump and keeps the
  precompute's hook waiting until the dump has ended. The session works on
  meanwhile, and the summary covers the conversation as it was when the
  precompute started: the dump covers all of it, whatever follows. One dump per
  cycle, no top-ups, and nothing to do at the swap.
- **The wait can't freeze the session.** It ends without a dump, as a refusal,
  10K tokens before the compaction point, where Claude Code would block on it;
  when a reply has been due for four minutes; after 25 minutes; and at once when
  you run `/compact`. A full compaction then gets its dump as before. A window
  smaller than the gate believes, such as one set with `--autocompact`, shows in
  how early the precompute starts, and bounds the wait.
- **The early request leaves the first word to the precompute.** With windows of
  about 240K to 440K it came before the precompute did, which made two dumps.
- **A call made together with the completion command is no longer work after the
  dump.** Claude did that in about one dump in fifteen, and a full compaction
  then asked for another one, up to five in a row. Claude Code keeps that whole
  reply word for word, so the dump counts, as long as no other reply follows.
- **A dump cut short by Esc is over.** It used to count as under way until the
  next turn end; now, while a compaction is held or waiting, the next prompt asks
  again.
- **The request says where it comes from.** Claude sometimes took it for a prompt
  injection and put the dump off to its turn end. With a sentence naming the hook
  you installed, Haiku 5.5 followed the first request in 38 of 40 sessions,
  against 27 of 40 without it.
- **`COMPACT_GATE_WAIT`** sets the longest wait in seconds; `0` brings the old
  refusal back. The `PreCompact` hook's timeout is now 30 minutes.

Checked in live interactive sessions (Claude Code 2.1.345, Haiku 5.5) while it was
being written: 34 automatic compactions out of 34 had nothing undumped in the
summary, and none had to be forced. Fourteen were precomputed, each with one
attempt, which waited 4 to 26 seconds for its dump, and 304 behind a five-minute
command; the swap took under 0.1 seconds in thirteen and 2.9 in the one whose
summary was not ready yet. Twenty ran in full, with windows of 150K and 300K,
where a precompute mostly starts too close to the compaction for a dump to fit.
Eight of the 34, two of them precomputed, ran on the released code. Existing
installs need no action; restart running sessions to load it.

## 0.3.1 — 2026-12-11

The gate now sees the end of a dump in a live session. 0.2.0 and 0.3.0 looked
for the completion marker in the transcript file, which Claude Code writes with
a delay: at a turn end the final reply, where the marker usually is, was not in
the file yet (18 of 18 dump endings checked). Such a dump never counted, so the
gate held the compaction, asked for another dump, and blocked another turn end:
on 2026-12-11 five dumps in a row, from 647K to 823K tokens, until the user
compacted by hand.

- **Read from the hooks' own input.** The dump's end, and what came after it,
  come from the events Claude Code hands the hooks, in order, and no longer from
  the transcript. The dump stays fresh while nothing followed its end but one
  closing reply, one prompt, or the two in that order: Claude Code keeps those
  word for word.
- **The end is reported by a command.** The request now asks for
  `echo "compact-gate: dump complete"`, which reaches the hook intact in the
  middle of a turn, where a line of text can be stored reworded. A compaction
  that was due then goes ahead on the very next request; a background
  precompute, at Claude Code's next attempt. The line in the turn's final reply
  still counts. Run without the skill ("nothing new since the last dump"), the
  command does not count, and the gate says so at once.
- **A typed `/mf:dump` vouches only for itself.** Its turn counted as the dump
  whatever else happened in it. Now more text in the same prompt, another prompt
  (queued, or after Esc) or a background task's notice leaves its end unknown:
  it lets no compaction through, and a top-up is due first.
- **Fewer blocked turn ends.** Claude is told to carry on as soon as the dump
  reports its end, and the turn end is not blocked while a background task is
  running or a wake-up is scheduled.
- **A notification is not you.** A background task's notice, or another session's
  message, arriving during a dump the gate asked for mid-task cancelled the
  request to carry on afterwards, as if you had taken over. Now only your own
  prompt does, or Esc. Nor does a notice repeat the request at once any more, which
  could bring up the reminder meant for an ignored one.
- **The gap check waits for its data.** It read the previous compaction's record;
  it now waits until the new one is written, and has its own log line
  (`"action": "gap"`) instead of the `SessionStart` one.

Checked in live interactive sessions (Claude Code 2.1.345) while it was being
written: 23 automatic compactions out of 23 had nothing undumped in the summary,
and none had to be forced. Twenty were full compactions, each let through within
a second of the dump's end; in one of them the marker was only in the final
reply, and that reply was missing from the file. Three were background
precomputes, let through at the prompt after a typed `/mf:dump` and swapped in
about 65 seconds later. The last five, one precompute among them, ran on the
released code. In one session Claude (Haiku 5.5) took the request for a prompt
injection and put the dump off until its turn ended, at 306K tokens with a 150K
window; the gate held the compaction until then.
Existing installs need no action; restart running sessions to load it.

## 0.3.0 — 2026-12-10

The turn no longer ends with a dump the gate asked for in the middle of a task.

- **Carry on after the dump.** A request that reached Claude after a tool call,
  or together with a prompt, interrupted work, but the dump's report reads like
  the end of the turn: twice on 2026-12-10 the session stopped there and sat
  idle until the user came back. The turn end right after such a dump is now
  blocked once, with a reason that asks Claude to carry on with what was in
  progress, or with the user's pending request, and to end the turn only when
  nothing is left or the next step needs the user. Claude Code marks the next
  turn end of a continued turn, so the block never repeats.
- **No late marker.** The block never asks for a forgotten completion marker:
  written after the turn's other work, it would vouch for that work as dumped.
  A dump that ended without it stays as 0.2.0 has it, never fresh, so the next
  attempt asks for a top-up.
- **Left alone:** a dump the gate asked for as the turn was ending, a typed
  `/mf:dump` (also one that answers the gate's request), a dump Claude takes on
  its own, and a dump interrupted by a new prompt.

Existing installs need no action; a session started before the update keeps
the hook it loaded until it is restarted.

## 0.2.0 — 2026-12-10

The dump now comes right before what the compaction summary covers. Until now a
finished dump counted for every automatic compaction attempt in the next quarter
of the window, so work done after the dump could go into the summary without
ever reaching project memory.

- **The summary's cut decides.** Claude Code keeps the last reply before an
  automatic compaction, or before its background precompute started, word for
  word, and summarises the rest. In local transcripts that holds for all 28 full
  compactions (22 manual, 6 automatic; Claude Code 2.1.307–2.1.341); for a
  precompute it rests on only 2 records, one automatic, so that half is
  provisional. The gate lets
  an attempt through only if nothing between the dump's end and that reply would
  be summarised: a prompt, a tool result, a reply, a prompt queued mid-turn, or
  another session's message such as a subagent's report. Otherwise it holds the
  attempt and asks for a short top-up dump. After one top-up it holds a stale
  precompute silently (a fresh one still goes through) and leaves it to the
  compaction itself, which Claude Code retries on every request, so the dump
  lands right before it. The gate tells that retry apart by its size, near the
  compaction point, or by its coming one reply after the last hold, so a window
  smaller than the gate can read is handled too (provisional: in two logged
  cycles, precompute retries came at least two replies apart). Where there is no
  room to hold that compaction (200K models, a full 1M window), every stale
  precompute asks for a top-up instead, with no cap.
- **The first attempt asks for the dump.** The precompute attempts Claude Code
  makes below the old request point (from ~80% of the window) are no longer held
  silently: the first one asks for the dump. The request 50K tokens before the
  compaction point stays, for when no attempt came first.
- **The dump ends at its marker.** The dump's end is the reply with its
  completion marker, found by position in the transcript rather than by time, so
  a top-up never takes an earlier dump's marker for its own. Without a marker,
  a typed `/mf:dump` ends at the last reply of its turn. A dump Claude started
  itself that ends its turn, or runs 40 tool calls, without the marker stops the
  requests but is never fresh, since task work may follow it in the same turn.
- **A swap keeps its label.** A summary precomputed right after a dump is still
  announced as dumped when a later attempt was held before the swap.
- **After the compaction**, Claude is told that memory covers everything the
  summary covers, and that the messages kept word for word are newer. The log's
  `SessionStart` line records how many messages the summary covered past the
  dump's end (`gap_entries`).

A manual `/compact` is unchanged: spinup follows it when a dump finished within
the last quarter of the window. Existing installs need no action.

## 0.1.2 — 2026-12-07

Housekeeping — coordinated marketplace version alignment alongside the `setup`
renames in `mf` (`/mf:mfsetup`) and `dm42` (`/dm42:dmsetup`), which free both
from Copilot's frontmatter-name collision. Nothing in this plugin was edited. No hook logic changed.

## 0.1.1 — 2026-12-02

Housekeeping — coordinated marketplace version alignment across every plugin, in
the same push as 0.1.0 and the `mf` 0.9.0 release. Nothing in this plugin
changed since 0.1.0. No hook logic changed.

## 0.1.0 — 2026-12-02

First release: compact-gate, one command hook (`hooks/hooks.json` →
`scripts/compact-gate.py`, seven events), no skills. It needs the `mf` plugin
(0.9.0 or later, whose `/mf:spinup` hands back to the work after its brief).

- **Dump first.** Within 50K tokens of Claude Code's auto-compaction point, the
  gate asks Claude to run `/mf:dump` at the next natural break. It holds the
  automatic compaction, and the background precompute silently, until the dump
  has finished. Holding needs an auto-compact window below the forced point plus
  ~33K (below ~973K by default). With a 1M-token model's full window, the gate
  asks at the precompute (~784K) and holds that, but the compaction itself
  (~967K) goes ahead. Claude Code's idle compaction (with a 1-hour prompt
  cache, about 54 minutes into an idle spell, from 200K tokens) is held too, and
  so skipped: cg recognises it as an automatic compaction after ten minutes
  without hook activity, and it never starts a dump request.
- **Forced when it must.** It lets compaction run without a dump at 940K tokens,
  or when requests fail because of the hold.
- **Spinup after.** After the compaction, or after a manual `/compact` that a
  fresh dump covers, Claude must run `/mf:spinup` before any other tool call. At
  most two calls are refused, so Claude is never locked out.
- **Never in the way.** A manual `/compact` is never held. If Claude ignores the
  request while compaction is held, the user sees the three commands to run, one
  per line, at no model-context cost. Subagents, headless `-p` runs, sessions with
  auto-compaction off, and agent-team teammates on Linux are left alone. A
  standalone copy that `~/.claude/settings.json` registers, and that still
  exists, takes precedence. The gate fails open on its own errors.
- **Platforms.** It runs on Linux and macOS, with a POSIX shell and Python 3.10+
  as `python3` on `PATH`. Every entry sets `onFailure: "continue"`. On Windows
  without Git Bash, Claude Code would otherwise turn a failing PreToolUse hook
  into a block on every tool call.
- **Validated on** Claude Code 2.1.334. On any other version, the gate says so,
  once per version.

Tests: `tests/test_compact_gate.py` runs the hook as a subprocess against a
throwaway HOME. It covers the nudges, holds, forced allows, dump tracking,
spinup enforcement and exemptions, plus `hooks.json` itself.

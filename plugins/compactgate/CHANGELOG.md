# Changelog

All notable changes to the `cg` (compactgate) plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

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

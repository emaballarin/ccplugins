# Changelog

All notable changes to the `ccbar` plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## 0.3.5 — 2026-12-22

- **Samples name the current Opus.** The README's sample band and table, two
  doc comments and the test fixtures showed Opus 5.5; they now show Opus 5.6.
  The band prints whatever model the session runs, as before: no hook logic
  changed.

Existing installs need no action.

## 0.3.4 — 2026-12-07

Housekeeping — coordinated marketplace version alignment alongside the `setup`
renames in `mf` (`/mf:mfsetup`) and `dm42` (`/dm42:dmsetup`), which free both
from Copilot's frontmatter-name collision. Nothing in this plugin was edited. No hook logic changed.

## 0.3.3 — 2026-12-02

Housekeeping — coordinated marketplace version alignment alongside the `mf`
0.9.0 release (`/mf:spinup` hands back to the work; templates re-synced) and the
new `cg` plugin (compact-gate: `/mf:dump` before an automatic compaction,
`/mf:spinup` after). Nothing in this plugin was edited. No hook logic changed.

## 0.3.2 — 2026-11-20

README: the validator's rule on `$` as Claude Code 2.1.328 applies it — `$`
may also be passed to a function of the module's own, declared at the top of
the same file or imported from another of its files.

Tests: the `AbovePrompt` fixture in `band.test.tsx` gains `isCollapsed`, which
Claude Code 2.1.328's props require; `claude plugin validate` reported its
absence 14 times.

Also part of the coordinated marketplace version alignment alongside the new
`hup` plugin (the built-in "You should know" heads-ups, piped to Claude), the
`mf` 0.8.4 release (`AGENTS.md` re-synced) and the `ccsci` 0.10.3 release
(four skill descriptions that route). No hook logic changed.

## 0.3.1 — 2026-10-19

Housekeeping — coordinated marketplace version alignment alongside the `mf`
0.8.1 and 0.8.2 releases (the `AGENTS.md`, `SOUL.md` and `USER.md` templates)
and the `ccsci` 0.10.2 release (the `paper-review` rules). Nothing in this
plugin was edited. No hook logic changed.

## 0.3.0 — 2026-10-09

Two settings, in `/config`; both default to the band as it was.

- **Token total (`tokens`)**: a choice. `new` (the default) counts new tokens, as before; `metered` adds the cache reads. Each response still counts once, subagents included. Changing it reloads ccbar, which rescans the transcript.
- **Clickable repository and branch (`links`, off by default)**: on GitHub, `owner/name` links to the repository and the branch to its `tree/<branch>` page; a detached `@<sha>` is not linked. The branch link is built from the local name, so an unpushed branch opens a 404. Off by default because where Claude Code does not detect OSC 8 hyperlinks (Apple Terminal, xterm, screen, tmux before 3.4; Konsole and foot without `FORCE_HYPERLINK=1`), each link prints its URL after its text, which can push the rest of the row off the band: at 160 columns, the context bar, tokens and rate limits.
- The two `.tsx` sources are in the house formatter's form; formatting only. Checked on Claude Code 2.1.295 as well as 2.1.289.

Install impact: none; set either in `/config` to use it.

## 0.2.0 — 2026-10-05

- **`Tok Σ` counts new tokens**: uncached input, cache writes and output. Cache reads, the conversation re-sent with every request, are left out. They were 97.9% of the metered total on the session measured (115.7M against 2.4M new), so the figure now shows how far the conversation has grown rather than how often it was re-sent. Still counted once per response, subagents included. The number shown drops sharply on upgrade: that is the definition changing, not data lost.
- **`Session` and `Weekly` wrap together**: the rate-limit windows (`Spend` too, behind a gateway) form one group, joined by a closer `·`, so a narrow row no longer leaves `Weekly` alone on the next one. Below about 45 columns the joined group no longer fits a row and is cut off at its end.
- **Hanging indent**: wrapped rows start under the first row's second segment, unless the indent would cost a row or leave a group too wide for the room beside it; then the whole band wraps flush left.

## 0.1.0 — 2026-10-05

First release. A status band above the prompt, drawn through `ui.render` on `AbovePrompt`:

- **Model and effort**: the main loop's model by name (`Opus 5.5`), and the effort level while extended thinking is on.
- **Repository**: GitHub `owner/name`, branch (`@<sha>` when detached) and a staged-plus-unstaged diff counter read without touching the index: `(+0 −0)` on a clean tree, left out when git cannot read it.
- **Context**: a bar over the model's window, its used part coloured by the `/context` categories, then the free window and the auto-compaction reserve; `used/window (n%)`, the percentage coloured by load against the auto-compaction point.
- **Session tokens** (`Tok Σ`): input, output, cache read and cache write over every API response of the session, subagents included, counted once per response at the largest value its lines record (subagent responses are written only as streaming lines).
- **Rate limits**: `Session` and `Weekly` usage, coloured by load, with reset countdowns to the minute.
- **Layout**: groups joined by one faint `·`, packed into rows by measured width; the bar narrows before the band wraps.
- **Refresh**: a 60 s idle tick plus every turn end, each source paced by its own minimum gap.

# compactgate

**cg** gives a long session's compactions the same rhythm as its days under [mindfunnel](../mindfunnel/README.md): `/mf:dump` before, `/mf:spinup` after. It is one command hook, compact-gate, and no skills. Installing it is the opt-in.

## Install

```
/plugin marketplace add emaballarin/ccplugins
/plugin install mf@ccplugins
/plugin install cg@ccplugins
```

cg calls mf's skills, so install both. To pause it without uninstalling: `/plugin disable cg@ccplugins`.

## What it does

In an interactive session:

1. **Dump first.** 50K tokens before Claude Code's auto-compaction point (with a window set; see below), the gate asks Claude to run `/mf:dump` at the next natural break. It holds the automatic compaction until the dump has finished, and holds the background summary Claude Code precomputes at ~80% too, silently. Claude Code's idle compaction is held as well and so skipped. With a 1-hour prompt cache, it runs about 54 minutes into an idle spell from 200K tokens, and cg recognises it as an automatic compaction after ten minutes without hook activity. It never starts a dump request, though Claude Code may show its own "compaction blocked by PreCompact hook" notice when you come back. If Claude ignores the request while compaction is held, you see the three commands to run, one per line. The reminder repeats every 25K tokens and costs no model context.
2. **Forced only when it must.** At 940K tokens, near where Claude Code would stop the turn, or when requests start failing because of the hold, the gate lets compaction run without a dump. Claude is then told that memory may be behind the summary.
3. **Spinup after.** After the compaction, Claude must run `/mf:spinup` before any other tool call. At most two calls are refused, so it is never locked out. It then carries on with the task.

A manual `/compact` is never held. When a fresh `/mf:dump` covers it, spinup follows it too, so `/mf:dump` then `/compact` is the on-demand checkpoint.

Left alone:

- subagents;
- headless `claude -p` runs;
- sessions with auto-compaction off;
- agent-team teammates on Linux, which it recognises through `/proc`. On macOS they are gated like any session.

## Where it triggers

The gate follows Claude Code's own compaction point, about 33K tokens below the model's auto-compact window. A hook can hold a compaction but not start one, and holding needs room before the point where Claude Code stops the turn. So the gate works as described only with a window below its forced point plus ~33K. That means below ~973K by default, and below ~195K for a 200K-context model. To dump earlier, lower the window. For example, in `~/.claude/settings.json`:

```json
{ "modelSettings": { "claude-opus-5-5": { "autoCompactWindow": 783000 } } }
```

This compacts at ~750K, with the dump requested at ~700K.

Sometimes a 1M-token model's window is the full context. That is Claude Code's fallback, unless its own defaults lower it. Then there is no such room: the compaction point (~967K) lies past the forced point. The gate asks for the dump at Claude Code's background precompute (~784K) instead, and holds that until the dump has finished. The compaction itself goes ahead, covered by that dump when there was one.

Environment knobs, all optional:

- `COMPACT_GATE_DUMP_BUFFER`: how far before compaction to ask. Default `50k`.
- `COMPACT_GATE_FORCE_AT`: the forced point. Default `940k`.
- `COMPACT_GATE_WINDOW`: the window, overriding what Claude Code's settings say. Use it when the window is set somewhere the gate cannot read.
- `COMPACT_GATE_ENTRYPOINTS`: which session kinds it acts in.
- `COMPACT_GATE_HOME`: where its state and log go.

## Requirements and caveats

- **The mf plugin**, for `/mf:dump` and `/mf:spinup`. Without it, Claude cannot dump, compaction is held until the forced point, and the spinup request goes unanswered.
- **Linux or macOS**, with a POSIX shell and Python 3.10+ as `python3` on `PATH`.
    - On stock macOS, `/usr/bin/python3` is 3.9. Install a newer one (for example with Homebrew) ahead of it on `PATH`.
    - The `python3` is whichever one the environment that launched Claude Code provides. An activated venv, pyenv or conda interpreter older than 3.10 turns every hook event into a hook error.
- **Not Windows.** Without Git Bash, Claude Code runs hook commands in PowerShell, which cannot run this one, so every hook event would end in a non-blocking hook error. With Git Bash, the gate itself fails, because it needs `fcntl`. Every entry sets `onFailure: "continue"`, so neither case can block a tool call.
- **State and log** live in `~/.claude/compact-gate/`.
- **Claude Code internals.** It reads Claude Code's transcript format and compaction thresholds, which are undocumented. They were validated on Claude Code 2.1.334. On any other version it says so, once per version.
- **Fails open.** An error of its own never blocks anything.

## Uninstall

```
/plugin uninstall cg@ccplugins
rm -rf ~/.claude/compact-gate/
```

## Links

- Marketplace: [emaballarin/ccplugins](https://github.com/emaballarin/ccplugins)
- Changelog: [CHANGELOG.md](CHANGELOG.md)

## License

MIT. See [LICENSE](../../LICENSE) at the marketplace root. Original work.

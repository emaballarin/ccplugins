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

1. **Dump right before the summary.** Claude Code writes the summary of an automatic compaction either in the background, precomputed from ~80% of the window, or when the compaction runs. Either way it keeps the last reply, and everything after it, word for word, and summarises the rest. At Claude Code's first attempt, the gate holds it and asks Claude to run `/mf:dump` at the next natural break; it also asks 50K tokens before the auto-compaction point (with a window set; see below) if no attempt came first. It lets an attempt through only if nothing the summary would cover came after the dump's end. Claude reports that end by running `echo "compact-gate: dump complete"`, as the gate asks; that line as the last one of its final reply counts too, and a `/mf:dump` you type ends with its turn, provided nothing else entered that turn: no more text in the prompt, no later prompt, no notice from a background task. A dump whose end the gate can't place is never enough on its own. The gate reads all this from what Claude Code hands its hooks, not from the transcript file, which lags behind the conversation. Another session's message, such as a subagent's report, counts as something the summary covers. When work came after it, the gate holds the attempt and asks for a short top-up dump. After one top-up it holds a stale precompute silently (a fresh one still goes through) and waits for the compaction itself: Claude Code retries that on every request, so the dump lands right before it. The gate tells that retry apart by the attempt's size, or by its coming one reply after the last hold, so a window smaller than the gate can read is handled too. Claude Code's idle compaction is held as well and so skipped. With a 1-hour prompt cache, it runs about 54 minutes into an idle spell from 200K tokens, and cg recognises it as an automatic compaction after ten minutes without hook activity. It never starts a dump request, though Claude Code may show its own "compaction blocked by PreCompact hook" notice when you come back. If Claude ignores the request while compaction is held, you see the three commands to run, one per line. The reminder repeats every 25K tokens and costs no model context.
2. **Forced only when it must.** At 940K tokens, near where Claude Code would stop the turn, or when requests start failing because of the hold, the gate lets compaction run without a dump. Claude is then told that memory may be behind the summary.
3. **No stop after the dump.** When the request reached Claude in the middle of a task, after a tool call or together with your prompt, the dump's report used to end the turn, and with nothing running in the background the session sat idle until you came back. Now Claude is told to carry on once the dump has reported its end, and the turn end right after such a dump is blocked once (Claude Code shows this as a stop hook reporting a problem; it is not an error). It still ends the turn when nothing is left or the next step needs you. The block is skipped while a background task is running or a wake-up is scheduled, since that starts the next turn anyway; a background process that never ends, such as a development server, counts as running too. A dump the gate asked for as the turn was ending, a `/mf:dump` you type, one Claude takes on its own, and one you interrupt with a new prompt are left alone; a background task's notice, or another session's message, is not such a prompt unless it comes after you pressed Esc. A dump that ended without reporting it still isn't enough on its own: the next compaction attempt asks for a top-up.
4. **Spinup after.** After the compaction, Claude must run `/mf:spinup` before any other tool call. At most two calls are refused, so it is never locked out. It then carries on with the task.

A manual `/compact` is never held. When a recent `/mf:dump` covers it (one within the last quarter of the window), spinup follows it too, so `/mf:dump` then `/compact` is the on-demand checkpoint.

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

This compacts at ~750K. The dump is asked for at Claude Code's first precompute attempt (about 650K in the two cycles logged so far), or at ~700K if none came first.

Sometimes a 1M-token model's window is the full context. That is Claude Code's fallback, unless its own defaults lower it. Then there is no such room: the compaction point (~967K) lies past the forced point. The gate then works on the background precompute (from ~80% of the window) alone: it asks for a dump, and for a top-up each time work came after it, with no cap, until a precompute starts right after a dump. That can mean several top-ups in one cycle. The compaction itself goes ahead at the forced point, without a fresh dump if no precompute got one.

Environment knobs, all optional:

- `COMPACT_GATE_DUMP_BUFFER`: how far before compaction to ask, when no compaction attempt has asked first. Default `50k`.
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
- **State and log** live in `~/.claude/compact-gate/`. Soon after each compaction, a line with `"action": "gap"` records how many messages the summary covered past the dump's end (`gap_entries`, 0 when the dump came right before it), read from the compaction's own record in the transcript.
- **Claude Code internals.** It relies on Claude Code's compaction thresholds and transcript format, which are undocumented. They were validated on Claude Code 2.1.334. On any other version it says so, once per version.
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

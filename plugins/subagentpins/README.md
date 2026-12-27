# pin

**pin** runs chosen types of subagents on a model and at an effort of their own, whatever the main conversation runs on.
By default it does one thing: `deep-researcher` runs on Opus at `xhigh`. Opus writes the better research reports, and it
resists instructions planted in web pages better; Fable is stronger at wide search. The figures stand in
[`deep-researcher.md`](../ccscience/agents/deep-researcher.md).

## Install

```
/plugin marketplace add emaballarin/ccplugins
/plugin install pin@ccplugins
```

### Requirements

- **Claude Code with function hooks enabled.** The function-hook API is early access and can change between releases; pin
  was built and tested on Claude Code 2.1.358. Function hooks also sit behind a rollout switch: where it is off, pin
  does not load, nothing is pinned, and Claude Code says so in the debug log (`claude --debug`).
- **Access to the pinned model.** Where Claude Code refuses it, the subagent starts on its usual model, and the log says so.

### Settings

`~/.mindfunnel/subagents.json`; without it, the defaults apply. An edit counts from the next subagent on.

```json
{
    "deep-researcher": { "model": "opus", "effort": "xhigh" },
    "Explore": { "model": "haiku" },
    "ccsci:computational-scientist": { "effort": "high" }
}
```

- **The key** is a type of subagent: `name` means it from any plugin, `plugin:name` from that one only and comes first.
- **`model`** is an alias (`opus`) or a full id, **`effort`** one of `low`, `medium`, `high`, `xhigh`, `max`. Either may be
  missing. An effort that comes with a model is used on that model only.
- **`{}`** switches a default off.
- **`"claude-code"` and `"pi"`** inside an entry hold what differs there: `{ "model": "opus", "pi": { "model": "openai-codex/gpt-6.3-astra" } }`.

An entry that cannot be read, or has a name that Claude Code cannot know, is left out and named once in the session; the
others still count. An id that looks right and does not exist is passed on, and the subagent then stops with an error.

## What it does and leaves alone

- It covers subagents that Claude starts, those that a subagent starts, and the agents of a workflow. For those the effort
  applies only where the script leaves it open: no `effort` in the script or its arguments, and no mention of
  another `workflow`. A saved workflow that is started by its name counts as asking.
- A model or an effort that the call asks for wins. An effort in the agent's definition wins, too, except in
  a workflow, where it cannot be seen; its `model` does not.
- Forks and teammates are left alone; a resumed run keeps its model.
- [Pi](https://pi.dev) gets the same from [`pi/subagent-effort.ts`](../../pi/subagent-effort.ts), with the same file and
  two differences. Types carry no plugin's name there, so a key `plugin:name` means `name`. And a model in the call does
  not win where the agent's own definition says `model: inherit`, as that of `deep-researcher` does, or where it is the
  very model of the session that calls, which cannot be told from none.

To see what subagents really ran on, look at the `model` and `effort` of the `assistant` lines in
`~/.claude/projects/<project>/<session>/subagents/`.

## How it works

- **The model** is set in `agent.spawn`, which Claude Code raises before it starts a subagent, a nested one or one of a
  workflow included. pin adds the model there if the call named none.
- **The effort** has no place in that event, so pin sends it with each request of the subagent, in `turn.step`. It looks
  the subagent up once in `$.agent.list()`, which shows whether the call or the definition chose an effort. No list names a
  workflow's agents, so for those it reads the script when the `Workflow` tool is called (`tool.call`).
- **The settings file** is read anew at every start of a subagent. Without a home folder or a readable file, the defaults
  apply; when a hook fails, the subagent starts as it would without pin.

## Design notes

- **No command hook.** A `PreToolUse` hook that rewrites the call would do for the model, but in auto mode Claude Code
  refuses a call whose input a hook changed, and Claude has to send it again. pin leaves the call as Claude wrote it.
- **`xhigh`, not the session's effort.** An inherited effort would sink whenever the session's is lowered, and research is
  the kind of long work on its own that this level is meant for.
- **A file, not `/config`.** Claude Code and Pi read the same one, so that a choice is made once.

## Development

Load the working copy with `claude --plugin-dir plugins/subagentpins`. Claude Code then lays this build's API typings under
`.claude-plugin/types/` (git-ignored); `tsconfig.json` extends them. Edits hot-reload at each turn end.

```
claude plugin validate plugins/subagentpins
claude plugin test plugins/subagentpins
tsc -p plugins/subagentpins
```

These need Claude Code itself and are not part of the repository's CI: run all three before a release. `hooks/pins.ts`
holds the pure logic (reading the file, finding a pin, comparing models) and is also loaded by Pi, so nothing of Claude
Code's API belongs there; `hooks/register.ts` holds the wiring. The tests cover both against a stand-in for Claude Code.
What a real subagent runs on is checked live only.

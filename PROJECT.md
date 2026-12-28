# PROJECT.md: Project-specific context

## What this project is

`ccplugins`: a personal Claude Code plugin marketplace, developed in the
open. Ten plugins: `mf` (mindfunnel), `ccsci` (ccscience), `ar`
(autoresearch), `tml` (tuneml), `ws` (whetstone), `ccbar` (ccbar), `dm42`
(dm42dev), `hup` (cchupipe), `cg` (compactgate), `pin` (subagentpins). `ccbar`,
`hup` and `pin` are the function-hook plugins: TypeScript hooks, no skills. `cg` is the command-hook
plugin: one Python script behind `hooks/hooks.json`, no skills, built on
`mf`'s `/mf:dump` and `/mf:spinup`. `dm42` is the one that compiles
native code: `/dm42:dmsetup` builds a C++ emulator into the user's cache
directory, outside the repository.

## Source layout

```
.claude-plugin/marketplace.json   # the catalogue: one entry per plugin
plugins/<descriptive-name>/       # one plugin each
├── .claude-plugin/plugin.json    # short `name` + `version`
├── skills/<skill>/SKILL.md       # auto-discovered — no "skills" key in plugin.json
├── agents/ references/ templates/ scripts/
└── README.md CHANGELOG.md [LICENSE] [NOTICE]
plugins/ccbar/ plugins/cchupipe/ plugins/subagentpins/  # function hooks instead of skills:
├── hooks/hooks.json + *.ts(x)    #   the hooks module and its helpers
├── types/index.d.ts              #   its type contract: $.state (ccbar), its tool (hup); pin has none
└── tests/*.test.ts(x)            #   run by `claude plugin test`, not CI
plugins/compactgate/              # a command hook instead of skills (cg):
├── hooks/hooks.json              #   seven events, one sh command, onFailure "continue"
└── scripts/compact-gate.py       #   tested by tests/test_compact_gate.py (in CI)
pi/ package.json                  # adapters for the Pi harness: a private Pi package,
│                                 #   not a plugin; plugin-specific ones in plugins/<name>/pi/
└── sandbox/                      #   a second package, which must load last
tests/                            # Tier-1 static + Tier-2 behavioural validation
docs/roadmap.md                   # deferred and parked ideas
```

## How to run / test / format

- Tests, from the repo root (Python 3.14+ is the declared floor; CI pins
  it): `pip install -r tests/requirements.txt && python -m pytest tests/ -q`.
  What each module checks: `tests/README.md`.
- `ccbar`, `hup` and `pin` (TypeScript, run by Claude Code), not in CI and part of
  every release of any (`hup`: `plugins/cchupipe`, `pin`: `plugins/subagentpins`):

    ```
    claude plugin validate plugins/ccbar
    claude plugin test plugins/ccbar
    tsc -p plugins/ccbar
    ```

    `tsc` needs the typings Claude Code lays in `.claude-plugin/types/` when it
    loads the folder (`claude --plugin-dir plugins/ccbar`).

- The Pi adapters (TypeScript), not in CI: `pi/check.sh`, on a machine with Pi installed.
  What each needs, and in which order Pi must load them: `pi/README.md`.

- Format: `~/bin/hyperformat .` (maintainer-local) — the house formatter;
  never hand-roll its steps. Its import reorder and `ruff format` can undo each
  other, so "N files reformatted" may net to no change: check `git diff --stat`.

## Conventions

- **Descriptive directory, short plugin `name`** (`mindfunnel` → `mf`).
  Everything user-facing uses the short name, including a plugin's state
  dir (`./.ar/`, `./.tml/`).
- **A release is** version bump + CHANGELOG entry + every doc restating the
  changed fact (plugin README, root README, `plugin.json` description,
  marketplace entry). Grep for restatements and check `git status` for
  scratch files before calling it done. Tier-1 enforces `plugin.json`
  version == newest CHANGELOG heading.
- **Before asking for commit approval**, state the install impact: is there
  a migration path, do existing installs need manual action?
- **Coordinated bump** — every other plugin up one patch, with a
  "Housekeeping — coordinated marketplace version alignment alongside …
  No skill logic changed." entry — happens only on explicit request; adding
  or removing a plugin never triggers one. When a change could warrant one,
  ask at commit approval; never silently omit it.
- **Bump what was released**: a plugin new in the same commit is not bumped
  again.
- **The Pi package has a version of its own**, in `package.json`: a release that
  changes `pi/` moves it, too. It has no changelog; the commit says what changed.
- **New plugin**: `plugins/` dir, marketplace entry, root README table row,
  layout-tree stanza, install line, license-paragraph mention.
- **Retiring a plugin**: one patch bump recording the supersession, committed
  alone, then the removal commit.
- Unrelated changes go in separate commits.

## Known pitfalls

- `ccbar`, `hup` and `pin` stand on the function-hook API, which is early access and
  moves between Claude Code releases; it also sits behind a rollout switch, so
  an install can load nothing. Re-run their three checks after a Claude Code
  update. The validator's one non-obvious rule: `$` is only ever spelled
  `$.noun.method(…)` where it is called (`read`/`update` excepted), never
  stored or returned, and passed only to a function of the module's own:
  declared at the top of the same file (a function declaration or a const
  bound to one) or imported from another of its files, which the validator
  then checks too (Claude Code 2.1.328).
- `pin`'s `hooks/pins.ts` is also loaded by Pi (`pi/subagent-effort.ts`): keep it free of Claude Code's API.
- `hup` reads the built-in "You should know" plugin's private `$.store`
  record (`sessions`): re-check it live after a Claude Code update. A shape
  change hup recognises shows as `formatMisses` in its own store and one
  toast; one it cannot (fields that keep their shape but change meaning)
  shows as heads-ups that stop arriving while `yskWrites` keeps climbing.
- `cg`'s compact-gate (`plugins/compactgate/scripts/compact-gate.py`) reads Claude Code's
  undocumented transcript format and compaction thresholds, as of 2.1.334 and re-checked on
  2.1.345 (it does not announce the version it runs on: these plugins run always-on in
  development, where a regression shows at once), and where Claude Code cuts a summary: the
  last reply before a compaction, or before its precompute started, is kept (local transcripts, 2.1.307–2.1.345: 28 of 28 full
  compactions and 23 of 23 precomputed ones). After an automatic compaction the
  gate allowed (`last_trigger` `auto`), the log's next `gap` line must show `gap_entries` 0;
  anything else means a summary covered undumped work, through a moved cut or one written
  without a PreCompact hook. A manual `/compact` may show more, by design.
- `cg`'s hook must not judge the current turn from the transcript file: Claude Code writes it with
  a delay, and at a turn end in an interactive session the final reply is not in it. Headless runs
  do have it, and so do fixtures written before the hook call, so both hide that kind of bug (0.2.0
  and 0.3.0 shipped it). `test_compact_gate.py` checks the hook against assumptions, not against
  Claude Code: before a release that touches dump tracking, and when the log shows a Claude Code
  update changed compaction (a `gap` line with `gap_entries` above 0 after an automatic
  compaction, or `no-record` / `no-dump`; then re-derive the thresholds too), run one **interactive**
  end-to-end session, for example in `tmux`, with a small window and a task that reads a dozen
  files of ~10K tokens one at a time:

    ```
    COMPACT_GATE_HOME=<scratch dir> COMPACT_GATE_WINDOW=150000 claude --autocompact 150k \
      --setting-sources "" --allowedTools "Bash Read Write Edit Skill" \
      --plugin-dir plugins/mindfunnel --plugin-dir plugins/compactgate
    ```

    `$COMPACT_GATE_HOME/log` must show `dump-done` with `end` `signal`, `allow-dumped` right after it,
    `spinup-invoked`, and `gap_entries` 0. That shows full compactions only: the precompute starts at
    85% of the window less 20K, too close to the compaction (the window less 33K) to wait for a dump.
    For precomputes use 500K and ~35 files of ~17K tokens: the log must show `wait`, `dump-done`, and
    `allow-dumped` with `waited`, once per cycle, then `precomputed` true in the `gap` line. Also run
    `claude plugin validate plugins/compactgate`.

- While a `cg` hook waits on a precompute, two facts about Claude Code carry the design, both observed
  on 2.1.345 only: the hook runs in the background until the compaction point, where the session
  blocks on it, and the summary covers the conversation as of the hook's _start_. If the second ever
  changed, `gap_entries` would stop being 0.

- Nothing checks the root README's prose, layout tree or license paragraph:
  grep it on every plugin or skill change.
- `test_referenced_paths.py` checks that a referenced file exists, not that
  its contents name the right plugin. After copying between plugins, grep
  for the source plugin's name.
- `§` section anchors are unchecked; prefer item references (`C7`), which
  `test_evidence_grades.py` resolves.
- `plugins/mindfunnel/templates/AGENTS.md` drifts behind the live
  `~/.mindfunnel/AGENTS.md`: `tests/test_template_drift.py` fails locally
  until they are byte-identical (it skips where no live file exists, as in
  CI), so run the suite before an `mf` release. Sync live →
  shipped: copy `AGENTS.md` verbatim; never copy `SOUL.md` / `USER.md`
  (personal, and this repo is public) — port only the generic patterns of
  their live edits, as placeholder examples, when warranted.
- CHANGELOG heading date formats are mixed (`— YYYY-MM-DD` dominates) and
  unvalidated.

## What not to touch

- Released CHANGELOG entries: history, not amended to match the present.
- Python-3.14-only syntax in kernels is correct by policy; don't "fix" it.

# PROJECT.md: Project-specific context

## What this project is

`ccplugins`: a personal Claude Code plugin marketplace, developed in the
open. Nine plugins: `mf` (mindfunnel), `ccsci` (ccscience), `ar`
(autoresearch), `tml` (tuneml), `ws` (whetstone), `ccbar` (ccbar), `dm42`
(dm42dev), `hup` (cchupipe), `cg` (compactgate). `ccbar` and `hup` are the
function-hook plugins: TypeScript hooks, no skills. `cg` is the command-hook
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
plugins/ccbar/ plugins/cchupipe/  # function hooks instead of skills:
├── hooks/hooks.json + *.ts(x)    #   the hooks module and its helpers
├── types/index.d.ts              #   its type contract: $.state (ccbar), its tool (hup)
└── tests/*.test.ts(x)            #   run by `claude plugin test`, not CI
plugins/compactgate/              # a command hook instead of skills (cg):
├── hooks/hooks.json              #   seven events, one sh command, onFailure "continue"
└── scripts/compact-gate.py       #   tested by tests/test_compact_gate.py (in CI)
tests/                            # Tier-1 static + Tier-2 behavioural validation
docs/roadmap.md                   # deferred and parked ideas
```

## How to run / test / format

- Tests, from the repo root (Python 3.14+ is the declared floor; CI pins
  it): `pip install -r tests/requirements.txt && python -m pytest tests/ -q`.
  What each module checks: `tests/README.md`.
- `ccbar` and `hup` (TypeScript, run by Claude Code), not in CI and part of
  every release of either (`hup`: `plugins/cchupipe`):

    ```
    claude plugin validate plugins/ccbar
    claude plugin test plugins/ccbar
    tsc -p plugins/ccbar
    ```

    `tsc` needs the typings Claude Code lays in `.claude-plugin/types/` when it
    loads the folder (`claude --plugin-dir plugins/ccbar`).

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
- **New plugin**: `plugins/` dir, marketplace entry, root README table row,
  layout-tree stanza, install line, license-paragraph mention.
- **Retiring a plugin**: one patch bump recording the supersession, committed
  alone, then the removal commit.
- Unrelated changes go in separate commits.

## Known pitfalls

- `ccbar` and `hup` stand on the function-hook API, which is early access and
  moves between Claude Code releases; it also sits behind a rollout switch, so
  an install can load nothing. Re-run their three checks after a Claude Code
  update. The validator's one non-obvious rule: `$` is only ever spelled
  `$.noun.method(…)` where it is called (`read`/`update` excepted), never
  stored or returned, and passed only to a function of the module's own:
  declared at the top of the same file (a function declaration or a const
  bound to one) or imported from another of its files, which the validator
  then checks too (Claude Code 2.1.328).
- `hup` reads the built-in "You should know" plugin's private `$.store`
  record (`sessions`): re-check it live after a Claude Code update. A shape
  change hup recognises shows as `formatMisses` in its own store and one
  toast; one it cannot (fields that keep their shape but change meaning)
  shows as heads-ups that stop arriving while `yskWrites` keeps climbing.
- `cg`'s compact-gate (`plugins/compactgate/scripts/compact-gate.py`) reads Claude Code's
  undocumented transcript format and compaction thresholds, as of `VALIDATED_VERSION` in the
  script (2.1.334), and where Claude Code cuts a summary: the last reply before a compaction, or
  before its precompute started, is kept (local transcripts, 2.1.307–2.1.341: 28 of 28 full
  compactions; the precompute half on only 2, so provisional). After an automatic compaction the
  gate allowed (`last_trigger` `auto`), the log's `SessionStart` line must show `gap_entries` 0;
  anything else means a summary covered undumped work, through a moved cut or one written
  without a PreCompact hook. A manual `/compact` may show more, by design.
  `test_compact_gate.py` checks the hook against those assumptions, not against
  Claude Code: after a Claude Code update, re-derive the thresholds and run one headless
  end-to-end session before bumping `VALIDATED_VERSION`. Headless runs are exempt by
  default, so opt them in, and shrink the window until compaction happens, with a task
  that reads a few large files one at a time:

    ```
    COMPACT_GATE_ENTRYPOINTS=cli,sdk-cli COMPACT_GATE_WINDOW=150000 claude -p --autocompact 150k \
      --plugin-dir plugins/mindfunnel --plugin-dir plugins/compactgate "<task>"
    ```

    The gate's log (`~/.claude/compact-gate/log`, or `$COMPACT_GATE_HOME/log` when set) must
    show `allow-dumped` and `spinup-invoked`. Also run `claude plugin validate plugins/compactgate`.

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

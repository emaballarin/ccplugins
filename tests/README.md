# Validation suite

## Tier 1 — static

Fast (<1s), free, dependency-light checks that keep the marketplace internally
consistent. They read files only — no plugin code is imported or executed
(kernels are parsed with `ast`), so nothing here needs matplotlib, pypdfium2, or
any other skill dependency installed.

## Run

```bash
pip install -r tests/requirements.txt
python -m pytest tests/ -q
```

**Python 3.14+ is required**, here and for the `ccsci` kernels. It is the
marketplace's declared floor, not an incidental local version: the house
formatter (`hyperformat`) runs `reorder-python-imports --py314-plus`, so every
`.py` in the repo may carry syntax older interpreters reject. CI pins the same
floor — a lower CI version would fail on source that is correct by policy.

CI runs the same command on every push and pull request
(`.github/workflows/validate.yml`).

## What is checked

| Module                      | Invariant                                                                                                                                                                                                                                                                                                                                                                                      |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_frontmatter.py`       | Each skill/agent has valid frontmatter: `name` matches its dir/file, `description` is non-empty, and any `allowed-tools` are known (see `KNOWN_TOOLS` in `_util.py`).                                                                                                                                                                                                                          |
| `test_versions.py`          | Each `plugin.json` `version` equals the newest `## X.Y.Z` heading in that plugin's `CHANGELOG.md`.                                                                                                                                                                                                                                                                                             |
| `test_marketplace.py`       | Every `marketplace.json` entry resolves to a real plugin dir whose `plugin.json` name matches; every plugin on disk is listed.                                                                                                                                                                                                                                                                 |
| `test_readme_sync.py`       | Each plugin README's skills table lists exactly the skills on disk — no undocumented skills, no orphaned rows.                                                                                                                                                                                                                                                                                 |
| `test_referenced_paths.py`  | `templates/…`, `references/…`, `scripts/…`, and `kernel.py` paths referenced inside a SKILL.md exist.                                                                                                                                                                                                                                                                                          |
| `test_substituted_paths.py` | `${CLAUDE_PLUGIN_ROOT}/…` and `${CLAUDE_SKILL_DIR}/…` paths inside a SKILL.md exist under the plugin root and the skill dir respectively.                                                                                                                                                                                                                                                      |
| `test_template_drift.py`    | `plugins/mindfunnel/templates/AGENTS.md` is byte-identical to the live `~/.mindfunnel/AGENTS.md`; on failure it prints the diff (or names a line-ending, BOM or final-newline difference) and the live → shipped `cp` for the machine where the baseline is edited. The one check that reads outside the repo: it skips where no live file exists, so it never runs in CI.                     |
| `test_template_markdown.py` | Every shipped `mindfunnel` template (`templates/*.md`) is structurally valid Markdown: each `<!--` closes before the next opens, a comment opened after text closes on that line, no `-->` sits outside a comment, and each code fence closes (same character, at least as long). A guard fails if the glob finds nothing; a table of valid and broken samples shows the check separates them. |
| `test_kernels.py`           | Each ccsci `kernel.py` parses and still defines every entrypoint its SKILL.md advertises (`KERNEL_API` manifest).                                                                                                                                                                                                                                                                              |
| `test_evidence_grades.py`   | Every `tml` tier-catalogue item carries a grade, every _change_ tier item (A/B/D — C is protocol rules, exempt) also declares a quality exposure, both ladders match what `evidence-grades.md` documents, and every `A#`/`B#`/`C#`/`D#`/`P#` cross-reference resolves. Tier files are discovered on disk, so a new catalogue is covered as soon as it exists.                                  |

## Tier 2 — behavioural (`test_kernel_behaviour.py`)

Tier 1 never executes plugin code. This one does, for the narrow set of ccsci
kernel helpers that are **pure** — no network, no filesystem, no third-party
import. Kernels defer every heavy import into a function body, so importing one
still needs nothing beyond the stdlib and the tier stays as fast and as
dependency-light as Tier 1. Anything needing matplotlib, pypdfium2, pdfplumber
or a live service is out of scope here by construction.

Covered: `finalize_outline` and `finalize_paper_brief` (the two invariants that
guard model-returned JSON), `litrev_contact` (no address configured must mean no
`mailto:` sent at all), `extract_dois`, `dedupe_records`, `pdf_guard_text` (a
delimiter can never be forged out of untrusted page text), the
`grid_geom` / `compose_crops` panel geometry, and `paper-review`'s
`export_notes.tag_three_column_tables` (every three-column table gets its
fixed-width colgroup whatever attributes the renderer emits, and nothing else is
touched).

Two more files extend this tier. `test_kernel_rendering.py` covers the helpers that draw,
compose or render (figure-style's arrow, NaN handling, end-of-line labels and contrast;
figure-composer's exact panel size and dpi; pdf-explore's errors, cache and missing-page reports);
each test skips where matplotlib or PIL is missing. `test_recipe_safety.py` runs every documented
`python3` recipe with a planted `secrets.py` and `json.py` in the working folder, and checks that no
recipe installs anything. Lookups against Crossref, doi.org and DataCite run on recorded responses in
`tests/fixtures/`, never on the network.

This tier earns its keep: writing it surfaced a live defect in `extract_dois`
(a markdown-bolded DOI immediately before a full stop kept its asterisks),
inherited from the Claude Science original and fixed in ccsci 0.7.0. The
regression case is parametrised in the file.

## Behavioural — `mf`'s park scripts (`test_park_scripts.py`)

Runs `plugins/mindfunnel/scripts/park.sh` and `unpark.sh` as `/mf:park` and
`/mf:unpark` do, on throwaway trees in `tmp_path`. The contract is that no path
loses, overwrites or deletes an entry the person did not give up:

- **round trips**: an identical tree (a space, a leading dash, symlinks, a
  symlink-only scratchpad), and a backslash name on its own, with GNU coreutils'
  `sha256sum` only (uutils' cannot check the escaped line back), popped after;
  identical entries already at the target pass, unrelated ones stay, a leftover
  temporary is replaced;
- **park**: a drop list matches exact paths and `/`-ended prefixes only, a line
  matching nothing is exit 6, an empty or absent one keeps everything (the
  `NR==FNR` regression); a failed park leaves nothing; a newline in a name, an
  empty scratchpad, a snapshot inside the scratchpad are refused; an unrestored
  snapshot is exit 4 with counts that hold under another locale and count
  symlinks, replaced only under `--replace`; unreadable or malformed records
  are exit 5, with no counts;
- **unpark**: a differing entry, a symlink in its place or on its path, and an
  exact symlink target are conflicts that keep the snapshot (exit 1), and
  `--beside` restores their parked versions under `PARKED-<id>/` instead, with or
  without `--keep`; a directory where a file belongs still lists every
  differing entry; a snapshot changed or corrupted since the park is exit 4; an
  uncreatable target is exit 5 and a failed pop exit 3, both with the snapshot
  whole; the restored manifest never overwrites or writes through a file; an
  unknown option, a `.partial` snapshot and overlapping paths touch nothing;
- **git**: `.mf/park/` lands in the project's own `.git/info/exclude`, once, even
  after a last line with no newline; a negation rule leaves the snapshot in
  place with exit 3; a project outside git parks without one.

Skips without bash, GNU tar, sha256sum or git.

## Behavioural — `cg`'s compact-gate (`test_compact_gate.py`)

Runs `plugins/compactgate/scripts/compact-gate.py` as Claude Code runs a hook. Each
case is a subprocess fed one event's JSON, against a throwaway HOME whose
transcript carries the token usage the case needs. A reply that reports a dump's
end, or ends a turn, reaches that transcript only after its hook ran, as in an
interactive session. The default fixture is a 400K window: compaction at 367K,
and the dump request at 317K. Covered:

- **nudging**: silent below the request point; the request repeats while
  ignored, and a turn end is blocked once;
- **a precompute's wait**: an attempt with room before the compaction point stays
  open, in a process of its own, until the dump ends, and then goes through
  whatever followed that dump. It needs a dump begun since the attempt, or the
  reported end of one already running; one cut short by Esc does not do, and is
  asked for again. It is refused near the compaction point and the forced one
  (bounded by the last request that set off no precompute when the window turns
  out smaller than believed), when a reply is long overdue (but not while a
  parallel call runs, or after Esc), in time before the hook's own timeout, on
  `/compact`, `/rewind` or a later attempt, and when the transcript is gone. A
  refusal is never followed by a wait on the next request. The other cases run
  with `COMPACT_GATE_WAIT=0`, where every attempt is answered at once;
- **holding**: an automatic compaction is held until a dump has finished. A
  running dump keeps it held. The first attempt, a precompute below the request
  point included, asks for the dump;
- **fresh dump**: an attempt goes through only if nothing its summary would
  cover came after the dump's end, checked for each kind of end against what may
  follow it: nothing, a prompt, one closing reply, or that reply and a prompt are
  fine; a tool call, an answered prompt or a second reply are not. A call made in
  the same reply as the signal is fine too, if the transcript shows it there and
  no reply followed. A stale
  attempt asks for one top-up, then waits
  for the compaction itself: within 10K of the compaction point, or retried one
  reply after the last hold (a window smaller than believed). Without room to
  hold that, every stale attempt asks for a top-up. A summary allowed after a
  dump keeps its label through a later hold;
- **dump tracking**: a dump starts with a `Skill` call or a typed `/mf:dump`. It
  ends with the Bash call that reports it (alone or at the end of a command, not
  merely mentioned), with the marker line in the turn's final reply, even while
  that reply is missing from the transcript, or with the turn of a typed
  `/mf:dump` that holds nothing else. Any other dump that ends its turn, or runs
  40 calls, without reporting its end counts as finished but never fresh. An end
  reported without any dump does not count: the request is repeated at once;
- **carrying on after the dump**: after a dump asked for mid-turn (after a tool
  call or with a prompt), Claude is told to carry on when the dump reports its
  end, and the turn end is blocked once; never twice in a row, never asking for a
  late marker (an unmarked dump stays never fresh), not while a background task
  runs or a wake-up is scheduled, and not after a request made at a turn end, a
  typed `/mf:dump` (also one restarting an asked-for dump), Claude's own dump, a
  prompt from the user (a task's notification or another session's message is
  none, unless it starts a new turn, as after Esc), or work that went on after
  the dump;
- **summary gap**: once the compaction's own record is in the transcript, and not
  the previous one's, the log records how many messages its summary covered past
  the dump's end; it gives up after ten hook calls. An unreadable record still leaves the re-orientation in place;
- **forcing**: at the forced point, which `COMPACT_GATE_FORCE_AT` can move; on an
  unknown size; after requests failed during a hold. Tool results since the last
  reply count, but images and duplicated results do not count as bytes;
- **the user reminder**: only after an ignored request while held, then every
  25K tokens, and never claiming a hold that is not there, nor while a
  precompute waits;
- **spinup**: after a covered compaction (automatic, or `/mf:dump` then
  `/compact`), other tool calls are refused until `/mf:spinup` runs, at most
  twice. Nothing happens after an undumped or stale-dump `/compact`;
- **sessions**: `clear` starts over; `resume` counts as activity and keeps a fresh dump and a pending
  spinup, since the conversation is the same;
- **exemptions**: subagents, teammates, headless and non-interactive
  entrypoints, auto-compaction off, and a standalone copy registered in
  `settings.json` that still exists;
- **idle compaction**: an automatic compaction after ten minutes without hook
  activity is held silently and starts no dump cycle, unless a fresh dump covers it;
- **robustness**: a malformed `COMPACT_GATE_WINDOW` counts as unset, and
  `COMPACT_GATE_DUMP_BUFFER=0` is kept. A session's lock file is refreshed on
  use, so pruning never removes a live one. A held automatic compaction clears a
  stale `/compact` label, and a dated model name (`claude-opus-4-20250514`)
  keeps its 200K limit;
- **packaging**: `hooks/hooks.json` registers the seven events with one command.
  Each entry has `onFailure: "continue"`: where Claude Code falls back to
  PowerShell, a failing shell-form PreToolUse hook would otherwise block every
  tool call. That exact command, run through `sh`, holds an automatic
  compaction, allows a manual one, and exits 0 when the script is missing.

The `hooks.json` case skips without a 3.10+ `python3` on `PATH`. The rest need
only the interpreter running the suite, on Linux: the gate uses `fcntl`, and two
exemption cases need `/proc`. The suite itself needs 3.11+. To check the hook's
3.10 floor, point `COMPACT_GATE_TEST_PYTHON` at a 3.10 interpreter. That runs
only the hook under it.

## Behavioural — `bib-audit`'s scenario fuzzer (`test_bib_audit_fuzz.py`)

The gate of spec S7 (`bib_audit_spec.md`). It plays seeded sequences of 3–5 audits of
one corpus (`fixtures/bibaudit_fuzz/corpus.bib`: retracted works, a wrong DOI, a malformed one, a preprint cited with
its journal DOI, an arXiv paper cited under its first version's title, a DataCite record, a DOI-less DBLP paper, a book
Crossref lists without authors, the same paper twice, an entry no source knows), with edits drawn between runs (title
word changed, subtitle added, rekey, the key given to another work, rules-version change, review answer) and a network
fault drawn per run and host (5xx, persistent 503, 429 with Retry-After 10 or 3600, 403, timeout, a body cut short, a
challenge page, or the whole run offline). After every run it checks the nine invariants of S7 against the corpus
audited once on a healthy network; a failure is reported with its seed, its run sequence and a shrunk shortest
reproduction.

The network is `urlopen` replaced by recorded answers (`fixtures/bibaudit_fuzz/answers/`, one JSON file per host,
keyed by request; batched requests are composed from their single-item answers) and time by a virtual clock, so a seed
replays in a few seconds. A request with no recorded answer is a test error naming its URL. After a kernel change asks
for new URLs, record them from the live services, healthy, paced and without credentials:

```bash
python3 tests/test_bib_audit_fuzz.py --record --seeds 1000   # fetch what the fixtures lack
python3 tests/test_bib_audit_fuzz.py --seeds 1000            # the gate before a review: a table per invariant
```

pytest runs 30 seeds, checks that the healthy audit of the corpus is what the corpus says, and runs the self-check: a
small known-bad patch per invariant, applied to a copy of the kernel, must be reported as that invariant. A patch whose
anchor no longer matches the kernel fails with a message to update `MUTANTS`.

## When a check fails

The message names the offending file and value. Three cases need a test edit
rather than a content fix:

- A genuinely new tool in `allowed-tools` → add it to `KNOWN_TOOLS` in `_util.py`.
- A new or renamed kernel entrypoint → update `KERNEL_API` in `test_kernels.py`
  (and the SKILL.md that calls it).
- A genuinely new evidence grade or exposure level → add it to `ALLOWED_GRADES` /
  `ALLOWED_EXPOSURES` in `test_evidence_grades.py` **and** to the matching ladder
  in `plugins/tuneml/references/evidence-grades.md`; the test cross-checks the
  two in both directions.

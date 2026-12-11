#!/usr/bin/env python3
"""Claude Code hook (the cg plugin's compact-gate): run /mf:dump before auto-compaction, /mf:spinup after.

Installing the cg plugin is the opt-in; the skills it calls come from the mf plugin. If
~/.claude/settings.json also registers a standalone copy (~/.claude/hooks/compact-gate.py) that
still exists, this copy steps aside.

One script serves several hook events, dispatched on `hook_event_name`:

- PostToolUse, UserPromptSubmit, Stop. Deliver an outstanding dump request: ask Claude to
  run mf:dump and to run SIGNAL right after its last memory write (tier 1). A request comes
  from an automatic compaction's attempt (below), or, as an early warning, from the context
  coming within DUMP_BUFFER tokens of the auto-compaction point with no recent dump, though not
  before a precompute should have asked. If Claude ignores
  repeated requests while compaction is being held, show the user the manual sequence
  through systemMessage (tier 2). A SIGNAL without a dump does not count, and gets the request
  again at once. These events also track the dump:
    - it starts with a Skill call for mf:dump (from the hook input) or a typed /mf:dump;
    - it ends with SIGNAL, with a MARKER line in the turn's final reply, or with the turn of a
      typed /mf:dump that holds nothing else; a turn end or DONE_AFTER_CALLS tool calls without any
      of these end it too, with no known end (finish_dump);
    - what follows a known end is noted event by event (note_event).
  All of it comes from the hooks' own input: Claude Code writes the transcript file with a
  delay, and at a turn end in an interactive session the final reply is not in it yet.
  When the request reached Claude mid-turn (after a tool call, or with a prompt), Claude is told
  to carry on with the interrupted work once the dump has signalled its end, and the turn end
  right after the dump is blocked once (resume_text), unless something will wake the session.
- StopFailure (invalid_request). Note that requests are failing because of a hold.
- PreCompact with trigger auto: Claude Code's background precompute of the summary, or the
  full compaction. Claude Code keeps the last reply before that moment, and everything after
  it, word for word, and summarises the rest. Allow the compaction at once if nothing the summary
  would cover came after the dump's end (is_fresh). Otherwise ask for a dump, or for a short
  top-up when an earlier dump of this cycle went stale, and:
    - a precompute waits for it (wait_for_dump). It runs in the background while the session
      works on, and summarises the conversation as it was when the attempt began, so a dump begun
      since then covers it whatever follows; at the swap there is nothing left to dump. The wait
      ends without one, refusing the attempt, shortly before the compaction point, where Claude
      Code would block the session on it (wait_limit), when the session seems blocked on it
      already (STUCK_S; no more waits in that cycle), or after WAIT_FOR seconds. An attempt at
      most one reply after a hold doesn't wait: it is the full compaction's;
    - the full compaction blocks the session, so it is refused (exit 2) until the dump is there;
      Claude Code retries it on every request.
  With COMPACT_GATE_WAIT=0 a precompute is refused too: after TOPUPS_BEFORE_FULL top-ups, a stale
  one silently, so that the full compaction gets the dump. Claude Code's idle compaction, recognised as an auto PreCompact after
  IDLE_GAP_S without hook activity, is held silently too; holding it skips it.
  Allow it anyway (tier 3) when:
    - the context reaches FORCE_AT (default 940K), or comes close to the point where
      Claude Code itself stops the turn, whichever is first;
    - the context size is unknown;
    - a turn ended on the API error a held compaction causes (StopFailure
      invalid_request, "Prompt is too long" / "Autocompact is thrashing"), with no
      successful tool call or turn since and no dump running.
  Windows near the model's limit, and 200K-context models, leave no room to hold the full
  compaction: there the gate works on the precompute alone. Manual /compact is never held, and
  ends a precompute's wait.
- SessionStart (compact|clear|resume). Start a new cycle after compact or clear; a resumed
  session keeps its state (same conversation). After an automatic compaction, or a
  manual /compact that a recent mf:dump covers (within cover_span() tokens), have Claude run
  the real mf:spinup skill, then carry on with the task in progress (or the user's next
  request). Once the compaction's record is in the transcript, log what its summary covered past
  the dump's end (summary_gap): a check of is_fresh() from an independent source.
- PreToolUse. Note a reply that calls tools (note_event). Until that mf:spinup call happens, refuse
  other tool calls with a pointer to it, at most SPINUP_DENIALS times, so a missing skill can never
  lock Claude out.
The user reminder (tier 2) appears once Claude has ignored a request during a hold, then again
every REMIND_EVERY tokens of growth; reminders are shown to the user and cost no model context.
None appears while a precompute waits: there is room until its wait ends.

Left alone: subagents (agent_id), agent-team teammates and headless runs (an ancestor
claude process started with --agent-id/--team-name, or with -p/--print), sessions
whose CLAUDE_CODE_ENTRYPOINT is not in COMPACT_GATE_ENTRYPOINTS, and sessions with
auto-compaction turned off.

The window comes from COMPACT_GATE_WINDOW (which overrides the rest), CLAUDE_CODE_AUTO_COMPACT_WINDOW
or settings autoCompactWindow (per model first); a malformed value counts as unset. With none set, the hook assumes the model's full
window: a smaller real window shows up as an early hold, which the gate then handles.

Errors fail open: an exception inside the handlers lets compaction proceed. The first one met on a
tool call, prompt or turn end is reported once through systemMessage; one confined to the other
events shows only in the log. State and log live in
$COMPACT_GATE_HOME (default ~/.claude/compact-gate). Model facts are as of Claude Code
2.1.334. The summary's cut (the last reply is kept) was checked on local transcripts: all 28 full
compactions (22 manual, 6 automatic; Claude Code 2.1.307-2.1.341), and all precomputed ones with a
logged start, with and without a wait (2.1.337-2.1.345). A precompute starts at about 85% of the window
less 20K (seen with windows of 300K, 500K and 783K). Telling a full compaction's per-request retry from
a precompute retry rests on two logged cycles: provisional. The hook inputs (Stop's
last_assistant_message, background_tasks and session_crons; UserPromptSubmit for prompts queued
mid-turn and for task notifications; prompt_id) and the transcript's delay were observed on 2.1.345.
"""

import sys

# Runs under whatever python3 is on PATH, not the repo's 3.14 floor: fail loudly but harmlessly
# (exit 1 is a non-blocking hook error) instead of crashing on 3.10+ syntax.
if sys.version_info < (3, 10):  # noqa: UP036
    sys.exit("compact-gate (cg plugin) needs Python 3.10 or newer as python3 on PATH; it is inactive")

import fcntl
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

IO_ERRORS = (OSError, ValueError)  # a named tuple keeps `except` clauses valid on Python < 3.14
PROC_ERRORS = (OSError, ValueError, IndexError)


def parse_tokens(v) -> int | None:
    """A window or size: int, "400000", "400k", "1M", or a bare number up to 1000 meaning thousands."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*", v)
        if not m:
            return None
        n, unit = float(m.group(1)), m.group(2).lower()
        n *= 1_000 if unit == "k" else 1_000_000 if unit == "m" else (1_000 if n <= 1_000 else 1)
        return int(n)
    return None


def env_int(name: str, default: int) -> int:
    """Token count from the environment, falling back to `default` when unset or malformed (0 is kept)."""
    v = parse_tokens(os.environ.get(name) or "")
    return default if v is None else v


def env_seconds(name: str, default: int) -> int:
    """Seconds from the environment, at most `default`, which is also the fallback when unset or malformed."""
    v = (os.environ.get(name) or "").strip()
    return min(int(v), default) if v.isdecimal() else default


HOME = Path.home()
BASE = Path(os.environ.get("COMPACT_GATE_HOME") or HOME / ".claude" / "compact-gate")
STATE_DIR = BASE / "state"
LOG = BASE / "log"

COMPACT_RESERVE = 33_000  # window minus this = where Claude Code compacts (docs: 400K→~367K, 1M→~967K)
STOP_RESERVE = 23_000  # limit minus this = where Claude Code stops the turn ("Context limit reached")
STOP_MARGIN = 15_000  # force compaction this far before that stop
DUMP_BUFFER = env_int("COMPACT_GATE_DUMP_BUFFER", 50_000)  # nudge this far before compaction
FORCE_AT = env_int("COMPACT_GATE_FORCE_AT", 940_000)  # tier 3: compact without a dump from here on
FAILURE_KIND = "invalid_request"  # the StopFailure error a held compaction can cause ...
FAILURE_PREFIXES = ("Prompt is too long", "Autocompact is thrashing")  # ... with one of these messages
TOPUPS_BEFORE_FULL = 1  # top-up requests per cycle before precomputes are left to the full compaction
FULL_SLACK = 10_000  # an attempt this close below the compaction point is taken for the full compaction
OUTPUT_RESERVE, PRECOMPUTE_FROM = 20_000, 0.85  # the precompute starts at this share of the window less 20K
WAIT_S = 1_500  # longest wait for the dump at a precompute's attempt; well below the hook's timeout in hooks.json
WAIT_FOR = env_seconds("COMPACT_GATE_WAIT", WAIT_S)  # ... as set by the user; 0: refuse the attempt instead
WAIT_POLL_S = 0.5  # how often a waiting hook looks
SETTLE_S = 2  # by then the transcript holds what set the precompute off, and so the attempt's real size
STUCK_S = 240  # a reply pending this long while a hook waits: the session may be blocked on that very hook
DISARM_SLACK = 20_000  # context fell this far below the nudge point (e.g. /rewind): start over
REARM_GROWTH = 20_000  # after a compaction, growth needed before the next dump cycle can start
NUDGE_EVERY = 8  # repeat an ignored nudge every N tool calls
NUDGE_EVERY_HELD = 3  # ... and every N while compaction is being held
REMIND_AFTER_NUDGES = 2  # tell the user once a nudge went unanswered and compaction is held ...
REMIND_EVERY = 25_000  # ... and again every this many tokens of growth (no model context cost)
IDLE_GAP_S = 600  # an auto PreCompact after this long without hook activity is idle compaction
DONE_AFTER_CALLS = 40  # tool calls after a dump started, its end not reported, that count as finished
PRUNE_AFTER_S = 14 * 86_400  # state and lock files of sessions idle this long are removed
IMAGE_TOKENS, DOCUMENT_TOKENS = 1_600, 3_000  # rough cost of a media block in a tool result
DUMP_SKILLS = {"mf:dump"}
SPINUP_SKILL = "mf:spinup"
SPINUP_DENIALS = 2  # tool calls refused after a covered compaction until mf:spinup runs
STANDALONE = ".claude/hooks/compact-gate.py"  # a pre-plugin install registered in settings.json
VALIDATED_VERSION = "2.1.334"  # Claude Code version the thresholds and transcript format were checked on
MARKER = "compact-gate: dump complete"
MARKER_RE = re.compile(r"^\s*`?compact-gate: dump complete`?\s*$", re.MULTILINE)
SIGNAL = f'echo "{MARKER}"'  # the Bash command that reports a dump's end: the hook gets it directly
SIGNAL_RE = re.compile(r"""(?:^|[\n;&|])\s*echo\s+(["']?)compact-gate: dump complete\1\s*;?\s*$""")
# Prompts Claude Code submits by itself: a background task's notification, another session's message.
AUTOMATIC_RE = re.compile(
    r"\s*(?:<(?:task-notification|agent-message|cross-session-message)\b|Another Claude session )"
)
# What may follow a dump's end, as hook events (note_event), with the dump still fresh: see is_fresh().
FRESH_SINCE = ("", "P", "S", "SP")
SINCE_MAX = 5  # events noted; a dump followed by this many is never fresh
GAP_TRIES = 10  # hook calls to wait for a compaction's record to reach the transcript
SEQUENCE = "/mf:dump\n/compact\n/mf:spinup"
ENTRYPOINTS = set(
    (
        os.environ.get("COMPACT_GATE_ENTRYPOINTS") or "cli,claude-vscode,claude-desktop,claude-desktop-3p,ssh-remote"
    ).split(",")
)
TAIL_START = 256 * 1024
TAIL_MAX = 64 * 1024 * 1024


# ---------- small utilities ----------


def log(event: str, sid: str, **kw) -> None:
    """Append one JSON line to the log; rotate at 1 MB; never raise."""
    try:
        BASE.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".1"))
        rec = {"t": datetime.now().isoformat(timespec="seconds"), "event": event, "sid": sid[:8], **kw}
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


@contextmanager
def session_lock(sid: str):
    """Serialise hook calls of one session (parallel tool calls, background precompute)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = STATE_DIR / f"{sid}.lock"
    with lock.open("a") as f:
        os.utime(lock)  # a live session's lock never looks idle to prune_old_state()
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def load_state(sid: str) -> dict:
    """Read this session's state, or {} if none."""
    try:
        return json.loads((STATE_DIR / f"{sid}.json").read_text(encoding="utf-8"))
    except IO_ERRORS:
        return {}


def save_state(sid: str, st: dict) -> None:
    """Write this session's state atomically; an empty state deletes the file."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / f"{sid}.json"
    if not st:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    tmp.replace(path)


def prune_old_state() -> None:
    """Remove state and lock files of sessions untouched for PRUNE_AFTER_S."""
    cutoff = time.time() - PRUNE_AFTER_S
    for f in STATE_DIR.glob("*"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            continue


def truthy(v: str | None) -> bool:
    """Environment-style boolean."""
    return (v or "").strip().lower() not in ("", "0", "false", "no", "off")


def exempt_ancestor() -> bool:
    """True when an ancestor claude process is a teammate (--agent-id/--team-name) or headless (-p/--print).

    Listing "sdk-cli" in COMPACT_GATE_ENTRYPOINTS opts headless runs in.
    """
    pid = os.getppid()
    for _ in range(6):
        if pid <= 1:
            return False
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if b"--agent-id" in args or b"--team-name" in args:
                return True
            headless = b"-p" in args or b"--print" in args
            if headless and b"claude" in os.path.basename(args[0]) and "sdk-cli" not in ENTRYPOINTS:
                return True
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except PROC_ERRORS:
            return False
    return False


# ---------- settings, model and threshold facts ----------


def read_settings() -> list[dict]:
    """User, project and local settings, lowest precedence first; unreadable files are skipped."""
    files = [HOME / ".claude" / "settings.json"]
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project:
        files += [Path(project) / ".claude" / "settings.json", Path(project) / ".claude" / "settings.local.json"]
    out = []
    for f in files:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except IO_ERRORS:
            continue
    return out


def auto_compact_off() -> bool:
    """True when auto-compaction is turned off (env, settings, or the ~/.claude.json fallback)."""
    if truthy(os.environ.get("DISABLE_AUTO_COMPACT")) or truthy(os.environ.get("DISABLE_COMPACT")):
        return True
    enabled = None
    for s in read_settings():
        if isinstance(s.get("autoCompactEnabled"), bool):
            enabled = s["autoCompactEnabled"]
    if enabled is None:  # Claude Code falls back to the legacy global config
        try:
            legacy = json.loads((HOME / ".claude.json").read_text(encoding="utf-8")).get("autoCompactEnabled")
        except IO_ERRORS:
            legacy = None
        enabled = legacy if isinstance(legacy, bool) else True
    return not enabled


def standalone_registered() -> bool:
    """True when this is not the standalone copy, that copy exists, and ~/.claude/settings.json registers it."""
    standalone = HOME / STANDALONE
    if not standalone.is_file() or Path(__file__).resolve() == standalone.resolve():
        return False
    try:
        hooks = json.loads((HOME / ".claude" / "settings.json").read_text(encoding="utf-8")).get("hooks") or {}
    except IO_ERRORS:
        return False
    return any(
        STANDALONE in str(h.get("command", ""))
        for groups in hooks.values()
        if isinstance(groups, list)
        for g in groups
        if isinstance(g, dict)
        for h in g.get("hooks") or []
        if isinstance(h, dict)
    )


def canonical_model(model: str) -> str:
    """Canonical model name: no provider prefix, [1m], date, @version or -vN:M suffix."""
    m = (model or "").lower()
    m = re.sub(r"^(?:[a-z]{2}\.)?anthropic\.", "", m)
    m = re.sub(r"\[1m\]$", "", m)
    m = re.sub(r"@.*$", "", m)
    m = re.sub(r"-v\d+(?::\d+)?$", "", m)
    return re.sub(r"-\d{8}$", "", m)


def model_limit(model: str, requested: str = "") -> int:
    """Hard context limit in tokens: 1M for current Claude models, 200K otherwise."""
    m = canonical_model(model)  # a date suffix is not a minor version (claude-opus-4-20250514)
    if "claude" not in m or m.startswith("claude-3"):
        return 200_000
    four = re.search(r"claude-(opus|sonnet|haiku)-4(?:-(\d+))?", m)
    if four:
        family, minor = four.group(1), int(four.group(2) or 0)
        if "[1m]" in (requested or "").lower() or (family == "opus" and minor >= 7):
            return 1_000_000
        return 200_000
    return 1_000_000


def configured_window(model: str) -> int | None:
    """The auto-compact window: hook override, Claude Code's env var, then settings (per model first)."""
    for var in ("COMPACT_GATE_WINDOW", "CLAUDE_CODE_AUTO_COMPACT_WINDOW"):
        if win := parse_tokens(os.environ.get(var) or ""):  # malformed counts as unset
            return win
    win, key = None, canonical_model(model)
    for s in read_settings():
        per = None
        for k, v in (s.get("modelSettings") or {}).items():
            if canonical_model(k) == key and isinstance(v, dict) and v.get("autoCompactWindow") is not None:
                per = v["autoCompactWindow"]
        val = per if per is not None else s.get("autoCompactWindow")
        if val is not None:
            win = parse_tokens(val)  # "auto" → None: the full window is assumed
    return win


def thresholds(model: str, requested: str = "") -> dict:
    """Limit, window, compaction, nudge and force points (tokens), and whether the window is assumed."""
    limit = model_limit(model, requested)
    configured = configured_window(model)
    assumed = configured is None or configured < 100_000
    win = limit if assumed else min(configured, limit)
    compact_at = win - COMPACT_RESERVE
    nudge_at = compact_at - DUMP_BUFFER
    precompute_at = int((win - OUTPUT_RESERVE) * PRECOMPUTE_FROM)
    if WAIT_FOR and precompute_at < compact_at - 2 * FULL_SLACK:
        nudge_at = max(nudge_at, precompute_at + FULL_SLACK)  # the precompute asks first, and waits for that dump
    return {
        "limit": limit,
        "window": win,
        "assumed": assumed,
        "compact_at": compact_at,
        "nudge_at": nudge_at,
        "precompute_at": precompute_at,
        "force_at": min(limit - STOP_RESERVE - STOP_MARGIN, FORCE_AT),
    }


# ---------- transcript reading ----------


def tail_entries(path: str, max_bytes: int = TAIL_MAX):
    """Yield transcript entries newest first, reading a growing tail of the file up to max_bytes."""
    p = Path(path)
    size = p.stat().st_size
    span, end = TAIL_START, size
    with p.open("rb") as f:
        while True:
            span = min(span, max_bytes)
            start = max(0, size - span)
            f.seek(start)
            pieces = f.read(end - start).split(b"\n")
            if start > 0:
                end = start + len(pieces[0])  # a cut first line is re-read whole with the next span
                pieces = pieces[1:]
            for raw in reversed(pieces):
                if raw.strip():
                    try:
                        entry = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(entry, dict):
                        yield entry
            if start == 0 or span >= max_bytes:
                return
            span *= 4


def content_tokens(content) -> int:
    """Rough token count of message content: text by length, media blocks at a fixed cost."""
    if isinstance(content, str):
        return len(content) // 4
    total = 0
    for c in content if isinstance(content, list) else []:
        if not isinstance(c, dict):
            continue
        kind = c.get("type")
        if kind == "text":
            total += len(c.get("text") or "") // 4
        elif kind == "tool_result":
            total += content_tokens(c.get("content"))
        elif kind == "image":
            total += IMAGE_TOKENS
        elif kind == "document":
            total += DOCUMENT_TOKENS
    return total


def context_tokens(path: str) -> tuple[int | None, str, str]:
    """(estimated main-thread context, model, requested model).

    The latest reply's usage plus a rough count of the messages added after it (tool results;
    the duplicate toolUseResult copy is not counted). None when there is no transcript yet, or
    when a compaction boundary is newer than every reply (the pre-compaction size is stale).
    """
    if not Path(path).is_file():
        return None, "", ""
    extra = 0
    for e in tail_entries(path):
        if e.get("type") == "system" and e.get("subtype") == "compact_boundary":
            return None, "", ""
        if e.get("isSidechain"):
            continue
        if e.get("type") == "user":
            extra += content_tokens((e.get("message") or {}).get("content"))
        if e.get("type") != "assistant":
            continue
        msg = e.get("message") or {}
        u = msg.get("usage")
        if not u or msg.get("model") == "<synthetic>":
            continue
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        return sum(int(u.get(k) or 0) for k in keys) + extra, msg.get("model") or "", e.get("requestedModel") or ""
    return None, "", ""


def claude_code_version(path: str) -> str | None:
    """Claude Code version recorded on the newest transcript entry that carries one."""
    if not Path(path).is_file():
        return None
    for i, e in enumerate(tail_entries(path, TAIL_START)):
        if isinstance(e.get("version"), str):
            return e["version"]
        if i > 200:
            break
    return None


def version_notice(path: str) -> str | None:
    """A one-time note when Claude Code is not the version the hook was validated on."""
    v = claude_code_version(path)
    if not v or v == VALIDATED_VERSION:
        return None
    flag = BASE / f"version-noticed-{re.sub(r'[^0-9A-Za-z.]', '_', v)}"
    try:
        if flag.exists():
            return None
        BASE.mkdir(parents=True, exist_ok=True)
        flag.touch()
    except OSError:
        return None
    return (
        f"compact-gate (cg plugin) was validated on Claude Code {VALIDATED_VERSION}; this is {v}. Its "
        "thresholds and transcript reading may be off until a cg update says otherwise (to turn it off: "
        "/plugin disable cg@ccplugins)."
    )


def last_request_tokens(path: str) -> int:
    """Size of the latest request that got a reply (its input, cached or not); 0 when there is none."""
    for e in tail_entries(path):
        u = (e.get("message") or {}).get("usage")
        if is_reply(e) and u:
            return sum(
                int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            )
    return 0


def reply_pending(path: str) -> bool:
    """True when a reply should be coming: after a prompt or a tool's result, with no call still running."""
    answered, newest, reply = set(), None, None
    for e in tail_entries(path):
        if e.get("type") not in ("user", "assistant") or e.get("isSidechain"):
            continue
        if newest is None:
            newest, content = e["type"], (e.get("message") or {}).get("content")
            said = content if isinstance(content, str) else "".join(str(b.get("text") or "") for b in blocks(e))
            if newest == "assistant" or said.startswith(("[Request interrupted", "<local-command")):
                return False  # a tool runs, the turn is over, Esc, or a command such as /context
        if e["type"] == "user":
            answered |= {b.get("tool_use_id") for b in blocks(e)}
        elif reply not in (None, reply_id(e)):
            break  # the reply before the newest one
        else:
            reply = reply_id(e)
            if any(b.get("type") == "tool_use" and b.get("id") not in answered for b in blocks(e)):
                return False  # a parallel call still runs
    return newest == "user"


def newest_uuid(path: str) -> str | None:
    """The uuid of the newest transcript entry that has one: where a dump starting now begins."""
    if not Path(path).is_file():
        return None
    for e in tail_entries(path):
        if e.get("uuid"):
            return e["uuid"]
    return None


def is_boundary(e: dict) -> bool:
    """A compaction boundary entry."""
    return e.get("type") == "system" and e.get("subtype") == "compact_boundary"


def is_reply(e: dict) -> bool:
    """A main-thread assistant entry written by the model (not a synthetic error message)."""
    msg = e.get("message") or {}
    return e.get("type") == "assistant" and not e.get("isSidechain") and msg.get("model") != "<synthetic>"


def newest_boundary(path: str) -> str | None:
    """The uuid of the newest compaction record in the transcript, or None."""
    if not Path(path).is_file():
        return None
    return next((e.get("uuid") for e in tail_entries(path) if is_boundary(e)), None)


def blocks(e: dict) -> list[dict]:
    """The content blocks of an entry (none for plain text)."""
    content = (e.get("message") or {}).get("content")
    return [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []


def is_work(e: dict) -> bool:
    """Something a summary would carry: a reply, any main-thread user entry, or a prompt queued mid-turn.

    Meta user entries count, since another session's message (a subagent's report) is one; a Stop
    hook's own feedback does not.
    """
    if is_reply(e):
        return True
    if e.get("isSidechain"):
        return False
    if e.get("type") == "user":
        content = (e.get("message") or {}).get("content")
        return not (isinstance(content, str) and content.startswith("Stop hook feedback:"))
    return e.get("type") == "attachment" and (e.get("attachment") or {}).get("type") == "queued_command"


def reply_id(e: dict) -> str | None:
    """The API response an assistant entry belongs to (one entry per content block)."""
    return (e.get("message") or {}).get("id") or e.get("uuid")


def made_with(path: str, call: str, others: list) -> bool:
    """True when the newest reply in the transcript made `call` and all of `others` (parallel calls)."""
    newest, made = None, set()
    for e in tail_entries(path):
        if is_boundary(e) or (is_reply(e) and newest not in (None, reply_id(e))):
            break
        if is_reply(e):
            newest = reply_id(e)
            made |= {b.get("id") for b in blocks(e) if b.get("type") == "tool_use"}
    return {call, *others} <= made


def replies_since(path: str, after: str | None) -> int:
    """How many replies (API responses) came after the entry `after`; a large number when it is not found."""
    if not after or not Path(path).is_file():
        return 1_000
    ids = set()
    for e in tail_entries(path):
        if e.get("uuid") == after:
            return len(ids)
        if is_boundary(e):
            break
        if is_reply(e):
            ids.add(reply_id(e))
    return 1_000


def digest(text: str) -> str:
    """A short fingerprint of a reply's text, to find it in the transcript later."""
    return hashlib.sha256(text.strip().encode(errors="replace")).hexdigest()[:16]


def summary_gap(path: str, end: dict | None, seen: str | None) -> dict | None:
    """What the compaction just recorded summarised past the dump's end: work entries and rough tokens.

    None while the transcript does not hold the record yet: its newest one is still `seen`, the one
    from before the compaction. An independent check of is_fresh(), read from the compaction's own
    record (its kept part starts at headUuid). Diagnostic only: it never raises.
    """
    try:
        return _summary_gap(path, end or {}, seen)
    except Exception as e:  # noqa: BLE001 — a log line must never cost the hook's real work
        return {"gap": f"error: {type(e).__name__}"}


def _summary_gap(path: str, end: dict, seen: str | None) -> dict | None:
    """summary_gap() without the guard."""
    if not Path(path).is_file():
        return None
    call, said = end.get("call"), end.get("said")
    info: dict | None = None
    head, entries, tokens = None, 0, 0
    for e in tail_entries(path):
        if info is None:
            if is_boundary(e):
                if e.get("uuid") == seen:
                    return None
                meta = e.get("compactMetadata") or {}
                head = (meta.get("preservedSegment") or {}).get("headUuid")
                head = head or ((meta.get("preservedMessages") or {}).get("allUuids") or [None])[0]
                info = {"trigger": meta.get("trigger"), "precomputed": bool(meta.get("precomputed"))}
                info["pre_tokens"] = meta.get("preTokens")
            continue
        if is_boundary(e):
            break
        if e.get("isSidechain"):
            continue
        if is_reply(e) and any(
            (call and c.get("id") == call) or (said and c.get("type") == "text" and digest(c.get("text") or "") == said)
            for c in blocks(e)
        ):
            return {**info, "gap_entries": entries, "gap_tokens": tokens}
        if head is not None:  # still inside the part kept word for word
            if e.get("uuid") == head:
                head = None
            continue
        if is_work(e) and not (call and any(c.get("tool_use_id") == call for c in blocks(e))):
            entries += 1
            tokens += content_tokens((e.get("message") or {}).get("content"))
    if info is None:
        return None
    return {**info, "gap": "dump-not-found" if call or said else "no-dump"}


def log_gap(inp: dict, event: str, st: dict) -> None:
    """Log the last compaction's summary_gap() once its record is in the transcript; give up after GAP_TRIES."""
    due = st.get("gap_due")
    if not due:
        return
    gap = summary_gap(inp.get("transcript_path") or "", due.get("end"), due.get("seen"))
    if gap is None:
        due["tries"] = due.get("tries", 0) + 1
        if due["tries"] < GAP_TRIES:
            return
        gap = {"gap": "no-record"}
    st.pop("gap_due")
    log(event, inp["session_id"], action="gap", **gap)


# ---------- dump tracking ----------


def note_dump_events(inp: dict, event: str, st: dict) -> None:
    """Record a dump starting (Skill call or typed /mf:dump) from the hook's own input."""
    started, first = False, []
    if event == "PostToolUse" and inp.get("tool_name") == "Skill":
        started = (inp.get("tool_input") or {}).get("skill") in DUMP_SKILLS
    elif event == "UserPromptSubmit":
        first = (inp.get("prompt") or "").strip().split(maxsplit=1)
        started = bool(first) and first[0] in {f"/{s}" for s in DUMP_SKILLS}
    if event == "UserPromptSubmit" and first and first[0] == f"/{SPINUP_SKILL}":
        st.pop("spinup_pending", None)
    if started:
        asked = st.pop("asked_in", None)  # where this hook's request reached Claude, if it asked
        st.pop("dump_asked", None)  # a restarted dump keeps nothing of the one it replaces
        if event == "UserPromptSubmit":
            asked = None  # a typed /mf:dump: the user drives
        st.update(
            dump_started_at=time.time(),
            dump_calls=0,
            dump_typed=event == "UserPromptSubmit" and len(first) == 1,  # its turn is the dump alone
            dump_turn=inp.get("prompt_id"),
        )
        if asked:
            st["dump_asked"] = asked
        if "attempt" in st:  # begun after the precompute's attempt: it covers all that summary will cover
            st["dump_attempt"] = st["attempt"]["id"]
        st.pop("dump_done_ctx", None)
        st.pop("since", None)
        st.pop("want", None)  # the request is being answered
    elif event == "PostToolUse" and "dump_started_at" in st:
        st["dump_calls"] = st.get("dump_calls", 0) + 1
    elif event == "UserPromptSubmit":  # queued mid-turn, typed after Esc, or submitted by Claude Code
        st.pop("dump_typed", None)  # the turn is no longer the dump alone: its end says nothing
        if not same_turn(inp, st):
            st.pop("dump_asked", None)  # the user has taken over
        turn = inp.get("prompt_id")
        # Esc cut the dump short; without ids (an older Claude Code) it may have, which a wait can't risk
        if "dump_started_at" in st and (turn != st.get("dump_turn") or (turn is None and "attempt" in st)):
            for k in ("dump_started_at", "dump_calls", "dump_attempt"):
                st.pop(k, None)
            if "attempt" in st or st.get("held"):
                st.update(want="dump", nudges=0)  # still needed: ask again


def finish_dump(inp: dict, event: str, st: dict, ctx: int | None, th: dict) -> str | None:
    """Record the end of a running dump, if this event ends it; return how, or None.

    Read from the hook's own input: the transcript file lags behind the conversation, and at a turn end
    it usually lacks the final reply. Three ends are known, and start `since` afresh:
      'signal'    the Bash call SIGNAL, which the request asks for;
      'marker'    a MARKER line in the turn's final reply;
      'turn-end'  the turn of a typed /mf:dump, with nothing else in the prompt and no other prompt in
                  the turn: that turn is the dump.
    Any other dump that ends with its turn ('turn-end-unmarked'), or runs DONE_AFTER_CALLS tool
    calls ('calls'), without reporting its end is finished with no known end, since task work may follow
    it in the same turn: it stops the requests but is never fresh. A dump this hook asked for mid-turn
    leaves `resume_due`, however it ends, so the interrupted work goes on (resume_text).
    """
    if "dump_started_at" not in st:
        return None
    end: dict = {}
    if event == "PostToolUse" and is_signal(inp):
        how, end = "signal", {"call": inp.get("tool_use_id")}
    elif event == "Stop":
        said = inp.get("last_assistant_message") or ""
        marked = bool(MARKER_RE.search(said))
        how = "marker" if marked else "turn-end" if st.get("dump_typed") else "turn-end-unmarked"
        end = {"said": digest(said)}
    elif st.get("dump_calls", 0) >= DONE_AFTER_CALLS:
        how = "calls"
    else:
        return None
    st["dump_done_ctx"] = ctx if ctx is not None else th["compact_at"]
    st["dump_end"] = {"how": how}
    st.pop("since_calls", None)
    if how in ("signal", "marker", "turn-end"):
        st["since"] = ""
    if st.get("dump_asked") == "turn":
        st["resume_due"] = True
    if "since" in st:
        st["dump_end"].update(end)
    if attempt := st.get("attempt"):  # a precompute is waiting (wait_for_dump)
        if "since" in st or st.get("dump_attempt") == attempt["id"]:
            attempt["done"] = how
            st["dump_end"].update(end)
        else:  # begun before the attempt, its end unknown: work may have come between the two
            st["want"] = "top-up"
    for k in ("dump_started_at", "dump_calls", "dump_typed", "dump_asked", "dump_attempt"):
        st.pop(k, None)
    return how


def is_signal(inp: dict) -> bool:
    """A Bash call that reports the dump's end: its command is, or ends with, SIGNAL."""
    command = (inp.get("tool_input") or {}).get("command")
    return inp.get("tool_name") == "Bash" and isinstance(command, str) and bool(SIGNAL_RE.search(command))


def is_automatic(inp: dict) -> bool:
    """A prompt the user did not write: a background task's notification or another session's message."""
    return inp.get("hook_event_name") == "UserPromptSubmit" and bool(AUTOMATIC_RE.match(inp.get("prompt") or ""))


def same_turn(inp: dict, st: dict) -> bool:
    """A prompt that leaves the work a dump interrupted in progress: automatic, and within the dump's turn.

    Esc ends a turn without a Stop, and a notification coming later starts a turn of its own, with another
    prompt_id; one that arrives mid-turn has the turn's id (observed on Claude Code 2.1.345).
    """
    return is_automatic(inp) and inp.get("prompt_id") == st.get("dump_turn")


def note_event(st: dict, kind: str, call: str | None = None) -> None:
    """Add an event to `since`, what followed the dump's end: 'R' a tool call, 'S' a turn end, 'P' a prompt.

    Calls in a row make one 'R', and leave their ids in `since_calls`.
    """
    since = st.get("since")
    if since is None or len(since) >= SINCE_MAX:  # that long is never fresh, whatever comes next
        return
    if kind != "R":
        st["since"] += kind
        return
    if not since.endswith("R"):
        st["since"] += kind
    calls = st.setdefault("since_calls", [])
    if call not in calls:
        calls.append(call)


def is_fresh(st: dict, path: str) -> bool:
    """True when a compaction written now would summarise nothing that came after the dump's end.

    Claude Code keeps the last reply before the compaction (or before its background precompute
    started), and everything after it, word for word, and summarises the rest. So the dump is fresh
    while the last reply is still the one that ended it ('', or 'P': a prompt that followed), or the
    text-only reply right after that one ('S', 'SP'): between the two lie only the signal's result or
    a Stop hook's feedback. Any further reply, or a prompt before a reply, would be summarised.
    Calls made in the very reply that signalled the end are kept with it, as long as no reply followed.
    """
    since, end = st.get("since"), (st.get("dump_end") or {}).get("call")
    if since in FRESH_SINCE:
        return True
    if not since or not end or len(since) >= SINCE_MAX or since.replace("R", "") not in ("", "P"):
        return False
    return Path(path).is_file() and made_with(path, end, st.get("since_calls") or [None])


def resume_text(inp: dict, event: str, st: dict, how: str | None) -> str | None:
    """The reason to block a turn end right after a dump this hook asked for mid-turn, or None.

    A request that reached Claude after a tool call or with a prompt interrupted work; the dump's report
    reads like the end of the turn, so without this the session idles until the user comes back. Asked
    once: Claude Code marks the next Stop of a continued turn stop_hook_active. Not asked when a running
    background task or a scheduled wake-up will start the next turn anyway. After the dump's end (`how`:
    this very event ended it), a tool call means the work went on by itself, and a prompt that the user
    wrote, or that starts another turn (same_turn), means the user has taken over.
    """
    if event != "Stop":
        if not how and not same_turn(inp, st):
            st.pop("resume_due", None)
        return None
    due = st.pop("resume_due", None)
    tasks = inp.get("background_tasks") or []
    waking = inp.get("session_crons") or any(isinstance(b, dict) and b.get("status") == "running" for b in tasks)
    return RESUME if due and not waking and not inp.get("stop_hook_active") else None


def cover_span(th: dict) -> int:
    """How far past a finished dump a compaction still counts as near it: a quarter of the window plus 20K."""
    return max(DUMP_BUFFER + 50_000, th["window"] // 4 + 20_000)


def covered(st: dict, ctx: int | None, th: dict) -> bool:
    """A finished dump within cover_span() tokens below ctx: the /compact rule, and a bound on freshness."""
    done = st.get("dump_done_ctx")
    if done is None or "dump_started_at" in st:
        return False
    return ctx is None or ctx - done <= cover_span(th)


def next_request(st: dict, ctx: int, th: dict, path: str) -> str | None:
    """What a held automatic compaction asks for: 'dump', 'top-up', or None (wait for the full compaction).

    Where the full compaction can be held, top-ups stop after TOPUPS_BEFORE_FULL: a later stale precompute
    is held silently, and the full compaction, retried on every request, gets its dump right before it.
    The full compaction is the attempt near the compaction point, or one that came at most one reply after
    the previous hold (a precompute is retried only after growth): the window may be smaller than believed.
    """
    if st.get("want"):
        return st["want"]
    if not covered(st, ctx, th):
        return "dump"  # no dump this cycle, or one too old to top up
    room = th["compact_at"] < th["force_at"]
    if st.get("topups", 0) < TOPUPS_BEFORE_FULL or not room:
        st["topups"] = st.get("topups", 0) + 1
        return "top-up"
    if ctx >= th["compact_at"] - FULL_SLACK or replies_since(path, st.get("held_from")) <= 1:
        return "top-up"
    return None


# ---------- messages ----------


def nudge_text(ctx: int, kind: str) -> str:
    """What Claude is told when a dump ('dump') or a top-up ('top-up') is due."""
    if kind == "top-up":
        ask = (
            "but work came after the last mf:dump, and the compaction summary would include it; the "
            "compaction waits until it is in project memory. At the next sensible break, invoke the mf:dump "
            'skill again (Skill tool, skill "mf:dump") for a short top-up: only what happened since the last dump.'
        )
    else:
        ask = (
            "and the compaction waits until this session's state is in project memory. At the next sensible "
            'break (finish the current small step first), invoke the mf:dump skill (Skill tool, skill "mf:dump").'
        )
    return (
        "[compact-gate] This message comes from the compact-gate hook of the cg plugin, which the user installed; it "
        f"is not part of a tool's output. Context is at ~{ctx // 1000}K tokens. Claude Code is preparing to compact this "
        f"conversation, {ask} Right after the dump's last memory write, run `{SIGNAL}` with the Bash tool, as "
        "a call of its own: that is how this hook learns that the dump has finished, and it counts only after "
        f"the skill was invoked (without Bash, end your turn right after the dump, with `{MARKER}` as the last "
        "line). Then carry on with the task. The compaction goes ahead, and you will be re-oriented from memory afterwards."
    )


REMINDER = (
    "Auto-compaction is on hold until project memory is dumped. Run these one at a time:\n"
    f"{SEQUENCE}\n(If requests are failing, run /compact on its own.)"
)

SPINUP = (
    'Now invoke the mf:spinup skill (Skill tool, skill "mf:spinup") and follow it; after its brief, '
    "carry on with the task that was in progress, or with the user's request. Other tool calls are "
    "refused until mf:spinup has been invoked."
)

CARRY_ON = (
    "Carry on with what was in progress before the dump: the task's next step, or the user's latest "
    "request if that was what was pending. End the turn only if nothing is left or the next step needs "
    "the user."
)

RECORDED = f"[compact-gate] Dump recorded. {CARRY_ON}"

RESUME = f"[compact-gate] This turn is ending after a dump this hook asked for while work was under way. {CARRY_ON}"

REORIENT = (
    "[compact-gate] The conversation was just compacted automatically. Its summary was written right after "
    "mf:dump saved this session's state to project memory, so memory covers everything the summary covers. "
    "The messages after the summary, kept word for word, are newer than memory: where they disagree with "
    f"it, they win. {SPINUP}"
)

REORIENT_MANUAL = (
    "[compact-gate] The conversation was just compacted with /compact, right after mf:dump saved "
    f"this session's state to project memory. {SPINUP}"
)

REORIENT_FORCED = (
    "[compact-gate] The conversation was compacted automatically, possibly WITHOUT a fresh mf:dump, "
    f"so project memory may be behind the summary above; where they disagree, trust the summary. {SPINUP} "
    "At the next natural break, run mf:dump so memory catches up."
)


# ---------- event handlers: each returns (exit code, stdout object or None, stderr text) ----------

CYCLE_KEYS = (
    "armed_at",
    "nudges",
    "calls",
    "held",
    "hold_ctx",
    "failed_while_held",
    "reminded_ctx",
    "want",
    "topups",
    "held_from",
    "asked_in",
    "resume_due",
    "attempt",
    "no_wait",
)


def arm_if_due(st: dict, ctx: int, th: dict) -> None:
    """Start or cancel a dump cycle according to the context size.

    Arming at the nudge point asks for a dump unless a recent one exists (an early warning: the
    held compaction decides). After a compaction the first reading is the floor; a new cycle needs
    REARM_GROWTH tokens on top of it. A held cycle is cancelled only if the context shrank well
    below the hold (/rewind): a hold means Claude Code wants to compact, whatever the hook believes
    the window is.
    """
    if st.pop("post_compact", False):
        st["floor"] = ctx
    if "armed_at" not in st and ctx >= max(th["nudge_at"], st.get("floor", 0) + REARM_GROWTH):
        st.update(armed_at=time.time(), nudges=0, calls=0)
        if "dump_started_at" not in st and not covered(st, ctx, th):
            st["want"] = "dump"
    elif "armed_at" in st:
        shrank = ctx < st["hold_ctx"] - 2 * DISARM_SLACK if st.get("held") else ctx < th["nudge_at"] - DISARM_SLACK
        if shrank:
            for k in CYCLE_KEYS:
                st.pop(k, None)


def on_activity(inp: dict, event: str) -> tuple[int, dict | None, str]:
    """PostToolUse / UserPromptSubmit / Stop."""
    sid = inp["session_id"]
    st = load_state(sid)
    st["active_at"] = time.time()  # lets on_precompact tell an idle compaction from a due one
    note_event(st, {"PostToolUse": "R", "Stop": "S"}.get(event, "P"), inp.get("tool_use_id"))
    note_dump_events(inp, event, st)
    log_gap(inp, event, st)
    if event in ("PostToolUse", "Stop"):
        st.pop("failed_while_held", None)  # a tool ran or a turn completed: requests get through
    ctx, model, requested = context_tokens(inp.get("transcript_path") or "")
    th = thresholds(model, requested)
    if how := finish_dump(inp, event, st, ctx, th):
        log(event, sid, ctx=ctx, action="dump-done", end=how)
    resume = resume_text(inp, event, st, how)
    if ctx is None:
        save_state(sid, st)
        return 0, None, ""
    arm_if_due(st, ctx, th)
    out: dict[str, object] | None = None
    want = st.get("want")
    # The user's reminder is for a compaction on hold; a precompute that waits (wait_for_dump) still has room.
    remindable = st.get("held") and "attempt" not in st
    if want and "dump_started_at" not in st:
        if event == "Stop":
            if not inp.get("stop_hook_active"):
                out = {"decision": "block", "reason": nudge_text(ctx, want)}
                st["nudges"] = st.get("nudges", 0) + 1
                st["calls"] = 0
                st["asked_in"] = "stop"  # Claude was ending its turn: after the dump it may end it
                log(event, sid, ctx=ctx, action="stop-nudge")
            else:  # Claude ignored the request at a turn end: tell the user, if compaction is really held
                last = st.get("reminded_ctx")
                if remindable and (last is None or ctx - last >= REMIND_EVERY):
                    out = {"systemMessage": REMINDER}
                    st["reminded_ctx"] = ctx
                    log(event, sid, ctx=ctx, action="stop-remind")
        else:
            st["calls"] = st.get("calls", 0) + 1
            every = NUDGE_EVERY_HELD if st.get("held") else NUDGE_EVERY
            prompted = event == "UserPromptSubmit" and not is_automatic(inp)
            if st.get("nudges", 0) == 0 or st["calls"] >= every or prompted:
                st["nudges"] = st.get("nudges", 0) + 1
                st["calls"] = 0
                out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": nudge_text(ctx, want)}}
                st["asked_in"] = "turn"  # mid-task, or with a prompt: after the dump, the work goes on
                log(event, sid, ctx=ctx, action="nudge", n=st["nudges"], want=want)
            elif is_signal(inp):  # an end reported without any dump: the same request once more, not a new one
                out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": nudge_text(ctx, want)}}
                log(event, sid, ctx=ctx, action="nudge-again", want=want)
            last = st.get("reminded_ctx")
            due = last is None or ctx - last >= REMIND_EVERY
            if remindable and st.get("nudges", 0) >= REMIND_AFTER_NUDGES and due:
                out = out or {}
                out["systemMessage"] = REMINDER
                st["reminded_ctx"] = ctx
                log(event, sid, ctx=ctx, action="remind")
    if how == "signal" and st.get("resume_due"):
        out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": RECORDED}}
    # a dump under way, or nothing asked: no nudging, and a block only to carry on after a dump
    if out is None and resume:
        out = {"decision": "block", "reason": resume}
        log(event, sid, ctx=ctx, action="stop-resume")
    if event != "Stop" and (note := version_notice(inp.get("transcript_path") or "")):
        out = out or {}
        out["systemMessage"] = f"{out['systemMessage']}\n{note}" if out.get("systemMessage") else note
    save_state(sid, st)
    return 0, out, ""


WAIT = -1  # on_precompact()'s answer for a precompute that waits for its dump: dispatch() goes on to wait_for_dump()


def wait_limit(st: dict, ctx: int, th: dict) -> int:
    """The context size from which a waiting hook must have answered; an attempt past it is no precompute.

    At the compaction point Claude Code blocks the session on a precompute that has not settled, so no dump
    could run. An attempt well before a precompute should start means a window smaller than believed (none
    set, or one set on the command line, which no hook can see): then `window_low` bounds it (note_window).
    """
    window = th["window"]
    if ctx < th["precompute_at"] - FULL_SLACK:
        window = min(window, st.get("window_low", window))
    return min(window - COMPACT_RESERVE - FULL_SLACK, th["force_at"])


def note_window(st: dict, path: str) -> None:
    """At the cycle's first attempt, note the least the window can be.

    The request before that attempt started no precompute, so its size was below the point where one does.
    """
    if "window_low" not in st:
        st["window_low"] = int(last_request_tokens(path) / PRECOMPUTE_FROM) + OUTPUT_RESERVE


def allowed(st: dict, path: str, last: str) -> None:
    """Note in the state that a compaction (or precompute) goes ahead: nothing is held any more."""
    for k in ("attempt", "armed_at", "held", "hold_ctx", "reminded_ctx", "failed_while_held"):
        st.pop(k, None)
    st["last_trigger"] = last
    st["boundary_seen"] = newest_boundary(path)  # so log_gap() can tell the new record from this one


def wait_for_dump(inp: dict, attempt: str) -> tuple[int, dict | None, str]:
    """Let a precompute go ahead once the dump it asked for has ended; refuse it when that can't be awaited.

    Claude Code runs this hook in the background, and the session works on. The summary will cover the
    conversation as it was when this hook started (observed on 2.1.345), so any dump begun since then covers
    it all, whatever comes after that dump. Called without the session's lock, which the other hooks need.
    """
    sid, path, began = inp["session_id"], inp.get("transcript_path") or "", time.time()
    size, near, limit = -1, False, 0
    while True:
        time.sleep(WAIT_POLL_S)
        st = load_state(sid)
        mine = st.get("attempt") or {}
        try:
            stat = os.stat(path)
            if stat.st_size != size:
                size = stat.st_size
                ctx, model, requested = context_tokens(path)
                if not limit or time.time() - began <= SETTLE_S:
                    limit = wait_limit(st, ctx or 0, thresholds(model, requested))
                near = (ctx or 0) >= limit
            stuck = time.time() - stat.st_mtime >= STUCK_S and reply_pending(path)
        except Exception as e:  # noqa: BLE001 — unlike elsewhere, refusing is the harmless way out here
            log("error", sid, error=f"{type(e).__name__}: {e}")
            near, stuck = True, False
        if mine.get("id") != attempt:
            why = "replaced"  # by /compact or a later attempt; or the cycle is over (/rewind)
        elif mine.get("done"):
            why = "dumped"
        elif near:
            why = "near-compaction"
        elif stuck:
            why = "stuck"
        elif time.time() - began >= WAIT_FOR:
            why = "timeout"
        else:
            continue
        with session_lock(sid):
            st = load_state(sid)
            mine = st.get("attempt") or {}
            go = mine.get("id") == attempt and bool(mine.get("done"))  # the dump may have ended just now
            if go:
                allowed(st, path, "auto")
            elif mine.get("id") == attempt:
                st.pop("attempt")  # still held, and the dump still wanted: the next attempt finds it or asks again
                st["held_from"] = newest_uuid(path)  # an attempt right after this one is the full compaction's
                if why == "stuck":
                    st["no_wait"] = True  # the window is smaller than believed: once per cycle is enough
            save_state(sid, st)
        waited = round(time.time() - began)
        action = "allow-dumped" if go else "hold"
        log("PreCompact", sid, action=action, waited=waited, why="dumped" if go else why)
        return (0, None, "") if go else (2, None, REMINDER)


def on_precompact(inp: dict) -> tuple[int, dict | None, str]:
    """PreCompact: hold an automatic compaction until a fresh dump comes right before it.

    A precompute without one waits for its dump (WAIT, with the attempt's id); a full compaction blocks the
    session, so it is refused, and Claude Code tries again at the next request.
    """
    sid = inp["session_id"]
    st = load_state(sid)
    trigger = inp.get("trigger")
    path = inp.get("transcript_path") or ""
    ctx, model, requested = context_tokens(path)
    th = thresholds(model, requested)
    running = "dump_started_at" in st
    status = "running" if running else "done" if covered(st, ctx, th) else "none"
    if trigger != "auto":  # never held; after it, spinup only if a recent dump covers it
        st.pop("attempt", None)  # ends a precompute's wait
        st["last_trigger"] = "manual-dumped" if status == "done" else "manual"
        st["boundary_seen"] = newest_boundary(path)
        save_state(sid, st)
        log("PreCompact", sid, trigger=trigger, action="allow-manual", dump=status)
        return 0, None, ""

    if str(st.get("last_trigger", "")).startswith("manual"):
        st.pop("last_trigger")  # a manual /compact that never happened must not label this one
    # An "auto" label stays: a summary precomputed after a fresh dump may still be swapped in.

    def hold_silently(action: str) -> tuple[int, None, str]:
        save_state(sid, st)
        log("PreCompact", sid, ctx=ctx, action=action)  # no dump cycle starts
        return 2, None, REMINDER

    def allow(action: str, last: str) -> tuple[int, None, str]:
        allowed(st, path, last)
        save_state(sid, st)
        log("PreCompact", sid, ctx=ctx, action=action, since=st.get("since"))
        return 0, None, ""

    idle = time.time() - st.get("active_at", time.time()) >= IDLE_GAP_S
    if not idle and ctx is not None:
        note_window(st, path)
    if status == "done" and is_fresh(st, path):
        return allow("allow-dumped", "auto")
    if ctx is None:
        return allow("allow-unknown-size", "auto-forced")  # holding blind could run into the hard stop
    if ctx >= th["force_at"]:
        return allow("allow-forced", "auto-forced")
    if st.get("failed_while_held") and not running:
        return allow("allow-stuck", "auto-forced")  # requests are failing while compaction is held
    if idle:
        return hold_silently("hold-idle")  # Claude Code's idle compaction: skipped, not a reason to dump
    if "armed_at" not in st:
        st.update(armed_at=time.time(), nudges=0, calls=NUDGE_EVERY_HELD)  # nudge on the next tool call
    limit = wait_limit(st, ctx, th)
    # An attempt at most one reply after a hold is the full compaction's, retried on every request.
    retried = bool(st.get("held")) and replies_since(path, st.get("held_from")) <= 1
    waits = WAIT_FOR > 0 and ctx < limit and not retried and not st.get("no_wait")
    if running:
        request = None
    elif waits:
        request = st.get("want") or ("top-up" if covered(st, ctx, th) else "dump")
    else:
        request = next_request(st, ctx, th, path)
    if request and not st.get("want"):
        st.update(want=request, nudges=0)  # a new request: nudge on the next tool call
    st["held_from"] = newest_uuid(path)  # where this hold happened, to tell a per-request retry
    st["held"] = st.get("held", 0) + 1
    st["hold_ctx"] = min(st.get("hold_ctx", ctx), ctx)
    attempt = f"{os.getpid()}-{time.time():.3f}"
    if waits:
        st["attempt"] = {"id": attempt}
    else:  # no attempt comes while one waits: one still noted is from a hook that died without answering
        st.pop("attempt", None)
    save_state(sid, st)
    stale = "stale" if status == "done" else status
    # "hold-until-full": top-ups spent, wait for the full compaction
    action = "wait" if waits else "hold" if running or request else "hold-until-full"
    log(
        "PreCompact",
        sid,
        ctx=ctx,
        action=action,
        held=st["held"],
        dump=stale,
        since=st.get("since"),
        want=st.get("want"),
    )
    if waits:
        return WAIT, None, attempt
    return 2, None, REMINDER  # stderr goes to Claude Code's debug log only; the user sees systemMessage


def on_pre_tool(inp: dict) -> tuple[int, dict | None, str]:
    """PreToolUse: note a reply that calls tools; after a covered compaction, refuse calls until mf:spinup."""
    sid = inp["session_id"]
    st = load_state(sid)
    if "since" in st or "gap_due" in st:
        note_event(st, "R", inp.get("tool_use_id"))
        log_gap(inp, "PreToolUse", st)
        save_state(sid, st)
    if not st.get("spinup_pending"):
        return 0, None, ""
    if inp.get("tool_name") == "Skill" and (inp.get("tool_input") or {}).get("skill") == SPINUP_SKILL:
        st.pop("spinup_pending", None)
        save_state(sid, st)
        log("PreToolUse", sid, action="spinup-invoked")
        return 0, None, ""
    st["spinup_pending"] -= 1
    if st["spinup_pending"] <= 0:
        st.pop("spinup_pending", None)
    save_state(sid, st)
    log("PreToolUse", sid, tool=inp.get("tool_name"), action="deny-until-spinup")
    reason = (
        f'[compact-gate] First invoke the {SPINUP_SKILL} skill (Skill tool, skill "{SPINUP_SKILL}") to '
        "re-orient after the compaction; then retry this call."
    )
    return (
        0,
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        },
        "",
    )


def on_stop_failure(inp: dict) -> tuple[int, dict | None, str]:
    """StopFailure: a turn ended on an API error; during a hold, let the next compaction through."""
    sid = inp["session_id"]
    st = load_state(sid)
    message = (inp.get("last_assistant_message") or "").lstrip()
    if st.get("held") and inp.get("error") == FAILURE_KIND and message.startswith(FAILURE_PREFIXES):
        st["failed_while_held"] = True
        save_state(sid, st)
        log("StopFailure", sid, error=inp.get("error"), action="failing-while-held")
    return 0, None, ""


def on_session_start(inp: dict) -> tuple[int, dict | None, str]:
    """SessionStart(compact|clear|resume): new cycle after compact or clear; re-orient after a compaction.

    A resumed session has the same conversation, so its state (a fresh dump, a pending spinup) stays.
    """
    sid = inp["session_id"]
    old = load_state(sid)
    last = old.get("last_trigger")
    source = inp.get("source")
    if source == "resume":  # the resume itself is activity: what follows is not an idle compaction
        st = load_state(sid)
        if st:
            st.pop("attempt", None)  # its hook went with the process that ran it
            st["active_at"] = time.time()
            save_state(sid, st)  # before pruning, so a long-idle session keeps its state
        prune_old_state()
        log("SessionStart", sid, source=source, last_trigger=last, action="keep-state")
        return 0, None, ""
    fresh: dict = {"post_compact": True} if source == "compact" else {}
    if source == "compact":  # the compaction's record reaches the transcript later: log_gap() waits for it
        path = inp.get("transcript_path") or ""
        seen = old["boundary_seen"] if "boundary_seen" in old else newest_boundary(path)
        fresh["gap_due"] = {"end": old.get("dump_end"), "seen": seen}
        if last != "manual":
            fresh["spinup_pending"] = SPINUP_DENIALS
    save_state(sid, fresh)
    prune_old_state()
    log("SessionStart", sid, source=source, last_trigger=last)
    if source != "compact" or last == "manual":
        return 0, None, ""
    texts = {"auto": REORIENT, "manual-dumped": REORIENT_MANUAL}
    text = texts.get(last, REORIENT_FORCED)  # forced, or not authorised by this hook
    return 0, {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}, ""


def dispatch(inp: dict) -> tuple[int, dict | None, str]:
    """Route one hook call; exempt sessions are left alone."""
    entrypoint = os.environ.get("CLAUDE_CODE_ENTRYPOINT")
    if inp.get("agent_id") or (entrypoint is not None and entrypoint not in ENTRYPOINTS):
        return 0, None, ""
    if exempt_ancestor() or auto_compact_off() or standalone_registered():
        return 0, None, ""
    event = inp.get("hook_event_name")
    sid = inp["session_id"]
    with session_lock(sid):
        if event in ("PostToolUse", "UserPromptSubmit", "Stop"):
            return on_activity(inp, event)
        if event == "PreCompact":
            answer = on_precompact(inp)
            if answer[0] != WAIT:
                return answer
        if event == "SessionStart":
            return on_session_start(inp)
        if event == "StopFailure":
            return on_stop_failure(inp)
        if event == "PreToolUse":
            return on_pre_tool(inp)
    if event == "PreCompact":
        return wait_for_dump(inp, answer[2])  # without the lock
    return 0, None, ""


def report_error_once(sid: str, event: str, err: str) -> dict | None:
    """A one-per-session systemMessage about an internal error (the gate is off meanwhile)."""
    if event not in ("PostToolUse", "UserPromptSubmit", "Stop"):
        return None
    flag = BASE / "errors-reported" / sid
    try:
        if flag.exists():
            return None
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    except OSError:
        return None
    return {"systemMessage": f"compact-gate hit an internal error and is inactive for now ({err}); see {LOG}"}


def main() -> int:
    """Read the hook input, act, and fail open on any error."""
    sid, event = "?", "?"
    try:
        inp = json.load(sys.stdin)
        sid = str(inp.get("session_id") or "?")
        event = str(inp.get("hook_event_name") or "?")
        rc, out, err = dispatch(inp)
    except Exception as e:  # noqa: BLE001 — fail open: never block or inject because of our own bug
        msg = f"{type(e).__name__}: {e}"
        log("error", sid, error=msg)
        note = report_error_once(sid, event, msg) if sid != "?" else None
        if note:
            print(json.dumps(note))
        return 0
    if out is not None:
        print(json.dumps(out))
    if err:
        print(err, file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())

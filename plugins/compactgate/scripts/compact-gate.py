#!/usr/bin/env python3
"""Claude Code hook (the cg plugin's compact-gate): run /mf:dump before auto-compaction, /mf:spinup after.

Installing the cg plugin is the opt-in; the skills it calls come from the mf plugin. If
~/.claude/settings.json also registers a standalone copy (~/.claude/hooks/compact-gate.py) that
still exists, this copy steps aside.

One script serves several hook events, dispatched on `hook_event_name`:

- PostToolUse, UserPromptSubmit, Stop. When the main thread's context comes within
  DUMP_BUFFER tokens of the auto-compaction point and no recent mf:dump covers it,
  ask Claude to run it and to print MARKER when it has finished (tier 1). If Claude
  ignores repeated requests while compaction is being held, show the user the manual
  sequence through systemMessage (tier 2). These events also track the dump:
    - it starts with a Skill call for mf:dump (from the hook input) or a typed /mf:dump;
    - it finishes with a MARKER line from Claude, the end of that turn (Stop), or
      DONE_AFTER_CALLS further tool calls.
  A finished dump covers compaction attempts up to cover_span() tokens past it (a quarter
  of the window plus 20K, at least 100K: Claude Code's precompute fires at ~80%).
- StopFailure (invalid_request). Note that requests are failing because of a hold.
- PreCompact with trigger auto, which includes Claude Code's background precompute.
  Hold it (exit 2) until a covering dump has finished. A precompute call below the nudge
  point (with a configured window) is held silently: it does not start the dump request.
  Neither does Claude Code's idle compaction, recognised as an auto PreCompact after
  IDLE_GAP_S without hook activity; holding it skips it.
  Allow it anyway (tier 3) when:
    - the context reaches FORCE_AT (default 940K), or comes close to the point where
      Claude Code itself stops the turn, whichever is first;
    - the context size is unknown;
    - a turn ended on the API error a held compaction causes (StopFailure
      invalid_request, "Prompt is too long" / "Autocompact is thrashing"), with no
      successful tool call or turn since and no dump running.
  Windows near the model's limit, and 200K-context models, leave no room to hold, so
  there only tier 1 applies. Manual /compact is never held.
- SessionStart (compact|clear|resume). Start a new cycle after compact or clear; a resumed
  session keeps its state (same conversation). After an automatic compaction, or a
  manual /compact that a fresh mf:dump covers, have Claude run the real mf:spinup skill, then
  carry on with the task in progress (or the user's next request).
- PreToolUse. Until that mf:spinup call happens, refuse other tool calls with a pointer to it,
  at most SPINUP_DENIALS times, so a missing skill can never lock Claude out.
The user reminder (tier 2) appears once Claude has ignored a request during a hold, then again
every REMIND_EVERY tokens of growth; reminders are shown to the user and cost no model context.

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
2.1.334.
"""

import sys

# Runs under whatever python3 is on PATH, not the repo's 3.14 floor: fail loudly but harmlessly
# (exit 1 is a non-blocking hook error) instead of crashing on 3.10+ syntax.
if sys.version_info < (3, 10):  # noqa: UP036
    sys.exit("compact-gate (cg plugin) needs Python 3.10 or newer as python3 on PATH; it is inactive")

import fcntl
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
PRECOMPUTE_FRACTION = 0.8  # Claude Code precomputes the summary at ~0.8 × (window − 20K)
DISARM_SLACK = 20_000  # context fell this far below the nudge point (e.g. /rewind): start over
REARM_GROWTH = 20_000  # after a compaction, growth needed before the next dump cycle can start
NUDGE_EVERY = 8  # repeat an ignored nudge every N tool calls
NUDGE_EVERY_HELD = 3  # ... and every N while compaction is being held
REMIND_AFTER_NUDGES = 2  # tell the user once a nudge went unanswered and compaction is held ...
REMIND_EVERY = 25_000  # ... and again every this many tokens of growth (no model context cost)
PRECOMPUTE_SLACK = 30_000  # a hold this close below the precompute point is the precompute
IDLE_GAP_S = 600  # an auto PreCompact after this long without hook activity is idle compaction
DONE_AFTER_CALLS = 40  # tool calls after a dump started, without a marker, that count as finished
PRUNE_AFTER_S = 14 * 86_400  # state and lock files of sessions idle this long are removed
IMAGE_TOKENS, DOCUMENT_TOKENS = 1_600, 3_000  # rough cost of a media block in a tool result
DUMP_SKILLS = {"mf:dump"}
SPINUP_SKILL = "mf:spinup"
SPINUP_DENIALS = 2  # tool calls refused after a covered compaction until mf:spinup runs
STANDALONE = ".claude/hooks/compact-gate.py"  # a pre-plugin install registered in settings.json
VALIDATED_VERSION = "2.1.334"  # Claude Code version the thresholds and transcript format were checked on
MARKER = "compact-gate: dump complete"
MARKER_RE = re.compile(r"^\s*`?compact-gate: dump complete`?\s*$", re.MULTILINE)
SEQUENCE = "/mf:dump\n/compact\n/mf:spinup"
ENTRYPOINTS = set(
    (
        os.environ.get("COMPACT_GATE_ENTRYPOINTS") or "cli,claude-vscode,claude-desktop,claude-desktop-3p,ssh-remote"
    ).split(",")
)
TAIL_START = 256 * 1024
TAIL_MAX = 64 * 1024 * 1024
MARKER_SCAN_BYTES = 8 * 1024 * 1024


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


def iso_to_epoch(ts: str | None) -> float | None:
    """Turn a transcript ISO timestamp into epoch seconds."""
    if not ts:
        return None
    try:  # Python 3.10's fromisoformat rejects the trailing "Z" Claude Code writes
        return datetime.fromisoformat(ts[:-1] + "+00:00" if ts.endswith("Z") else ts).timestamp()
    except ValueError:
        return None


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
    """Limit, window, compaction, nudge, precompute and force points (tokens), and whether the window is assumed."""
    limit = model_limit(model, requested)
    configured = configured_window(model)
    assumed = configured is None or configured < 100_000
    win = limit if assumed else min(configured, limit)
    compact_at = win - COMPACT_RESERVE
    return {
        "limit": limit,
        "window": win,
        "assumed": assumed,
        "compact_at": compact_at,
        "nudge_at": compact_at - DUMP_BUFFER,
        "precompute_at": int(PRECOMPUTE_FRACTION * (win - 20_000)),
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
                        yield json.loads(raw)
                    except ValueError:
                        continue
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


def marker_since(path: str, since: float) -> bool:
    """True if an assistant text block written at or after `since` has a MARKER line."""
    if not Path(path).is_file():
        return False
    for e in tail_entries(path, MARKER_SCAN_BYTES):
        ts = iso_to_epoch(e.get("timestamp"))
        if e.get("type") != "assistant" or e.get("isSidechain") or ts is None or ts < since - 2:
            continue  # no early stop: entries are not strictly in timestamp order
        for c in (e.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text" and MARKER_RE.search(c.get("text") or ""):
                return True
    return False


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
        st.update(dump_started_at=time.time(), dump_calls=0)
        st.pop("dump_done_ctx", None)
    elif event == "PostToolUse" and "dump_started_at" in st:
        st["dump_calls"] = st.get("dump_calls", 0) + 1


def cover_span(th: dict) -> int:
    """How far past a finished dump a compaction is still covered: spans precompute to threshold."""
    return max(DUMP_BUFFER + 50_000, th["window"] // 4 + 20_000)


def dump_status(inp: dict, event: str, st: dict, ctx: int | None, th: dict) -> str:
    """'none', 'running' or 'done' (a finished dump within cover_span below ctx); records finishes in `st`."""
    start = st.get("dump_started_at")
    if start is not None:
        finished = (
            event == "Stop"  # the dump's turn is over
            or st.get("dump_calls", 0) >= DONE_AFTER_CALLS
            or marker_since(inp.get("transcript_path") or "", start)
        )
        if not finished:
            return "running"
        st["dump_done_ctx"] = ctx if ctx is not None else th["compact_at"]
        st.pop("dump_started_at", None)
        st.pop("dump_calls", None)
    done = st.get("dump_done_ctx")
    if done is None:
        return "none"
    return "done" if ctx is None or ctx - done <= cover_span(th) else "none"


# ---------- messages ----------


def nudge_text(ctx: int, th: dict) -> str:
    """What Claude is told when the dump is due."""
    return (
        f"[compact-gate] Context is at ~{ctx // 1000}K tokens; auto-compaction is due (around "
        f"~{th['compact_at'] // 1000}K, or now if it has been held) and is held until this session's "
        "state is in project memory. At the next sensible break (finish the current small step first), "
        f'invoke the mf:dump skill (Skill tool, skill "mf:dump"). When the dump has fully finished, write '
        f"the line {MARKER} on its own in your reply, then carry on with the task. Compaction then "
        "proceeds automatically and you will be re-oriented from memory afterwards."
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

REORIENT = (
    "[compact-gate] The conversation was just compacted automatically, right after mf:dump saved "
    f"this session's state to project memory. {SPINUP}"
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

CYCLE_KEYS = ("armed_at", "nudges", "calls", "held", "hold_ctx", "failed_while_held", "reminded_ctx")


def arm_if_due(st: dict, ctx: int, th: dict) -> None:
    """Start or cancel a dump cycle according to the context size.

    After a compaction the first reading is the floor; a new cycle needs REARM_GROWTH tokens on
    top of it. A held cycle is cancelled only if the context shrank well below the hold (/rewind):
    a hold means Claude Code wants to compact, whatever the hook believes the window is.
    """
    if st.pop("post_compact", False):
        st["floor"] = ctx
    if "armed_at" not in st and ctx >= max(th["nudge_at"], st.get("floor", 0) + REARM_GROWTH):
        st.update(armed_at=time.time(), nudges=0, calls=0)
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
    note_dump_events(inp, event, st)
    if event in ("PostToolUse", "Stop"):
        st.pop("failed_while_held", None)  # a tool ran or a turn completed: requests get through
    ctx, model, requested = context_tokens(inp.get("transcript_path") or "")
    th = thresholds(model, requested)
    if ctx is None:
        if event == "Stop":
            dump_status(inp, event, st, None, th)  # a dump's turn still ends
        save_state(sid, st)
        return 0, None, ""
    arm_if_due(st, ctx, th)
    before = st.get("dump_done_ctx")
    status = dump_status(inp, event, st, ctx, th)
    if st.get("dump_done_ctx") != before and st.get("dump_done_ctx") is not None:
        log(event, sid, ctx=ctx, action="dump-done")
    out: dict[str, object] | None = None
    if status == "none" and "armed_at" in st:
        if event == "Stop":
            if not inp.get("stop_hook_active"):
                out = {"decision": "block", "reason": nudge_text(ctx, th)}
                st["nudges"] = st.get("nudges", 0) + 1
                log(event, sid, ctx=ctx, action="stop-nudge")
            else:  # Claude ignored the request at a turn end: tell the user, if compaction is really held
                last = st.get("reminded_ctx")
                if st.get("held") and (last is None or ctx - last >= REMIND_EVERY):
                    out = {"systemMessage": REMINDER}
                    st["reminded_ctx"] = ctx
                    log(event, sid, ctx=ctx, action="stop-remind")
        else:
            st["calls"] = st.get("calls", 0) + 1
            every = NUDGE_EVERY_HELD if st.get("held") else NUDGE_EVERY
            if st.get("nudges", 0) == 0 or st["calls"] >= every or event == "UserPromptSubmit":
                st["nudges"] = st.get("nudges", 0) + 1
                st["calls"] = 0
                out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": nudge_text(ctx, th)}}
                log(event, sid, ctx=ctx, action="nudge", n=st["nudges"])
            last = st.get("reminded_ctx")
            due = last is None or ctx - last >= REMIND_EVERY
            if st.get("held") and st.get("nudges", 0) >= REMIND_AFTER_NUDGES and due:
                out = out or {}
                out["systemMessage"] = REMINDER
                st["reminded_ctx"] = ctx
                log(event, sid, ctx=ctx, action="remind")
    # status "running": the dump is under way, so no nudging and no blocking
    if event != "Stop" and (note := version_notice(inp.get("transcript_path") or "")):
        out = out or {}
        out["systemMessage"] = f"{out['systemMessage']}\n{note}" if out.get("systemMessage") else note
    save_state(sid, st)
    return 0, out, ""


def on_precompact(inp: dict) -> tuple[int, dict | None, str]:
    """PreCompact: hold an automatic compaction (or precompute) until a covering dump has finished."""
    sid = inp["session_id"]
    st = load_state(sid)
    trigger = inp.get("trigger")
    ctx, model, requested = context_tokens(inp.get("transcript_path") or "")
    th = thresholds(model, requested)
    status = dump_status(inp, "PreCompact", st, ctx, th)
    if trigger != "auto":  # never held; after it, spinup only if a fresh dump covers it
        st["last_trigger"] = "manual-dumped" if status == "done" else "manual"
        save_state(sid, st)
        log("PreCompact", sid, trigger=trigger, action="allow-manual", dump=status)
        return 0, None, ""

    st.pop("last_trigger", None)  # a manual /compact that never happened must not label this one

    def hold_silently(action: str) -> tuple[int, None, str]:
        save_state(sid, st)
        log("PreCompact", sid, ctx=ctx, action=action)  # no dump cycle starts
        return 2, None, REMINDER

    def allow(action: str, last: str) -> tuple[int, None, str]:
        st["last_trigger"] = last
        save_state(sid, st)
        log("PreCompact", sid, ctx=ctx, action=action)
        return 0, None, ""

    if status == "done":
        return allow("allow-dumped", "auto")
    if ctx is None:
        return allow("allow-unknown-size", "auto-forced")  # holding blind could run into the hard stop
    if ctx >= th["force_at"]:
        return allow("allow-forced", "auto-forced")
    if st.get("failed_while_held") and status != "running":
        return allow("allow-stuck", "auto-forced")  # requests are failing while compaction is held
    if time.time() - st.get("active_at", time.time()) >= IDLE_GAP_S:
        return hold_silently("hold-idle")  # Claude Code's idle compaction: skipped, not a reason to dump
    early = th["precompute_at"] - PRECOMPUTE_SLACK <= ctx < th["nudge_at"]
    if "armed_at" not in st and early and not th["assumed"]:
        return hold_silently("hold-precompute")  # the nudge comes at nudge_at
    if "armed_at" not in st:
        st.update(armed_at=time.time(), nudges=0, calls=NUDGE_EVERY_HELD)  # nudge on the next tool call
    st["held"] = st.get("held", 0) + 1
    st["hold_ctx"] = min(st.get("hold_ctx", ctx), ctx)
    save_state(sid, st)
    log("PreCompact", sid, ctx=ctx, action="hold", held=st["held"], dump=status)
    return 2, None, REMINDER  # stderr goes to Claude Code's debug log only; the user sees systemMessage


def on_pre_tool(inp: dict) -> tuple[int, dict | None, str]:
    """PreToolUse: after a covered compaction, refuse tool calls until mf:spinup is invoked."""
    sid = inp["session_id"]
    st = load_state(sid)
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
    last = load_state(sid).get("last_trigger")
    source = inp.get("source")
    if source == "resume":  # the resume itself is activity: what follows is not an idle compaction
        st = load_state(sid)
        if st:
            st["active_at"] = time.time()
            save_state(sid, st)  # before pruning, so a long-idle session keeps its state
        prune_old_state()
        log("SessionStart", sid, source=source, last_trigger=last, action="keep-state")
        return 0, None, ""
    fresh: dict = {"post_compact": True} if source == "compact" else {}
    if source == "compact" and last != "manual":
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
            return on_precompact(inp)
        if event == "SessionStart":
            return on_session_start(inp)
        if event == "StopFailure":
            return on_stop_failure(inp)
        if event == "PreToolUse":
            return on_pre_tool(inp)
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

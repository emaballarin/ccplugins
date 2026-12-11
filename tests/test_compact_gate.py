"""Offline tests for the cg plugin's compact-gate hook: each case runs the script as a subprocess against a fake HOME."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime
from datetime import UTC
from pathlib import Path
from typing import Any

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "compactgate"
SCRIPT = PLUGIN / "scripts" / "compact-gate.py"
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
# The interpreter that runs the hook (not the suite): set it to check the hook's 3.10 floor.
HOOK_PYTHON = os.environ.get("COMPACT_GATE_TEST_PYTHON") or sys.executable
PY3 = shutil.which("python3")
PY3_OK = (
    bool(PY3)
    and subprocess.run(
        [PY3, "-c", "import sys; sys.exit(sys.version_info < (3, 10))"], check=False, capture_output=True
    ).returncode
    == 0
)
SEQ = "/mf:dump\n/compact\n/mf:spinup"
MARKER = "compact-gate: dump complete"
OPUS = "claude-opus-5-5"
SCRUB = (
    "COMPACT_GATE_HOME",
    "COMPACT_GATE_WINDOW",
    "COMPACT_GATE_DUMP_BUFFER",
    "COMPACT_GATE_FORCE_AT",
    "COMPACT_GATE_ENTRYPOINTS",
    "COMPACT_GATE_WAIT",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
    "DISABLE_AUTO_COMPACT",
    "DISABLE_COMPACT",
    "CLAUDE_PROJECT_DIR",
)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Gate(unittest.TestCase):
    """Default fixture: window 400K → compaction 367K, nudge 317K, precompute from ~323K, force 940K."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / ".claude").mkdir()
        self.write_settings({"autoCompactWindow": 400000})
        self.cwd = self.home / "proj"
        self.cwd.mkdir()
        self.sid = "test-session-0001"
        self.tdir = self.home / ".claude" / "projects" / "-proj"
        self.tdir.mkdir(parents=True)
        self.tp = self.tdir / f"{self.sid}.jsonl"
        self.tp.write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    # --- transcript and hook helpers ---
    def write_settings(self, s):
        (self.home / ".claude" / "settings.json").write_text(json.dumps(s))

    def add(self, entry):
        with self.tp.open("a") as f:
            f.write(json.dumps(entry) + "\n")

    def ctx(self, tokens, model=OPUS, t=None, requested=None, msg_id=None):
        """An assistant entry carrying usage (a thinking block: not a text reply); returns its uuid."""
        e = {
            "type": "assistant",
            "uuid": str(uuid.uuid4()),
            "isSidechain": False,
            "timestamp": iso(t or time.time()),
            "message": {
                "model": model,
                "content": [{"type": "thinking", "thinking": "x"}],
                "usage": {
                    "input_tokens": 2,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": tokens - 2,
                    "output_tokens": 0,
                },
            },
        }
        if requested:
            e["requestedModel"] = requested
        if msg_id:
            e["message"]["id"] = msg_id
        self.add(e)
        return e["uuid"]

    def text(self, body, t=None, msg_id=None):
        """An assistant text entry; returns its uuid."""
        e = {
            "type": "assistant",
            "uuid": str(uuid.uuid4()),
            "isSidechain": False,
            "timestamp": iso(t or time.time()),
            "message": {"model": OPUS, "content": [{"type": "text", "text": body}]},
        }
        if msg_id:
            e["message"]["id"] = msg_id
        self.add(e)
        return e["uuid"]

    def run_hook(self, event, raw=None, env_extra=None, teammate=False, **extra) -> tuple[int, Any, str]:
        inp = {
            "session_id": self.sid,
            "transcript_path": str(self.tp),
            "cwd": str(self.cwd),
            "hook_event_name": event,
            **extra,
        }
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_CODE_ENTRYPOINT": "cli"}
        for k in SCRUB:
            env.pop(k, None)
        env["COMPACT_GATE_WAIT"] = "0"  # answer a precompute's attempt at once; waiting() has the other cases
        env.update(env_extra or {})
        cmd = [HOOK_PYTHON, "-I", str(SCRIPT)]
        if teammate:
            wrap = "import subprocess,sys; sys.exit(subprocess.run(sys.argv[1:4]).returncode)"
            cmd = [sys.executable, "-c", wrap, *cmd, "--agent-id", "mate@team"]
        p = subprocess.run(
            cmd,
            check=False,
            input=raw if raw is not None else json.dumps(inp),
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def tool(self, name="Read", **kw):
        return self.run_hook("PostToolUse", tool_name=name, tool_input={"file_path": "/x"}, **kw)

    def dump_call(self):
        return self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"})

    def precompact(self, **kw):
        return self.run_hook("PreCompact", trigger="auto", **kw)[0]

    @contextmanager
    def waiting(self, seconds=20, **env_extra):
        """An automatic PreCompact left running, as Claude Code leaves it during a precompute, until the block ends."""
        inp = {
            "session_id": self.sid,
            "transcript_path": str(self.tp),
            "cwd": str(self.cwd),
            "hook_event_name": "PreCompact",
            "trigger": "auto",
        }
        env = {k: v for k, v in os.environ.items() if k not in SCRUB}
        env |= {"HOME": str(self.home), "CLAUDE_CODE_ENTRYPOINT": "cli", "COMPACT_GATE_WAIT": str(seconds), **env_extra}
        before = self.state().get("attempt")
        with subprocess.Popen(
            [HOOK_PYTHON, "-I", str(SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        ) as p:
            p.stdin.write(json.dumps(inp).encode())
            p.stdin.close()
            until = time.time() + 10
            while p.poll() is None and self.state().get("attempt") in (None, before) and time.time() < until:
                time.sleep(0.05)
            try:
                yield p
            finally:
                p.kill()

    def still_waiting(self, p):
        """The hook has looked at the state at least once more and has not answered."""
        time.sleep(1.5)
        return p.poll() is None

    def state(self):
        f = self.home / ".claude" / "compact-gate" / "state" / f"{self.sid}.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def ctx_of(self, out):
        return out["hookSpecificOutput"]["additionalContext"]

    # --- tier 1: nudging ---
    def test_below_nudge_point_is_silent(self):
        self.ctx(316_000)
        self.assertEqual(self.tool()[:2], (0, None))
        self.assertNotIn("armed_at", self.state())

    def test_nudge_at_threshold_then_every_8_calls(self):
        self.ctx(318_000)
        out = self.tool()[1]
        self.assertIn('skill "mf:dump"', self.ctx_of(out))
        self.assertIn(f'run `echo "{MARKER}"` with the Bash tool', self.ctx_of(out))  # what the hook listens for
        self.assertIn("without Bash, end your turn right after the dump", self.ctx_of(out))  # no work before the marker
        self.assertIn("hook of the cg plugin, which the user installed", self.ctx_of(out))  # not a tool's output
        self.assertNotIn("systemMessage", out)
        outs = [self.tool()[1] for _ in range(8)]
        self.assertEqual([o is not None for o in outs], [False] * 7 + [True])

    def test_user_prompt_nudges_every_time_when_armed(self):
        self.ctx(330_000)
        for _ in range(2):
            out = self.run_hook("UserPromptSubmit", prompt="go on")[1]
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")

    def test_disarm_when_context_drops(self):
        self.ctx(320_000)
        self.tool()
        self.ctx(290_000)  # below 317K - 20K
        self.assertEqual(self.tool()[:2], (0, None))
        self.assertNotIn("armed_at", self.state())

    def test_stop_blocks_once_then_reminds_only_when_held(self):
        self.ctx(330_000)
        out = self.run_hook("Stop", stop_hook_active=False)[1]
        self.assertEqual(out["decision"], "block")
        self.assertIn("mf:dump", out["reason"])
        self.assertIsNone(self.run_hook("Stop", stop_hook_active=True)[1])  # nothing held: no "on hold" claim
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        out = self.run_hook("Stop", stop_hook_active=True)[1]
        self.assertIn(SEQ, out["systemMessage"])
        self.assertIsNone(self.run_hook("Stop", stop_hook_active=True)[1])  # cadence: not again before +25K
        self.assertFalse(any(o and "systemMessage" in o for o in (self.tool()[1] for _ in range(4))))

    def test_early_auto_precompact_asks_for_the_dump(self):
        self.ctx(305_000)  # Claude Code's background precompute, below the 317K nudge point
        self.assertEqual(self.precompact(), 2)
        self.assertIn("mf:dump", self.ctx_of(self.tool()[1]))  # asked at the first attempt, not at 317K
        self.assertIn("armed_at", self.state())

    def test_hold_even_if_never_armed(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    def test_held_cycle_not_wiped_when_window_smaller_than_believed(self):
        self.ctx(170_000)  # Claude Code compacts far below the hook's own nudge point
        self.assertEqual(self.precompact(), 2)
        self.assertIsNotNone(self.tool()[1])  # still nudges: the hold is not forgotten
        self.assertEqual(self.state().get("held"), 1)

    def test_reminder_after_ignored_request_then_every_25k(self):
        self.ctx(320_000)
        self.tool()  # request 1
        self.ctx(370_000)
        rc, _, err = self.run_hook("PreCompact", trigger="auto")
        self.assertEqual(rc, 2)
        self.assertIn(SEQ, err)
        outs = [self.tool()[1] for _ in range(3)]  # held: the next request comes within 3 calls
        reminded = [o for o in outs if o and "systemMessage" in o]
        self.assertEqual(len(reminded), 1)  # request 1 was ignored: tell the user once
        self.assertIn(SEQ, reminded[0]["systemMessage"])
        self.assertFalse(any(o and "systemMessage" in o for o in (self.tool()[1] for _ in range(6))))
        self.ctx(396_000)  # +26K since the reminder
        self.assertIn(SEQ, self.tool()[1]["systemMessage"])

    def test_dump_running_then_marker_opens_gate_and_reorients(self):
        self.ctx(320_000)
        self.tool()
        self.assertIsNone(self.dump_call()[1])  # dump starts (from the hook's own input)
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)  # running: still held
        for _ in range(5):
            self.assertIsNone(self.tool()[1])  # no nudges while it runs
        self.signal()
        self.assertEqual(self.precompact(), 0)
        out = self.run_hook("SessionStart", source="compact")[1]
        self.assertIn('skill "mf:spinup"', self.ctx_of(out))  # the real skill, not a paraphrase
        self.assertIn("carry on with the task that was in progress", self.ctx_of(out))
        self.assertNotIn("Stop", self.ctx_of(out))  # spinup has no forced stop left to skip
        self.assertNotIn("WITHOUT", self.ctx_of(out))
        self.assertEqual(
            {k: self.state()[k] for k in ("post_compact", "spinup_pending")},
            {"post_compact": True, "spinup_pending": 2},
        )
        self.assertNotIn("armed_at", self.state())  # a new cycle

    def test_dump_finished_by_turn_end(self):
        self.ctx(320_000)
        self.tool()
        self.dump_call()
        self.ctx(330_000)
        out = self.run_hook("Stop", stop_hook_active=False)[1]  # asked mid-turn: the turn goes on
        self.assertIn("Carry on with what was in progress", out["reason"])
        self.assertIsNone(self.run_hook("Stop", stop_hook_active=True)[1])
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)  # no marker: its turn may hold task work after the dump
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))

    def test_typed_dump_command_finished_by_turn_end(self):
        self.ctx(320_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)  # its turn is still running
        self.run_hook("Stop", stop_hook_active=False)
        self.assertEqual(self.precompact(), 0)

    def test_dump_without_marker_done_after_40_calls(self):
        self.ctx(320_000)
        self.dump_call()
        self.ctx(370_000)
        for _ in range(39):
            self.tool()
        self.assertEqual(self.precompact(), 2)
        self.tool()
        self.assertEqual(self.precompact(), 2)  # finished, with no known end: never fresh
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))  # not running any more: a top-up is asked

    def test_marker_before_dump_start_does_not_count(self):
        self.ctx(320_000)
        self.signal()
        self.dump_call()
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    def test_marker_inside_a_sentence_does_not_count(self):
        self.ctx(320_000)
        self.dump_call()
        self.stop(f"When finished I will write '{MARKER}' on its own line.")
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    def test_other_skill_does_not_start_a_dump(self):
        self.ctx(320_000)
        self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:spinup"})
        self.run_hook("Stop", stop_hook_active=True)
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    def test_proactive_dump_skips_the_early_request_not_the_check(self):
        self.ctx(300_000)  # below the 317K nudge point
        self.dump_call()
        self.run_hook("Stop", stop_hook_active=False)  # finished at 300K ≥ 317K - 50K
        self.ctx(320_000)
        self.assertIsNone(self.tool()[1])  # no nudge: already dumped
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)  # replies came after the dump: the summary would hold them

    def test_old_dump_does_not_cover_cycle(self):
        self.ctx(150_000)
        self.dump_call()
        self.run_hook("Stop", stop_hook_active=False)  # finished at 150K: too early
        self.ctx(320_000)
        self.assertIsNotNone(self.tool()[1])
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    # --- tier 3 ---
    def test_forced_at_940k_with_forced_spinup(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        self.tool()
        self.ctx(935_000)
        self.assertEqual(self.precompact(), 2)
        self.tool()
        self.ctx(941_000)
        self.assertEqual(self.precompact(), 0)
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])
        self.assertIn("WITHOUT", out)
        self.assertIn('skill "mf:spinup"', out)

    def test_assumed_window_precompute_zone_still_nudges(self):
        self.write_settings({})  # assumed 1M window: its precompute zone is ~754K..917K
        self.ctx(760_000, model="claude-fable-5-2")
        self.assertEqual(self.precompact(), 2)
        self.assertIsNotNone(self.tool()[1])  # not silent: the window is only assumed

    def test_force_point_is_configurable(self):
        env = {"COMPACT_GATE_FORCE_AT": "600k"}
        self.ctx(590_000)
        self.assertEqual(self.precompact(env_extra=env), 2)
        self.tool(env_extra=env)
        self.ctx(601_000)
        self.assertEqual(self.precompact(env_extra=env), 0)

    def test_tool_results_since_last_reply_count_towards_force(self):
        self.ctx(925_000)
        self.assertEqual(self.precompact(), 2)
        self.add({
            "type": "user",
            "timestamp": iso(time.time()),
            "message": {"content": [{"type": "tool_result", "content": "z" * 80_000}]},
        })
        self.tool()
        self.assertEqual(self.precompact(), 0)  # ~925K + 20K ≥ 940K

    def test_images_and_duplicated_results_are_not_counted_as_bytes(self):
        self.ctx(900_000)
        self.assertEqual(self.precompact(), 2)
        b64 = "A" * 300_000
        self.add({
            "type": "user",
            "timestamp": iso(time.time()),
            "toolUseResult": {"file": {"base64": b64, "content": "y" * 200_000}},
            "message": {
                "content": [
                    {"type": "tool_result", "content": [{"type": "image", "source": {"type": "base64", "data": b64}}]}
                ]
            },
        })
        self.tool()
        self.assertEqual(self.precompact(), 2)  # +1.6K for the image (901.6K < 940K), not +125K of bytes

    def test_api_failure_during_hold_allows(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        self.run_hook(
            "StopFailure",
            error="invalid_request",
            last_assistant_message="Prompt is too long: 1012345 tokens > 1000000 maximum",
        )
        self.assertEqual(self.precompact(), 0)
        self.assertEqual(self.state().get("last_trigger"), "auto-forced")

    def test_transient_failure_or_no_hold_does_not_allow(self):
        self.ctx(370_000)
        self.run_hook(
            "StopFailure",
            error="invalid_request",
            last_assistant_message="Prompt is too long: 1012345 tokens > 1000000 maximum",
        )  # no hold yet
        self.assertEqual(self.precompact(), 2)
        self.run_hook("StopFailure", error="overloaded")  # transient: ignored
        self.assertEqual(self.precompact(), 2)

    def test_unrelated_failures_do_not_allow(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        self.run_hook("StopFailure", error="unknown", last_assistant_message="The response could not be read")
        self.assertEqual(self.precompact(), 2)
        self.run_hook("StopFailure", error="invalid_request", last_assistant_message="Image is too large")
        self.assertEqual(self.precompact(), 2)

    def test_failure_flag_cleared_by_a_successful_tool_call(self):
        self.ctx(370_000)
        self.precompact()
        self.run_hook(
            "StopFailure",
            error="invalid_request",
            last_assistant_message="Prompt is too long: 1012345 tokens > 1000000 maximum",
        )
        self.tool()  # requests are getting through again
        self.assertEqual(self.precompact(), 2)

    def test_failure_during_running_dump_does_not_force(self):
        self.ctx(370_000)
        self.precompact()
        self.dump_call()
        self.tool()
        self.tool()
        self.run_hook(
            "StopFailure",
            error="invalid_request",
            last_assistant_message="Prompt is too long: 1012345 tokens > 1000000 maximum",
        )
        self.run_hook("UserPromptSubmit", prompt="continue")
        self.assertEqual(self.precompact(), 2)  # the dump is still running

    def test_assumed_window_early_hold_nudges_and_forces_at_940k(self):
        self.write_settings({})  # Fable with no window: 1M assumed, but Claude Code asks at 370K
        self.ctx(370_000, model="claude-fable-5-2")
        self.assertEqual(self.precompact(), 2)
        self.assertIn("mf:dump", self.ctx_of(self.tool()[1]))  # assumed window: an early hold still nudges
        self.ctx(935_000, model="claude-fable-5-2")
        self.assertEqual(self.precompact(), 2)
        self.tool()
        self.ctx(941_000, model="claude-fable-5-2")
        self.assertEqual(self.precompact(), 0)

    def test_repeated_holds_alone_never_allow(self):
        self.ctx(370_000)
        self.assertEqual([self.precompact() for _ in range(5)], [2] * 5)

    def test_user_typing_dump_after_reminder_is_not_forced(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        self.run_hook("Stop", stop_hook_active=False)
        self.assertEqual(self.precompact(), 2)
        self.assertIn(SEQ, self.run_hook("Stop", stop_hook_active=True)[1]["systemMessage"])
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.assertEqual(self.precompact(), 2)  # the dump is running: still held, not forced
        self.run_hook("Stop", stop_hook_active=False)
        self.assertEqual(self.precompact(), 0)
        self.assertEqual(self.state().get("last_trigger"), "auto")

    def test_large_window_precompute_hold_then_threshold(self):
        self.write_settings({"autoCompactWindow": 900000})  # compaction 867K; precompute ~704K
        self.ctx(704_000)
        self.assertEqual(self.precompact(), 2)  # precompute held: first hold 704K
        self.dumped()
        self.ctx(710_000)
        self.tool()  # the work goes on
        self.ctx(867_000)
        self.assertEqual(self.precompact(), 2)  # replies since the dump: not fresh, though within the 245K span

    def test_large_window_threshold_not_forced_before_compaction_point(self):
        self.write_settings({"autoCompactWindow": 900000})
        self.ctx(704_000)
        self.precompact()  # first hold at the precompute point
        self.tool()
        self.ctx(867_000)
        self.assertEqual(self.precompact(), 2)  # force is the absolute 940K, not relative to the first hold

    def test_200k_model_has_no_hold_room(self):
        self.write_settings({})
        self.ctx(118_000, model="claude-sonnet-4-5")  # nudge point 200K - 33K - 50K = 117K
        self.assertIsNotNone(self.tool()[1])
        self.ctx(166_000, model="claude-sonnet-4-5")  # force: min(200K - 38K, 940K) = 162K
        self.assertEqual(self.precompact(), 0)

    def test_unknown_origin_compaction_gets_forced_reorient(self):
        out = self.run_hook("SessionStart", source="compact")[1]  # no PreCompact seen
        self.assertIn("WITHOUT", self.ctx_of(out))

    def test_unset_window_assumes_full_window(self):
        self.write_settings({})
        self.ctx(320_000, model="claude-fable-5-2")  # with a 1M window the nudge point is 917K
        self.assertIsNone(self.tool()[1])
        self.ctx(370_000, model="claude-fable-5-2")  # Claude Code compacts earlier than assumed
        self.assertEqual(self.precompact(), 2)
        self.assertIn("mf:dump", self.ctx_of(self.tool()[1]))

    def test_stale_dump_does_not_cover_far_later_compaction(self):
        self.write_settings({"autoCompactWindow": 900000})
        self.ctx(320_000)
        self.dump_call()
        self.run_hook("Stop", stop_hook_active=False)  # finished at 320K
        self.ctx(870_000)
        self.assertEqual(self.precompact(), 2)  # 550K later: memory is stale

    def test_rewind_below_a_hold_cancels_the_cycle(self):
        self.ctx(370_000)
        self.precompact()
        self.ctx(300_000)  # well below the hold and the nudge point
        self.assertIsNone(self.tool()[1])
        self.assertNotIn("held", self.state())

    def test_window_suffixes_and_auto(self):
        self.write_settings({"autoCompactWindow": "400k"})
        self.ctx(318_000)
        self.assertIsNotNone(self.tool()[1])
        self.write_settings({"autoCompactWindow": "auto"})
        self.run_hook("SessionStart", source="clear")
        self.assertIsNone(self.tool()[1])  # auto: full 1M window assumed
        self.assertIsNotNone(self.tool(env_extra={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "250k"})[1])

    def test_marker_in_backticks_counts(self):
        self.ctx(320_000)
        self.dump_call()
        self.stop(f"`{MARKER}`")
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 0)

    # --- the dump comes right before what the summary covers ---
    def user(self, content: str | list = "go on"):
        """A main-thread user entry: a prompt, or a tool result when content is a list; returns its uuid."""
        e = {
            "type": "user",
            "uuid": str(uuid.uuid4()),
            "isSidechain": False,
            "timestamp": iso(time.time()),
            "message": {"role": "user", "content": content},
        }
        self.add(e)
        return e["uuid"]

    def result(self, chars=2):
        return self.user([{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok" * (chars // 2)}])

    def signal(self, command=f'echo "{MARKER}"'):
        """The Bash call that reports a dump's end. Its entries reach the transcript only after the hooks ran."""
        call = f"toolu_{uuid.uuid4().hex[:8]}"
        inp = {"tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": call}
        self.run_hook("PreToolUse", **inp)
        out = self.run_hook("PostToolUse", **inp)[1]
        reply = self.text("Memory saved.", msg_id=call)
        self.add({
            "type": "assistant",
            "uuid": str(uuid.uuid4()),
            "message": {"id": call, "model": OPUS, "content": [{"type": "tool_use", "id": call, "name": "Bash"}]},
        })
        self.user([{"type": "tool_result", "tool_use_id": call, "content": MARKER}])
        return out, reply

    def dumped(self):
        """A dump that reported its end; returns the uuid of the reply that did."""
        self.dump_call()
        return self.signal()[1]

    def stop(self, text, active=False, **extra):
        """A turn end: the hook is handed the final reply, which reaches the transcript only afterwards."""
        out = self.run_hook("Stop", stop_hook_active=active, last_assistant_message=text, **extra)[1]
        self.text(text)
        return out

    def worked(self, tokens, **kw):
        """A prompt and a reply that calls a tool: work the summary would cover."""
        self.run_hook("UserPromptSubmit", prompt="go on")
        self.user()
        self.ctx(tokens, **kw)
        self.run_hook("PreToolUse", tool_name="Read", tool_input={"file_path": "/x"})
        self.tool()

    def restart(self):
        self.tp.write_text("")
        self.run_hook("SessionStart", source="clear")

    def last_log(self, event):
        lines = (self.home / ".claude" / "compact-gate" / "log").read_text().splitlines()
        return [r for r in map(json.loads, lines) if r["event"] == event][-1]

    def test_marker_in_the_final_reply_counts_before_it_reaches_the_transcript(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)
        self.tool()  # the request arrives mid-task
        self.dump_call()
        self.assertEqual(self.stop(f"Memory updated.\n\n{MARKER}")["decision"], "block")  # carry on
        self.assertEqual(self.precompact(), 0)  # the continued turn's first request: compacted at once

    # --- a precompute waits for its dump ---
    def test_precompute_waits_for_the_dump_it_asks_for(self):
        self.ctx(325_000)  # below the early request (317K)
        with self.waiting() as p:
            self.assertIn("mf:dump", self.ctx_of(self.tool()[1]))
            self.dump_call()
            self.tool("Write")
            self.assertTrue(self.still_waiting(p))
            self.signal()
            self.worked(330_000)  # what follows is kept word for word: the summary was cut at the attempt
            self.assertEqual(p.wait(10), 0)
        self.assertEqual(self.last_log("PreCompact")["action"], "allow-dumped")
        self.assertNotIn("held", self.state())
        self.assertIsNone(self.tool()[1])  # ready for the swap: nothing more to dump
        self.boundary({"trigger": "auto", "precomputed": True})
        out = self.run_hook("SessionStart", source="compact")[1]
        self.assertIn("memory covers everything the summary covers", self.ctx_of(out))

    def test_precompute_with_a_fresh_dump_or_the_full_compaction_do_not_wait(self):
        self.ctx(325_000)
        self.dumped()
        with self.waiting() as p:
            self.assertEqual(p.wait(5), 0)
        self.restart()
        self.ctx(360_000)  # the full compaction (367K) blocks the session: waiting here would freeze it
        with self.waiting() as p:
            self.assertEqual(p.wait(5), 2)
        self.assertNotIn("waited", self.last_log("PreCompact"))

    def test_precompute_during_a_dump_needs_its_end_reported(self):
        for reported in (True, False):
            with self.subTest(reported=reported):
                self.restart()
                self.ctx(325_000)
                self.dump_call()  # Claude's own, begun before the attempt: work may have come after it
                with self.waiting() as p:
                    self.assertIsNone(self.tool()[1])  # under way: nothing to ask for
                    if reported:
                        self.signal()
                        self.assertEqual(p.wait(10), 0)
                        continue
                    self.assertIn("mf:dump", self.stop("Memory saved, and the bug is fixed.")["reason"])
                    self.assertTrue(self.still_waiting(p))

    def test_a_dump_begun_during_the_wait_counts_however_it_ends(self):
        self.ctx(325_000)
        with self.waiting() as p:
            self.tool()
            self.dump_call()
            self.stop("Memory saved, and the bug is fixed.")  # its end not reported
            self.assertEqual(p.wait(10), 0)
        self.run_hook("SessionStart", source="compact")
        self.boundary({"trigger": "auto", "precomputed": True})
        self.pre("Skill", skill="mf:spinup")
        lines = (self.home / ".claude" / "compact-gate" / "log").read_text().splitlines()
        gap = next(r for r in map(json.loads, lines) if r.get("action") == "gap")
        self.assertNotEqual(gap.get("gap"), "no-dump")  # which would read as undumped work

    def test_a_dump_cut_short_by_esc_does_not_count(self):
        self.ctx(325_000)
        with self.waiting() as p:
            self.tool(prompt_id="turn-1")
            self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"}, prompt_id="turn-1")
            # Esc: no Stop. The next prompt starts another turn and is asked again.
            out = self.run_hook("UserPromptSubmit", prompt="do this instead", prompt_id="turn-2")[1]
            self.assertIn("mf:dump", self.ctx_of(out))
            self.assertNotIn("systemMessage", out)  # the request was not ignored
            self.assertTrue(self.still_waiting(p))

    def test_a_dump_cut_short_is_over_also_without_a_wait(self):
        for prompt_id in ("turn-2", None):  # no id: an older Claude Code, where the two can't be told apart
            with self.subTest(prompt_id=prompt_id):
                self.restart()
                first, later = ({"prompt_id": "turn-1"}, {"prompt_id": prompt_id}) if prompt_id else ({}, {})
                self.ctx(325_000)
                if prompt_id:
                    self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"}, **first)
                    self.run_hook("UserPromptSubmit", prompt="do this instead", **later)
                with self.waiting() as p:
                    self.assertIn("mf:dump", self.ctx_of(self.tool(**later)[1]))
                    if not prompt_id:
                        self.dump_call()
                        self.run_hook("UserPromptSubmit", prompt="do this instead")
                    self.stop("Done that.", **later)
                    self.assertTrue(self.still_waiting(p))

    def test_a_prompt_queued_during_the_dump_does_not_cut_it_short(self):
        self.ctx(325_000)
        with self.waiting() as p:
            self.tool(prompt_id="turn-1")
            self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"}, prompt_id="turn-1")
            self.run_hook("UserPromptSubmit", prompt="also do this", prompt_id="turn-1")
            self.signal()
            self.assertEqual(p.wait(10), 0)

    def test_waiting_ends_before_the_compaction_point(self):
        self.ctx(325_000)
        with self.waiting() as p:
            self.tool()
            self.assertTrue(self.still_waiting(p))
            self.ctx(358_000)  # at 367K Claude Code would stop the session until this hook answers
            self.assertEqual(p.wait(5), 2)
        self.assertEqual(self.state()["want"], "dump")  # still asked for: the full compaction comes next

    def test_waiting_ends_earlier_when_the_window_is_only_assumed(self):
        self.write_settings({})  # taken for 1M; the precompute (85% of the window less 20K) tells another story
        self.ctx(320_000)  # the last request that started none: the window is at least 396K, compacting at 363K
        self.result(chars=100_000)  # and this, 25K tokens, set it off
        with self.waiting() as p:
            self.assertTrue(self.still_waiting(p))
            self.ctx(354_000)
            self.assertEqual(p.wait(5), 2)
        with self.waiting() as p:  # the next attempt's own size, far above, says nothing new
            self.assertEqual(p.wait(5), 2)
        self.assertNotIn("waited", self.last_log("PreCompact"))

    def test_waiting_ends_when_the_session_seems_stuck_on_it(self):
        long_ago = time.time() - 600
        calls = [{"type": "tool_use", "id": i, "name": "Bash"} for i in ("toolu_1", "toolu_2")]
        message = {"id": "m1", "model": OPUS, "content": calls}
        rows = {
            "result": (True, self.result),  # the next reply should have come by now
            "idle": (False, lambda: None),
            "a parallel call still running": (
                False,
                lambda: (self.add({"type": "assistant", "uuid": "u1", "message": message}), self.result()),
            ),
            "esc": (False, lambda: self.user([{"type": "text", "text": "[Request interrupted by user]"}])),
            "esc, then a prompt": (
                True,
                lambda: (self.user([{"type": "text", "text": "[Request interrupted by user]"}]), self.user("go on")),
            ),
            "a local command": (False, lambda: self.user("<local-command-stdout>Context: 41%</local-command-stdout>")),
        }
        for name, (pending, act) in rows.items():
            with self.subTest(name):
                self.restart()
                self.ctx(325_000)
                act()
                with self.waiting() as p:
                    os.utime(self.tp, (long_ago, long_ago))
                    if pending:
                        self.assertEqual(p.wait(5), 2)
                    else:
                        self.assertTrue(self.still_waiting(p))

    def test_waiting_ends_in_time(self):
        self.ctx(325_000)
        with self.waiting(seconds=2) as p:
            self.assertEqual(p.wait(10), 2)
        self.assertEqual(self.last_log("PreCompact")["why"], "timeout")

    def test_waiting_gives_way(self):
        rows = {
            "manual": lambda: self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0),
            "rewind": lambda: (self.ctx(200_000), self.tool()),
            "transcript gone": self.tp.unlink,
        }
        for name, act in rows.items():
            with self.subTest(name):
                self.restart()
                self.ctx(325_000)
                with self.waiting() as p:
                    act()
                    self.assertEqual(p.wait(5), 2)

    def test_a_later_attempt_replaces_the_one_waiting(self):
        self.ctx(325_000)
        with self.waiting() as first:
            self.worked(328_000)
            self.worked(331_000)
            with self.waiting() as second:
                self.assertEqual(first.wait(5), 2)
                self.dumped()
                self.assertEqual(second.wait(10), 0)

    def test_waiting_never_blocks_every_request(self):
        for why in ("timeout", "stuck"):
            with self.subTest(why):
                self.restart()
                self.ctx(325_000)
                self.result()
                with self.waiting(seconds=2) as p:
                    if why == "stuck":
                        os.utime(self.tp, (time.time() - 600,) * 2)
                    self.assertEqual(p.wait(10), 2)
                self.assertEqual(self.last_log("PreCompact")["why"], why)
                self.assertNotIn("attempt", self.state())
                with self.waiting() as p:  # at once again: a full compaction, in a window smaller than believed
                    self.assertEqual(p.wait(5), 2)
                self.assertNotIn("waited", self.last_log("PreCompact"))
                self.worked(328_000)
                self.worked(331_000)
                with self.waiting() as p:  # after growth, a precompute; but after "stuck" this cycle waits no more
                    self.assertEqual(self.still_waiting(p), why == "timeout")

    def test_waiting_respects_a_window_smaller_than_the_configured_one(self):
        self.write_settings({"autoCompactWindow": 783000})  # but started with --autocompact 300k, say
        self.ctx(235_000)  # compaction at 267K
        with self.waiting() as p:
            self.assertTrue(self.still_waiting(p))
            self.ctx(255_000)
            self.assertEqual(p.wait(5), 2)

    def test_the_bound_for_a_smaller_window_holds_as_the_context_grows(self):
        self.ctx(300_000)  # believed 400K, where a precompute starts at 323K: really 373K, compacting at 340K
        with self.waiting() as p:
            self.assertTrue(self.still_waiting(p))
            self.assertTrue(self.still_waiting(p))
            self.ctx(335_000)  # a size at which a precompute could start in the believed window
            self.assertEqual(p.wait(5), 2)

    def test_an_assumed_window_is_bounded_by_the_first_attempt_also_when_fresh(self):
        self.write_settings({})
        self.ctx(320_000)
        self.dumped()
        self.assertEqual(self.precompact(), 0)  # ... and then the precompute fails, say
        self.worked(340_000)
        self.worked(367_000)
        with self.waiting() as p:
            self.assertEqual(p.wait(5), 2)
        self.assertNotIn("waited", self.last_log("PreCompact"))

    def test_waiting_has_the_whole_room_of_a_window_known_rightly(self):
        self.ctx(290_000)  # the transcript lags: the result that set off the precompute, at 323K, is not in it yet
        with self.waiting() as p:
            self.result(chars=160_000)
            self.assertTrue(self.still_waiting(p))
            self.ctx(350_000)  # the bound for a wrong window would be 318K
            self.assertTrue(self.still_waiting(p))
            self.ctx(358_000)
            self.assertEqual(p.wait(5), 2)

    def test_a_refused_wait_is_followed_by_the_full_compaction(self):
        self.ctx(325_000)
        with self.waiting() as p:
            self.worked(330_000)
            self.worked(345_000)
            self.ctx(358_000)
            self.assertEqual(p.wait(5), 2)
        self.ctx(356_000)  # right after it, whatever the estimate says
        with self.waiting() as p:
            self.assertEqual(p.wait(5), 2)
        self.assertNotIn("waited", self.last_log("PreCompact"))

    def test_a_resumed_session_has_no_hook_waiting(self):
        self.ctx(325_000)
        with self.waiting():
            pass  # Claude Code quits, and the hook with it
        self.run_hook("SessionStart", source="resume")
        self.assertNotIn("attempt", self.state())

    def test_waiting_ends_before_the_forced_point(self):
        self.ctx(325_000)
        with self.waiting(COMPACT_GATE_FORCE_AT="340k") as p:
            self.assertTrue(self.still_waiting(p))
            self.ctx(341_000)
            self.assertEqual(p.wait(5), 2)

    def test_early_request_leaves_the_first_word_to_the_precompute(self):
        wait = {"COMPACT_GATE_WAIT": "1500"}
        self.ctx(330_000)  # past 317K, and past 323K, where a precompute should start any moment
        self.assertIsNone(self.tool(env_extra=wait)[1])
        self.ctx(334_000)  # none came
        self.assertIn("mf:dump", self.ctx_of(self.tool(env_extra=wait)[1]))

    def test_the_hand_back_survives_the_end_of_the_wait(self):
        self.write_settings({"autoCompactWindow": 783000})
        self.ctx(650_000)
        with self.waiting() as p:
            self.tool(prompt_id="turn-1")
            self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"}, prompt_id="turn-1")
            self.signal()
            self.assertEqual(p.wait(10), 0)
        note = "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"
        self.run_hook("UserPromptSubmit", prompt=note, prompt_id="turn-1")
        self.assertIn("Carry on", self.stop("Dump done.", prompt_id="turn-1")["reason"])

    def test_no_user_reminder_while_a_precompute_waits(self):
        self.ctx(325_000)
        with self.waiting() as p:
            outs = [self.tool()[1] for _ in range(8)]  # requests 1, 2 and 3: ignored, or not taken up yet
            outs.append(self.stop("Done.", active=True))
            self.assertEqual(sum("mf:dump" in self.ctx_of(o) for o in outs if o and "hookSpecificOutput" in o), 3)
            self.assertFalse([o for o in outs if o and "systemMessage" in o])  # there is room: nothing for the user yet
            self.ctx(358_000)
            self.assertEqual(p.wait(5), 2)
        outs = [self.tool()[1] for _ in range(3)]  # the full compaction is held now
        self.assertTrue(any(SEQ in str(o.get("systemMessage")) for o in outs if o))

    def test_a_wait_that_died_does_not_silence_the_reminder(self):
        self.ctx(325_000)
        with self.waiting():
            self.tool()
        self.assertIn("attempt", self.state())  # killed without an answer
        self.ctx(368_000)
        self.assertEqual(self.precompact(), 2)  # the full compaction, held
        outs = [self.tool()[1] for _ in range(6)]
        self.assertTrue(any(SEQ in str(o.get("systemMessage")) for o in outs if o))

    def test_waiting_asks_for_a_top_up_when_an_earlier_dump_went_stale(self):
        self.ctx(310_000)
        self.dumped()
        self.worked(325_000)
        with self.waiting():
            self.assertIn("short top-up", self.ctx_of(self.tool()[1]))

    def test_signal_ends_the_dump_mid_turn_and_hands_back(self):
        self.ctx(370_000)
        self.precompact()
        self.tool()
        self.dump_call()
        self.assertIn("Carry on with what was in progress", self.ctx_of(self.signal()[0]))
        self.assertEqual(self.precompact(), 0)  # the very next request compacts, mid-turn

    def test_no_block_while_something_will_wake_the_session(self):
        task = {"id": "b1", "type": "shell", "status": "running"}
        rows = {
            "a running job": ({"background_tasks": [task]}, False),
            "a scheduled wake-up": ({"session_crons": [{"id": "c1"}]}, False),
            "a finished job": ({"background_tasks": [{**task, "status": "completed"}]}, True),
        }
        for name, (extra, blocked) in rows.items():
            with self.subTest(name):
                self.restart()
                self.ctx(320_000)
                self.tool()
                self.dumped()
                self.assertEqual(self.stop("Waiting for the runs.", **extra) is not None, blocked)

    def test_work_after_the_dump_asks_for_a_top_up(self):
        self.ctx(320_000)
        self.tool()  # the early request
        self.dumped()
        self.worked(330_000)  # the next prompt and its reply: a summary written now would cover both
        self.assertEqual(self.precompact(), 2)
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))
        self.dumped()
        self.assertEqual(self.precompact(), 0)
        self.assertEqual(self.state().get("last_trigger"), "auto")

    def test_what_may_follow_the_dump_and_still_be_fresh(self):
        prompt = lambda: self.run_hook("UserPromptSubmit", prompt="go on")  # also a peer's report
        call = lambda: self.run_hook("PreToolUse", tool_name="Read", tool_input={"file_path": "/x"})
        reply = lambda: self.stop("Nothing is left to do.", active=True)
        ends = {
            "signal": self.dumped,
            "final marker": lambda: (self.dump_call(), self.stop(MARKER)),
            "typed": lambda: (self.run_hook("UserPromptSubmit", prompt="/mf:dump"), self.stop("Memory updated.")),
        }
        rows = {  # what came after the dump's end -> the attempt's exit code
            "nothing": ((), 0),
            "a prompt, not yet answered": ((prompt,), 0),  # it follows the last reply: kept word for word
            "one closing reply": ((reply,), 0),  # it is the last reply: kept
            "one closing reply, then a prompt": ((reply, prompt), 0),
            "a tool call": ((call,), 2),  # its result would be summarised
            "a prompt and its answer": ((prompt, reply), 2),  # the prompt would be
            "two replies": ((reply, reply), 2),  # the first would be
            "two prompts": ((prompt, prompt), 2),  # an interrupted answer may lie between them
            "a closing reply, a prompt and its answer": ((reply, prompt, reply), 2),
        }
        for end, finish in ends.items():
            for name, (after, rc) in rows.items():
                with self.subTest(end=end, after=name):
                    self.restart()
                    self.ctx(320_000)
                    finish()
                    for step in after:
                        step()
                    self.assertEqual(self.precompact(), rc)

    def test_another_prompt_in_a_typed_dumps_turn_leaves_its_end_unknown(self):
        self.ctx(320_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.run_hook("UserPromptSubmit", prompt="also fix the bug")  # queued mid-turn, or typed after Esc
        self.tool("Edit")
        self.stop("Memory updated, and the bug is fixed.")
        self.assertEqual(self.precompact(), 2)

    def test_a_notification_in_a_typed_dumps_turn_leaves_its_end_unknown(self):
        self.ctx(320_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.run_hook("UserPromptSubmit", prompt="<task-notification>\n<task-id>b1</task-id>\n</task-notification>")
        self.stop("Memory updated. The background job found three more cases.")
        self.assertEqual(self.precompact(), 2)

    def test_a_typed_dump_with_more_in_the_prompt_leaves_its_end_unknown(self):
        self.ctx(320_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump then fix the bug")
        self.tool("Edit")
        self.stop("Memory updated, and the bug is fixed.")
        self.assertEqual(self.precompact(), 2)

    def test_calls_in_the_same_reply_as_the_signal_are_kept_with_it(self):
        signal = {"tool_name": "Bash", "tool_input": {"command": f'echo "{MARKER}"'}, "tool_use_id": "toolu_s"}
        read = {"tool_name": "Read", "tool_input": {"file_path": "/x"}, "tool_use_id": "toolu_r"}
        pre, post = "PreToolUse", "PostToolUse"
        together = [(pre, signal), (pre, read), (post, signal), (post, read)]
        in_turn = [(pre, signal), (post, signal), (pre, read), (post, read)]
        queued = ("UserPromptSubmit", {"prompt": "also do this"})
        answer = ("Stop", {"last_assistant_message": "The file says so."})
        rows = {
            "together": (together, "one", 0),
            "one after the other": (in_turn, "one", 0),
            "a prompt queued meanwhile": ([*together[:3], queued, together[3]], "one", 0),
            "a reply after them": ([*together, answer], "one", 2),  # the summary would cover what Read returned
            "a reply of its own": (in_turn, "two", 2),
            "not in the transcript yet": (together, None, 2),
        }
        for name, (events, replies, rc) in rows.items():
            with self.subTest(name):
                self.restart()
                self.ctx(370_000)
                self.dump_call()
                for event, inp in events:
                    self.run_hook(event, **inp)
                for call in ("toolu_s", "toolu_r") if replies else ():
                    self.add({
                        "type": "assistant",
                        "uuid": str(uuid.uuid4()),
                        "message": {
                            "id": "m1" if replies == "one" else call,
                            "model": OPUS,
                            "content": [{"type": "tool_use", "id": call, "name": "x"}],
                        },
                    })
                    self.user([{"type": "tool_result", "tool_use_id": call, "content": "ok"}])
                self.assertEqual(self.precompact(), rc)
                if rc == 0:  # a reply that fires no hook, such as one cut by Esc, comes between after all
                    self.text("The file says", msg_id="m2")
                    self.assertEqual(self.precompact(), 2)

    def test_calls_made_with_an_earlier_signal_do_not_count_for_this_one(self):
        self.ctx(370_000)
        self.dumped()
        self.worked(371_000)
        self.dump_call()
        signal = {"tool_name": "Bash", "tool_input": {"command": f'echo "{MARKER}"'}, "tool_use_id": "toolu_s"}
        read = {"tool_name": "Read", "tool_input": {"file_path": "/x"}, "tool_use_id": "toolu_r"}
        for event, inp in (
            ("PreToolUse", signal),
            ("PostToolUse", signal),
            ("PreToolUse", read),
            ("PostToolUse", read),
        ):
            self.run_hook(event, **inp)
        calls = [{"type": "tool_use", "id": i, "name": "x"} for i in ("toolu_s", "toolu_r")]
        message = {"id": "m1", "model": OPUS, "content": calls}
        self.add({"type": "assistant", "uuid": str(uuid.uuid4()), "message": message})
        self.assertEqual(self.precompact(), 0)

    def test_an_unreported_dump_end_is_not_logged_as_one(self):
        self.ctx(320_000)
        self.dump_call()
        self.stop("Memory saved, and the bug is fixed.")  # the fix may have come after the dump
        self.ctx(945_000)
        self.assertEqual(self.precompact(), 0)  # forced
        self.run_hook("SessionStart", source="compact")
        self.boundary({"trigger": "auto", "preTokens": 1})
        self.pre("Skill", skill="mf:spinup")
        lines = (self.home / ".claude" / "compact-gate" / "log").read_text().splitlines()
        self.assertIn("no-dump", [r.get("gap") for r in map(json.loads, lines)])

    def test_signal_command_forms(self):
        rows = {
            f"echo {MARKER}": 0,
            f"python3 save.py && echo '{MARKER}'": 0,  # after the last memory write, in the same call
            f'grep "{MARKER}" log': 2,
            f'echo "{MARKER}" && rm notes.md': 2,  # more work after it
            f"echo 'not yet: {MARKER}'": 2,
        }
        for command, rc in rows.items():
            with self.subTest(command):
                self.restart()
                self.ctx(320_000)
                self.dump_call()
                self.signal(command)
                self.assertEqual(self.precompact(), rc)

    def test_only_a_bash_call_is_a_signal(self):
        self.ctx(320_000)
        self.dump_call()
        self.run_hook("PostToolUse", tool_name="Monitor", tool_input={"command": f'echo "{MARKER}"'})
        self.assertEqual(self.precompact(), 2)

    def test_a_signal_without_a_dump_is_answered_at_once_and_does_not_count(self):
        self.ctx(330_000)
        self.dumped()
        self.worked(370_000)
        self.precompact()  # stale: asks for a top-up
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))
        out = self.signal()[0]  # "nothing new": the command alone, without the skill
        self.assertIn('skill "mf:dump"', self.ctx_of(out))
        self.assertEqual(self.precompact(), 2)

    def test_a_signal_without_a_dump_changes_nothing_else(self):
        self.ctx(330_000)
        self.assertIn("mf:dump", self.stop("Done.")["reason"])  # asked as the turn was ending: it may end after it
        self.signal()
        self.dump_call()
        self.assertIsNone(self.signal()[0])
        self.restart()
        self.ctx(370_000)
        self.precompact()
        self.tool()
        self.assertNotIn("systemMessage", self.signal()[0])  # the request again, not yet the user's reminder

    def test_a_notification_is_not_an_ignored_request(self):
        self.ctx(370_000)
        self.precompact()
        self.assertIn("mf:dump", self.ctx_of(self.tool()[1]))
        note = "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"
        self.assertIsNone(self.run_hook("UserPromptSubmit", prompt=note)[1])  # no repeat, no user's reminder
        self.assertIn("mf:dump", self.ctx_of(self.run_hook("UserPromptSubmit", prompt="go on")[1]))

    def test_a_request_at_a_turn_end_during_a_hold_is_not_taken_for_a_mid_turn_one(self):
        for first_call in (self.signal, self.tool):  # the command without a dump, or a look around first
            with self.subTest(first_call.__name__):
                self.restart()
                self.ctx(370_000)
                self.precompact()
                self.assertIn("mf:dump", self.stop("Done.")["reason"])
                out = first_call()
                self.assertNotIn("systemMessage", (out[0] if first_call == self.signal else out[1]) or {})
                self.dump_call()
                self.assertIsNone(self.signal()[0])

    def test_a_notification_after_esc_does_not_restart_the_work(self):
        note = "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"
        # After Esc (which fires no Stop) the notification starts a turn of its own, with its own prompt_id.
        for signalled, turn in ((False, "turn-2"), (True, "turn-2"), (False, "turn-1"), (True, "turn-1")):
            with self.subTest(signalled=signalled, turn=turn):
                self.restart()
                self.ctx(330_000)
                self.tool(prompt_id="turn-1")  # asked mid-turn
                self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": "mf:dump"}, prompt_id="turn-1")
                if signalled:
                    self.signal()
                self.run_hook("UserPromptSubmit", prompt=note, prompt_id=turn)
                blocked = self.stop("The job has finished.", prompt_id=turn)
                self.assertEqual(blocked is not None, turn == "turn-1")

    def test_a_prompt_the_user_did_not_write_keeps_the_hand_back(self):
        automatic = (
            "<task-notification>\n<task-id>b1</task-id>\n</task-notification>",
            '<agent-message from="a1">\nDone.\n</agent-message>',
            '<cross-session-message from="a1">\nDone.\n</cross-session-message>',
            'Another Claude session sent a message:\n<agent-message from="a1">\nDone.\n</agent-message>',
        )
        for prompt in automatic:
            for late in (False, True):
                with self.subTest(prompt[:25], late=late):
                    self.restart()
                    self.ctx(330_000)
                    self.tool()  # asked mid-turn
                    self.dump_call()
                    if not late:
                        self.run_hook("UserPromptSubmit", prompt=prompt)
                    self.assertIn("Dump recorded", self.ctx_of(self.signal()[0]))
                    if late:
                        self.run_hook("UserPromptSubmit", prompt=prompt)
                    self.assertIn("Carry on", self.stop("Dump done.")["reason"])

    def test_full_compaction_found_by_its_retries_when_the_window_is_smaller(self):
        self.ctx(240_000)  # the hook believes 400K (compaction at 367K); Claude Code compacts far earlier
        self.precompact()
        self.dumped()
        self.worked(245_000)
        self.precompact()  # stale: the one top-up
        self.dumped()
        self.worked(250_000)
        self.assertEqual(self.precompact(), 2)  # stale again, far below 367K: taken for a precompute
        self.assertIsNone(self.tool()[1])
        self.result()
        self.ctx(252_000, msg_id="r9")  # one reply (two entries) later Claude Code tries again:
        self.text("Reading the next file.", msg_id="r9")  # a compaction retried on every request
        self.assertEqual(self.precompact(), 2)
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))

    def test_a_dump_asked_mid_turn_does_not_end_the_turn(self):
        def after_a_tool_call():
            self.ctx(320_000)
            self.tool()  # the request arrives in the middle of a task

        def with_a_prompt():
            self.ctx(320_000)
            self.run_hook("UserPromptSubmit", prompt="and the figures?")  # the request rides on the prompt

        rows = (  # how the request arrived, whether the dump wrote its marker → the attempt's exit code
            ("after a tool call, marked", after_a_tool_call, True, 0),
            ("after a tool call, unmarked", after_a_tool_call, False, 2),  # no known end: never fresh
            ("with a prompt, marked", with_a_prompt, True, 0),
        )
        for name, asked, marked, rc in rows:
            with self.subTest(name):
                self.restart()
                asked()
                self.dump_call()
                out = self.stop(MARKER if marked else "Memory updated.")
                self.assertEqual(out["decision"], "block")  # the turn goes on
                self.assertIn("Carry on with what was in progress", out["reason"])
                self.assertNotIn(MARKER, out["reason"])  # never a late marker: it would vouch for later work
                self.assertIsNone(self.stop("Nothing is left to do.", active=True))  # never twice in a row
                self.assertEqual(self.precompact(), rc)

    def test_a_late_marker_does_not_make_an_unmarked_dump_fresh(self):
        self.ctx(320_000)
        self.tool()
        self.dump_call()
        self.tool()  # no signal, and the task goes on in the same turn
        self.stop("Memory updated, and the figures are done.")  # carry on
        self.stop(MARKER, active=True)  # written after the task work: it cannot vouch for it
        self.assertEqual(self.precompact(), 2)

    def test_resume_survives_a_compaction_attempt_after_the_dump(self):
        self.ctx(320_000)
        self.tool()
        self.dumped()
        self.assertEqual(self.precompact(), 0)  # the precompute starts; the turn then ends without a tool call
        self.assertIn("Carry on with what was in progress", self.run_hook("Stop", stop_hook_active=False)[1]["reason"])

    def test_no_resume_when_the_dump_was_not_asked_mid_turn(self):
        def at_a_turn_end():
            self.ctx(330_000)
            self.run_hook("Stop", stop_hook_active=False)  # the request comes as the turn ends
            self.dumped()

        def typed_after_a_request():
            self.ctx(320_000)
            self.tool()  # a request reached Claude mid-task ...
            self.run_hook("UserPromptSubmit", prompt="/mf:dump")  # ... and the user typed the dump
            self.text(MARKER)

        def on_its_own():
            self.ctx(200_000)  # nothing asked for: Claude dumps at a checkpoint of its own
            self.dumped()

        def typed_over_an_asked_dump():
            self.ctx(320_000)
            self.tool()
            self.dump_call()  # the asked-for dump starts; the user presses Esc and types it instead
            self.run_hook("UserPromptSubmit", prompt="/mf:dump")
            self.text(MARKER)

        def interrupted():
            self.ctx(320_000)
            self.tool()
            self.dump_call()  # the asked-for dump starts, then the user presses Esc and asks something
            self.run_hook("UserPromptSubmit", prompt="what's 2+2?")
            self.text("4")

        rows = (
            ("asked at a turn end", at_a_turn_end),
            ("typed after a request", typed_after_a_request),
            ("typed over an asked-for dump", typed_over_an_asked_dump),
            ("on its own", on_its_own),
            ("interrupted by a new prompt", interrupted),
        )
        for name, setup in rows:
            with self.subTest(name):
                self.restart()
                setup()
                self.assertIsNone(self.run_hook("Stop", stop_hook_active=False)[1])

    def test_no_second_block_in_a_turn_the_gate_already_continued(self):
        self.ctx(330_000)
        self.run_hook("Stop", stop_hook_active=False)  # the request comes as the turn ends: it goes on
        for _ in range(8):
            self.tool()  # in the continued turn the request comes again, after a tool call
        self.dumped()
        self.assertIsNone(self.run_hook("Stop", stop_hook_active=True)[1])

    def test_work_after_the_marker_needs_no_resume(self):
        self.ctx(320_000)
        self.tool()
        self.dumped()
        self.tool()  # Claude carried on by itself
        self.assertIsNone(self.run_hook("Stop", stop_hook_active=False)[1])

    def test_the_marker_not_the_turn_end_marks_the_dump_end(self):
        self.ctx(320_000)
        self.dumped()
        self.ctx(330_000)
        self.tool()  # the dump's turn goes on with other work
        self.stop("The figures are done.")
        self.assertEqual(self.precompact(), 2)

    def test_one_top_up_then_the_full_compaction_gets_the_dump(self):
        self.ctx(305_000)
        self.assertEqual(self.precompact(), 2)  # the first precompute attempt asks for the dump
        self.dumped()
        self.worked(312_000)
        self.assertEqual(self.precompact(), 2)  # stale: one top-up
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))
        self.dumped()
        self.worked(330_000)
        self.assertEqual(self.precompact(), 2)  # stale again, 37K below the 367K compaction point
        self.assertIsNone(self.tool()[1])  # no third request for a precompute
        self.user()
        self.ctx(345_000)
        self.result()
        self.ctx(360_000)  # two replies on, but within 10K of 367K: the full compaction by its size
        self.assertEqual(self.precompact(), 2)
        self.assertIn("short top-up", self.ctx_of(self.tool()[1]))
        self.dumped()
        self.assertEqual(self.precompact(), 0)

    def test_without_room_to_hold_every_stale_attempt_asks_for_a_top_up(self):
        self.write_settings({})  # assumed 1M window: the full compaction (~967K) lies past the 940K force point
        fable = "claude-fable-5-2"
        self.ctx(790_000, model=fable)
        self.precompact()
        for tokens in (800_000, 810_000):
            self.dumped()
            self.worked(tokens, model=fable)
            self.assertEqual(self.precompact(), 2)
            self.assertIn("short top-up", self.ctx_of(self.tool()[1]))

    def test_a_later_hold_keeps_the_dumped_label_for_the_swap(self):
        self.ctx(320_000)
        self.dumped()
        self.assertEqual(self.precompact(), 0)  # the precompute starts right after the dump
        self.worked(340_000)
        self.assertEqual(self.precompact(), 2)  # a later attempt before the swap: stale, held
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])  # the precomputed summary goes in
        self.assertNotIn("WITHOUT", out)
        self.assertIn("kept word for word", out)  # memory is older than the messages after the summary
        self.assertIsNotNone(self.pre("Read"))  # spinup enforced

    def boundary(self, meta):
        self.add({
            "type": "system",
            "subtype": "compact_boundary",
            "uuid": str(uuid.uuid4()),
            "timestamp": iso(time.time()),
            "compactMetadata": meta,
        })

    def test_gap_logged_once_the_compaction_record_is_written(self):
        rows = (  # name, how the dump ended, work after it, how the record names the kept part
            ("cut at the signal's reply", "signal", False, "segment"),
            ("cut at the final reply", "marker", False, "segment"),
            ("cut two replies later", "signal", True, "segment"),
            ("a record with only the kept message list", "signal", True, "list"),
        )
        for name, how, later, kept_as in rows:
            with self.subTest(name):
                self.restart()
                self.boundary({"trigger": "auto", "preTokens": 1, "preservedSegment": {"headUuid": "old"}})
                self.ctx(320_000)
                if how == "signal":
                    head = self.dumped()
                else:
                    self.dump_call()
                    self.stop(MARKER)
                    self.user("Stop hook feedback: carry on")
                    head = self.text("Nothing is left to do.")
                self.assertEqual(self.precompact(), 0)
                if later:
                    self.worked(330_000)
                    self.user()
                    head = self.ctx(340_000)
                self.user()
                self.run_hook("SessionStart", source="compact")  # the record is not in the transcript yet:
                self.pre("Skill", skill="mf:spinup")  # only the previous compaction's is
                meta = {"trigger": "auto", "preTokens": 371_000, "precomputed": True}
                if kept_as == "segment":
                    meta["preservedSegment"] = {"headUuid": head}
                else:
                    meta["preservedMessages"] = {"allUuids": [head, str(uuid.uuid4())]}
                self.boundary(meta)
                self.tool()
                rec = self.last_log("PostToolUse")
                self.assertEqual((rec["action"], rec["pre_tokens"]), ("gap", 371_000))
                self.assertEqual(rec["gap_entries"], 3 if later else 0)  # a prompt, a reply, a prompt

    def test_unreadable_compaction_record_still_reorients(self):
        self.auto_compacted_without_session_start()
        self.boundary("not an object")
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])
        self.assertIn('skill "mf:spinup"', out)
        self.assertIsNone(self.pre("Skill", skill="mf:spinup"))
        self.assertEqual(self.last_log("PreToolUse")["action"], "spinup-invoked")

    def test_gap_is_given_up_when_no_new_record_comes(self):
        self.boundary({"trigger": "auto", "preTokens": 1})  # an earlier compaction's: never to be reported
        self.auto_compacted_without_session_start()
        self.run_hook("SessionStart", source="compact")
        for _ in range(9):
            self.pre("Skill", skill="mf:spinup")
        self.assertIsNone(self.last_log("PreToolUse").get("gap"))
        self.pre("Skill", skill="mf:spinup")
        self.assertEqual(self.last_log("PreToolUse").get("gap"), "no-record")

    def test_gap_after_a_compaction_the_gate_did_not_see_coming(self):
        self.boundary({"trigger": "auto", "preTokens": 1})
        self.ctx(320_000)
        self.run_hook("SessionStart", source="compact")  # no PreCompact before it
        self.pre("Read")  # its record is not written yet
        self.boundary({"trigger": "auto", "preTokens": 2})
        self.pre("Skill", skill="mf:spinup")
        lines = (self.home / ".claude" / "compact-gate" / "log").read_text().splitlines()
        self.assertEqual([r["pre_tokens"] for r in map(json.loads, lines) if r.get("action") == "gap"], [2])

    def test_a_transcript_line_that_is_no_entry_is_skipped(self):
        self.ctx(320_000)
        with self.tp.open("a", encoding="utf-8") as f:
            f.write("[]\n")
        self.assertIn("mf:spinup", self.ctx_of(self.run_hook("SessionStart", source="compact")[1]))
        self.assertEqual(self.precompact(), 2)

    def test_gap_after_a_manual_compaction_describes_that_one(self):
        self.boundary({"trigger": "auto", "preTokens": 1})
        self.ctx(320_000)
        self.run_hook("PreCompact", trigger="manual")
        self.run_hook("SessionStart", source="compact")
        self.pre("Read")  # its record is not written yet
        self.boundary({"trigger": "manual", "preTokens": 2})
        self.pre("Read")
        self.assertEqual(self.last_log("PreToolUse")["pre_tokens"], 2)

    def test_gap_when_the_record_is_written_before_the_session_start(self):
        for trigger, size in (("auto", 2), ("manual", 3)):  # both cases write to one log
            with self.subTest(trigger):
                self.restart()
                self.boundary({"trigger": "auto", "preTokens": 1})
                self.ctx(320_000)
                self.dumped()
                self.run_hook("PreCompact", trigger=trigger)
                self.boundary({"trigger": trigger, "preTokens": size})
                self.run_hook("SessionStart", source="compact")
                self.pre("Skill", skill="mf:spinup")
                lines = (self.home / ".claude" / "compact-gate" / "log").read_text().splitlines()
                gaps = [r.get("pre_tokens") for r in map(json.loads, lines) if r.get("action") == "gap"]
                self.assertEqual(gaps[-1:], [size])

    def test_only_an_asked_for_dump_is_handed_back(self):
        self.ctx(200_000)
        self.dump_call()  # Claude's own dump
        self.assertIsNone(self.signal()[0])

    def test_a_reply_that_is_not_valid_text_does_not_break_the_gate(self):
        self.ctx(320_000)
        self.dump_call()
        self.assertEqual(self.run_hook("Stop", last_assistant_message=f"\ud83d\n{MARKER}")[1], None)
        self.assertEqual(self.precompact(), 0)

    def auto_compacted_without_session_start(self):
        self.ctx(370_000)
        self.dumped()
        self.assertEqual(self.precompact(), 0)

    def test_internal_error_reported_once(self):
        gate_home = self.home / "gh"
        gate_home.mkdir()
        (gate_home / "state").write_text("not a dir")  # makes the session lock fail
        env = {"COMPACT_GATE_HOME": str(gate_home)}
        self.ctx(330_000)
        rc, out, _ = self.tool(env_extra=env)
        self.assertEqual(rc, 0)
        self.assertIn("internal error", out["systemMessage"])
        self.assertEqual(self.tool(env_extra=env)[:2], (0, None))  # only once per session
        self.assertEqual(self.precompact(env_extra=env), 0)  # fails open

    def test_version_canary_once_per_new_version(self):
        self.add({"type": "user", "version": "2.1.400", "timestamp": iso(time.time()), "message": {"content": "hi"}})
        self.ctx(100_000)
        out = self.tool()[1]
        self.assertIn("2.1.400", out["systemMessage"])
        self.assertIsNone(self.tool()[1])  # told once
        self.add({"type": "user", "version": "2.1.334", "timestamp": iso(time.time()), "message": {"content": "hi"}})
        self.assertIsNone(self.tool()[1])  # the validated version: nothing to say

    def pre(self, name="Read", **inp):
        return self.run_hook("PreToolUse", tool_name=name, tool_input=inp or {"file_path": "/x"})[1]

    def auto_compacted(self):
        self.ctx(370_000)
        self.dumped()
        self.assertEqual(self.precompact(), 0)
        self.run_hook("SessionStart", source="compact")

    def test_spinup_enforced_after_auto_compaction(self):
        self.auto_compacted()
        out = self.pre("Read")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn('skill "mf:spinup"', out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIsNone(self.pre("Skill", skill="mf:spinup"))  # the spinup call itself goes through
        self.assertIsNone(self.pre("Read"))  # and the enforcement ends

    def test_spinup_enforcement_gives_up_after_two_denials(self):
        self.auto_compacted()
        self.assertIsNotNone(self.pre("Read"))
        self.assertIsNotNone(self.pre("Bash"))
        self.assertIsNone(self.pre("Read"))  # never locks Claude out

    def test_no_spinup_enforcement_after_manual_compaction(self):
        self.ctx(370_000)
        self.run_hook("PreCompact", trigger="manual")
        self.run_hook("SessionStart", source="compact")
        self.assertIsNone(self.pre("Read"))

    def test_typed_spinup_clears_enforcement(self):
        self.auto_compacted()
        self.run_hook("UserPromptSubmit", prompt="/mf:spinup")
        self.assertIsNone(self.pre("Read"))

    def test_other_skill_does_not_satisfy_spinup(self):
        self.auto_compacted()
        self.assertIsNotNone(self.pre("Skill", skill="mf:dump"))

    def test_subagent_tool_calls_not_refused(self):
        self.auto_compacted()
        out = self.run_hook("PreToolUse", tool_name="Read", tool_input={"file_path": "/x"}, agent_id="a1")[1]
        self.assertIsNone(out)

    # --- manual /compact after a fresh dump (the on-demand path) ---
    def test_typed_dump_then_manual_compact_runs_spinup(self):
        self.ctx(200_000)  # well below the nudge point: a checkpoint on demand
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.tool()
        self.run_hook("Stop", stop_hook_active=False)  # the dump's turn ends: finished
        self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0)
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])
        self.assertIn("compacted with /compact", out)
        self.assertIn('skill "mf:spinup"', out)
        self.assertNotIn("WITHOUT", out)
        self.assertIsNotNone(self.pre("Read"))  # enforced as after an automatic compaction
        self.assertIsNone(self.pre("Skill", skill="mf:spinup"))
        self.assertIsNone(self.pre("Read"))

    def test_manual_compact_after_stale_dump_runs_no_spinup(self):
        self.ctx(100_000)
        self.dumped()
        self.tool()  # the dump finishes at ~100K
        self.ctx(300_000)  # +200K: past the 120K a dump covers with a 400K window
        self.tool()
        self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0)
        self.assertIsNone(self.run_hook("SessionStart", source="compact")[1])
        self.assertIsNone(self.pre("Read"))

    # --- plugin packaging ---
    def register_standalone(self):
        standalone = 'f="$HOME/.claude/hooks/compact-gate.py"; exec /usr/bin/python3 -I "$f"'
        self.write_settings({
            "autoCompactWindow": 400000,
            "hooks": {"PreCompact": [{"hooks": [{"type": "command", "command": standalone}]}]},
        })

    def test_standalone_registration_takes_precedence(self):
        self.register_standalone()
        (self.home / ".claude" / "hooks").mkdir()
        (self.home / ".claude" / "hooks" / "compact-gate.py").write_text("# standalone copy\n")
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 0)  # the plugin copy steps aside
        self.assertEqual(self.state(), {})

    def test_registration_of_a_deleted_standalone_is_ignored(self):
        self.register_standalone()  # registered, but the file is gone: it would exit 0 and gate nothing
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    def test_malformed_window_env_counts_as_unset(self):
        self.ctx(330_000)  # past the 317K request point of the 400K window in settings
        self.assertIsNotNone(self.tool(env_extra={"COMPACT_GATE_WINDOW": "bogus"})[1])

    def test_lock_file_is_touched_on_use(self):
        self.ctx(100_000)
        self.tool()
        lock = self.home / ".claude" / "compact-gate" / "state" / f"{self.sid}.lock"
        old = time.time() - 30 * 86_400
        os.utime(lock, (old, old))
        self.tool()
        self.assertGreater(lock.stat().st_mtime, time.time() - 3_600)  # not prunable while in use

    def age_activity(self, seconds):
        f = self.home / ".claude" / "compact-gate" / "state" / f"{self.sid}.json"
        st = json.loads(f.read_text())
        st["active_at"] -= seconds
        f.write_text(json.dumps(st))

    def test_idle_compaction_held_silently(self):
        self.ctx(250_000)  # far below the 317K request point: Claude Code's idle compaction, not a due one
        self.tool()
        self.age_activity(3_600)
        self.assertEqual(self.precompact(), 2)  # skipped
        self.assertNotIn("armed_at", self.state())  # no dump cycle
        self.assertIsNone(self.run_hook("UserPromptSubmit", prompt="back")[1])  # no nudge on return

    def test_prompt_after_a_break_refreshes_activity(self):
        self.ctx(250_000)
        self.tool()
        self.age_activity(3_600)  # an hour away
        self.run_hook("UserPromptSubmit", prompt="back")  # the prompt is activity
        self.ctx(370_000)  # and it pushes past the 367K compaction point
        self.assertEqual(self.precompact(), 2)
        self.assertIn("armed_at", self.state())  # a due compaction, not an idle one

    def test_turn_end_refreshes_activity(self):
        self.ctx(250_000)
        self.tool()
        self.age_activity(3_600)
        self.run_hook("Stop", stop_hook_active=False)
        self.assertEqual(self.precompact(), 2)
        self.assertIn("armed_at", self.state())

    def test_idle_gap_boundary_is_ten_minutes(self):
        self.ctx(250_000)
        self.tool()
        self.age_activity(570)  # 9.5 min: still a due compaction
        self.assertEqual(self.precompact(), 2)
        self.assertIn("armed_at", self.state())
        self.run_hook("SessionStart", source="clear")
        self.tool()
        self.age_activity(630)  # 10.5 min: idle
        self.assertEqual(self.precompact(), 2)
        self.assertNotIn("armed_at", self.state())

    def test_auto_compaction_right_after_activity_still_arms(self):
        self.ctx(250_000)
        self.tool()  # fresh activity: a hold here is a real (if early) compaction
        self.assertEqual(self.precompact(), 2)
        self.assertIn("armed_at", self.state())

    def test_idle_compaction_allowed_when_a_dump_covers_it(self):
        self.ctx(250_000)
        self.dumped()
        self.age_activity(3_600)
        self.assertEqual(self.precompact(), 0)

    def test_held_auto_compaction_clears_a_stale_manual_label(self):
        self.ctx(200_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.run_hook("Stop", stop_hook_active=False)
        self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0)  # then the /compact fails
        self.ctx(360_000)  # past the 120K the dump covers
        self.tool()
        self.assertEqual(self.precompact(), 2)
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])  # compacted despite the hold
        self.assertIn("WITHOUT", out)
        self.assertNotIn("compacted with /compact", out)

    def test_dated_legacy_model_has_a_200k_limit(self):
        self.write_settings({})
        self.ctx(165_000, model="claude-opus-4-20250514")  # force: min(200K - 38K, 940K) = 162K
        self.assertEqual(self.precompact(), 0)

    def test_zero_dump_buffer_is_honoured(self):
        self.ctx(340_000)  # past 317K, short of the 367K compaction point
        self.assertIsNone(self.tool(env_extra={"COMPACT_GATE_DUMP_BUFFER": "0"})[1])
        self.assertIsNotNone(self.tool()[1])  # the default 50K buffer asks here

    def test_other_hooks_in_settings_do_not_disable_the_plugin_copy(self):
        self.write_settings({
            "autoCompactWindow": 400000,
            "hooks": {
                "PostToolUse": [{"matcher": "Write|Edit", "hooks": [{"type": "command", "command": "ruff format"}]}]
            },
        })
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 2)

    # --- exemptions ---
    def test_manual_never_held_and_no_reorient(self):
        self.ctx(370_000)
        self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0)
        self.assertIsNone(self.run_hook("SessionStart", source="compact")[1])

    def test_clear_resets(self):
        self.ctx(330_000)
        self.tool()
        self.assertIsNone(self.run_hook("SessionStart", source="clear")[1])
        self.assertEqual(self.state(), {})

    def test_resume_keeps_a_fresh_dump_for_the_next_compact(self):
        self.ctx(200_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.run_hook("Stop", stop_hook_active=False)  # dumped, then the user quits
        self.assertIsNone(self.run_hook("SessionStart", source="resume")[1])  # claude --resume
        self.assertIn("dump_done_ctx", self.state())
        self.assertEqual(self.run_hook("PreCompact", trigger="manual")[0], 0)
        out = self.ctx_of(self.run_hook("SessionStart", source="compact")[1])
        self.assertIn("compacted with /compact", out)

    def test_resume_counts_as_activity(self):
        self.ctx(250_000)
        self.tool()
        self.age_activity(7_200)  # quit two hours ago
        self.run_hook("SessionStart", source="resume")
        self.assertEqual(self.precompact(), 2)  # Claude Code's precompute on resume: a due compaction
        self.assertIn("armed_at", self.state())

    def test_resume_after_a_long_absence_keeps_state(self):
        self.ctx(200_000)
        self.run_hook("UserPromptSubmit", prompt="/mf:dump")
        self.run_hook("Stop", stop_hook_active=False)
        f = self.home / ".claude" / "compact-gate" / "state" / f"{self.sid}.json"
        old = time.time() - 15 * 86_400
        os.utime(f, (old, old))  # older than the 14-day prune
        self.run_hook("SessionStart", source="resume")
        self.assertIn("dump_done_ctx", self.state())

    def test_resume_keeps_a_pending_spinup(self):
        self.auto_compacted()
        self.run_hook("SessionStart", source="resume")  # quit before spinup, then resumed
        self.assertIsNotNone(self.pre("Read"))

    def test_subagent_teammate_and_headless_left_alone(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(agent_id="a1"), 0)
        self.assertEqual(self.precompact(teammate=True), 0)
        self.assertEqual(self.precompact(env_extra={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}), 0)
        self.assertIsNone(
            self.run_hook("Stop", stop_hook_active=False, env_extra={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})[1]
        )
        self.assertEqual(self.precompact(), 2)  # the interactive lead session is held

    def test_headless_ancestor_left_alone(self):
        fake = self.home / "bin" / "claude"
        fake.parent.mkdir()
        fake.symlink_to(sys.executable)
        wrap = "import subprocess,sys; sys.exit(subprocess.run(sys.argv[1:4]).returncode)"
        inp = json.dumps({
            "session_id": self.sid,
            "transcript_path": str(self.tp),
            "cwd": str(self.cwd),
            "hook_event_name": "PreCompact",
            "trigger": "auto",
        })
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_CODE_ENTRYPOINT": "cli"}
        for k in SCRUB:
            env.pop(k, None)
        self.ctx(370_000)
        p = subprocess.run(
            [str(fake), "-c", wrap, HOOK_PYTHON, "-I", str(SCRIPT), "-p"],
            input=inp,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
        self.assertEqual(p.returncode, 0, p.stderr)  # a claude -p ancestor: exempt
        self.assertEqual(self.precompact(), 2)
        env["COMPACT_GATE_ENTRYPOINTS"] = "cli,sdk-cli"  # explicit opt-in: headless runs are gated
        p = subprocess.run(
            [str(fake), "-c", wrap, HOOK_PYTHON, "-I", str(SCRIPT), "-p"],
            input=inp,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_legacy_global_auto_compact_off(self):
        self.write_settings({"autoCompactWindow": 400000})
        (self.home / ".claude.json").write_text(json.dumps({"autoCompactEnabled": False}))
        self.ctx(370_000)
        self.assertEqual(self.precompact(), 0)

    def test_auto_compact_off_means_no_gate(self):
        self.ctx(370_000)
        self.assertEqual(self.precompact(env_extra={"DISABLE_AUTO_COMPACT": "1"}), 0)
        self.write_settings({"autoCompactWindow": 400000, "autoCompactEnabled": False})
        self.assertEqual(self.precompact(), 0)
        self.assertIsNone(self.tool()[1])

    def test_fail_open_on_garbage(self):
        self.assertEqual(self.run_hook("PreCompact", raw="not json")[:2], (0, None))

    def test_missing_transcript_allows_and_is_quiet(self):
        self.tp.unlink()
        self.assertEqual(self.run_hook("PreCompact", trigger="auto")[:2], (0, None))  # unknown size: allow
        self.assertEqual(self.run_hook("UserPromptSubmit", prompt="hi")[:2], (0, None))
        log = self.home / ".claude" / "compact-gate" / "log"
        self.assertFalse(log.exists() and '"error"' in log.read_text())

    # --- thresholds and transcript reading ---
    def test_per_model_window_beats_top_level_and_dated_key_matches(self):
        for key in (OPUS, "claude-opus-5-5-20261001"):
            self.write_settings({"autoCompactWindow": 400000, "modelSettings": {key: {"autoCompactWindow": 900000}}})
            self.run_hook("SessionStart", source="clear")
            self.ctx(370_000)  # below the 817K nudge point of a 900K window
            self.assertIsNone(self.tool()[1], key)
            self.ctx(820_000)
            self.assertIsNotNone(self.tool()[1], key)

    def test_claude_code_window_env_var_respected(self):
        self.ctx(170_000)
        self.assertIsNotNone(self.tool(env_extra={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "250000"})[1])

    def test_project_settings_window_via_project_dir(self):
        proj = self.cwd / ".claude"
        proj.mkdir()
        (proj / "settings.json").write_text(json.dumps({"modelSettings": {OPUS: {"autoCompactWindow": 900000}}}))
        self.ctx(330_000)
        self.assertIsNotNone(self.tool()[1])  # without the project dir: 400K window
        self.run_hook("SessionStart", source="clear")
        self.assertIsNone(self.tool(env_extra={"CLAUDE_PROJECT_DIR": str(self.cwd)})[1])

    def test_requested_1m_model_gets_1m_limit(self):
        self.write_settings({})
        self.ctx(175_000, model="claude-sonnet-4-5", requested="claude-sonnet-4-5[1m]")
        self.assertEqual(self.precompact(), 2)  # 1M: held, not forced as a 200K model would be

    def test_compact_boundary_hides_stale_usage(self):
        self.ctx(330_000)
        self.add({"type": "system", "subtype": "compact_boundary", "timestamp": iso(time.time())})
        self.assertEqual(self.tool()[:2], (0, None))
        self.assertNotIn("armed_at", self.state())

    def test_no_rearm_right_after_compaction(self):
        self.run_hook("SessionStart", source="compact")
        self.ctx(330_000)  # first reading after compaction, already past 317K
        self.assertIsNone(self.tool()[1])
        self.ctx(349_000)  # +19K: below floor + 20K
        self.assertIsNone(self.tool()[1])
        self.ctx(351_000)  # +21K: re-arms
        self.assertIsNotNone(self.tool()[1])

    def test_fresh_session_has_no_floor(self):
        self.ctx(318_000)
        self.assertIsNotNone(self.tool()[1])

    def test_large_tail_entry_still_finds_usage(self):
        self.ctx(330_000)
        self.add({"type": "user", "timestamp": iso(time.time()), "message": {"content": "y" * 3_000_000}})
        self.assertIsNotNone(self.tool()[1])


class PluginHooks(unittest.TestCase):
    """hooks/hooks.json: what it registers, and that its command runs the gate only when opted in."""

    def command(self) -> str:
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
        cmds = {h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]}
        self.assertEqual(len(cmds), 1)
        return cmds.pop()

    def test_registers_every_event_the_gate_handles(self):
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(
            set(hooks),
            {"PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "PreCompact", "SessionStart", "StopFailure"},
        )
        self.assertEqual(hooks["SessionStart"][0]["matcher"], "compact|clear|resume")
        self.assertEqual(hooks["StopFailure"][0]["matcher"], "invalid_request")
        entries = [h for groups in hooks.values() for g in groups for h in g["hooks"]]
        # Under PowerShell (Windows without Git Bash) a shell-form PreToolUse hook that exits
        # neither 0 nor 2 blocks the tool call, unless onFailure is "continue" (Claude Code 2.1.334).
        self.assertTrue(all(h.get("onFailure") == "continue" and "args" not in h for h in entries))
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/compact-gate.py", self.command())
        # On a timeout Claude Code goes on with the compaction: the gate must have answered well before.
        wait = int(re.search(r"^WAIT_S = ([\d_]+)", SCRIPT.read_text(encoding="utf-8"), re.MULTILINE).group(1))
        self.assertGreaterEqual(hooks["PreCompact"][0]["hooks"][0]["timeout"], wait + 120)

    @unittest.skipUnless(PY3_OK, "the command runs python3 from PATH, which must be 3.10+")
    def test_command_runs_the_gate(self):
        cmd = self.command()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            (home / ".claude" / "settings.json").write_text(json.dumps({"autoCompactWindow": 400000}))
            tp = home / "t.jsonl"
            tp.write_text(
                json.dumps({
                    "type": "assistant",
                    "timestamp": iso(time.time()),
                    "message": {
                        "model": OPUS,
                        "content": [{"type": "thinking", "thinking": "x"}],
                        "usage": {"input_tokens": 370_000, "output_tokens": 0},
                    },
                })
                + "\n"
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "CLAUDE_CODE_ENTRYPOINT": "cli",
                "CLAUDE_PLUGIN_ROOT": str(PLUGIN),
            }

            def run(trigger: str, root: Path = PLUGIN) -> int:
                payload = {
                    "session_id": "s",
                    "transcript_path": str(tp),
                    "cwd": tmp,
                    "hook_event_name": "PreCompact",
                    "trigger": trigger,
                }
                return subprocess.run(
                    ["sh", "-c", cmd],
                    input=json.dumps(payload),
                    capture_output=True,
                    text=True,
                    env={**env, "CLAUDE_PLUGIN_ROOT": str(root)},
                    timeout=30,
                    check=False,
                ).returncode

            self.assertEqual(run("auto"), 2)  # installed is opted in: held, no dump yet
            self.assertEqual(run("manual"), 0)
            # a missing script exits 0: python3 would exit 2 on it, which blocks
            self.assertEqual(run("auto", root=home / "no-plugin"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)

import assert from "node:assert/strict";
import { test } from "node:test";
import { limitsText, readEvent, readWindows, timeLeft } from "../lib/plan-limits.ts";

test("the windows read as in ccbar", () => {
  const p = "anthropic-ratelimit-unified";
  const windows = readWindows({ [`${p}-5h-utilization`]: "0.09", [`${p}-5h-reset`]: "15660", [`${p}-7d-utilization`]: "0.27", [`${p}-7d-reset`]: "183600", [`${p}-status`]: "allowed" });
  assert.equal(limitsText(windows, 0), "Claude: Session 9% (4h 21m) · Weekly 27% (2d 3h)");
});

test("missing or unreadable headers give no window, not a zero", () => {
  assert.deepEqual(readWindows({}), []);
  assert.deepEqual(readWindows({ "anthropic-ratelimit-unified-5h-utilization": "" }), []);
  assert.equal(limitsText([{ plan: "Claude", label: "Session", used: 1.02 }], 0), "Claude: Session 102%");
});

test("a window that has reset shows no time", () => {
  assert.equal(timeLeft(100, 200), "");
  assert.equal(timeLeft(160, 100), "1m");
});

test("a ChatGPT plan reads the same but for its name, from its event and from headers", () => {
  const event = { type: "codex.rate_limits", plan_type: "plus", rate_limits: { primary: { used_percent: 9, window_minutes: 300, reset_at: 15660 }, secondary: { used_percent: 27, window_minutes: 10080, reset_at: 183600 } } };
  assert.equal(limitsText(readEvent(event), 0), "ChatGPT: Session 9% (4h 21m) · Weekly 27% (2d 3h)");
  const p = "x-codex";
  const headers = { [`${p}-primary-used-percent`]: "9", [`${p}-primary-window-minutes`]: "300", [`${p}-primary-reset-at`]: "15660", [`${p}-secondary-used-percent`]: "27", [`${p}-secondary-window-minutes`]: "10080", [`${p}-secondary-reset-at`]: "183600" };
  assert.equal(limitsText(readWindows(headers), 0), "ChatGPT: Session 9% (4h 21m) · Weekly 27% (2d 3h)");
});

test("other events, missing windows and other lengths", () => {
  for (const other of [undefined, null, "x", {}, { type: "response.created" }, { type: "codex.rate_limits" }, { type: "codex.rate_limits", rate_limits: { primary: null, secondary: { used_percent: null, window_minutes: 300 } } }]) assert.deepEqual(readEvent(other), []);
  const only = (minutes: number) => limitsText(readEvent({ type: "codex.rate_limits", rate_limits: { primary: { used_percent: 0, window_minutes: minutes } } }), 0);
  assert.deepEqual([only(180), only(43_200)], ["ChatGPT: 3h 0%", "ChatGPT: 30d 0%"]);
});

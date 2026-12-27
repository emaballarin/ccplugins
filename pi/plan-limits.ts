/**
 * Shows how much of the plan is used in Pi's footer, which has everything else ccbar shows. The figures come with each
 * reply: of a Claude plan through pi-claude-bridge, of a ChatGPT plan in headers or in an event of their own. Choosing
 * another model clears them until its first reply.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { limitsText, readEvent, readWindows, type Window } from "./lib/plan-limits.ts";

export default function (pi: ExtensionAPI) {
  const show = (windows: Window[], ctx: ExtensionContext) => {
    if (windows.length > 0) ctx.ui.setStatus("plan-limits", limitsText(windows, Date.now() / 1000));
  };
  pi.on("after_provider_response", (event, ctx) => show(readWindows(event.headers), ctx));
  pi.on("provider_stream_event", (event, ctx) => show(readEvent(event.data), ctx));
  pi.on("model_select", (_event, ctx) => ctx.ui.setStatus("plan-limits", undefined));
}

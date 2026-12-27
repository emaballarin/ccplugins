/**
 * Lets a Claude plan serve as the reviewer of risky actions. pi-permission-classifier forces one tool call, and
 * pi-claude-bridge answers direct calls in plain text only: the `claude-reviewer` provider translates between them.
 * A reply that is not exactly the requested object stays text, which the classifier takes as "ask the person".
 *
 * It thinks at the level that `modelThinkingLevels` in Pi's settings.json gives `claude-reviewer/<model>`; without one, at
 * Claude Code's default.
 */
import { type AssistantMessage, type Context, createAssistantMessageEventStream, getCurrentSystemPrompt, getCurrentTools, type JsonObject, type Model } from "@earendil-works/pi-ai";
import { complete, getModels, registerApiProvider } from "@earendil-works/pi-ai/compat";
import { type ExtensionAPI, getAgentDir } from "@earendil-works/pi-coding-agent";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { answerFormat, readArguments } from "./lib/forced-tool.ts";

const API = "claude-reviewer";
const BRIDGE = "claude-bridge";

/** The level set for a reviewing model, read at each call, so that a change counts at once. */
function levelOf(id: string): string | undefined {
  try {
    const { modelThinkingLevels } = JSON.parse(readFileSync(join(getAgentDir(), "settings.json"), "utf8")) as { modelThinkingLevels?: Record<string, string> };
    return modelThinkingLevels?.[`${API}/${id}`];
  } catch {
    return undefined; // a reviewer at its default level is better than none
  }
}

function stream(model: Model<any>, context: Context, options?: { signal?: AbortSignal }) {
  const events = createAssistantMessageEventStream();
  const ask = async (): Promise<AssistantMessage> => {
    const tools = context.tools ?? getCurrentTools(context.messages);
    const tool = tools[0];
    if (!tool || tools.length !== 1) throw new Error(`${API} answers one forced tool call, not ${tools.length}`);
    const system = context.systemPrompt ?? getCurrentSystemPrompt(context.messages) ?? "";
    const level = levelOf(model.id);
    // The bridge turns thinking off for a model that can think and is given no level.
    const reply = await complete(
      { ...model, provider: BRIDGE, api: BRIDGE, compat: undefined, reasoning: level !== undefined },
      { systemPrompt: `${system}\n\n${answerFormat(tool)}`, messages: context.messages.filter((m) => m.role === "user") },
      { signal: options?.signal, apiKey: "not-used", ...(level && level !== "off" ? { reasoning: level } : {}) } as never,
    );
    const own = { ...reply, provider: model.provider, api: model.api };
    if (reply.stopReason !== "stop") return own;
    const args = readArguments(reply.content.map((c) => (c.type === "text" ? c.text : "")).join(""), tool);
    return args ? { ...own, stopReason: "toolUse", content: [{ type: "toolCall", id: `review_${Date.now()}`, name: tool.name, arguments: args as JsonObject }] } : own;
  };
  void ask()
    .catch((e: unknown): AssistantMessage => {
      const usage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
      return { role: "assistant", content: [], api: model.api, provider: model.provider, model: model.id, usage, stopReason: options?.signal?.aborted ? "aborted" : "error", errorMessage: e instanceof Error ? e.message : String(e), timestamp: Date.now() };
    })
    .then((message) => {
      if (message.stopReason === "error" || message.stopReason === "aborted") events.push({ type: "error", reason: message.stopReason, error: message });
      else {
        events.push({ type: "start", partial: { ...message, content: [] } });
        events.push({ type: "done", reason: message.stopReason === "toolUse" ? "toolUse" : "stop", message });
      }
      events.end(message);
    });
  return events;
}

export default function (pi: ExtensionAPI) {
  const models = getModels("anthropic")
    .filter((m) => /^claude-(haiku|sonnet)-\d+-\d+$/.test(m.id))
    .map((m) => ({ id: m.id, name: `${m.name} (action reviewer only)`, reasoning: false, input: ["text" as const], cost: m.cost, contextWindow: m.contextWindow, maxTokens: 4096 }));
  pi.registerProvider(API, { name: "Claude, action reviewer only", baseUrl: "claude-reviewer://local", apiKey: "not-used", api: API as never, models, streamSimple: stream as never });
  registerApiProvider({ api: API, stream, streamSimple: stream } as never);
}

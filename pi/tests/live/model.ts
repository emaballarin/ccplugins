/** For live.test.ts: a model that calls the tools listed in STEPS, one per reply, and stand-ins for tools that do nothing. */
import { type AssistantMessage, createAssistantMessageEventStream, type ToolCall } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

interface Step {
  tool: string;
  args: ToolCall["arguments"];
}
export default function (pi: ExtensionAPI) {
  const steps = JSON.parse(process.env.STEPS ?? "[]") as Step[];
  let next = 0;
  const usage = { input: 1, output: 1, cacheRead: 0, cacheWrite: 0, totalTokens: 2, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
  const model = { id: "m", name: "m", reasoning: false, input: ["text" as const], cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 200_000, maxTokens: 4096 };
  pi.registerProvider("scripted", {
    name: "scripted",
    baseUrl: "x://y",
    apiKey: "none",
    api: "scripted-api",
    models: [model],
    streamSimple: (m) => {
      const step = steps[next++];
      const stream = createAssistantMessageEventStream();
      const content: AssistantMessage["content"] = step ? [{ type: "toolCall", id: `call_${next}`, name: step.tool, arguments: step.args }] : [{ type: "text", text: "done" }];
      const message = { role: "assistant" as const, content, api: m.api, provider: m.provider, model: m.id, usage, stopReason: step ? ("toolUse" as const) : ("stop" as const), timestamp: Date.now() };
      queueMicrotask(() => {
        stream.push({ type: "start", partial: { ...message, content: [] } });
        stream.push({ type: "done", reason: message.stopReason, message });
        stream.end(message);
      });
      return stream;
    },
  });
  for (const name of ["bash", "bg_run"]) {
    pi.registerTool({
      name,
      label: name,
      description: name,
      parameters: Type.Object({ command: Type.String(), name: Type.Optional(Type.String()), cwd: Type.Optional(Type.String()) }),
      execute: async (_id, { command }) => ({ content: [{ type: "text", text: `WOULD RUN: ${command}` }], details: {} }),
    });
  }
  for (const name of ["fetch_content", "lsp_navigation"]) {
    pi.registerTool({ name, label: name, description: name, parameters: Type.Unsafe<object>({ type: "object" }), execute: async () => ({ content: [{ type: "text", text: `WOULD USE ${name}` }], details: {} }) });
  }
}

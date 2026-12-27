/** Pure helpers that ask for one forced tool call in plain text, for a model route that takes no tools. */

interface ToolSchema {
  type?: string;
  properties?: Record<string, { type?: string; enum?: readonly unknown[]; description?: string }>;
  required?: readonly string[];
}
export interface PlainTool {
  name: string;
  description?: string;
  parameters: unknown;
}

/** What to append to the system prompt so that the reply is the tool's arguments and nothing else. */
export function answerFormat(tool: PlainTool): string {
  return `Where these instructions or the message mention the ${tool.name} tool, answer in writing instead: reply with one JSON object and nothing else, no prose and no code fence. It holds the arguments of ${tool.name} (${tool.description ?? "no description"}), as this JSON Schema gives them:\n${JSON.stringify(tool.parameters)}`;
}

/** The arguments in `reply`, or undefined unless the whole reply is one object that fits the schema. */
export function readArguments(reply: string, tool: PlainTool): Record<string, unknown> | undefined {
  const text = reply.trim().replace(/^```(?:json)?\s*\n([\s\S]*?)\n?```$/, "$1");
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return undefined;
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) return undefined;
  const args = value as Record<string, unknown>;
  const { properties = {}, required = [] } = tool.parameters as ToolSchema;
  if (required.some((key) => !(key in args))) return undefined;
  for (const [key, v] of Object.entries(args)) {
    const spec = properties[key];
    if (!spec || (spec.type === "string" && typeof v !== "string") || (spec.enum && !spec.enum.includes(v))) return undefined;
  }
  return args;
}

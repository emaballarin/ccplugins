/**
 * Keeps other tools within what the permission gate can judge. It sees a tool's name and its path, not the rest. List
 * this package before @gotgenes/pi-permission-system.
 *
 * - `grep` and `find` without a path search the current folder. The path is filled in, so that the rules see it.
 * - pi-lens can rename files and apply edits through a language server: only its reading operations and previews pass.
 * - pi-web-access can open files on this machine: only web addresses pass.
 * - pi-lens uses the language servers already installed and downloads nothing.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const LSP_READS = new Set(
  "definition typeDefinition declaration references hover signatureHelp documentSymbol findSymbol workspaceSymbol implementation prepareCallHierarchy incomingCalls outgoingCalls workspaceDiagnostics capabilities".split(" "),
);
const LSP_PREVIEWS = new Set(["rename", "rename_file", "codeAction"]);

/** Why a call goes beyond what the gate can judge, or undefined. */
export function beyond(tool: string, input: Record<string, unknown>): string | undefined {
  if (tool === "lsp_navigation") {
    const operation = String(input.operation);
    if (LSP_READS.has(operation) || (LSP_PREVIEWS.has(operation) && input.apply === false)) return undefined;
    return `\`${operation}\` can change files without a permission check. Preview it with "apply": false, then make the change with edit, write or the shell.`;
  }
  if (tool === "fetch_content") {
    const addresses = [input.url, input.urls].flat().filter((a) => a !== undefined && a !== null);
    if (addresses.every((a) => typeof a === "string" && /^\s*https?:\/\/[^\s]+\s*$/i.test(a))) return undefined;
    return "This tool is allowed for full web addresses only (https://…). Open files on this machine with read.";
  }
  return undefined;
}

export default function (pi: ExtensionAPI) {
  process.env.PI_LENS_DISABLE_LSP_INSTALL ??= "1";
  process.env.PI_LENS_DISABLE_TOOL_INSTALL ??= "1";
  pi.on("tool_call", (event) => {
    const input = event.input as Record<string, unknown>;
    if ((event.toolName === "grep" || event.toolName === "find") && !input.path) input.path = ".";
    const reason = beyond(event.toolName, input);
    return reason ? { block: true, reason } : undefined;
  });
}

#!/usr/bin/env bash
# Type-check the Pi adapters against the installed Pi, then run their tests, some of them in a real Pi with a scripted
# model and a shell that runs nothing. No install, no network, no model call.
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")"
agent=${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}
pi_modules=$agent/install/releases/$(<"$agent/install/current-version")/node_modules
config=$(mktemp --suffix=.json)
trap 'rm -f -- "$config"' EXIT
types=$(dirname -- "$(realpath -- "$pi_modules/@types/node" 2>/dev/null || true)")
cat >"$config" <<JSON
{ "compilerOptions": { "strict": true, "noEmit": true, "module": "nodenext", "target": "es2024", "skipLibCheck": true,
    "allowImportingTsExtensions": true, "erasableSyntaxOnly": true, "noUnusedLocals": true, "types": ["node"],
    "typeRoots": ["${PI_CHECK_TYPES:-$types}"],
    "paths": {
      "@earendil-works/pi-coding-agent": ["$pi_modules/@earendil-works/pi-coding-agent/dist/index.d.ts"],
      "@earendil-works/pi-ai/compat": ["$pi_modules/@earendil-works/pi-ai/dist/compat.d.ts"],
      "@earendil-works/pi-ai": ["$pi_modules/@earendil-works/pi-ai/dist/index.d.ts"],
      "@earendil-works/pi-tui": ["$pi_modules/@earendil-works/pi-tui/dist/index.d.ts"],
      "typebox": ["$pi_modules/typebox/build/index.d.mts"] } },
  "include": ["$PWD/*.ts", "$PWD/lib/*.ts", "$PWD/tests/**/*.ts", "$PWD/sandbox/**/*.ts", "$PWD/../plugins/*/pi/**/*.ts"] }
JSON
tsc -p "$config"
shopt -s nullglob
tests=()
for folder in tests sandbox/tests ../plugins/mindfunnel/pi/tests ../plugins/compactgate/pi/tests; do
  found=("$folder"/*.test.ts)
  ((${#found[@]} > 0)) || { echo "check.sh: no tests in $folder" >&2; exit 1; }
  tests+=("${found[@]}")
done
node --test "${tests[@]}"

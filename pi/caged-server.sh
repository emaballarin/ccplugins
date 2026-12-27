#!/bin/sh
# Start a language server that can look but not touch: caged-server.sh PROGRAM [ARG...]. Linux, with bubblewrap and the
# socket filter of @anthropic-ai/sandbox-runtime.
#
# Language servers run what a project brings along: the python of its virtual environment, TypeScript plugins, or a
# server of its own in node_modules/.bin. No permission check sees that. In here such a program can read the disk and
# answer its editor, and nothing else: no writing, no network, no sockets, no sight of other processes.
set -eu
here=$PWD
path=$PATH
program=$(command -v -- "${1:?which language server?}") || { echo "caged-server.sh: $1 is not installed" >&2; exit 127; }
shift
# From here on, nothing that runs outside may come from the project.
PATH=/usr/local/bin:/usr/bin:/bin
filter=${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/npm/node_modules/@anthropic-ai/sandbox-runtime/vendor/seccomp
case $(uname -m) in x86_64) filter=$filter/x64/apply-seccomp ;; aarch64) filter=$filter/arm64/apply-seccomp ;; esac
filter=$(realpath -m -- "$filter") # its folder may lie in /tmp, by a link
[ -x "$filter" ] || { echo "caged-server.sh: there is no $filter" >&2; exit 127; }
# Pyright takes the packages of the first python on the PATH.
for venv in "${VIRTUAL_ENV:-}" "$here/.venv" "$here/venv"; do
    if [ -n "$venv" ] && [ -x "$venv/bin/python" ]; then
        path=$venv/bin:$path
        break
    fi
done
# A server looks every few seconds whether the editor lives, by the number in its first message, and quits if not. In
# here it cannot see the editor, so the number is taken out, as the protocol allows; --die-with-parent ends it instead.
relay='
import json, os, subprocess, sys, threading
server = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE)
def feed():
    head = b""
    while not head.endswith(b"\r\n\r\n") and (byte := os.read(0, 1)):
        head += byte
    size = next((int(line[15:]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length:") and line[15:].strip().isdigit()), 0)
    body = b""
    while len(body) < size and (part := os.read(0, size - len(body))):
        body += part
    try:
        message = json.loads(body)
        message["params"]["processId"] = None
        body = json.dumps(message).encode()
        head = b"Content-Length: %d\r\n\r\n" % len(body)
    except (ValueError, KeyError, TypeError):
        pass
    try:
        server.stdin.write(head + body)
        server.stdin.flush()
        while part := os.read(0, 65536):
            server.stdin.write(part)
            server.stdin.flush()
        server.stdin.close()
    except BrokenPipeError:
        pass
threading.Thread(target=feed, daemon=True).start()
code = server.wait()
os._exit(code if code >= 0 else 128 - code)
'
set -- --setenv PATH "$path" --chdir "$here" -- "$filter" /usr/bin/python3 -I -S -c "$relay" "$program" "$@"
# What comes first here is mounted last: folders with keys are hidden even in a project that holds them.
for keys in .ssh .secrets .gnupg .aws .kube; do
    [ ! -d "$HOME/$keys" ] || set -- --tmpfs "$HOME/$keys" "$@"
done
# /tmp and /run are left out, but not a project that lies there.
case $here in /tmp/* | /run/*) set -- --ro-bind "$here" "$here" "$@" ;; esac
exec bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /run --tmpfs /tmp --unshare-all --cap-drop ALL --new-session --die-with-parent "$@"

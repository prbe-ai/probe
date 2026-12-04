#!/bin/bash
# The one script every hooks.json entry runs: `dispatch.sh <lane>`.
#
# hooks.json's entries are frozen (Codex trusts each by a hash of the whole
# entry and silently skips a changed one until the researcher re-approves it in
# /hooks), so everything that may change lives behind them: this file,
# dispatch.py, and routes.json (which hooks run, per event and tool). The
# entries carry no tool matcher on purpose: which tools are guarded is
# routes.json's to decide, so a new tool can be guarded in any release.
#
# Fail-open: nothing here exits non-zero (a veto on PreToolUse and
# UserPromptSubmit), not even with dispatch.py missing mid-install. dispatch.py
# runs under `-S` (stdlib only, ~10ms less start-up on every event), on Probe's
# own python when there is one, else python3 (below), and
# decides from the payload's bytes, before parsing it, whether any route can
# apply to this tool call.

HOOKS="${BASH_SOURCE[0]%/*}"
[ "$HOOKS" != "${BASH_SOURCE[0]}" ] || HOOKS="$PWD"
[ -f "$HOOKS/dispatch.py" ] || exit 0
# Keep only the absolute entries of PATH and PYTHONPATH: an empty or relative one names the folder
# this runs in, the session's, which the agent can write (a planted `python3`, or a `json.py` Python
# imports at start-up). Builtins only on Linux and macOS (hooks/session-folder.sh's rule, the tap's).
windows=""
is_windows() {  # real Windows: OSTYPE (which can be inherited) only says when to ask `uname`
    if [ -z "$windows" ]; then
        windows=no
        case "${OSTYPE:-}" in
            msys* | cygwin*) case "$(/usr/bin/uname -s 2>/dev/null)" in MINGW* | MSYS* | CYGWIN*) windows=yes ;; esac ;;
        esac
    fi
    [ "$windows" = yes ]
}
drop_relative_entries() {
    local separator=":" rest entry kept=""
    rest="${!1-}"
    if [ "$1" = PYTHONPATH ] && [ -n "$rest" ] && is_windows; then separator=";"; fi
    [ -z "$rest" ] || rest="$rest$separator"
    while [ -n "$rest" ]; do
        entry="${rest%%"$separator"*}"
        rest="${rest#*"$separator"}"
        case "$entry" in
            /*) kept="${kept:+$kept$separator}$entry" ;;
            [A-Za-z]:[\\/]* | \\\\*) ! is_windows || kept="${kept:+$kept$separator}$entry" ;;
        esac
    done
    if [ -n "$kept" ]; then
        export "$1=$kept"
    elif [ "$1" = PATH ]; then
        export PATH=/usr/bin:/bin  # never empty or unset: bash then searches the current folder
    else
        unset "$1"
    fi
}
drop_relative_entries PATH
drop_relative_entries PYTHONPATH
# The interpreter: Probe's own before the system's, for the hooks that send to api.prbe.ai. Probe's
# (uv's OpenSSL 3.5) agrees a post-quantum key (X25519MLKEM768) there; Apple's python3 (LibreSSL)
# stops at TLS 1.2 and Ubuntu's (OpenSSL 3.0) has no such key. In order: the CLI's interpreter its
# runtime.json names (`_service_paths.runtime_path`: PROBE_SERVICE_ROOT's when that is absolute),
# the uv tool env's (`fallback_python`), then PATH's python3. Found with builtins alone (no python,
# jq or cat starts just to look). A candidate counts only as an absolute path, with no newline, to
# an executable file, and one that will not start (another machine's, on a shared home) falls
# through to the next (`execfail`), as does one that starts but cannot import dispatch.py (below).
# A python that starts never exits 2 (a veto) before that code runs: 2 is its usage error, and `-S -c`
# is valid on all of them. Windows keeps PATH's python3. tests/test_hook_dispatch.py holds these
# places to _service_paths.py's.
pythons=()
add_python() {
    case "$1" in /*) ;; *) return 0 ;; esac
    case "$1" in *$'\n'*) return 0 ;; esac
    if [ -f "$1" ] && [ -x "$1" ]; then pythons+=("$1"); fi
}
if ! is_windows; then
    state=""
    case "${HOME:-}" in /*) state="$HOME/.local/state/probe/service" ;; esac
    case "${PROBE_SERVICE_ROOT:-}" in /*) state="$PROBE_SERVICE_ROOT" ;; esac
    if [ -n "$state" ] && [ -f "$state/runtime.json" ]; then
        runtime=""
        IFS= read -r -n 4096 -d '' runtime 2>/dev/null <"$state/runtime.json" || true  # 1 at EOF
        named='[{,][[:space:]]*"python"[[:space:]]*:[[:space:]]*"([^"\\]*)"'
        if [[ $runtime =~ $named ]]; then add_python "${BASH_REMATCH[1]}"; fi
    fi
    case "${HOME:-}" in /*) add_python "$HOME/.local/share/uv/tools/probe-research/bin/python" ;; esac
fi
if command -v python3 >/dev/null 2>&1; then pythons+=(python3); fi
set +e  # an inherited SHELLOPTS=errexit: a failed exec below must try the next, never end the hook
shopt -s execfail
# Imported, not run as a script, so python caches its bytecode. The hooks
# folder replaces the empty first sys.path entry (the session's working
# directory) `-c` puts there BEFORE anything but the builtin sys is imported:
# a project's own os.py must never run in place of the stdlib's.
# A dispatch.py that will not import on this interpreter (too old for it, a
# broken stdlib) hands the event to the next candidate (PROBE_HOOK_NEXT, the
# code itself in PROBE_HOOK_START); with none left, or unreadable or half-written
# mid-update on all of them, it exits 0: python's own exit for a script it cannot
# open is 2, a veto. Neither variable reaches the routes.
# Every argument goes on: hooks.json passes the lane alone; the Probe service
# adds `--record-keeping` when it runs a queued event's routes (dispatch.py, D36).
PROBE_HOOK_START='
import sys
sys.path[0] = sys.argv[1]
try:
    import dispatch
except BaseException:
    try:
        import os
        rest = [p for p in os.environ.pop("PROBE_HOOK_NEXT", "").split("\n") if p]
    except BaseException:
        rest = []
    while rest:
        python = rest.pop(0)
        try:
            os.environ["PROBE_HOOK_NEXT"] = "\n".join(rest)
            os.execvp(python, [python, "-S", "-c", os.environ["PROBE_HOOK_START"]] + sys.argv[1:])
        except BaseException:
            pass
    sys.exit(0)
import os
os.environ.pop("PROBE_HOOK_NEXT", None)
os.environ.pop("PROBE_HOOK_START", None)
dispatch.run(sys.argv[2:])
'
export PROBE_HOOK_START
for i in "${!pythons[@]}"; do
    printf -v next '%s\n' "${pythons[@]:i+1}"  # a builtin: no subshell per event
    PROBE_HOOK_NEXT="$next" exec "${pythons[i]}" -S -c "$PROBE_HOOK_START" "$HOOKS" "$@"
done
exit 0

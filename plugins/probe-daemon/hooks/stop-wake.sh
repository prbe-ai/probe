#!/bin/bash
# Claude Code's Stop wake for one kind of message ($1: alert, answer or message): claude-reads.json
# runs it once per kind, each with its own chat label, and reads_hook.py waits for that kind only.
# Exits before Python unless that kind can come for this session.
[ "${CLAUDE_CODE_SESSION_ATTENDED:-}" = 1 ] || exit 0
SID="${CLAUDE_CODE_SESSION_ID:-${CODEX_THREAD_ID:-}}"; SID="${SID//[^A-Za-z0-9_-]/}"; [ -n "$SID" ] || exit 0
shopt -s nullglob
R="${XDG_STATE_HOME:-$HOME/.local/state}/probe/reads"
case "${1:-}" in
  # A session the daemon serves: its worker's run alerts.
  alert) [ -f "$R/status/$SID.json" ] || exit 0 ;;
  # An open ask or writer request (taken by the worker or not): its end.
  answer) W=("$R/asks/$SID"/a*.json "$R/asks/$SID"/.taken/a*.json "$R/requests/$SID"/w*.json "$R/requests/$SID"/.taken/w*.json)
          [ ${#W[@]} -gt 0 ] || exit 0 ;;
  # A waiting server message, a session the daemon serves or that reads or records without one (the Probe
  # service polls for it), or an open ask or writer request (a message landing during that wait wakes the
  # idle agent): its inbox messages.
  message) W=("$R/messages/$SID"/00000000000000000000-n*.json)
           A=("$R/asks/$SID"/a*.json "$R/asks/$SID"/.taken/a*.json "$R/requests/$SID"/w*.json "$R/requests/$SID"/.taken/w*.json)
           M=""; [ -f "${R%/reads}/sessions/$SID.state" ] && read -r M 2>/dev/null <"${R%/reads}/sessions/$SID.state"
           [ ${#W[@]} -gt 0 ] || [ ${#A[@]} -gt 0 ] || [ -f "$R/status/$SID.json" ] ||
             [ "$M" = full ] || [ "$M" = read-only ] || exit 0 ;;
  *) exit 0 ;;
esac
export PROBE_READS_GROUP="$1"
ROOT="${PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"; ROOT="${ROOT%/}"
if [ ! -f "$ROOT/hooks/reads_hook.py" ] && [ -n "${PLUGIN_ROOT:-}" ]; then
  ROOT="$(ls -dt "${ROOT%/*}"/[0-9]*.[0-9]*/.codex-plugin/plugin.json 2>/dev/null | head -1)"
  ROOT="${ROOT%/.codex-plugin/plugin.json}"; [ -n "$ROOT" ] && export PLUGIN_ROOT="$ROOT"
fi
[ -f "$ROOT/hooks/reads_hook.py" ] || exit 0
[ -n "${PLUGIN_ROOT:-}" ] && export PROBE_AGENT=codex
# Probe's own python first, as dispatch.sh picks it (its TLS agrees a post-quantum key with
# api.prbe.ai): runtime.json's, the uv tool env's, then PATH's python3 (tests/test_hook_python.py
# holds these places to _service_paths.py's). One that will not start falls through; Windows keeps
# python3. `-S`, as its routes run it: never the CLI's site-packages.
set +e
P=()
add() { case "$1" in /*) [[ $1 != *$'\n'* && -f $1 && -x $1 ]] && P+=("$1") ;; esac; return 0; }
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *) S=""; case "${HOME:-}" in /*) S="$HOME/.local/state/probe/service" ;; esac
     case "${PROBE_SERVICE_ROOT:-}" in /*) S="$PROBE_SERVICE_ROOT" ;; esac
     if [ -n "$S" ] && [ -f "$S/runtime.json" ]; then
       J=""; IFS= read -r -n 4096 -d '' J 2>/dev/null <"$S/runtime.json"
       N='[{,][[:space:]]*"python"[[:space:]]*:[[:space:]]*"([^"\\]*)"'
       if [[ $J =~ $N ]]; then add "${BASH_REMATCH[1]}"; fi
     fi
     case "${HOME:-}" in /*) add "$HOME/.local/share/uv/tools/probe-research/bin/python" ;; esac ;;
esac
# PATH's absolute entries only, as dispatch.sh keeps them: this runs in the session's folder, outside
# the agent's sandbox, and a relative entry would find a python3 the agent planted there.
K=""; IFS=: read -r -a D <<<"${PATH:-}"; for d in "${D[@]}"; do case "$d" in /*) K="${K:+$K:}$d" ;; esac; done
export PATH="${K:-/usr/bin:/bin}"  # never empty: bash then searches the current folder
if PY="$(command -v python3)"; then P+=("$PY"); fi
shopt -s execfail
for PY in "${P[@]}"; do exec "$PY" -S "$ROOT/hooks/reads_hook.py"; done
exit 0

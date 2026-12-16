#!/bin/bash
# UserPromptSubmit: make sure the Probe service still records this session.
#
# Nothing else does. SessionStart asks the service to record it (`tap record`) and
# SessionEnd asks it to finish, so a session whose start the service never took
# (none could start, a restart in between) or whose service died stays unrecorded
# until a genuinely NEW session starts. The heal asks again: session-start.sh, which
# only asks the service (service-only task 15); nothing records here.
#
# THE COMMON PATH MUST BE FREE. This runs on every prompt, alongside two other
# hooks. A recorded session costs one file read and one `kill -0`: no python, no
# subprocess, no network. Only the rare unrecorded case pays for an ask.
# First of all, before any program starts: leave the session's folder, which the agent can write
# (hooks/session-folder.sh). Sets SESSION_DIR and TAP_HOOKS_DIR; this runs in the tap's own folder.
[ -f "${BASH_SOURCE[0]%/*}/session-folder.sh" ] && . "${BASH_SOURCE[0]%/*}/session-folder.sh" \
    && tap_leave_session_folder "${BASH_SOURCE[0]}" || exit 0

# An open session runs the INSTALLED tap's copy of this script when that is
# another one: a tap fix reaches it at its next event (hooks/installed-tap.sh).
# Then, before stdin is read. That copy starts here too, so it is told the session's folder.
if [ -f "$TAP_HOOKS_DIR/installed-tap.sh" ] && . "$TAP_HOOKS_DIR/installed-tap.sh"; then
    export TAP_SESSION_DIR="$SESSION_DIR"
    tap_run_installed "${BASH_SOURCE[0]}" "$@"
    unset TAP_SESSION_DIR
    tap_yields_to_shim "${BASH_SOURCE[0]}" && exit 0
fi

set -uo pipefail

SOURCE="${PROBE_TAP_SOURCE:-claude_code}"
ROOT="${PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
case "$SOURCE" in
    claude_code | codex | pi) ;;
    # Any other hook-plugin harness (Kimi Code) runs this from its own copy of
    # the plugin, and sets neither variable.
    *) [ -n "$ROOT" ] || ROOT="$(cd "$TAP_HOOKS_DIR/.." && pwd)" ;;
esac
ROOT="${ROOT%/}"
[ -x "$ROOT/hooks/session-start.sh" ] || exit 0

HOOK_INPUT=$(cat 2>/dev/null || true)
# Its values, and its session id without the harness's own prefix, from its
# registry row (tap/hook_env.py): ONE python start, the same cost as the parse
# below.
REGISTRY_ENV=""
case "$SOURCE" in
    claude_code | codex | pi) ;;
    *)
        REGISTRY_ENV=$(printf '%s' "$HOOK_INPUT" | PROBE_TAP_SOURCE="$SOURCE" PYTHONPATH="$ROOT" \
            python3 -m tap hook-env --source "$SOURCE" --payload 2>/dev/null || echo "")
        ;;
esac
if [ -n "$REGISTRY_ENV" ]; then
    eval "$REGISTRY_ENV"
    SID="$TAP_SESSION_ID"
    HOOK_INPUT="$TAP_HOOK_INPUT"
else
    # No python start on the common path (it was ~19 ms of this hook's ~25):
    # the payload's one "session_id", when it names exactly one and that is
    # a plain id (JSON escaping keeps a prompt's own text from spelling one).
    # Anything else is parsed, as before, and so is a payload past 256 KB
    # (a pasted log), where python's parse is as quick. Only a regex and a
    # whole-string match, both linear: never `${x#*pat}`, which is quadratic
    # in where the match is (12 s at 120 KB).
    SID=""
    if [ "${#HOOK_INPUT}" -le 262144 ] && [[ "$HOOK_INPUT" =~ \"session_id\"[[:space:]]*:[[:space:]]*\"([A-Za-z0-9._-]{1,128})\" ]]; then
        SID="${BASH_REMATCH[1]}"
        case "$HOOK_INPUT" in *\"session_id\"*\"session_id\"*) SID="" ;; esac
    fi
    [ -n "$SID" ] || SID=$(printf '%s' "$HOOK_INPUT" | python3 -c \
        'import json,sys; v=json.load(sys.stdin).get("session_id"); print(v if isinstance(v,str) else "")' \
        2>/dev/null || echo "")
    SID="${SID%$'\r'}"
fi
[ -n "$SID" ] || exit 0
# One file name, whichever parse gave it: every watcher file and marker path
# below is built from it, and the heal may remove the marker it names.
case "$SID" in */* | . | ..) exit 0 ;; esac

# Codex only (the branch below): say so when Probe's own hooks are not running
# in this session (hooks/probe-hooks-trust.sh). Printed only where this hook
# would otherwise exit silently; the cold path below prints session-start.sh's
# JSON instead, and the next prompt carries the message.
PROBE_HOOKS_CHECK=""
quiet_exit() {
    [ -z "$PROBE_HOOKS_CHECK" ] || probe_hooks_nudge "$SID" "$ROOT" || true
    exit 0
}

if [ -n "$REGISTRY_ENV" ]; then
    PREFIX="$TAP_WATCHER_PREFIX"
elif [ "$SOURCE" = "codex" ]; then
    PREFIX="prbe-codex-tap"
    if [ -f "$ROOT/hooks/probe-hooks-trust.sh" ]; then
        # shellcheck source=probe-hooks-trust.sh
        . "$ROOT/hooks/probe-hooks-trust.sh" && PROBE_HOOKS_CHECK=1
    fi
else
    PREFIX="probe-research-tap"
fi

# A watcher file of this user's: a regular file, not a link, owned by us. /tmp
# is shared: another user's file could name any process, and a link to a tty or
# a FIFO would block the read. OWN_PID: the pid in one, when it is a number
# above 1 (`kill -0 0` asks this hook's own process group, which is always
# there, so a file saying 0 read as a live daemon on every prompt, forever),
# else empty. Set, not printed: called without `$(...)`, and read with bash's
# own `read` (a regular file, so it cannot block), it starts no process, as
# the `cat` it replaced did.
OWN_PID=""
own_pid() {
    local pid=""
    OWN_PID=""
    { [ -f "$1" ] && [ ! -L "$1" ] && [ -O "$1" ] && [ -s "$1" ]; } || return 0
    IFS= read -r -n 32 pid <"$1" 2>/dev/null || true
    pid="${pid%$'\r'}"
    case "$pid" in '' | *[!0-9]*) return 0 ;; esac
    [ "$pid" -gt 1 ] 2>/dev/null || return 0
    OWN_PID="$pid"
}

# The watcher folder (`tap/config.py` `_watcher_dir`): PROBE_TAP_WATCHER_DIR when
# it names an absolute folder, else /tmp.
WATCHER_DIR=/tmp
case "${PROBE_TAP_WATCHER_DIR:-}" in /*) WATCHER_DIR="$PROBE_TAP_WATCHER_DIR" ;; esac
# No `.pid` look here any more (E6): nothing current writes a watcher's pid file, and an old
# one naming any live pid read as "recorded" for good. Only the `.hosted` marker below counts.
PID=""
# A new agent process carries on this session: a resume. Antigravity fires no
# session start for one (`agy --conversation <id>`: its first prompt's
# PreInvocation is the first event), so this hook is all that records it again.
# The session's last recording ended with the process before (its `.hosted`
# marker goes then, or soon after), and the ten-minute bound below would hold
# the heal back for a resume within ten minutes of the last one: the chat ran
# unrecorded, with no daemon, until a later heal. NEW_OWNER: the agent the
# Probe service verified for this event (PROBE_SERVICE_OWNER_PID) is not the
# one the session's `.owner` record names (`tap owner`, which the heal below
# rewrites, so the next prompt takes the fast path again), and that one is
# gone. Two live processes on one session (two terminals) are not a resume:
# neither takes the session from the other. Pid only: a reused pid falls back
# to the ten-minute bound. Read with bash's own `read`, a regex and `kill -0`:
# no process. No record, or no verified agent: unknown, and the hook goes on
# as before.
VERIFIED=""
case "${PROBE_SERVICE_OWNER_PID:-}" in '' | *[!0-9]*) ;; *) VERIFIED="$PROBE_SERVICE_OWNER_PID" ;; esac
OWNF="${WATCHER_DIR}/${PREFIX}-watcher-${SID}.owner"
# OWNER_REC: the pid the `.owner` record names, else empty.
OWNER_REC=""
read_owner() {
    local line=""
    OWNER_REC=""
    { [ -f "$OWNF" ] && [ ! -L "$OWNF" ] && [ -O "$OWNF" ] && [ -s "$OWNF" ]; } || return 0
    IFS= read -r -n 512 line <"$OWNF" 2>/dev/null || true
    [[ "$line" =~ \"pid\"[[:space:]]*:[[:space:]]*([0-9]+) ]] && OWNER_REC="${BASH_REMATCH[1]}"
    return 0
}
NEW_OWNER=""
if [ -n "$VERIFIED" ]; then
    read_owner
    if [ -n "$OWNER_REC" ] && [ "$OWNER_REC" != "$VERIFIED" ] && ! kill -0 "$OWNER_REC" 2>/dev/null; then
        NEW_OWNER=1
    fi
fi
# The Probe service records it (plan A2): its pid, in the marker `tap record`
# wrote. A service that restarted resumes the session under a new pid; the cold
# path below (at most every ten minutes) asks it again and rewrites the marker.
# Only a marker of this user's naming a real pid (`own_pid`): pid 1 is init,
# never the service. Not for a new agent process (NEW_OWNER): the marker may
# still name the service while it finishes the old process's recording.
# The marker is the service's own (E5): written when it takes the session, removed when no
# recording of it runs there any more, whatever ended it. So a marker naming a live pid is
# "recorded", and no marker (or a dead pid) is "not recorded": the heal below runs.
HOSTF="${WATCHER_DIR}/${PREFIX}-watcher-${SID}.hosted"
HOSTED_LIVE=""
own_pid "$HOSTF"
PID="$OWN_PID"
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    [ -z "$NEW_OWNER" ] && quiet_exit
    HOSTED_LIVE=1
fi

# --- cold path only, from here down ---
#
# The state dir must be the SAME path `tap/config.py::plugin_dir()` computes,
# because the marker below is `heal_marker()`'s file and the ten-minute bound
# is one rule shared with `probe`'s ensure_capture. Two spellings would be two
# independent windows, each blind to the other and neither reporting an error.
# tests/test_ensure_daemon_hook.py pins this against `cfg.heal_marker()`.
case "$SOURCE" in
    codex)
        STATE="${PRBE_CODEX_TAP_PLUGIN_DIR:-}"
        if [ -z "$STATE" ]; then
            STATE="$HOME/.codex/state/probe-research-tap"
            # plugin_dir()'s one-way legacy fallback: a standalone tap's durable
            # state keeps its path, clean installs get the unified name.
            if [ -e "$HOME/.codex/state/prbe-codex-tap-plugin" ] && [ ! -e "$STATE" ]; then
                STATE="$HOME/.codex/state/prbe-codex-tap-plugin"
            fi
        fi
        ;;
    pi)
        STATE="${PROBE_PI_TAP_PLUGIN_DIR:-$HOME/.pi/agent/state/probe-research-tap}"
        ;;
    *)
        STATE="${PROBE_RESEARCH_TAP_PLUGIN_DIR:-$HOME/.claude/plugins/probe-research-tap}"
        ;;
esac
# A registry harness: the folder its row names (tap/config.py::plugin_dir()).
[ -z "$REGISTRY_ENV" ] || STATE="$TAP_PLUGIN_DIR"

# The heal's holds, at the path `probe`'s ensure_capture also stamps
# (tap/config.py::heal_marker). The marker names the tap version that wrote it,
# and only this version's own marker holds: an older tap's (empty before 0.10.74)
# never holds back the first heal on a newly installed tap, so a fix reaches an
# open chat at its next prompt (11-09). Two kinds (E6):
# - `<version> retry [<s>]`: every heal stamps it BEFORE it runs, held <s>
#   seconds (30 when unsaid): a heal that failed, was refused or was cut short is
#   tried again after it, and each one in a row that failed doubles it, up to
#   600 s, so a chat the service keeps refusing costs one ask every ten minutes.
# - `<version>[ <pid>]`: the service took the session (its marker names a live
#   pid after the heal). Held ten minutes, but only while the `.hosted` marker
#   still names a live pid: the service removes that marker when the recording
#   ends, so a drop right after a heal is healed at the next prompt (R35). After
#   the version, the agent process it healed for: a new one (NEW_OWNER) heals
#   once, not on every prompt.
# ensure_capture heals pi only, which never runs this hook, so its empty marker
# never meets this check. Read with bash's own `read`: no process on this path either.
TAP_VER=""
if [ -f "$ROOT/tap/__init__.py" ]; then
    while IFS= read -r _line || [ -n "$_line" ]; do
        case "$_line" in
            '__version__ = "'*) TAP_VER="${_line#*\"}"; TAP_VER="${TAP_VER%%\"*}"; break ;;
        esac
    done <"$ROOT/tap/__init__.py"
fi
MARKER="$STATE/heal/$SID"
MARKED_FOR=""
RETRY_S=""
# Only a marker of this user's that is not a link holds anything back, whatever
# it says after the version (an agent's pid, or `retry`): any other is no marker.
if [ -f "$MARKER" ] && [ ! -L "$MARKER" ] && [ -O "$MARKER" ]; then
    MARKED=""
    [ -s "$MARKER" ] && { IFS= read -r -n 64 MARKED <"$MARKER" 2>/dev/null || true; }
    NOW=$(date +%s)
    # GNU first, and then refuse anything that is not digits. On GNU coreutils
    # `-f` is *filesystem* status and `%m` is not one of its directives, so
    # `stat -f %m` reads `%m` as a FILENAME: it prints the marker's filesystem
    # block on stdout and exits 1, and the `||` appends the real mtime to that
    # block. `$((NOW - THEN))` then evaluates the whole thing as arithmetic,
    # reaches the bare word `File`, and `set -u` makes that fatal -- killing
    # this hook two lines above the respawn it exists to perform. BSD `stat`
    # rejects `-c` outright, so this order serves both. The digit guard is the
    # belt: no `||` chain can ever put prose into the arithmetic again.
    THEN=$(stat -c %Y "$MARKER" 2>/dev/null || stat -f %m "$MARKER" 2>/dev/null || echo 0)
    case "$THEN" in '' | *[!0-9]*) THEN=0 ;; esac
    case "$MARKED" in *" "*) MARKED_FOR="${MARKED#* }" ;; esac
    case "$MARKED_FOR" in
        retry) RETRY_S=30 ;;
        "retry "*)
            RETRY_S="${MARKED_FOR#retry }"
            case "$RETRY_S" in '' | *[!0-9]* | ?????*) RETRY_S=30 ;; esac
            ;;
    esac
    [ -n "$RETRY_S" ] && MARKED_FOR=retry
    if [ -n "$RETRY_S" ]; then
        HOLD_S="$RETRY_S"
    elif [ -n "$HOSTED_LIVE" ]; then
        HOLD_S=600
    else
        HOLD_S=0  # the session it healed is not recorded now: no hold
    fi
    if [ $((NOW - THEN)) -lt "$HOLD_S" ] && [ "${MARKED%% *}" = "$TAP_VER" ] \
        && { [ -z "$NEW_OWNER" ] || [ "$MARKED_FOR" = "$VERIFIED" ] || [ "$MARKED_FOR" = retry ]; }; then
        quiet_exit
    fi
fi

mkdir -p "$STATE/heal" 2>/dev/null || true
# A marker that is a link, not a regular file (a FIFO would block the write) or
# not this user's goes: the writes below never follow one, and the next prompt
# reads the marker they write. One that cannot be removed is not written.
if [ -L "$MARKER" ] || { [ -e "$MARKER" ] && { [ ! -f "$MARKER" ] || [ ! -O "$MARKER" ]; }; }; then
    rm -f "$MARKER" 2>/dev/null || true
    { [ -L "$MARKER" ] || [ -e "$MARKER" ]; } && MARKER=/dev/null
fi
HEALED="$TAP_VER${VERIFIED:+ $VERIFIED}"
# The retry hold, before the heal runs: 30 s, doubled for each heal in a row that did not
# take (the last marker was a retry of this version), at most 600 s.
NEXT_RETRY_S=30
if [ -n "$RETRY_S" ] && [ "${MARKED%% *}" = "$TAP_VER" ]; then
    NEXT_RETRY_S=$((RETRY_S * 2))
    [ "$NEXT_RETRY_S" -le 600 ] || NEXT_RETRY_S=600
fi
printf '%s retry %s' "$TAP_VER" "$NEXT_RETRY_S" >"$MARKER" 2>/dev/null || true

# Never `exec`, and never propagate session-start.sh's status. This hook is
# fail-open by contract, and on UserPromptSubmit an exit code of 2 BLOCKS the
# user's prompt — so an ask that went wrong must not be able to cost the
# researcher their turn. session-start.sh already logs its own failures.
# It starts in the tap's folder, as this hook runs, and is told the session's (TAP_SESSION_DIR).
# Its record's ask waits 3 s at most (`tap record --within`), or what the caller's own hook leaves it
# (TAP_RECORD_WITHIN_S: turn-end.sh's, inside Stop's 3 s).
if [ -n "$REGISTRY_ENV" ]; then
    # Kimi Code injects a UserPromptSubmit hook's stdout into the model's
    # context as text, so session-start.sh's Claude Code JSON stays out of it.
    printf '%s' "$HOOK_INPUT" | TAP_HEAL=1 TAP_RECORD_WITHIN_S="${TAP_RECORD_WITHIN_S:-3}" TAP_SESSION_DIR="$SESSION_DIR" "$ROOT/hooks/session-start.sh" >/dev/null || true
else
    printf '%s' "$HOOK_INPUT" | TAP_HEAL=1 TAP_RECORD_WITHIN_S="${TAP_RECORD_WITHIN_S:-3}" TAP_SESSION_DIR="$SESSION_DIR" "$ROOT/hooks/session-start.sh" || true
fi
# The service took the session (its `.hosted` marker names a live pid): the ten-minute
# marker, which holds only while that stays so. Otherwise the retry marker stays, and the
# next heal waits its hold out. Its stdout is the hook's reply: print nothing.
own_pid "$HOSTF"
if [ -n "$OWN_PID" ] && kill -0 "$OWN_PID" 2>/dev/null; then
    printf '%s' "$HEALED" >"$MARKER" 2>/dev/null || true
fi
exit 0

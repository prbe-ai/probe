"""Ask the Probe service to record this session (plan A2): the only recorder there is (service-only task 15).

    python -m tap record  --session-id S --cwd C (--transcript T | --transcript-dir D | --no-transcript) [--plugin-root R]
    python -m tap recording --session-id S
    python -m tap finish  --session-id S [--wait SECONDS] [--reason R] [--from-pid PID] [--own-window-only]

`record` (SessionStart, and `tap start`): ensures the service, then
`session.record` with what `tap watch` would have been started with -- the
session's id, folder and transcript, this plugin folder (the service runs the
newest one it is given), the session's mode, its agent process (`tap owner`'s
record) and the environment variables a recorder reads (TAP_ENV, never the
rest of the agent's environment). Exit 0: the service records it (and
`cfg.hosted_file` names the service's pid: the service writes it before it
answers, E5; this client writes it only for an answer whose service did
not, `_service_wrote_marker`). Anything else (exit 1: no service,
an older one, refused, PROBE_TAP_HOSTED=0): nothing records it, and the next
prompt's heal asks again. Bounded: at most TOTAL_S, inside SessionStart's 10 s.

`recording`: exit 0 when the service records the session now.

`finish` (SessionEnd): the agent process running the hook (`--from-pid`
walks up to it, as `tap owner` does; the one the service verified when it
runs the hook) lets go of the chat, for `--reason` (`exit`, `clear`,
`resume`, ...). The service finishes the chat (its last pass and FINALIZE,
the shutdown sentinel) only when no other agent process carries it (E3), and
this waits up to `--wait` for that. Exit 0 when it finished, 1 when the
service does not record it, 2 when it did not finish in time, 3 when another
agent process still carries it. No service answering (none runs, an older
one that does not know the call): this touches the shutdown sentinel itself,
which ends whatever records the chat, as the hook did before.

Stdlib only; never raises.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
import threading
import time
from pathlib import Path

from tap import __version__
from tap import config as cfg
from tap import owner as session_owner
from tap.service.protocol import Method

#: "0": never ask the service (nothing then records the session: a test, a fault being chased).
HOSTED_ENV = "PROBE_TAP_HOSTED"
#: The environment a recorder reads, by name or prefix: where the agent and
#: Probe keep their files, how the network is reached, the tap's own settings.
#: The service keeps the session's copy in memory and, to resume it after a
#: restart, on disk (0600): never the rest of the agent's environment.
TAP_ENV_NAMES = frozenset({
    "HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "TZ", "TMPDIR", "PLUGIN_ROOT", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    # Python reads these on every OS (`tempfile`'s folder, `getpass.getuser`).
    "TEMP", "TMP", "USERNAME",
})
TAP_ENV_PREFIXES = ("PROBE_", "PRBE_", "CLAUDE_", "CODEX_", "KIMI_", "PI_", "XDG_", "LC_")
#: All of `record`, a service start and a restart onto this tap included.
TOTAL_S = 6.0
CALL_TIMEOUT_S = 2.0


#: A name like these is a credential: only Probe's own (`PROBE_*`, `PRBE_*`:
#: the tap's token overrides, the daemon's key) go to the service, which keeps
#: them on disk to resume (0600). Never an agent's (CLAUDE_CODE_OAUTH_TOKEN,
#: CODEX_API_KEY, KIMI_API_KEY...): no recorder reads them.
_CREDENTIAL = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.IGNORECASE)


def tap_env(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {
        k: v for k, v in environ.items()
        if isinstance(v, str) and (k in TAP_ENV_NAMES or k.startswith(TAP_ENV_PREFIXES))
        and (not _CREDENTIAL.search(k) or k.startswith(("PROBE_", "PRBE_")))
    }


def enabled() -> bool:
    return os.environ.get(HOSTED_ENV, "1") != "0"


#: What `ensure` answers when a service is, or is about to be, there to wait for (`start.Ensured`):
#: anything else (no interpreter, confined, uninstalling, its back-off) means none is coming.
COMING = frozenset({"running", "spawned", "starting"})


def _connection(start: bool, deadline: float):
    from tap.service import client

    conn = client.connect(min(CALL_TIMEOUT_S, max(0.1, deadline - time.monotonic())))
    if conn is None and start and client.ensure() in COMING:
        while conn is None and time.monotonic() < deadline:
            time.sleep(0.05)
            conn = client.connect(min(CALL_TIMEOUT_S, max(0.1, deadline - time.monotonic())))
    if conn is None:
        return None
    try:
        from tap.service.protocol import Client

        conn.hello(Client.TAP, __version__)
    except Exception:  # noqa: BLE001
        conn.close()
        return None
    return conn


def _call(method: str, params: dict, *, deadline: float, start: bool = False):
    conn = _connection(start, deadline)
    if conn is None:
        return None
    try:
        conn.sock.settimeout(max(0.1, deadline - time.monotonic()))
        return conn.call(method, params)
    except Exception:  # noqa: BLE001 -- an older service (unknown method), a refusal: not recorded
        return None
    finally:
        conn.close()


def _write_hosted(sid: str, pid: object) -> None:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return
    path = cfg.hosted_file(sid)
    # Per thread: the service writes it from its loop while a recorder thread of it may write it too.
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with contextlib.suppress(OSError):
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(pid))
        os.replace(tmp, path)
    with contextlib.suppress(OSError):
        tmp.unlink()


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        pass
    import subprocess

    try:
        return subprocess.run(  # noqa: S603 - fixed binary, no shell
            ["/bin/ps", "-ww", "-p", str(pid), "-o", "command="],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def hosted_pid(sid: str) -> int | None:
    """The Probe service's pid when it records `sid` (its marker names a live
    service of this user), else None. Never asks the service: a file, a
    `kill -0`, the process's command line."""
    path = cfg.hosted_file(sid)
    try:
        if path.lstat().st_uid != os.getuid():
            return None
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if pid <= 1:
        return None
    from tap.service import procid

    if not procid.exists(pid):
        return None
    return pid if _is_service(pid) else None


def _is_service(pid: int) -> bool:
    """Is `pid` this user's Probe service? Its command line names it."""
    return "probe.service" in _cmdline(pid)


def _params(args) -> dict:
    from tap import service_link

    sid = args.session_id
    record = session_owner._read(sid)
    owner = {"pid": record.pid, "start_time": record.start} if record else service_link._env_owner()
    root = args.plugin_root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return {
        "sid": sid,
        "harness": cfg.capture_source(),
        "mode": service_link.session_mode(sid) or "inline",
        "owner": owner,
        "generation": int(time.time() * 1000),
        "state_dir": str(service_link.lease.sessions_dir().parent.resolve()),
        "cwd": os.path.abspath(str(args.cwd)),
        "transcript": os.path.abspath(str(args.transcript)) if args.transcript else None,
        "transcript_dir": os.path.abspath(str(args.transcript_dir)) if args.transcript_dir else None,
        # Codex keeps no file for this chat (`transcript_path: null`): registered with no recorder.
        **({"no_transcript": True} if getattr(args, "no_transcript", False) else {}),
        "tap_root": os.path.abspath(str(root)),
        "tap_version": __version__,
        "env": tap_env(),
        # The file the Probe service accepted for a fenced caller (`dev:ino`): its recorder reads only it.
        **({"transcript_identity": args.transcript_identity} if getattr(args, "transcript_identity", None) else {}),
    }


def try_record(args) -> bool:
    """`record`, for callers in this package (`tap start`). Never raises."""
    if not enabled():
        return False
    try:
        deadline = time.monotonic() + _within(args)
        params = _params(args)
        answer = _call(Method.SESSION_RECORD, params, deadline=deadline, start=True)
        while isinstance(answer, dict) and answer.get("restart") and time.monotonic() < deadline:
            # The service ran an older tap and restarts onto this one: ask the next one.
            time.sleep(0.25)
            answer = _call(Method.SESSION_RECORD, params, deadline=deadline, start=True)
        if isinstance(answer, dict) and answer.get("recording") is True:
            if not _service_wrote_marker(answer):
                _write_hosted(args.session_id, answer.get("pid"))
            return True
        if isinstance(answer, dict) and answer.get("reason"):
            _say_refused(args.session_id, str(answer["reason"]))
    except Exception:  # noqa: BLE001 -- not recorded: the next prompt's heal asks again
        pass
    return False



def _service_wrote_marker(answer: dict) -> bool:
    """Did the service write the chat's `.hosted` before it answered (E5)? Then this client writes none: a write
    after the answer could bring back a marker the recording's end (`_ended`) removed meanwhile, naming a live
    service for a chat nobody records (O19). This service says `marker`. 0.911.0 said `hosted_marker` and wrote
    it for every recording but one it started held off (`started` and `off`: no loop to write it). A service
    older than both, or this one for a chat it parks for a tap update, says neither and wrote none."""
    if answer.get("marker") is True:
        return True
    is_held_off_start = answer.get("started") is True and answer.get("off") is True
    return answer.get("hosted_marker") is True and not is_held_off_start

#: Why the Probe service turned a session away, in plain words (its `RECORD_REFUSALS`).
REFUSALS = {
    "no_owner": "no agent process was found above this hook",
    "owner_gone": "its agent process has exited",
    "no_tap": "the service could not load this tap",
    "tap_unloadable": "the service could not load this newer tap before",
}


def _say_refused(session_id: str, reason: str) -> None:
    """The service's refusal on stderr, which the hook appends to the tap log (11-09)."""
    with contextlib.suppress(Exception):
        why = REFUSALS.get(reason, "the service gave no more detail")
        print(f"tap: the Probe service did not record session {session_id}: {reason} ({why})", file=sys.stderr)


def _within(args) -> float:
    """`record`'s whole budget: `--within` (the caller's hook has less than SessionStart's: the
    prompt's heal, 5 s in all), at most TOTAL_S."""
    within = getattr(args, "within", None)
    return max(0.5, min(TOTAL_S, within)) if isinstance(within, (int, float)) and within > 0 else TOTAL_S


def record(args) -> int:
    return 0 if try_record(args) else 1


def recording(args) -> int:
    answer = _call(Method.SESSION_RECORDING, {"sid": args.session_id}, deadline=time.monotonic() + CALL_TIMEOUT_S)
    return 0 if isinstance(answer, dict) and answer.get("recording") is True else 1


#: `session.finish` was never answered: no service, or one that refused the call (an older one).
_UNANSWERED = object()
#: The agent process this SessionEnd comes from could not be found: nothing is released.
_UNKNOWN = object()


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _finishing_owner(args) -> dict | None:
    """The agent process this SessionEnd comes from: the one the service verified (it runs the hook), else
    the nearest agent above `--from-pid`, else the chat's `.owner` record (the latest SessionStart's). With
    `--own-window-only` (the hook of a chat nothing records here) never `.owner`: it may name another window."""
    start = getattr(args, "from_pid", None)
    # A dropped chat's goodbye rides on this release (F5b): `.owner` is the latest SessionStart's, maybe another
    # window, whose crash a release in its name could hide, and a verified pid alone may since be another
    # process's. With no agent found above the hook it asks nothing: its own exit tells (a missed goodbye, never
    # a hidden crash). A recorded chat keeps both fallbacks: its end finalizes the recording.
    own_only = getattr(args, "own_window_only", False)
    found = None
    if isinstance(start, int) and start > 1:
        verified = os.environ.get(session_owner.VERIFIED_PID_ENV, "").strip()
        found = (session_owner.find_verified_owner(start, verified) if verified
                 else session_owner.find_owner(start))
        if found is None and not _is_running(start):
            # The hook left before the walk (`/clear` gives it ~0.3 s): the verified process itself, else
            # nothing (`.owner` may name another window).
            found = session_owner.find_verified_process(verified) if verified and not own_only else None
            if found is None:
                return _UNKNOWN
    if found is None and own_only:
        return _UNKNOWN
    found = found or session_owner._read(args.session_id)
    return {"pid": found.pid, "start_time": found.start} if found is not None else None


def _ask_finish(params: dict, deadline: float):
    """`session.finish`'s answer; `_UNANSWERED` when no service took the call. A call cut short after it
    went out (a timeout while the service finishes) is answered: the service has it."""
    conn = _connection(False, deadline)
    if conn is None:
        return _UNANSWERED
    try:
        conn.sock.settimeout(max(0.1, deadline - time.monotonic()))
        return conn.call(Method.SESSION_FINISH, params)
    except OSError:
        return None
    except Exception:  # noqa: BLE001 -- an older service that does not know the call, a refusal
        return _UNANSWERED
    finally:
        conn.close()


def finish(args) -> int:
    wait = max(0.0, min(60.0, float(args.wait or 0)))
    params = {"sid": args.session_id, "wait": wait}
    owner = _finishing_owner(args)
    if owner is _UNKNOWN:
        return 1  # its own exit still lets go of the chat (the service watches it)
    if owner is not None:
        params.update(owner=owner, reason=str(getattr(args, "reason", None) or "end")[:32])
    answer = _ask_finish(params, time.monotonic() + wait + CALL_TIMEOUT_S)
    is_unanswered = answer is _UNANSWERED and hosted_pid(args.session_id) is None
    if is_unanswered or (isinstance(answer, dict) and not answer.get("recording")
                         and answer.get("over", True) is not False):
        # No service records it (none answers and its marker names none), or the service says nothing
        # does and the chat is over: the sentinel ends whatever does (an older wrapper), and the marker,
        # naming no recording (an off chat's own agent; a chat with no transcript), goes. A live service
        # that did not answer in time is not asked to end the chat: its owners' exits end it.
        with contextlib.suppress(OSError):
            cfg.shutdown_sentinel(args.session_id).touch()
        with contextlib.suppress(OSError):
            path = cfg.hosted_file(args.session_id)
            if os.name == "nt" or path.lstat().st_uid == os.getuid():
                path.unlink()
    if not isinstance(answer, dict) or not answer.get("recording"):
        return 1
    if answer.get("over") is False:
        return 3
    return 0 if answer.get("finished") else 2


def main(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"tap {command}")
    parser.add_argument("--session-id", required=True)
    if command == "record":
        parser.add_argument("--cwd", required=True)
        parser.add_argument("--transcript")
        parser.add_argument("--transcript-dir")
        parser.add_argument("--no-transcript", action="store_true")
        parser.add_argument("--plugin-root")
        parser.add_argument("--within", type=float, default=None)
    if command == "finish":
        parser.add_argument("--wait", type=float, default=0.0)
        parser.add_argument("--reason", default=None)
        parser.add_argument("--from-pid", type=int, default=None)
        parser.add_argument("--own-window-only", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 1
    try:
        return {"record": record, "recording": recording, "finish": finish}[command](args)
    except Exception:  # noqa: BLE001 -- not recorded: the next prompt's heal asks again
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))

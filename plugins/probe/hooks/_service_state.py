"""What the Probe service is doing when it gave no usable answer: `get_service_state` names one state from the files
the service already writes, and each state has its words here, once.

Stdlib only, and `paths` is handed in: the status line runs a byte copy of this file (`hooks/_service_state.py`,
`make sync-session-marker`) beside its copy of `service_api/paths.py`. Why each rule: DESIGN.md.
"""

from __future__ import annotations

import enum
import json
import os
import socket
import sys
import time
from typing import NamedTuple


class ServiceState(str, enum.Enum):
    BUSY = "busy"
    UPDATING = "updating"
    STARTING = "starting"
    NOT_RESPONDING = "not_responding"
    DOWN = "down"
    SIGNED_OUT = "signed_out"
    UNKNOWN = "unknown"

    __str__ = str.__str__  # its value, on every Python


#: What the status line says for each state.
LINE_WORDS = {
    ServiceState.BUSY: "Probe service busy",
    ServiceState.UPDATING: "Probe service updating",
    ServiceState.STARTING: "Probe service starting",
    ServiceState.NOT_RESPONDING: "Probe service not responding",
    ServiceState.DOWN: "Probe service down",
    ServiceState.SIGNED_OUT: "signed out of Probe",
    ServiceState.UNKNOWN: "Probe status unavailable",
}
#: The state in a sentence: "the Probe service is <words>".
STATE_WORDS = {
    ServiceState.BUSY: "busy",
    ServiceState.UPDATING: "updating",
    ServiceState.STARTING: "starting",
    ServiceState.NOT_RESPONDING: "not responding",
    ServiceState.DOWN: "not running",
    ServiceState.SIGNED_OUT: "not running: this computer is signed out of Probe",
    ServiceState.UNKNOWN: "in a state Probe can't read",
}
#: The states that end by themselves (a yellow dot, "again in a minute").
PASSING_STATES = frozenset({ServiceState.BUSY, ServiceState.UPDATING, ServiceState.STARTING})

#: A start, or an update's restart, may take this long (`start.SPAWN_SETTLE_S`).
START_LIMIT_S = 120.0
#: How long one ask for a start counts as a start under way (the status line's ENSURE_EVERY_S).
ASK_LIMIT_S = 30.0
#: A live service silent this long is stuck: its own Vitals ends it there (`LAG_EXIT_S`).
STUCK_AFTER_S = 60.0
#: No failed draw for this long ends a silence: nobody was asking.
SILENCE_GAP_S = 3600.0
#: A date this far ahead of `now` was written this moment, by another process: not a clock that stepped back.
SAME_MOMENT_S = 5.0
#: The stop reasons that mean a new version starts next (`StopReason.UPDATE`, `TAP_UPDATE`).
UPDATE_REASONS = ("update", "tap_update")
#: `stop_record.LAST_STOP_NAME`.
LAST_STOP_NAME = "last-stop.json"
#: When the service went silent (text) and the last draw it left unanswered (date), one per computer.
SILENT_NAME = "statusline.silent"

_NOBODY_LISTENS = (FileNotFoundError, ConnectionRefusedError)
#: The socket took the connection, then nothing came (BlockingIOError: its queue is full).
_NO_ANSWER = (ConnectionError, TimeoutError, socket.timeout, BlockingIOError)


class Holder(NamedTuple):
    """`service.lock`: the process that last held it, and when it took it."""

    pid: int
    start: str
    at: float


def get_service_state(paths, failure: "BaseException | None", *, has_greeted: bool = False,
                      asked_at: "float | None" = None, silent_since: "float | None" = None,
                      now: "float | None" = None) -> ServiceState:
    """The state behind `failure`, what the last ask got. `has_greeted`: the service answered hello, or said it is
    busy. `asked_at`: when a start was last asked for. `silent_since`: `load_silent_since`. Never raises OSError."""
    if has_greeted:
        return _get_greeted_state(paths, time.time() if now is None else now)
    if os.name == "nt":  # no service runs there
        return ServiceState.DOWN
    is_refused = is_unlistened(failure)
    is_connected = not is_refused and isinstance(failure, _NO_ANSWER)
    if not is_refused and not is_connected:
        return ServiceState.UNKNOWN
    now = time.time() if now is None else now
    holder = load_holder(paths)
    is_live = _is_live(paths, holder)
    if is_live is None:  # its pids are hidden from here: a taken connection is the only proof
        is_live = is_connected
    held_s = _get_age(holder.at, now) if holder is not None else None
    # A pid that runs, long past its start, with nothing listening is no service (a Mac cannot tell a reused pid).
    is_gone = not is_live or (is_refused and held_s is not None and held_s >= START_LIMIT_S)
    if is_gone and os.path.lexists(paths.get_retired_mark_path()):
        return ServiceState.SIGNED_OUT
    if _is_updating(paths, holder, is_live, now):
        return ServiceState.UPDATING
    silent_s = max(0.0, now - silent_since) if silent_since is not None else 0.0
    if is_connected:  # with no service alive, the OS took it for one still to come
        is_starting = not is_live or (held_s is not None and held_s < START_LIMIT_S)
    else:
        is_starting = ((is_live and held_s is not None and held_s < START_LIMIT_S)
                       or (asked_at is not None and silent_s < ASK_LIMIT_S) or _has_running_spawn(paths, now))
    if is_starting and silent_s < START_LIMIT_S:
        return ServiceState.STARTING
    if not is_connected or not is_live:
        return ServiceState.DOWN
    is_stuck = silent_s >= STUCK_AFTER_S and (held_s is None or held_s >= STUCK_AFTER_S)
    return ServiceState.NOT_RESPONDING if is_stuck else ServiceState.BUSY


def _get_greeted_state(paths, now: float) -> ServiceState:
    """It runs and is only late: just after an update or a start, that is why."""
    holder = load_holder(paths)
    if _is_updating(paths, holder, True, now):
        return ServiceState.UPDATING
    held_s = _get_age(holder.at, now) if holder is not None else None
    return ServiceState.STARTING if held_s is not None and held_s < START_LIMIT_S else ServiceState.BUSY


def is_unlistened(failure: "BaseException | None") -> bool:
    """Nothing listens there. Python's own "AF_UNIX path too long" (no errno) is one: a service under a long home links
    a short folder first (`paths._socket_in`), so none has run."""
    return isinstance(failure, _NOBODY_LISTENS) or (type(failure) is OSError and failure.errno is None)


def is_running(state: ServiceState) -> "bool | None":
    """Does a service run in this state? None: it is coming up, or it cannot be told."""
    if state in (ServiceState.BUSY, ServiceState.NOT_RESPONDING):
        return True
    return False if state in (ServiceState.DOWN, ServiceState.SIGNED_OUT) else None


def load_holder(paths) -> "Holder | None":
    try:
        with open(paths.lock_path(), encoding="utf-8") as handle:
            pid, _, start = handle.read(200).strip().partition(" ")  # a Mac's start is a date, spaces and all
            at = os.fstat(handle.fileno()).st_mtime
        return Holder(int(pid), start, at)
    except (OSError, ValueError):
        return None


# -- the silence ---------------------------------------------------------------


def get_silent_path(paths) -> str:
    """Beside the service's folder: there before a service ever made that folder."""
    return str(paths.root_dir() / f"{SILENT_NAME}.{paths.machine_key()}")


def load_silent_since(paths, now: "float | None" = None) -> "float | None":
    """When the service stopped answering the status line, or None: it answers, or nobody asked for SILENCE_GAP_S."""
    now = time.time() if now is None else now
    try:
        with open(get_silent_path(paths), encoding="utf-8") as handle:
            text = handle.read(40)
            last = os.fstat(handle.fileno()).st_mtime
    except (OSError, ValueError):
        return None
    if not -SAME_MOMENT_S <= now - last <= SILENCE_GAP_S:
        return None
    try:
        since = float(text)
    except ValueError:  # another draw is writing it
        return last
    return since if now - since >= -SAME_MOMENT_S else None


def note_silence(paths, now: "float | None" = None) -> "float | None":
    """An ask got no answer: when the silence began. Created once and only re-dated after, so a draw that finds it
    gone (another was answered) never brings an old silence back. None: it cannot be kept here."""
    now = time.time() if now is None else now
    path = get_silent_path(paths)
    since = load_silent_since(paths, now)
    try:
        if since is not None:
            os.utime(path, (now, now))
            return since
        try:
            os.unlink(path)  # too old, or dated ahead
        except FileNotFoundError:
            pass
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
            handle.write(repr(now))
        os.utime(path, (now, now))
        return now
    except FileExistsError:
        return load_silent_since(paths, now)
    except OSError:
        return since


# -- what the files say --------------------------------------------------------


def _is_updating(paths, holder: "Holder | None", is_live: bool, now: float) -> bool:
    """The service stopped for an update, and `service.lock` still names that process or a live newer one (a dead
    newer one is an update that crashed)."""
    stop = _load_json(paths.service_dir() / LAST_STOP_NAME)
    age = _get_age(stop.get("at"), now)
    if stop.get("reason") not in UPDATE_REASONS or age is None or age >= START_LIMIT_S or holder is None:
        return False
    return is_live or (holder.pid == stop.get("pid") and holder.start == (stop.get("start") or ""))


def _has_running_spawn(paths, now: float) -> bool:
    """Did a start asked under START_LIMIT_S ago make a process that still runs (`starts.json`'s newest)?"""
    starts = _load_json(paths.starts_path()).get("starts")
    spawn = starts[-1] if isinstance(starts, list) and starts else None
    if not isinstance(spawn, dict) or type(spawn.get("pid")) is not int:
        return False
    age = _get_age(spawn.get("at"), now)
    start = spawn.get("start")
    return age is not None and age < START_LIMIT_S and _is_process_running(
        spawn["pid"], start if isinstance(start, str) else "")


def _is_live(paths, holder: "Holder | None") -> "bool | None":
    """Does the lock's process run? None: this process may not see its pid (`sdk/marker/daemon`'s `_is_gone_here`)."""
    if holder is None:
        return False
    if _is_process_running(holder.pid, holder.start):
        return True
    own = paths.get_pid_namespace()
    if own == paths._ROOT_PID_NAMESPACE or not sys.platform.startswith("linux"):
        return False
    try:
        with open(paths.get_pidns_path(), encoding="utf-8") as handle:
            words = handle.read(200).split()
    except (OSError, ValueError):
        return None
    return False if own and words == [str(holder.pid), holder.start, own] else None


def _is_process_running(pid: int, start: str) -> bool:
    """That process, not another one with its number (Linux: `start` is /proc's; a Mac's takes too long to read)."""
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except (OSError, OverflowError):
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            fields = handle.read().rpartition(")")[2].split()
        return fields[0] != "Z" and (not start or fields[19] == start)
    except (OSError, IndexError):
        return True


def _get_age(at: object, now: float) -> "float | None":
    """Seconds since `at`; None for no date, or one ahead of this clock (it stepped back). 0: written this moment."""
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    return max(0.0, now - at) if now - at >= -SAME_MOMENT_S else None


def _load_json(path) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}

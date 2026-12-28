"""Which process a pid names: its parent, its kernel start time, its names.

A pid alone is not an identity. Pids are reused, so "pid 4242 is alive" says
nothing about whether it is still the agent that registered a session. The
pair (pid, start time) is: a recycled pid names a process with a different
start time, and that reads as gone, never as alive.

This is the ONE definition of that pair. The tap's `owner.py` records an
agent's `{pid, start}` with it at SessionStart and the Probe service checks the
same pair with it, so both sides must compute the start time the same way (on
Linux, clock ticks since boot from /proc; elsewhere `ps`'s `lstart` in UTC). On
macOS the kernel is read through libproc (`proc_pidinfo`), never by forking `ps`:
a fork of a large process holds every thread of it (H1/H2, 3ef85fb2: a `ps` fork
in a 3.2 s late loop). `ps` stays the fallback.
Moved here from the tap's `owner.py`, which now imports it.

Stdlib only, and synced byte-for-byte into the tap (`tap/service/procid.py`,
`make sync-service-client`).
"""

from __future__ import annotations

import contextlib
import functools
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_PS_TIMEOUT_S = 5


@dataclass(frozen=True)
class Proc:
    ppid: int
    start: str
    zombie: bool
    names: frozenset


def proc_linux(pid: int) -> Proc | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # `pid (comm) state ppid ...`: comm may hold spaces and parens, so split at
    # the LAST ')'. Field 22 (starttime, clock ticks since boot) is index 19 of
    # what follows it.
    close = raw.rfind(")")
    fields = raw[close + 2 :].split()
    if close < 0 or len(fields) < 20:
        return None
    comm = raw[raw.find("(") + 1 : close]
    names = {comm}
    with contextlib.suppress(OSError):
        argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0", 1)[0]
        names.add(os.path.basename(argv0.decode("utf-8", "replace")))
    try:
        ppid = int(fields[1])
    except ValueError:
        return None
    return Proc(ppid, fields[19], fields[0] == "Z", frozenset(names))


#: `PROC_PIDTBSDINFO` and `PROC_PGRP_ONLY` (macOS `<sys/proc_info.h>`), and `SZOMB` (`<sys/proc.h>`).
_PIDTBSDINFO = 3
_PGRP_ONLY = 2
_ZOMBIE = 5
#: `CTL_KERN`, `KERN_PROCARGS2` (`<sys/sysctl.h>`): argc, then the exec path, then argv.
_KERN = 1
_PROCARGS2 = 49
#: libSystem holds libproc (`proc_pidinfo`, `proc_listpids`, `proc_pidpath`) and `sysctl`.
_LIBSYSTEM = "/usr/lib/libSystem.B.dylib"


@functools.cache
def _load_libproc():
    """libSystem through ctypes, loaded once; None when it cannot be (not macOS, no ctypes)."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        found = ctypes.CDLL(_LIBSYSTEM, use_errno=True)
        found.proc_pidinfo  # noqa: B018 -- probe for the symbol
    except (ImportError, OSError, AttributeError):  # a Python built without ctypes, or no libproc
        return None
    return found


@functools.cache
def _make_bsdinfo():
    """`struct proc_bsdinfo` (136 bytes), built once."""
    import ctypes

    class BsdInfo(ctypes.Structure):
        _fields_ = [
            ("flags", ctypes.c_uint32), ("status", ctypes.c_uint32), ("xstatus", ctypes.c_uint32),
            ("pid", ctypes.c_uint32), ("ppid", ctypes.c_uint32),
            ("uid", ctypes.c_uint32), ("gid", ctypes.c_uint32), ("ruid", ctypes.c_uint32),
            ("rgid", ctypes.c_uint32), ("svuid", ctypes.c_uint32), ("svgid", ctypes.c_uint32),
            ("rfu_1", ctypes.c_uint32), ("comm", ctypes.c_char * 16), ("name", ctypes.c_char * 32),
            ("nfiles", ctypes.c_uint32), ("pgid", ctypes.c_uint32), ("pjobc", ctypes.c_uint32),
            ("tdev", ctypes.c_uint32), ("tpgid", ctypes.c_uint32), ("nice", ctypes.c_int32),
            ("start_tvsec", ctypes.c_uint64), ("start_tvusec", ctypes.c_uint64),
        ]

    return BsdInfo


def render_lstart(seconds: int) -> str:
    """Epoch seconds as `ps -o lstart=` prints them under `LC_ALL=C TZ=UTC0`, single-spaced as
    `proc_ps` joins them: `Wed Sep 3 07:43:28 2026` (`asctime`'s names are never the locale's)."""
    import time

    return " ".join(time.asctime(time.gmtime(seconds)).split())


def _read_bsdinfo(pid: int):
    """(ppid, pgid, start, zombie, comm) from `proc_pidinfo(PROC_PIDTBSDINFO)`, or None (gone, not
    ours to read, no libproc)."""
    lib = _load_libproc()
    if lib is None:
        return None
    import ctypes

    info = _make_bsdinfo()()
    size = ctypes.sizeof(info)
    try:
        got = lib.proc_pidinfo(ctypes.c_int(pid), ctypes.c_int(_PIDTBSDINFO), ctypes.c_uint64(0),
                               ctypes.byref(info), ctypes.c_int(size))
    except (OSError, ValueError):
        return None
    if got != size:
        return None
    comm = info.comm.decode("utf-8", "replace")
    return int(info.ppid), int(info.pgid), render_lstart(int(info.start_tvsec)), info.status == _ZOMBIE, comm


def _read_procargs(pid: int) -> bytes | None:
    """`sysctl KERN_PROCARGS2`'s bytes for `pid` on macOS (what `ps` reads); None elsewhere or unreadable
    (another user's process)."""
    lib = _load_libproc()
    if lib is None:
        return None
    import ctypes

    try:
        mib = (ctypes.c_int * 3)(_KERN, _PROCARGS2, pid)
        size = ctypes.c_size_t(0)
        if lib.sysctl(mib, 3, None, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if lib.sysctl(mib, 3, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
            return None
    except (OSError, AttributeError, ValueError):
        return None
    return ctypes.string_at(buffer, size.value)


def read_args(pid: int) -> list[str] | None:
    """`pid`'s arguments, exact, on macOS; None elsewhere or unreadable."""
    raw = _read_procargs(pid)
    return None if raw is None else parse_procargs(raw)


def get_launch_path(pid: int) -> str | None:
    """The path `pid`'s file was started from, which macOS keeps when that file is gone and `get_executable_path`
    has nothing to say; None elsewhere or unreadable. The kernel wrote it at the exec: `argv[0]` is not read."""
    raw = _read_procargs(pid)
    return None if raw is None else parse_launch_path(raw)


def parse_launch_path(raw: bytes) -> str | None:
    """`KERN_PROCARGS2`'s exec path, the text between argc and its first NUL; None when it is not a full path
    (a program started as `./agy` names no file by it)."""
    path, end, _ = raw[4:].partition(b"\0")
    return path.decode("utf-8", "replace") if end and path.startswith(b"/") else None


def parse_procargs(raw: bytes) -> list[str] | None:
    """`KERN_PROCARGS2`'s bytes as the argument list: argc (an int), the exec path, its NUL padding,
    then argc NUL-ended arguments (then the environment, never read). None when malformed."""
    if len(raw) < 4:
        return None
    argc = int.from_bytes(raw[:4], sys.byteorder)
    rest = raw[4:]
    end = rest.find(b"\0")
    if end < 0 or argc <= 0:
        return None
    start = end
    while start < len(rest) and rest[start] == 0:
        start += 1
    parts = rest[start:].split(b"\0")[:argc]
    if len(parts) < argc:
        return None
    return [part.decode("utf-8", "replace") for part in parts]


def read_process_darwin(pid: int) -> Proc | None:
    """`proc` from the macOS kernel (libproc), no fork; None when it cannot be read (then `ps`)."""
    found = _read_bsdinfo(pid)
    if found is None:
        return None
    ppid, _pgid, start, zombie, comm = found
    names = set()
    args = read_args(pid)
    argv0 = args[0] if args else None
    if argv0:
        names.add(os.path.basename(argv0))
    executable = get_executable_path(pid)
    if executable:
        names.add(os.path.basename(executable))
    if not names and comm:
        names.add(comm)
    return Proc(ppid, start, zombie, frozenset(names))


def proc_ps(pid: int) -> Proc | None:
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", "ppid=,stat=,lstart=,args=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=_PS_TIMEOUT_S,
            check=False,
            # `lstart` is LOCAL time: a laptop changing timezone would change
            # every recorded start and read every live owner as gone.
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"},
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    # `lstart` is always five tokens under LC_ALL=C: `Wed Sep 23 07:43:28 2026`.
    tokens = out.split()
    if len(tokens) < 8:
        return None
    try:
        ppid = int(tokens[0])
    except ValueError:
        return None
    names = {os.path.basename(tokens[7])}
    executable = get_executable_path(pid)
    if executable:
        names.add(os.path.basename(executable))
    return Proc(ppid, " ".join(tokens[2:7]), tokens[1].startswith("Z"), frozenset(names))


#: `PROC_PIDPATHINFO_MAXSIZE` (macOS `<sys/proc_info.h>`).
_PATH_MAX = 4096


def get_executable_path(pid: int) -> str | None:
    """The file a process runs, from the macOS kernel (`proc_pidpath`); None
    elsewhere or when it cannot be had. `ps`'s `args` cannot say where a path
    with a space ends: the Claude app keeps Claude Code under `~/Library/
    Application Support/`, whose first word is `Application`. No file is
    touched, so no macOS privacy prompt."""
    lib = _load_libproc()
    if lib is None:
        return None
    import ctypes

    try:
        pidpath = lib.proc_pidpath
    except AttributeError:
        return None
    pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    pidpath.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(_PATH_MAX)
    if pidpath(pid, buffer, _PATH_MAX) <= 0:
        return None
    return buffer.value.decode("utf-8", "replace") or None


def _has_process_folder() -> bool:
    """Linux's /proc: processes are read from it."""
    return Path("/proc/self/stat").exists()


def proc(pid: int) -> Proc | None:
    if pid <= 0:
        return None
    if _has_process_folder():
        return proc_linux(pid)
    if _load_libproc() is not None:
        found = read_process_darwin(pid)
        if found is not None or not exists(pid):
            return found
    return proc_ps(pid)


def members(pgid: int) -> list[tuple[int, str]]:
    """`(pid, start)` of every running (not zombie) process in process group
    `pgid`, its start time as `start_time` reads it; [] when none or when they
    cannot be listed."""
    found: list[tuple[int, str]] = []
    if pgid <= 1:
        return found
    if _has_process_folder():
        try:
            entries = [e for e in os.listdir("/proc") if e.isdigit()]
        except OSError:
            return found
        for entry in entries:
            try:
                raw = Path(f"/proc/{entry}/stat").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            close = raw.rfind(")")
            fields = raw[close + 2 :].split()
            if close < 0 or len(fields) < 20 or fields[0] in ("Z", "X"):
                continue
            with contextlib.suppress(ValueError):
                if int(fields[2]) == pgid:
                    found.append((int(entry), fields[19]))
        return found
    if _load_libproc() is not None:
        listed = _list_group_darwin(pgid)
        if listed is not None:
            return listed
    try:
        out = subprocess.run(
            ["ps", "-A", "-ww", "-o", "pid=,pgid=,stat=,lstart="],
            capture_output=True,
            text=True,
            timeout=_PS_TIMEOUT_S,
            check=False,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"},  # as `proc_ps`: the same start string
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return found
    for line in out.splitlines():
        tokens = line.split()
        if len(tokens) < 8 or tokens[2].startswith("Z"):
            continue
        with contextlib.suppress(ValueError):
            if int(tokens[1]) == pgid:
                found.append((int(tokens[0]), " ".join(tokens[3:8])))
    return found


def _list_group_darwin(pgid: int) -> list[tuple[int, str]] | None:
    """`members` from libproc (`proc_listpids(PROC_PGRP_ONLY)`), no fork; None when it cannot list."""
    import ctypes

    lib = _load_libproc()
    try:
        room = lib.proc_listpids(ctypes.c_uint32(_PGRP_ONLY), ctypes.c_uint32(pgid), None, ctypes.c_int(0))
        if room <= 0:
            return [] if room == 0 else None
        count = room // ctypes.sizeof(ctypes.c_int) + 16
        pids = (ctypes.c_int * count)()
        got = lib.proc_listpids(ctypes.c_uint32(_PGRP_ONLY), ctypes.c_uint32(pgid), pids,
                                ctypes.c_int(ctypes.sizeof(pids)))
    except (OSError, AttributeError, ValueError):
        return None
    if got < 0:
        return None
    found = []
    for pid in pids[: got // ctypes.sizeof(ctypes.c_int)]:
        info = _read_bsdinfo(pid) if pid > 0 else None
        if info is not None and info[1] == pgid and not info[3]:
            found.append((int(pid), info[2]))
    return found


def exists(pid: int) -> bool:
    """Does a process `pid` exist (ours or not)? `os.kill(pid, 0)`."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def get_pid_namespace(pid: int | None = None) -> str | None:
    """The pid namespace of `pid` (default: this process) as Linux names it,
    `pid:[<inode>]`, or None (no /proc, or not ours to read). A pid means the
    same process only within one namespace: a sandbox or container has its own."""
    try:
        return os.readlink(f"/proc/{'self' if pid is None else pid}/ns/pid")
    except OSError:
        return None


def start_time(pid: int) -> str | None:
    """The kernel start time of a RUNNING `pid`, or None (gone, a zombie, unreadable)."""
    info = proc(pid)
    if info is None or info.zombie:
        return None
    return info.start


def alive(pid: int, start: str) -> bool | None:
    """Is the process (pid, start) still running?

    True: that exact process. False: gone, exited and unreaped, or the pid now
    names another process. None: it exists but this platform cannot read its
    start time, so nothing can be said either way.
    """
    if pid <= 1 or not start:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass  # exists but is not ours to signal: a reused pid, most likely
    info = proc(pid)
    if info is None:
        return None
    return not info.zombie and info.start == start

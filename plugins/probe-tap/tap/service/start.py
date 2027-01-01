"""make sure a service runs: the OS starts it where its activation units are (D19), else a rate-limited detached spawn; a fenced caller goes through the drop folder; an older service is replaced (D15); the uninstall barrier."""

from __future__ import annotations

import contextlib
import errno
import importlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import paths, procid
from .service_api import TIMEOUT_S, Connection, ServiceError, connect
from .vocabularies import Client
from .wire import Method

#: `ensure` stops spawning after this many starts in START_WINDOW_S: a service
#: that crash-loops shows up as repeated starts in service.log, never as a
#: process storm (plan "Crash").
MAX_STARTS = 3
START_WINDOW_S = 60.0
#: A spawn younger than this whose process still runs is starting: no second spawn, and a `probe` waits
#: for it. A fresh Mac's first start outlasted 10 s; at 3 s a slow start drew 2 more spawns (PR29).
SPAWN_SETTLE_S = 120.0
#: How long a spawn stays recorded: its back-off minute, and past SPAWN_SETTLE_S (a stuck one is said so).
START_RECORD_S = 2 * SPAWN_SETTLE_S
START_LOCK_WAIT_S = 2.0
#: `min_version`: how long an older service may take to exit once asked to stop (its recorders pause first),
#: and how long the current one started in its place gets to answer.
STOP_EXIT_WAIT_S = 15.0
START_WAIT_S = 10.0
#: A waiting caller looks for the answer every FAST_POLL_S for its first FAST_POLL_FOR_S (a warm start answers
#: in ~0.3 s), then every SLOW_POLL_S: a slow first start is CPU-bound, and a 50 Hz loop beside it took ~1/3
#: longer (throttled container, PR46).
FAST_POLL_S = 0.02
FAST_POLL_FOR_S = 1.0
SLOW_POLL_S = 0.25
#: A fenced caller's hello through the drop folder waits at least this long (as `connect`'s 0.5 s).
FENCED_HELLO_S = 0.5
#: `systemctl` / `launchctl`, at most.
MANAGER_TIMEOUT_S = 10.0
#: `_activate` restarts the socket unit at most this often (its stamp file's age), and never while
#: `service.lock` names a live process: a slow service is no dead one (D7; 12-04: 1,000s of restarts failed the unit).
SOCKET_RESTART_EVERY_S = 60.0
SOCKET_RESTART_NAME = "socket-restart.stamp"
#: The stamp's text: a restart asked, or one `systemctl` refused (callers then spawn a service until it ages out).
SOCKET_RESTART_ASKED = b"asked\n"
SOCKET_RESTART_FAILED = b"failed\n"

#: Where Cursor's and Kimi's plugins install from when set (`SOURCE_ENV` of `cursor_agent.config`, `kimi_code.config`).
PLUGIN_SOURCE_VARS = ("PROBE_CURSOR_PLUGIN_SOURCE", "PROBE_KIMI_PLUGIN_SOURCE")

#: The only variables the service starts with (plan X2): never an agent's
#: PROBE_TOKEN, endpoint or PYTHONPATH, which would leak the first launcher's
#: context into every later client's requests. The PROBE_SERVICE_* are
#: test-only overrides of the lifecycle and updater timers (and of where the
#: telemetry thread POSTs, `background.TELEMETRY_HOST_ENV`).
ENV_ALLOWLIST = (
    "HOME",
    "PATH",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TMPDIR",
    "PROBE_SERVICE_GRACE_S",
    "PROBE_SERVICE_DISCOVERY_S",
    "PROBE_SERVICE_TTL_S",
    "PROBE_SERVICE_WORKER_STOP_S",
    "PROBE_SERVICE_DEFER_LIMIT_S",
    "PROBE_SERVICE_UPDATE_TIMEOUT_S",
    "PROBE_SERVICE_UPDATE_STOP_GRACE_S",
    "PROBE_SERVICE_RECORDER_RETRY_S",
    "PROBE_SERVICE_RESUME_SPREAD_S",
    "PROBE_SERVICE_CLAIM_GRACE_S",
    # How often `sessions.json` and `recorders.json` are written at most (`batched_writer.INTERVAL_ENV`).
    "PROBE_SERVICE_SAVE_INTERVAL_S",
    "PROBE_SERVICE_ALERT_POLL_S",
    "PROBE_SERVICE_KEEPER",
    "PROBE_SERVICE_WORKER_POLL_S",
    "PROBE_SERVICE_WORKER_BACKOFF_S",
    # How long the service stays after its last `probe` command, and its CLI host idles (cli.run).
    "PROBE_SERVICE_COMMAND_LINGER_S",
    "PROBE_SERVICE_MAX_COMMANDS",
    "PROBE_COMMAND_HOST_IDLE_S",
    # Another copy's own service (`paths.SERVICE_ROOT_ENV`, D13): it must live under that copy's root.
    "PROBE_SERVICE_ROOT",
    # The watch's test-only switches (`watch.REPORTS_ENV`, `watch.SCAN_ENV`).
    "PROBE_SERVICE_REPORTS",
    "PROBE_SERVICE_WATCH_S",
    "PROBE_SERVICE_TELEMETRY_HOST",
    # Where the CLI's product events go and whether they are a rig's (install-audit L9): a harness's service kept
    # neither, so its installs reached prod PostHog untagged.
    "PROBE_TELEMETRY_HOST",
    "PROBE_TELEMETRY_INTERNAL",
    # A test's service resumes on the taps its tests name (`handlers.hooks.RELEASE_TAP_ENV`).
    "PROBE_SERVICE_RELEASE_TAP",
    # The person's opt-out of Probe's entries in each agent's sandbox config (service-only M3).
    "PROBE_SANDBOX_ACCESS",
    # Where Cursor's and Kimi's plugins install from (`plugin_mirror.find_source`): the update the service runs
    # installs them, so without these it fetched GitHub's instead of the folder its starter named (T9 failure 4).
    # A path its starter set, which sticks: every service after it (its successor, `lifecycle.py`; the one the
    # post-update guard starts) keeps it until one starts without it, so `probe doctor` names it while the
    # service has one (`Updater.public` `plugin_sources`). A caller's command never passes one (`fence.FENCED_DENIED`).
    *PLUGIN_SOURCE_VARS,
    # The state root a client named (the SDK's on a read-only home, `paths.SERVICE_ROOT_ENV`):
    # the service it starts must serve from the same folder.
    "PROBE_SERVICE_ROOT",
)


#: The machine service's entry (private, the CLI's) and the delivery service's (public: the SDK's,
#: plan D28), which the SDK starts on its own interpreter.
MACHINE_MODULE = "probe.service"
DELIVERY_MODULE = "probe.sdk.delivery.service"


#: `build_module_argv`'s `-c` program: `sys.argv[1]` is the folder holding `probe`, put on the path
#: before the first site-packages (never before the stdlib, where a stray `typing.py` would shadow
#: it; not at all when it is there already), `sys.argv[2]` the module, run as `-m` runs it.
MODULE_BOOTSTRAP = (
    "import runpy, sys\n"
    "d, m = sys.argv.pop(1), sys.argv.pop(1)\n"
    "if d not in sys.path:\n"
    "    sys.path.insert(next((n for n, p in enumerate(sys.path) "
    "if p.endswith(('site-packages', 'dist-packages'))), len(sys.path)), d)\n"
    "runpy.run_module(m, run_name='__main__', alter_sys=True)\n"
)


def build_module_argv(python: str, module: str, args: list, package_dir: str | None) -> list:
    """`python -I -m module *args`, and when `package_dir` names the folder that holds `probe`
    (a `pip install --user` or PYTHONPATH install, which `-I` hides, H1), that folder on
    `sys.path` first: `-I -c MODULE_BOOTSTRAP package_dir module *args`. `-I` either way: no
    caller's PYTHONPATH, user site or working folder can swap the code that runs."""
    if not package_dir:
        return [python, "-I", "-m", module, *args]
    return [python, "-I", "-c", MODULE_BOOTSTRAP, package_dir, module, *args]


def get_argv_module(argv: list) -> str:
    """The module a `build_module_argv` argv runs (its program's name otherwise)."""
    if "-m" in argv[:-1]:
        return argv[argv.index("-m") + 1]
    at = argv.index("-c") if "-c" in argv else -1
    if at >= 0 and at + 3 < len(argv) and argv[at + 1] == MODULE_BOOTSTRAP:
        return argv[at + 3]
    return argv[0]


def get_package_dir() -> str | None:
    """The folder that holds this process's `probe` package, or None where this file is not in one
    (the tap's copy)."""
    here = os.path.abspath(__file__)
    package = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    if os.path.basename(package) != "probe" or not os.path.isfile(os.path.join(package, "__init__.py")):
        return None
    return os.path.dirname(package)


class Ensured:
    """What `ensure` did."""

    RUNNING = "running"  # a service answered
    SPAWNED = "spawned"  # none did; this call started one
    #: One is starting: another caller spawned it moments ago, or the OS starts it (D19).
    STARTING = "starting"
    BACKOFF = "backoff"  # MAX_STARTS in START_WINDOW_S already: not again yet
    #: No interpreter to start it with, the OS would not start it, or (fenced) no drop folder.
    UNAVAILABLE = "unavailable"
    #: `probe uninstall` runs (its barrier is LIVE: `uninstall_barrier`). None started.
    UNINSTALLING = "uninstalling"
    #: `min_version` was asked and an older service answers that was not replaced (D15): it
    #: refused to stop (an update or an action runs), what would start is older too, or this
    #: caller is fenced (it never stops the service). It still serves.
    OLDER = "older"


# -- the uninstall barrier (plan clean-uninstall-reinstall, build contract) ------
#
# `probe uninstall` writes `<state dir>/uninstall/barrier.json`; while it is
# LIVE nothing of Probe's starts or updates anything: `ensure` (UNINSTALLING),
# the service's own start, the guard, the keeper, `write_runtime`, a daemon
# worker's start, and every installer. ONE reader decides LIVE / STALE:
# `probe.shared.updates.uninstall_barrier` (stdlib). This file is also the tap's copy,
# which has no `probe` to import: there the file being present is enough
# (conservative: nothing parsed, nothing cleared; the CLI's reader clears a
# stale one).

UNINSTALLING_MESSAGE = "Probe is being uninstalled on this computer; nothing of Probe starts until that finishes"
#: The commands that finish an uninstall that stopped halfway (`get_command_word` decides).
FINISHING_COMMANDS = frozenset({"uninstall", "repair"})
#: `probe`'s global options that take a value (`cli/main.py` `_root`): skipped before the command.
_VALUED_GLOBALS = ("--base-url", "--spool-dir")


def get_command_word(argv: list[str]) -> str | None:
    """The command `probe <argv>` names, past its global options (`--base-url X`, `--sync`, ...)."""
    is_value_next = False
    for token in argv:
        if is_value_next:
            is_value_next = False
            continue
        if token in _VALUED_GLOBALS:
            is_value_next = True
            continue
        if token.startswith("-"):
            continue
        return token
    return None


#: Set on the one service `ensure` starts for `probe uninstall` or `probe repair` after an
#: uninstall stopped halfway (its barrier LIVE, its owner gone): those two finish it, and run in
#: the service like every `probe` (service-only A2). Nothing else starts.
FINISHING_UNINSTALL_ENV = "PROBE_SERVICE_FINISHING_UNINSTALL"
#: "never": this process starts no service, by any route (the daemon's jailed commands, D13). Inside a jail
#: `/proc/self/status` is unreadable, so `_is_like_its_ancestors` alone would read it as unconfined.
SERVICE_START_ENV = "PROBE_SERVICE_START"


def uninstall_barrier() -> dict | None:
    """The uninstall barrier's record when it is LIVE, else None (none, a
    stale one, or one out of a fallback root's reach). `{}` for a LIVE one nothing could be read of. Never raises."""
    try:
        os.stat(paths.uninstall_barrier_path())
    except FileNotFoundError:
        return None  # the common path: one failed stat, nothing imported
    except OSError:
        pass
    if paths.is_uninstall_mark_out_of_reach():
        return None
    reader = None
    # The old name is a CLI from before agent:12, which the tap's copy of this file can sit beside.
    for name in ("probe.shared.updates.uninstall_barrier", "probe._shared.uninstall_barrier"):  # restructure-guard-ok
        try:
            reader = importlib.import_module(name)
            break
        except ImportError:
            continue
    if reader is None:
        return {}
    try:
        data = reader.read()
        return data if data is not None and reader.state(data) == reader.State.LIVE else None
    except Exception:  # noqa: BLE001 -- a broken barrier reads as an uninstall running
        return {}


def is_retired(*, should_clear_stale: bool = False) -> bool:
    """Probe refused this machine's login for good (alerting audit T6, `probe.foundation.retired_mark`):
    only a person's `probe` command starts a service, which runs commands only, until a new sign-in.
    `should_clear_stale` (the machine's own service only) removes a mark an earlier login left. Never raises.
    The tap's copy, with no `probe` to import, reads the mark being there as enough."""
    try:
        os.stat(paths.get_retired_mark_path())
    except FileNotFoundError:
        return False  # the common path: one failed stat, nothing imported
    except OSError:
        pass
    try:
        reader = importlib.import_module("probe.sdk.settings.key_refusal")
    except ImportError:
        return True
    try:
        return bool(reader.is_login_retired(should_clear_stale=should_clear_stale))
    except Exception:  # noqa: BLE001 -- a mark that cannot be judged keeps the machine retired
        return True


def is_off_here() -> bool:
    """Is a retired computer off by its own uninstall, its login never refused? Never raises; False in the tap's copy,
    which has no `probe` to import."""
    try:
        return bool(importlib.import_module("probe.foundation.retired_mark").is_uninstalled_here())
    except Exception:  # noqa: BLE001 -- the refused-login words then
        return False


# -- starting the service ------------------------------------------------------

#: Services this process spawned, polled on every later `ensure` so a
#: long-lived spawner (a tap) reaps the exited ones instead of keeping zombies.
_children: list = []


def _reap() -> None:
    for child in list(_children):
        if child.poll() is not None:
            _children.remove(child)


def runtime_python() -> str | None:
    """The CLI's interpreter: runtime.json's, else the uv tool env's, else None."""
    candidates = []
    try:
        data = json.loads(paths.runtime_path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("python"), str):
            candidates.append(paths.find_this_machines_python(data["python"]))
    except (OSError, ValueError):
        pass
    candidates.append(str(paths.fallback_python()))
    for candidate in candidates:
        if _is_runnable(candidate):
            return candidate
    return None


def get_cli_python() -> str | None:
    """This machine's CLI install's interpreter (H-3): runtime.json's when it names this machine (or
    no machine: an older CLI's record) and runs here, else the uv tool env's. None where no CLI is
    installed here: a pip-only box, or a shared home whose runtime.json is another machine's. Under
    a root of its own (PROBE_SERVICE_ROOT: a read-only home, or beside an older service, C1) only
    that root's runtime.json counts: the uv tool env there is the older CLI the SDK moved away from."""
    try:
        data = json.loads(paths.runtime_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and isinstance(data.get("python"), str):
        machine, python = data.get("machine"), paths.find_this_machines_python(data["python"])
        if machine not in (None, paths.install_key()) and python == data["python"]:
            return None  # another machine's CLI, on a home both share
        if _is_runnable(python):
            return python
    if os.environ.get(paths.SERVICE_ROOT_ENV) or paths.get_root_override():
        return None
    fallback = str(paths.fallback_python())
    return fallback if _is_runnable(fallback) else None


def _is_runnable(path: str) -> bool:
    return os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK) and paths.has_its_probe(path)


def write_runtime(python: str, cli_version: str, *, root: Path | None = None, **notes: bool) -> bool:
    """Record the CLI's interpreter for every client (the CLI calls this at start), with what else is known of it.

    Cheap when nothing changed: one small read. True when the file was written.
    """
    if uninstall_barrier() is not None:
        return False  # Probe is being uninstalled: nothing of it is recorded again
    # abspath, never realpath: a venv's python is a symlink to the base
    # interpreter, and resolving it would lose the venv.
    # The machine it was written on: on a home several machines share, another one's CLI is not
    # this machine's install (`get_cli_python`).
    wanted = {"python": os.path.abspath(python), "cli_version": cli_version, "machine": paths.install_key(), **notes}
    target = paths.runtime_path() if root is None else root / paths.RUNTIME_NAME
    try:
        if json.loads(target.read_text(encoding="utf-8")) == wanted:
            return False
    except (OSError, ValueError):
        pass
    paths.private_dir(target.parent)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
            json.dump(wanted, handle)
        os.replace(tmp, target)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
    return True


def _clean_env() -> dict:
    env = {name: os.environ[name] for name in ENV_ALLOWLIST if name in os.environ}
    override = paths.get_root_override()
    if override:
        env[paths.SERVICE_ROOT_ENV] = override  # this process's own state root (`paths.set_root`)
    env.setdefault("HOME", str(paths.home()))
    env.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    return env


def _read_starts(now: float) -> list:
    """The spawns recorded in the last START_RECORD_S (MAX_STARTS counts only START_WINDOW_S's)."""
    try:
        data = json.loads(paths.starts_path().read_text(encoding="utf-8"))
        starts = data.get("starts") if isinstance(data, dict) else None
    except (OSError, ValueError):
        starts = None
    kept = []
    for entry in starts or []:
        if isinstance(entry, dict) and isinstance(entry.get("at"), (int, float)):
            if now - float(entry["at"]) < START_RECORD_S:
                kept.append(entry)
    return kept


def get_last_spawn() -> dict | None:
    """The newest spawn recorded (`{"at", "pid", "start"}`) in the last START_RECORD_S, or None."""
    starts = _read_starts(time.time())
    return starts[-1] if starts else None


def is_spawn_starting(spawn: dict | None, now: float) -> bool:
    """Is `spawn` (a `get_last_spawn` record) still starting: younger than SPAWN_SETTLE_S, its process running?"""
    if not isinstance(spawn, dict) or now - float(spawn.get("at", 0)) >= SPAWN_SETTLE_S:
        return False
    return is_spawn_running(spawn)


def is_spawn_running(spawn: dict) -> bool:
    """Does the process `spawn` names still run (that process: its start time, when recorded, rules out a reused pid)?"""
    pid, started = spawn.get("pid"), spawn.get("start")
    if isinstance(pid, int) and isinstance(started, str) and started:
        found = procid.alive(pid, started)
        if found is not None:
            return found
    return _pid_runs(pid)


def _write_starts(starts: list) -> None:
    target = paths.starts_path()
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
            json.dump({"starts": starts}, handle)
        os.replace(tmp, target)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def forget_start(*pids: int) -> None:
    """A service restarting on purpose (an update, a newer tap) takes its own
    start out of the count: only a service that dies backs `ensure` off
    (MAX_STARTS). Without it an update's restart and the tap restart right
    after it left the next start refused for most of a minute, and every hook
    meanwhile found no service. Never raises."""
    try:
        paths.ensure_dirs()
        fd = os.open(paths.start_lock_path(), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        return
    try:
        if not _lock(fd, time.monotonic() + START_LOCK_WAIT_S):
            return
        starts = _read_starts(time.time())
        kept = [entry for entry in starts if entry.get("pid") not in pids]
        if len(kept) != len(starts):
            _write_starts(kept)
    finally:
        os.close(fd)  # releases start.lock


def _pid_runs(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        return False
    if not procid.exists(pid):
        return False
    return procid.start_time(pid) is not None  # a zombie we spawned does not run


#: A child that outlives its parent and never gets its terminal's Ctrl-C: its own session.
_DETACHED: dict = {"start_new_session": True}


def is_uninstall_orphaned() -> bool:
    """Is the uninstall barrier LIVE with its owner gone: an uninstall that stopped halfway, which
    only `probe uninstall` or `probe repair` may finish? Never raises."""
    try:
        reader = importlib.import_module("probe.shared.updates.uninstall_barrier")
        data = reader.read()
        if data is None or data.get(reader._UNREADABLE) or not isinstance(data.get("pid"), int):  # noqa: SLF001
            return False  # nothing to tell its owner by: still running, as far as anyone can say
        return reader.state(data) == reader.State.LIVE and not reader._owner_runs(data)  # noqa: SLF001
    except Exception:  # noqa: BLE001 -- the tap's copy has no reader: never
        return False


#: The loader's variables the SDK's interpreter may need to run at all (a conda or module-loaded
#: Python on a cluster): a delivery service, started on that interpreter, keeps them (H-4).
LOADER_ENV_PREFIXES = ("LD_", "DYLD_")


def _spawn(python: str, module: str = MACHINE_MODULE, package_dir: str | None = None,
           extra_env: dict | None = None) -> int:
    log_fd = os.open(
        paths.log_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600
    )
    try:
        spawn = dict(
            stdin=subprocess.DEVNULL,
            stdout=log_fd,
            stderr=log_fd,
            cwd=str(paths.service_dir()),
            env={**_clean_env(), **(extra_env or {})},
            close_fds=True,
            **_DETACHED,
        )
        argv = build_module_argv(python, module, [], package_dir)
        child = subprocess.Popen(argv, **spawn)  # noqa: S603 -- the CLI's or the SDK's interpreter, our module
    finally:
        os.close(log_fd)
    _children.append(child)
    return child.pid


def _is_like_its_ancestors() -> bool:
    """Linux: is this process confined as the oldest process of this user above it is (its agent,
    its login shell, a container's first process of this user)? A seccomp filter, no_new_privs, or
    a mount or user namespace of its own that one lacks is a sandbox around this process, and a
    service spawned here would inherit it (round 3, M-d): then nothing is spawned. Unknown: yes.
    KNOWN GAP: a Landlock domain shows in none of these; and inside a pid namespace of its own the
    walk ends at that namespace's first process."""
    if not sys.platform.startswith("linux"):
        return True
    mine, ancestor = _get_confinement(os.getpid()), _get_oldest_ancestor()
    if mine is None or ancestor is None:
        return True
    theirs = _get_confinement(ancestor)
    return theirs is None or theirs == mine


def _get_confinement(pid: int) -> tuple | None:
    """(Seccomp, Seccomp_filters, NoNewPrivs, mount namespace, user namespace) of `pid`; None unreadable."""
    try:
        fields = {}
        with open(f"/proc/{pid}/status", encoding="utf-8") as handle:
            for line in handle:
                key, _, value = line.partition(":")
                fields[key] = value.strip()
        return (fields.get("Seccomp"), fields.get("Seccomp_filters"), fields.get("NoNewPrivs"),
                os.readlink(f"/proc/{pid}/ns/mnt"), os.readlink(f"/proc/{pid}/ns/user"))
    except OSError:
        return None


def _get_oldest_ancestor() -> int | None:
    """The oldest process of this user above this one (by parent pid), or None when there is none."""
    uid, pid, found, seen = str(os.getuid()), os.getppid(), None, set()
    while pid > 1 and pid not in seen and len(seen) < 64:
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/status", encoding="utf-8") as handle:
                fields = dict(line.partition(":")[::2] for line in handle)
        except OSError:
            break
        if fields.get("Uid", "").split()[:1] != [uid]:
            break
        found = pid
        try:
            pid = int(fields.get("PPid", "0").strip())
        except ValueError:
            break
    return found


def _has_no_new_privs() -> bool:
    """Linux: does this process run with no_new_privs (`NoNewPrivs: 1`)? Elsewhere, no."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            return any(line.split(":", 1)[1].strip() == "1" for line in handle if line.startswith("NoNewPrivs:"))
    except OSError:
        return False


def _lock(fd: int, deadline: float) -> bool:
    while True:
        if paths.try_lock(fd):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def ensure(*, wait: float = 0.0, min_version: str | None = None, is_finishing_uninstall: bool = False,
           sdk_python: str | None = None, package_dir: str | None = None, starter_env: dict | None = None,
           replacing: dict | None = None, is_command: bool = False, is_private: bool = False) -> str:
    """Make sure a service runs (an `Ensured` value). Never raises.

    Where this machine's activation units are and name this host (`paths.get_activation_unit()`,
    D19) the OS starts it: this asks the OS, and spawns only when the OS will not (no user manager
    answers: a home shared between machines, a container). Elsewhere (a container, a training box)
    this spawns `python -I -m probe.service` detached. A fenced caller (a sandbox refused the socket, or hides
    its folder) never starts one: its hello in the drop folder does (`_ensure_fenced`). `wait` > 0 waits that long
    for it to answer (`probe service start`); hooks and taps pass nothing and go on at once.
    `min_version`: an older service is stopped and a current one started (D15), else OLDER.
    `PROBE_SERVICE_START=never` (SERVICE_START_ENV): nothing is spawned, activated or stopped: RUNNING when
    one answers, else UNAVAILABLE.
    `replacing`: the `service.hello` answer of a running service that cannot serve this caller (it
    answered `-32601` to a method this release has). While the service on the socket is still that
    one (its `pid` and `started_at`), it is stopped and one started whatever any version says
    (runtime.json's may be stale after an upgrade in place), else OLDER (it refused to stop, or did
    not exit). Any other service (a successor another caller started, or the one this call started
    because that one had gone) is used as it is: RUNNING, never stopped.
    While `probe uninstall` runs (`uninstall_barrier`): UNINSTALLING, nothing started or written --
    but for `probe uninstall` / `probe repair` (`is_finishing_uninstall`) after an uninstall stopped
    halfway (its owner gone): they finish it, in a service started for them (FINISHING_UNINSTALL_ENV).
    While Probe refuses this machine's login for good (`is_retired`, T6): UNAVAILABLE, nothing
    reached, started or activated -- but for a person's `probe` command (`is_command`: the shim, the
    installer's `probe service start`), whose service runs commands only, so a sign-in can run.
    `sdk_python` (the SDK's own interpreter, its `probe` in `package_dir`): where this machine has
    a CLI install (`get_cli_python`) the SDK starts the machine service like any client (H-3); only
    where it has none does it spawn the public delivery service on its own interpreter
    (`DELIVERY_MODULE`, plan D9, D28), with its loader variables (H-4) and `starter_env` (M-5).
    `is_private`: the root is one SDK process's own (`handoff.use_own_service`): spawned however confined.
    """
    _reap()
    is_finishing = False
    if uninstall_barrier() is not None:
        if not (is_finishing_uninstall and is_uninstall_orphaned()):
            return Ensured.UNINSTALLING
        is_finishing = True
    if not is_command and is_retired():
        return Ensured.UNAVAILABLE
    reached = _reach(0.5)
    if os.environ.get(SERVICE_START_ENV) == "never":
        return Ensured.RUNNING if reached == Ensured.RUNNING else Ensured.UNAVAILABLE  # never spawn or activate
    if reached == _FENCED:
        return _ensure_fenced(wait, min_version)
    spawn_args = {"sdk_python": sdk_python, "package_dir": package_dir, "starter_env": starter_env}
    outcome = Ensured.RUNNING if reached else _start(wait, is_finishing, spawn_args, is_private=is_private)
    if replacing is not None:
        # Only a service that was there when this call came can be the one that refused.
        return _replace_older(min_version, wait, refusing=replacing) if reached else outcome
    if min_version and outcome == Ensured.RUNNING:
        return _replace_older(min_version, wait)
    return outcome


#: `_reach`: a sandbox refused this process the socket (EPERM/EACCES at `socket()` or `connect()`).
_FENCED = "fenced"


def _reach(timeout: float) -> str | None:
    """RUNNING when something listens on the socket, _FENCED when a sandbox refuses it to this
    process (EPERM / EACCES) or hides this machine's folder from it (`is_folder_hidden`), else None. A private-folder
    refusal (a PermissionError with no errno) is None."""
    try:
        Connection.open(timeout).close()
    except PermissionError as exc:
        return _FENCED if exc.errno in (errno.EPERM, errno.EACCES) or is_folder_hidden() else None
    except OSError:
        return _FENCED if is_folder_hidden() else None
    return Ensured.RUNNING


def is_folder_hidden() -> bool:
    """Has a sandbox hidden this machine's service folder from this process? It mounts something
    else over it (an empty tmpfs): the folder is on another device than the folder holding it. A
    machine no service ran on yet has no folder at all, and that one spawns."""
    try:
        return os.stat(paths.service_dir()).st_dev != os.stat(paths.root_dir()).st_dev
    except OSError:
        return False


def _is_spawnable(*, is_private: bool = False) -> bool:
    """May this process spawn the service (`_start`)? A private one always; else not with
    no_new_privs where this machine's units are on disk, matching this host or not (L4), and only
    when it is confined as its ancestors are."""
    has_units = paths.get_activation_unit(must_match_host=False) is not None
    return is_private or (not (has_units and _has_no_new_privs()) and _is_like_its_ancestors())


def _start(wait: float, is_finishing: bool = False, spawn_args: dict | None = None, *, is_private: bool = False) -> str:
    """No service answers: the OS starts it (`_activate`) where this machine's units are and their
    `ConditionHost=` names this host, else (or when the OS will not) one spawn; then, with `wait`,
    its first answer. A process with no_new_privs never spawns one where the units are on disk at
    all, matching or not (L4: it may be in a Landlock domain no check sees, and its service would be
    too); where none are (a container, a training box: every process has it) it does. Both gates
    guard the machine's shared service: a `is_private` one serves only the process that starts it,
    inside its confinement (D31's `is_confined_unlike_this_service`)."""
    is_activated = paths.get_activation_unit() is not None
    # The finisher of a halfway uninstall is always spawned with its mark: an activated service
    # carries none and would exit at once under the live barrier.
    outcome = _activate() if is_activated and not is_finishing else Ensured.UNAVAILABLE
    if outcome == Ensured.UNAVAILABLE and _is_spawnable(is_private=is_private):
        outcome = _spawn_once(is_finishing, **(spawn_args or {}))
    if wait > 0 and outcome in (Ensured.SPAWNED, Ensured.STARTING):
        asked = time.monotonic()
        while time.monotonic() < asked + wait:
            probe = connect(0.5)
            if probe is not None:
                probe.close()
                return Ensured.RUNNING
            time.sleep(get_poll_s(asked))
    return outcome


def get_poll_s(asked: float) -> float:
    """The pause before a waiting caller's next look for an answer, its wait begun at `asked` (monotonic s)."""
    return FAST_POLL_S if time.monotonic() - asked < FAST_POLL_FOR_S else SLOW_POLL_S


def _spawn_once(is_finishing: bool = False, *, sdk_python: str | None = None, package_dir: str | None = None,
                starter_env: dict | None = None) -> str:
    """One detached spawn under start.lock, rate-limited (MAX_STARTS in START_WINDOW_S): the machine
    service (one that finishes a halfway uninstall carries FINISHING_UNINSTALL_ENV), or for an SDK
    where this machine has no CLI install the public delivery service."""
    try:
        paths.ensure_dirs()
        fd = os.open(paths.start_lock_path(), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        return Ensured.UNAVAILABLE
    try:
        if not _lock(fd, time.monotonic() + START_LOCK_WAIT_S):
            return Ensured.STARTING
        probe = connect(0.5)
        if probe is not None:
            probe.close()
            return Ensured.RUNNING
        now = time.time()
        starts = _read_starts(now)
        if is_spawn_starting(starts[-1] if starts else None, now):
            return Ensured.STARTING
        if sum(1 for entry in starts if now - float(entry["at"]) < START_WINDOW_S) >= MAX_STARTS:
            return Ensured.BACKOFF
        python, module, extra = runtime_python(), MACHINE_MODULE, None
        if sdk_python is not None:
            cli = get_cli_python()
            if cli is not None:
                python = cli
            else:
                python, module = (sdk_python if os.path.isabs(sdk_python) else None), DELIVERY_MODULE
                extra = {**{name: value for name, value in os.environ.items()
                            if name.startswith(LOADER_ENV_PREFIXES)}, **(starter_env or {})}
        if python is None:
            return Ensured.UNAVAILABLE
        try:
            if is_finishing:
                extra = {**(extra or {}), FINISHING_UNINSTALL_ENV: "1"}
            pid = _spawn(python, module, package_dir if module == DELIVERY_MODULE else None, extra)
        except OSError:
            return Ensured.UNAVAILABLE
        started = procid.start_time(pid)  # with the pid, the process's identity (`is_spawn_running`)
        starts.append({"at": now, "pid": pid, **({"start": started} if started else {})})
        _write_starts(starts)
        return Ensured.SPAWNED
    finally:
        os.close(fd)  # releases start.lock


def get_manager_env() -> dict:
    """The environment `systemctl --user` needs to find this user's manager: a service or hook
    may run without XDG_RUNTIME_DIR or the session bus, filled in from `/run/user/<uid>`."""
    env = dict(os.environ)
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    with contextlib.suppress(OSError):
        if os.path.isdir(runtime) and os.stat(runtime).st_uid == os.getuid():
            env["XDG_RUNTIME_DIR"] = runtime
            bus = os.path.join(runtime, "bus")
            if "DBUS_SESSION_BUS_ADDRESS" not in env and os.path.exists(bus):
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    return env


def _run_manager(argv: list) -> int:
    """`systemctl` / `launchctl`'s exit status; -1 when it would not run."""
    try:
        return subprocess.run(argv, capture_output=True, timeout=MANAGER_TIMEOUT_S, check=False,  # noqa: S603
                              stdin=subprocess.DEVNULL, env=get_manager_env()).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def _activate() -> str:
    """Ask the OS to listen on the service's socket and drop folder (the units were never started
    since a service `ensure` spawned wrote them, H2, or were stopped, or failed): systemd resets a
    failed socket or path unit, starts both, and restarts the socket when nothing listens after;
    launchd kicks the agent, loading it first when it is not. STARTING (the OS starts the service
    on the next connection), else UNAVAILABLE: no user manager answers, or it would not start
    them (the caller then spawns one)."""
    if sys.platform == "darwin":
        domain, label = f"gui/{os.getuid()}", paths.get_activation_label()
        if _run_manager(["launchctl", "kickstart", f"{domain}/{label}"]) != 0:
            _run_manager(["launchctl", "bootstrap", domain, str(paths.get_activation_path())])
            if _run_manager(["launchctl", "kickstart", f"{domain}/{label}"]) != 0:
                return Ensured.UNAVAILABLE
        return Ensured.STARTING
    name = paths.get_activation_name()
    units = [f"{name}.socket", f"{name}.path"]
    if _run_manager(["systemctl", "--user", "show-environment"]) != 0:
        return Ensured.UNAVAILABLE
    _run_manager(["systemctl", "--user", "reset-failed", *units])
    if _run_manager(["systemctl", "--user", "start", *units]) != 0:
        return Ensured.UNAVAILABLE
    if _reach(0.5) is None:
        if _should_restart_socket():
            if _run_manager(["systemctl", "--user", "restart", units[0]]) != 0:
                _save_socket_restart(SOCKET_RESTART_FAILED)
                return Ensured.UNAVAILABLE
        elif _has_socket_restart_failed():
            return Ensured.UNAVAILABLE  # the last one failed this minute: the caller spawns one
    return Ensured.STARTING


def _should_restart_socket() -> bool:
    """May `_activate` restart the socket unit nothing answers on? Never while the service holding
    `service.lock` still runs (slow, not dead: the next connection reaches it), and at most once per
    SOCKET_RESTART_EVERY_S otherwise (D7). Never raises."""
    if _is_holder_alive():
        return False
    import fcntl  # noqa: PLC0415 -- POSIX only, and only systemd's path comes here

    try:
        folder = paths.service_dir()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(folder / SOCKET_RESTART_NAME, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        return False  # no stamp, no restart: an unwritable folder never turns this into a restart storm
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # two callers at once: the one holding it restarts
        info, now = os.fstat(fd), time.time()
        if info.st_size and 0 <= now - info.st_mtime < SOCKET_RESTART_EVERY_S:
            return False
        os.ftruncate(fd, 0)
        os.write(fd, SOCKET_RESTART_ASKED)
        os.utime(fd, (now, now))
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def _save_socket_restart(outcome: bytes) -> None:
    """Write how the restart `_should_restart_socket` allowed went (its stamp's text). Never raises."""
    with contextlib.suppress(OSError):
        path = paths.service_dir() / SOCKET_RESTART_NAME
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.write(fd, outcome)
            now = time.time()
            os.utime(fd, (now, now))
        finally:
            os.close(fd)


def _has_socket_restart_failed() -> bool:
    """Did the socket restart of the last SOCKET_RESTART_EVERY_S fail, with no live lock holder?"""
    try:
        path = paths.service_dir() / SOCKET_RESTART_NAME
        is_recent = 0 <= time.time() - path.stat().st_mtime < SOCKET_RESTART_EVERY_S
        return is_recent and path.read_bytes() == SOCKET_RESTART_FAILED and not _is_holder_alive()
    except OSError:
        return False


def _is_holder_alive() -> bool:
    """Does the process `service.lock` names (`<pid> <start time>`, `main._name_holder`) still run? One whose
    start time cannot be read counts as running: a restart then waits for it, never kills it."""
    try:
        pid_s, _, started = paths.lock_path().read_text(encoding="utf-8").strip().partition(" ")
        pid = int(pid_s)
    except (OSError, ValueError):
        return False
    if pid <= 1 or pid == os.getpid():
        return False
    if not started.strip():
        return _pid_runs(pid)
    return procid.alive(pid, started.strip()) is not False


def _ensure_fenced(wait: float, min_version: str | None) -> str:
    """A fenced caller: a hello through the drop folder, for which the OS starts the service
    (systemd's `.path`, launchd's `QueueDirectories`); nothing is spawned or stopped from inside
    a fence (D19). RUNNING, OLDER (below `min_version`), STARTING (asked, no answer yet), or
    UNAVAILABLE (no drop folder; or the tap's copy of this file, which has no drop client)."""
    try:
        transports = importlib.import_module("probe.foundation.service_api.transports")
    except ImportError:
        return Ensured.UNAVAILABLE
    try:
        channel = transports.DropTransport().connect(max(wait, FENCED_HELLO_S), client=Client.CLI,
                                                     client_version="unknown")
        hello = channel.call(Method.HELLO)
    except (ConnectionRefusedError, TimeoutError):
        return Ensured.STARTING  # its request reached the folder: the OS starts the service for it
    except (OSError, ServiceError, ValueError):
        return Ensured.UNAVAILABLE
    found = hello.get("service_version") if isinstance(hello, dict) else None
    return Ensured.OLDER if min_version and _is_older(found, min_version) else Ensured.RUNNING


def _replace_older(min_version: str | None, wait: float, *, refusing: dict | None = None) -> str:
    """D15: a service older than `min_version` is asked to stop, and a current one started once
    it exited. OLDER when it stays: it refused (an update or an action runs), it did not exit in
    STOP_EXIT_WAIT_S, what would start is older too (`_get_start_version`), or nothing here could
    start one (no units that name this host, and this process may not spawn: L4). `refusing` (`ensure`'s
    `replacing`): no version is read; the service is stopped only when it is that one (the stop goes
    on the connection whose hello said so, to that process alone), else RUNNING."""
    try:
        with Connection.open(TIMEOUT_S) as connection:
            hello = connection.hello(Client.CLI, "unknown")
            if refusing is not None:
                if not _is_same_service(hello, refusing):
                    return Ensured.RUNNING  # a successor: never stopped
            elif not _is_older(hello.get("service_version"), min_version):
                return Ensured.RUNNING
            elif _is_older(_get_start_version(), min_version):
                return Ensured.OLDER
            if paths.get_activation_unit() is None and not _is_spawnable():
                return Ensured.OLDER  # nothing here could start its successor: never stop it
            old = hello.get("pid")
            connection.call(Method.STOP)
    except ServiceError:
        return Ensured.OLDER
    except OSError:
        old = None  # it went meanwhile
    deadline = time.monotonic() + STOP_EXIT_WAIT_S
    while _pid_runs(old):
        if time.monotonic() >= deadline:
            return Ensured.OLDER
        time.sleep(0.05)
    return _start(max(wait, START_WAIT_S)) if _reach(0.5) is None else _wait_for_answer(max(wait, START_WAIT_S))


def _is_same_service(hello: dict, refusing: dict) -> bool:
    """Do two `service.hello` answers come from one service process (its `pid` and `started_at`)? Never
    without a valid start time on both: a pid alone may be another service's after a reuse, and
    `true == 1.0` (a malformed hello) is no match (#4312 post-merge review)."""
    sides = [(side.get("pid"), side.get("started_at")) if isinstance(side, dict) else (None, None)
             for side in (hello, refusing)]
    if not all(type(pid) is int and type(started) in (int, float, str) and started != "" for pid, started in sides):
        return False
    (pid, started), (refusing_pid, refusing_started) = sides
    return pid == refusing_pid and type(started) is type(refusing_started) and started == refusing_started


def _wait_for_answer(wait: float) -> str:
    """The OS listens on the path (activation): its next service answers within `wait`, or STARTING."""
    asked = time.monotonic()
    while time.monotonic() < asked + wait:
        with contextlib.suppress(OSError, ServiceError, ValueError):
            with Connection.open(0.5) as connection:
                connection.hello(Client.CLI, "unknown")
                return Ensured.RUNNING
        time.sleep(get_poll_s(asked))
    return Ensured.STARTING


def _get_start_version() -> str | None:
    """The release that would start: the python this machine's activation unit runs, asked
    (M3: the unit names the tool path's python, which need not be runtime.json's), else
    runtime.json's `cli_version`. None: unknown."""
    unit = paths.get_activation_unit()
    python = _get_unit_python(unit) if unit is not None else None
    if python is None:
        return _get_runtime_version()
    try:
        done = subprocess.run([python, "-I", "-c", "import probe; print(probe.__version__)"],  # noqa: S603
                              capture_output=True, text=True, timeout=MANAGER_TIMEOUT_S, check=False,
                              stdin=subprocess.DEVNULL, env=_clean_env())
    except (OSError, subprocess.SubprocessError):
        return None
    found = done.stdout.strip()
    return found if done.returncode == 0 and found else None


def _get_unit_python(unit) -> str | None:
    """The interpreter an activation unit runs: the `.service` beside a systemd `.socket`
    (`ExecStart="<python>" ...`), launchd's `ProgramArguments[0]`."""
    try:
        if unit.suffix == ".plist":
            import plistlib

            argv = plistlib.loads(unit.read_bytes()).get("ProgramArguments") or []
            return argv[0] if argv and isinstance(argv[0], str) else None
        text = unit.with_suffix(".service").read_text(encoding="utf-8")
    except (OSError, ValueError, AttributeError):
        return None
    found = re.search(r'^ExecStart="((?:[^"\\]|\\.)*)"', text, re.MULTILINE)
    if found is None:
        return None
    return found.group(1).replace('\\"', '"').replace("\\\\", "\\").replace("%%", "%").replace("$$", "$")


def _get_runtime_version() -> str | None:
    """runtime.json's `cli_version`: the release `ensure` starts (None: unknown)."""
    try:
        found = json.loads(paths.runtime_path().read_text(encoding="utf-8")).get("cli_version")
    except (OSError, ValueError, AttributeError):
        return None
    return found if isinstance(found, str) else None


def _get_release(version: object) -> tuple | None:
    """`0.398.0` (or `0.398.0.dev3+g1`) -> (0, 398, 0); None for anything else."""
    found = re.match(r"(\d+(?:\.\d+)*)", version) if isinstance(version, str) else None
    return tuple(int(part) for part in found.group(1).split(".")) if found else None


def _is_older(found: object, wanted: object) -> bool:
    """Is `found` a release older than `wanted`? Unknown either way: no."""
    have, need = _get_release(found), _get_release(wanted)
    return have is not None and need is not None and have < need

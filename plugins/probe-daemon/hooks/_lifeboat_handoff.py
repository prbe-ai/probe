"""The hand-off: download the newest Probe CLI, then run the rest of the update in ITS code.

FROZEN. This file is digest-pinned by `agent/tests/test_handoff_frozen.py`:
it is the one piece of updater code a newer release cannot replace on a
machine that is already stuck, so a change to it is deliberate. To change it,
raise HANDOFF_VERSION and re-pin the digest (the test says how).

Why it exists (plan "Fool-proof automatic updates", A1/B1). An update used to
run every step in the INSTALLED release's code, so a bug in that release's
updater (a plugin step that raised, a hang, an install it could not do) could
only be fixed by a person. Now the old code does exactly two things -- find the
newest release and download it beside the running one -- and then replaces
itself (`os.execve`, the same pid) with the NEW release's
`python -I -m probe.core.run update`, which switches the CLI and updates
everything else (`probe.core.adopt`). A bug in today's updater is fixed by
shipping a newer release.

The same file runs in two places:

    stage 1   inside a release: every update entry calls `stage1(trigger)`
              first (`probe.core.adopt.begin`), before any other updater code.
              "current" (or any answer that is not a hand-off) returns to the
              caller, which goes on in-process as before.
    lifeboat  outside every release: copies under
              ~/.local/state/probe/lifeboat/{current,known-good}/handoff.py,
              run by `lifeboat.sh` with whatever Python works. It installs
              the newest release on a machine that has been behind for 12 h by
              its own clock (5 min, when its service was asked for a check and
              still has not answered). Since HANDOFF_VERSION 3 it also rebuilds
              an active env that is broken whatever its version (gone, no
              Python, or it does not import what its release has:
              `Layout.broken`), when the service has stayed silent 5 min
              after an ask, beside it (a generation folder, `<version>+g<N>`,
              when the version's own is taken), and hands that the update
              (`Act.BROKEN_ENV`), as a release new enough to take it over
              (ADOPT_SINCE) only. It never switches back: that is the
              guard's, in release code.

Neither one does anything while an uninstall is LIVE (`uninstalling`).

Modes:

    python -I -S handoff.py --selftest              exit 0: it parses and its imports load
    python -I handoff.py --stage1 --trigger T [--reason R]
    python -I handoff.py --lifeboat --trigger keeper|session|cli

    exit 0 normal (nothing to do, or done), 1 a hand-off that failed (logged),
    3 an internal error of its own (the wrapper then tries known-good).

Files (all under S = ~/.local/state/probe and L = S/lifeboat, never moved by XDG_STATE_HOME):

    L/env.json     written by RELEASE code; read here (`read_env`)
    L/state.json   written ONLY here, lifeboat mode: its own clocks
    L/acted.json   a lifeboat rescue's record, in steps: `attempted` and `failed` here,
                   `rescued`/`refused` by the release it exec'd, `kept`/`switched_back` by
                   its guard; the service reports it once it is final
    L/wheels/      the Probe wheels as fetched (`<real name>.whl`, `<real name>.whl.part`),
                   and `target.json`: the version part-way fetched (`find_kept_target`)
    L/rebuilds.json  written ONLY by a rescue's stage 1: fresh copies of the active
                     version that did not start, held off 24 h (`hold_rebuild`)
    S/uninstall/barrier.json           read: an uninstall that runs (`uninstalling`)
    <versions_root>/install.lock       the one install lock (`fcntl.flock`)
    <versions_root>/install.lock.json  its holder: {"pid", "start", "cmd", "at", "mono"}
    <versions_root>/install.lock.lease the holder across hosts:
                                       {"host", "boot", "pidns", "machine", "pid", "start", "at"}
    <versions_root>/active.json        read: the active, rejected and `dropped_with`
    <versions_root>/<v>/probe-research       a release's env, as the hand-off installs it
    <versions_root>/<v>+g<N>/probe-research  the same release rebuilt (N >= 2): never a
                                             release itself; its version is its dist-info's

The install lock (I8): every install and switch, from any path, holds it.
A waiter waits for a live holder; one that has held it STALE_HOLDER_S (45
min: the service's 30 min update limit + 15) by the wall clock AND awake
(`mono`: a sleeping laptop does not age it), and whose argv is one of our
updates (`holder_kind`: the update child, this file, the CLI's own update),
is stopped: SIGTERM, KILL_GRACE_S, SIGKILL -- to its process group only when
it leads one of its own, else to it alone. The lock fd is handed across the
exec (PROBE_INSTALL_LOCK_FD), so the new release switches under the same
lock without taking it again (`install_lock` is re-entrant).

An install counts only when uv exits 0 and leaves a complete env (its
receipt included), and the new env is exec'd only once its update path
imports (`starts`). A failed install, or an env whose import fails, is
deleted (never the active env) and installed afresh next time; one whose
check could not run (a timeout) is kept for the next try. `--with`
packages are left out only as the last try (`attempts`). Since
HANDOFF_VERSION 4 no try leaves the Python to uv: a retry, and a first try
with nothing pinned, ask for `fallback_python` (FALLBACK_PYTHON when the
caller names none). Since HANDOFF_VERSION 5 a try re-reads the index of both packages
`[all]` installs (`probe-research` and the compiled `probe-research-cli` it pins): with
probe-research's alone, uv's cached probe-research-cli index left a release minutes old
unresolvable ("no version of probe-research-cli==X"). Since HANDOFF_VERSION 6 a try compiles
bytecode (`UV_COMPILE_BYTECODE=1`, before the switch): the new service's first hook events import
`.pyc`, not source. The variable, never `--compile-bytecode`: an older uv ignores an unknown variable
but refuses an unknown flag, which would fail every update. Since HANDOFF_VERSION 7 the two Probe
wheels are fetched first (`fetch_wheels`): resumed with HTTP `Range` across tries and cycles,
checked against the index's sha256, stopped only by STALL_S without a byte (never by a wall cap), and
pinned to uv as direct file requirements under their real names (the receipt then restated as
`==X`, `rewrite_receipt`); uv's own cap is sized for the work left (UV_LOCAL_S). A target part-way
fetched is kept across cycles (`find_kept_target`), and its abandoned files are capped (`prune_wheels`).
Every install says where it stopped (`report`: `failed_step`, `install_s`, `stderr_tail`). The
lifeboat counts "behind" in AWAKE time that resets on progress, acts on it only when the normal
updater's own record (`update.json`) shows it failing or not running, gates "service down" on awake
time since its ask, never rebuilds a version the index no longer has, and writes `acted.json` in
steps (`attempted`, then `failed` here, or `rescued`/`refused` by the release it exec'd).
Since HANDOFF_VERSION 8 the install lock reaches other hosts where flock may not (audit 12-13
F12, T7): a flock can stop at this host (NFS mounted `nolock` or `local_lock=`), and one folder can be
local on one host (the file server) and remote on another, so every holder also claims
`install.lock.lease`, on every filesystem, by an atomic hard link (an exclusive create where the
filesystem has no links). A lease of this host's is judged by its holder's pid and start, one of this
host's earlier boot is gone, and another host's is live until STALE_HOLDER_S after it was written, all
by the file server's clock; a stale one is removed by one waiter at a time (`install.lock.lease.break`),
and only while it is the very file judged, never from under a newer holder. Accepted limits: a holder
stalled past STALE_HOLDER_S (as a local one would be stopped), or a waiter stalled inside a takedown past
LEASE_BREAK_S, can be overtaken; two Macs (no boot id) with one pid and start second share a lease.
An older copy (HANDOFF_VERSION 7 or below) never reads the lease: it takes the flock alone, as before.
Since HANDOFF_VERSION 9 "since this boot began" is read from the kernel's boot clock (`CLOCK_BOOTTIME`),
not `/proc/uptime`, which Sysbox and LXCFS containers fill with their own, shorter uptime. Files are as in v8.
Since HANDOFF_VERSION 10 a self-hosted server can say "run exactly this" (`cli.pinned`, beside `operator: self_hosted`): the pinned release replaces any
other, an older one too (`is_wanted`), and a computer on such a server never asks PyPI what is newest. `state.json`'s
`last_manifest` also says where its answer was read (`source`).

Versions: releases are plain X.Y.Z[.N]; anything else is never newer, and a
generation folder's name (`0.2.0+g2`) is no release: an env's version is read
from its dist-info first, everywhere. Handoff v1 and v2 copies read it the same
way (dist-info first, then a folder name that is a release), so a `+gN` layout
reads right to them too.

Stdlib only, and nothing from `probe`: the lifeboat runs it outside every
release, with `-I -S`.

Test-only environment (nothing else reads these):
    PROBE_HANDOFF_NOW       a unix time: the clock rejected-expiry and the
                            lifeboat's clocks read (default: the real time)
    PROBE_HANDOFF_PYPI_URL  the PyPI JSON URL (default: pypi.org's); its root
                            (`.../pypi`) serves the per-version JSON too
    PROBE_HANDOFF_MONO      a monotonic reading: the lifeboat's awake clock
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: no side-by-side installs there (`installs.usable`)
    fcntl = None  # type: ignore[assignment]

HANDOFF_VERSION = 10

DIST = "probe-research"
#: The compiled CLI `[all]` pins (`probe-research-cli==X`, the split release 0.370.0 on).
CLI_DIST = "probe-research-cli"
VERSIONS_DIRNAME = "probe-versions"
ACTIVE_NAME = "active.json"
LOCK_NAME = "install.lock"
LOCK_RECORD_NAME = "install.lock.json"
#: The install lock's holder across hosts (HANDOFF_VERSION 8).
LEASE_NAME = "install.lock.lease"
#: How often a waiter looks at another host's lease again (a file read on the shared home).
LEASE_POLL_S = 1.0
#: A stale lease's takedown takes milliseconds; a break this old was left by a waiter that died in it.
LEASE_BREAK_S = 60.0
#: `<version>+g<N>`: a release's env rebuilt beside the folder named for it (N >= 2).
GENERATION_MARK = "+g"
FIRST_GENERATION = 2
#: A rebuilt env's `PROBE_HANDOFF_FROM`: `<version>+broken`, a PEP 440 local
#: version (the report and the server take it) that never equals the version
#: rebuilt, so release code reports the rebuild as the change it is.
BROKEN_MARK = "+broken"
#: The first release with `probe.core.adopt`, what a hand-off execs into: an
#: env older than it can take no update over, so it is never rebuilt as
#: itself (`rescue_version`), and its check asks only for what every release
#: has (`Layout.broken`): a healthy 0.320 is not a broken 0.330.
ADOPT_SINCE = "0.328.0"
#: What a new env's update path must import before it is exec'd (`starts`).
UPDATE_MODULES = ("probe.core.run", "probe.core.adopt")
#: What every release imports, however old.
EVERY_RELEASE_MODULES = ("probe",)
#: The `--python` of a retry once the pinned Python failed, and of a first try
#: with none pinned, when the caller (`install_inputs`, env.json) names no
#: `fallback_python`: release code's `installs.PYTHON_REQUEST`. Left to choose,
#: uv took a new Mac's Homebrew 3.15, where the CLI needs Rust (T19, 2026-11-03).
FALLBACK_PYTHON = "3.13"
#: S/uninstall/barrier.json: an uninstall's own record of itself (plan
#: clean-uninstall-reinstall, Build contract). `{"v", "pid", "start", "at",
#: "plan", "phase"}`, written atomically.
BARRIER_DIRNAME = "uninstall"
BARRIER_NAME = "barrier.json"
#: Until these phases end an uninstall has changed nothing it cannot take
#: back: a barrier at one of them whose owner is gone is STALE. Any other
#: phase -- a later one, an unknown one, none -- is LIVE whoever owns it.
BARRIER_STALE_PHASES = ("planned", "stopping", "draining")
#: A barrier that cannot be read is LIVE while its file is this fresh.
UNREADABLE_BARRIER_LIVE_S = 3600
#: L/rebuilds.json (written by a rescue's stage 1 alone): a copy of the
#: ACTIVE version installed afresh that does not start either holds that
#: version off this long -- the next would fail the same way. Nothing else
#: does (a timeout, the network, a missing uv: tried again an hour on).
REBUILDS_NAME = "rebuilds.json"
REBUILD_HOLD_S = 24 * 3600
DEFAULT_BASE_URL = "https://api.research.prbe.ai"
MANIFEST_PATH = "/v1/client-version"
#: The manifest's `operator` on a customer's own server: only that one's `cli.pinned` counts.
SELF_HOSTED = "self_hosted"
PYPI_URL = "https://pypi.org/pypi/probe-research/json"

#: Every network read: the manifest, PyPI.
HTTP_TIMEOUT_S = 5.0
#: At most this much of an answer is read (PyPI's JSON for probe-research was
#: 855,606 bytes on 2026-10-26, and grows with every release).
MAX_ANSWER_BYTES = 32 * 1024 * 1024
#: uv writes it last: an env without it is a half-finished install.
RECEIPT_NAME = "uv-receipt.toml"
#: The new env's import check before the exec (`starts`).
IMPORT_TIMEOUT_S = 30.0
#: One `uv tool install` while the Probe wheels are local (four tries at most: as
#: recorded, on the fallback Python, without the `--with` packages an earlier install
#: left out, without any): resolve, the dependency changes, link and compile, measured
#: 2.7 s on a warm cache. With the wheels NOT local (a private index, a platform no wheel
#: fits) a try may use what is left of the budget: no per-try cap (R5).
UV_LOCAL_S = 240.0
#: Before v7, the one cap of every try (`uv_tool.py` of older releases still reads it).
UV_TIMEOUT_S = 300.0
#: ...and all of them together, at most: the service gives its update child
#: 30 min, and the plugins' and pi's steps come after this one. A uv that
#: TIMES OUT ends the install there (the machine or the network, not the
#: package set): the next update tries again.
INSTALL_BUDGET_S = 600.0
#: The wheel fetch stops when no byte arrives for this long (a stall), never at a wall
#: cap: what it has is kept and the next try or cycle resumes from there.
STALL_S = 60.0
#: A fetch request that failed (reset, 5xx) is asked again this often in a row, at most.
FETCH_RETRIES = 3
FETCH_CHUNK = 64 * 1024
#: L/wheels: its folder, the kept target, and its cap: files of any version but the
#: target go at every fetch, and past this many bytes the oldest go too.
WHEELS_DIRNAME = "wheels"
TARGET_NAME = "target.json"
WHEELS_MAX_BYTES = 400 * 1024 * 1024
#: A target part-way fetched is kept over a newer release this long at most.
TARGET_KEEP_S = 24 * 3600
#: The tail of uv's output an install keeps (`report["stderr_tail"]`).
TAIL_CHARS = 2000
#: What a failed install says it stopped at (`report["failed_step"]`).
STEP_FETCH, STEP_RESOLVE, STEP_INSTALL, STEP_COMPILE, STEP_RECEIPT, STEP_CHECK = (
    "fetch", "resolve", "install", "compile", "receipt", "check")
#: How long a waiter waits for a live holder before it answers busy.
LOCK_WAIT_S = 120.0
LOCK_POLL_S = 0.5
#: A holder this old, running our update, is stopped (UPDATE_TIMEOUT_S 30 min + 15).
STALE_HOLDER_S = 45 * 60
KILL_GRACE_S = 10.0
#: A rejected version is skipped this long (I1).
REJECT_TTL_S = 24 * 3600
#: The lifeboat acts once the machine has been behind this long AWAKE (`count_awake_since`),
#: the clock reset by any progress (the active version moved), and only when the normal
#: updater's record shows it failing or not running (`describe_updater_stuck`).
BEHIND_ACT_S = 12 * 3600
#: ... "failing": this many update cycles in a row ended not ok (`failed_in_a_row`).
UPDATER_FAILED_ACT = 2
#: One lifeboat run adds at most this much awake time (a clock that jumped: never one run's
#: worth of a whole rescue).
AWAKE_STEP_MAX_S = 12 * 3600 - 60
#: The normal updater's record, beside the service (`update.json`), when env.json does not name it.
UPDATE_STATE_NAME = "update.json"
#: ... or, behind with the service silent (keeper runs), once it ASKED the
#: service for a check (`asked_at`) this long ago and it is silent still: the
#: ask starts an idle service, which then updates as usual, and only a
#: service that cannot start is left to the lifeboat.
SERVICE_DOWN_ACT_S = 5 * 60
#: An ask older than this is no answer to wait on: a fresh ask, not a rescue.
ASK_FRESH_S = 30 * 60
#: ... and asks the service for a check this often with no session (keeper runs).
KEEPER_CHECK_S = 6 * 3600
#: The manifest is read at most this often in lifeboat mode.
MANIFEST_EVERY_S = 3600
#: A rescue of the same release is not started again within this long of the last one.
ACT_RETRY_S = 3600
#: A log file past this is started again.
MAX_LOG_BYTES = 1024 * 1024

#: Set on the new release's process: the env it is to switch to (`probe.core.adopt`).
ADOPT_ENV = "PROBE_UPDATE_ADOPT"
#: The install lock's fd, inherited across the exec.
LOCK_FD_ENV = "PROBE_INSTALL_LOCK_FD"
#: What asked for this update: the report's trigger (`lifeboat` from here).
TRIGGER_ENV = "PROBE_HANDOFF_TRIGGER"
#: The version the machine ran before: the report's `cli.before`.
FROM_ENV = "PROBE_HANDOFF_FROM"
#: A JSON list of the `--with` packages the install had to leave out.
DROPPED_WITH_ENV = "PROBE_HANDOFF_DROPPED_WITH"
NOW_ENV = "PROBE_HANDOFF_NOW"
MONO_ENV = "PROBE_HANDOFF_MONO"
PYPI_URL_ENV = "PROBE_HANDOFF_PYPI_URL"
#: A machine that installs from an index of its own: the wheels are never fetched from PyPI.
INDEX_ENV_NAMES = ("UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX", "UV_EXTRA_INDEX_URL", "UV_FIND_LINKS",
                   "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_FIND_LINKS")

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3


class Result:
    """What `stage1` answered (its "result"), when it did not exec."""

    ADOPT = "adopt"  # PROBE_UPDATE_ADOPT is set: the release adopts, nothing is installed
    NOT_MANAGED = "not_managed"  # no uv tool install of the CLI to update side by side
    BUSY = "busy"  # another live updater holds the install lock
    NO_TARGET = "no_target"  # neither the manifest nor PyPI answered
    UNKNOWN_ACTIVE = "unknown_active"  # the active version could not be read
    CURRENT = "current"  # the active one is the release to run (`is_wanted`)
    REJECTED = "rejected"  # the newest release was switched back from < 24 h ago
    INSTALL_FAILED = "install_failed"
    #: Installed, but its import check could not run (a timeout, a kill): kept, tried next time.
    UNCHECKED = "unchecked"
    EXEC_FAILED = "exec_failed"
    #: An uninstall is LIVE (`uninstalling`): nothing was read, locked or installed.
    UNINSTALLING = "uninstalling"
    #: A rescue (`rescue=True`) found the active env starts after all: nothing to rebuild.
    HEALTHY = "healthy"
    #: A rescue's release is held: a fresh rebuild of it did not start < 24 h ago (`hold_rebuild`).
    HELD = "held"
    #: A rescue's only release is older than ADOPT_SINCE: it could take no update over.
    TOO_OLD = "too_old"


class Source:
    """Where `latest_release` read its answer."""

    MANIFEST = "manifest"
    PINNED = "pinned"  # the server's people run exactly this one
    PYPI = "pypi"


class Act:
    """Why a lifeboat run started a rescue: `state.json` `last_act` and
    `acted.json` `reason` (reported as `lifeboat.acted`)."""

    BEHIND = "behind"  # (a) behind for BEHIND_ACT_S by its own clock
    SERVICE_DOWN = "service_down"  # (b) behind, the service silent after an ask
    BROKEN_ENV = "broken_env"  # (d) the active env broken, the service silent after an ask


class Trigger:
    KEEPER = "keeper"
    SESSION = "session"
    CLI = "cli"
    #: What a lifeboat rescue reports (`probe.core.adopt`).
    LIFEBOAT = "lifeboat"


LIFEBOAT_TRIGGERS = (Trigger.KEEPER, Trigger.SESSION, Trigger.CLI)
_RELEASE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")
_EXTRA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")
#: CA bundles tried when the interpreter's own store cannot verify (a python.org
#: build on macOS has none until its `Install Certificates` ran).
_CA_BUNDLES = (
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/opt/homebrew/etc/ca-certificates/cert.pem",
    "/usr/local/etc/ca-certificates/cert.pem",
)
_UV_CANDIDATES = (
    ".local/bin/uv",
    ".cargo/bin/uv",
    "/opt/homebrew/bin/uv",
    "/usr/local/bin/uv",
    "/usr/bin/uv",
)


def _log(message: str) -> None:
    with contextlib.suppress(Exception):
        print(f"probe handoff: {message}", file=sys.stderr, flush=True)


def now() -> float:
    """The clock: PROBE_HANDOFF_NOW when a test sets it, else the real time."""
    raw = os.environ.get(NOW_ENV)
    if raw:
        with contextlib.suppress(ValueError):
            return float(raw)
    return time.time()


def get_awake_clock() -> float:
    """The awake clock (`time.monotonic()`: system-wide since boot on Linux and macOS,
    stopped while the machine sleeps); PROBE_HANDOFF_MONO when a test sets it."""
    raw = os.environ.get(MONO_ENV)
    if raw:
        with contextlib.suppress(ValueError):
            return float(raw)
    return time.monotonic()


# -- versions ----------------------------------------------------------------------


def release(version: object) -> tuple | None:
    """`X.Y.Z[.N]` as a 4-tuple, else None (a pre-release, a local tag, garbage)."""
    if not isinstance(version, str):
        return None
    found = _RELEASE.match(version.strip())
    return tuple(int(part or 0) for part in found.groups()) if found else None


def newer(candidate: object, base: object) -> bool:
    """Is `candidate` a release strictly newer than `base`? Either one not a plain release: no."""
    a, b = release(candidate), release(base)
    return bool(a and b and a > b)


def is_wanted(target: object, active: object, source: str | None = None) -> bool:
    """Is `target` to replace `active`: a newer release, or, `PINNED`, any other one that can take an update over?"""
    if source != Source.PINNED:
        return newer(target, active)
    return bool(release(target) and release(active)) and release(target) != release(active) and takes_over(target)


def find_target(record: dict, latest: object, active: object, source: str | None = None) -> str | None:
    """What an update installs: `latest` when it is wanted, or a newer release this machine already holds part of."""
    if not is_wanted(latest, active, source):
        return None
    return latest if source == Source.PINNED else find_kept_target(record, latest, active) or latest


def generation_of(name: object) -> tuple[str, int] | None:
    """A generation folder's name (`0.2.0+g2`) as `(its release, N)`, else
    None. Only ever read to number the next one (`Layout.next_generation`):
    such a name is never a version (`release` refuses it)."""
    if not isinstance(name, str) or GENERATION_MARK not in name:
        return None
    base, _, number = name.rpartition(GENERATION_MARK)
    if not number.isdigit() or release(base) is None:
        return None
    return base, int(number)


# -- paths and files ---------------------------------------------------------------


def state_root() -> Path:
    """`~/.local/state/probe` (`probe.service.paths.state_dir()`'s rule: never moved by XDG)."""
    return Path.home() / ".local" / "state" / "probe"


def lifeboat_dir() -> Path:
    """`~/.local/state/probe/lifeboat`."""
    return state_root() / "lifeboat"


def barrier_path() -> Path:
    """`~/.local/state/probe/uninstall/barrier.json`: an uninstall's own record."""
    return state_root() / BARRIER_DIRNAME / BARRIER_NAME


def env_path() -> Path:
    return lifeboat_dir() / "env.json"


def state_path() -> Path:
    return lifeboat_dir() / "state.json"


def acted_path() -> Path:
    return lifeboat_dir() / "acted.json"


class ActedState:
    """`acted.json` `state` (v7; a record without one is a v6 copy's: unconfirmed).
    Written here: ATTEMPTED (the rescue began), FAILED (it ended without handing the
    update over: `outcome` is stage 1's result). By the release it exec'd: RESCUED
    (switched) or REFUSED (its check failed). By that release's guard: KEPT or
    SWITCHED_BACK. Only a record past ATTEMPTED and RESCUED is final."""

    ATTEMPTED = "attempted"
    FAILED = "failed"
    RESCUED = "rescued"
    REFUSED = "refused"
    KEPT = "kept"
    SWITCHED_BACK = "switched_back"


def write_acted(record: dict) -> None:
    """`acted.json` (atomically); a write that fails leaves the last one. Never raises."""
    with contextlib.suppress(OSError):
        _write_json(acted_path(), {**record, "handoff": HANDOFF_VERSION})


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    """Atomically, mode 0600; the lifeboat's own folder made 0700."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent == lifeboat_dir():
        with contextlib.suppress(OSError):
            os.chmod(path.parent, 0o700)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def read_env() -> dict:
    """`L/env.json` (release code writes it), or {}."""
    data = _read_json(env_path())
    return data if data.get("v") == 1 else {}


def read_state() -> dict:
    data = _read_json(state_path())
    if data.get("v") != 1:
        data = {"v": 1}
    for key in ("first_seen_behind", "behind_version", "service_down_since", "last_keeper_check",
                "last_manifest", "last_act", "asked_at", "env_check",
                # v7: the awake clocks (`count_awake_since`)
                "last_run", "behind_awake_s", "behind_since", "behind_active", "ask_awake_s", "updater_look",
                "look_awake_s"):
        data.setdefault(key, None)
    return data


def write_state(state: dict) -> None:
    _write_json(state_path(), {**state, "v": 1})


def env_python(env: Path) -> Path:
    return env / "bin" / "python"


def _tool_dir(env: dict) -> Path:
    """uv's tool folder: UV_TOOL_DIR, else `uv tool dir`, else uv's default."""
    if env.get("UV_TOOL_DIR"):
        return Path(env["UV_TOOL_DIR"])
    uv = find_uv(None, env)
    if uv:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            out = subprocess.run([uv, "tool", "dir"], capture_output=True, text=True, timeout=15,
                                 stdin=subprocess.DEVNULL, env=env, check=False)
            lines = (out.stdout or "").strip().splitlines()
            if out.returncode == 0 and lines and os.path.isabs(lines[-1]):
                return Path(lines[-1])
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "uv" / "tools"


def find_uv(recorded: object, env: dict) -> str | None:
    """The `uv` binary: the recorded path, else PATH, else where its installers put it."""
    candidates = [recorded] if isinstance(recorded, str) and recorded else []
    found = shutil.which("uv", path=env.get("PATH") or os.defpath)
    if found:
        candidates.append(found)
    for rel in _UV_CANDIDATES:
        candidates.append(rel if rel.startswith("/") else str(Path.home() / rel))
    for candidate in candidates:
        if os.path.isabs(candidate) and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def env_version(env: Path, *, timeout: float = 30.0) -> str | None:
    """The probe-research version installed in `env`: its dist-info folder's
    name (no interpreter started), else its own interpreter's answer."""
    found = []
    for site in [*env.glob("lib/python3*/site-packages"), *env.glob("Lib/site-packages")]:
        for info in site.glob("probe_research-*.dist-info"):
            version = info.name[len("probe_research-"): -len(".dist-info")]
            if release(version):
                found.append(version)
    if found:
        return max(found, key=release)
    python = env_python(env)
    if not python.exists():
        return None
    try:
        out = subprocess.run(
            [str(python), "-I", "-c", f"from importlib.metadata import version; print(version({DIST!r}))"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out.stdout or "").strip()
    return text if out.returncode == 0 and text else None


def complete(env: Path, version: str) -> bool:
    """Is `env` an environment uv finished, of exactly `version`: its
    interpreter, its dist-info and the receipt uv writes last?"""
    return (
        env_python(env).exists()
        and (env / RECEIPT_NAME).is_file()
        and release(env_version(env)) == release(version) is not None
    )


def takes_over(version: object) -> bool:
    """Is `version` a release that can take an update over (it has
    `probe.core.adopt`: ADOPT_SINCE or newer)?"""
    found = release(version)
    return found is not None and found >= release(ADOPT_SINCE)


def starts(env: Path, modules: tuple = UPDATE_MODULES) -> tuple[str | None, bool]:
    """Does `env` import `modules` (by default a new env's own update path,
    `probe.core.run` and `probe.core.adopt`)? `(None, False)` when it does;
    else `(what it said, broken)`: `broken` when the import itself failed
    (the release is), not when the check could not finish (a timeout on a
    loaded machine, an OSError, a kill by a signal -- the OOM killer: the
    machine's, so the env is kept for the next try). An env that fails is
    never exec'd: it would die before it could reject itself."""
    try:
        done = subprocess.run(
            [str(env_python(env)), "-I", "-c", "import " + ", ".join(modules)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=IMPORT_TIMEOUT_S,
            cwd=str(Path.home()), check=False,
        )
    except subprocess.TimeoutExpired:
        return f"timed out after {IMPORT_TIMEOUT_S:g} s", False
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{type(exc).__name__}: {exc}", False
    if done.returncode == 0:
        return None, False
    if done.returncode < 0:
        return f"killed by signal {-done.returncode}", False
    tail = (done.stderr or "").strip().splitlines()[-1:] or [f"exit {done.returncode}"]
    return tail[0][:300], True


class Layout:
    """Where the CLI's uv tool install lives: the tool path and the versions folder."""

    def __init__(self, tools: Path) -> None:
        self.tools = tools
        self.tool_env = tools / DIST
        self.root = tools.parent / VERSIONS_DIRNAME

    def usable(self) -> bool:
        """A uv tool env (a folder or our link) at the tool path, the versions
        folder on its filesystem (a switch is one rename), POSIX."""
        if os.name == "nt" or fcntl is None:
            return False
        if not (self.tool_env.is_symlink() or self.tool_env.is_dir()):
            return False
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            return os.stat(self.root).st_dev == os.stat(self.tools).st_dev
        except OSError:
            return False

    def record(self) -> dict:
        return _read_json(self.root / ACTIVE_NAME)

    def active_version(self) -> str | None:
        """The version the tool path runs now: the dist-info of the env it
        resolves to (a `uv tool upgrade` through the link moves it, not the
        folder's name), else its version folder's name when that is a
        release -- a generation folder's (`0.2.0+g2`) never is."""
        if self.tool_env.exists():
            found = env_version(self.tool_env)
            if found:
                return found
        target = self._link_target()
        if target is not None and release(target.parent.name):
            return target.parent.name
        return None

    def _link_target(self) -> Path | None:
        """Where the tool path's link points (absolute), or None: not a link."""
        if not self.tool_env.is_symlink():
            return None
        with contextlib.suppress(OSError):
            target = Path(os.readlink(self.tool_env))
            return target if target.is_absolute() else self.tool_env.parent / target
        return None

    def structure(self) -> str | None:
        """What is missing of the active env, seen with a few stats and no
        interpreter: the env the tool path names is gone, or has no
        `bin/python` (a deleted env, an interpreter `uv python` removed).
        None when neither -- and when there is no tool path at all (a
        person's `uv tool uninstall`: nothing of ours to rebuild)."""
        env = self.tool_env
        if not (env.is_symlink() or env.is_dir()):
            return None
        if not env.exists():
            return f"{env} names {self._link_target()}, which is gone"
        if not env_python(env).exists():
            return f"{env} has no bin/python"
        return None

    def broken(self) -> tuple[str | None, bool]:
        """Is the active env broken: gone, without its python (`structure`), or
        it does not import what its version has (`starts`: a release that
        takes updates over, its update path, as every new env before its
        exec; an older one, or one whose version cannot be read, only what
        every release has -- `probe.core.adopt` is no part of 0.320)?
        `(what was found, broken)`: a check that could not finish (a
        timeout, a kill: the machine's) is not broken."""
        problem = self.structure()
        if problem:
            return problem, True
        if not (self.tool_env.is_symlink() or self.tool_env.is_dir()):
            return f"no uv tool env at {self.tool_env}", False
        version = env_version(self.tool_env)
        return starts(self.tool_env, UPDATE_MODULES if takes_over(version) else EVERY_RELEASE_MODULES)

    def broken_label(self, active: object) -> str:
        """How a rebuild names the env it replaces (`PROBE_HANDOFF_FROM`,
        `acted.json` `from`): `<version>+broken` -- the version the active
        one was, else the release its folder is named for (a generation's
        included), else `0+broken`."""
        base = active if release(active) else None
        if base is None:
            target = self._link_target()
            name = target.parent.name if target is not None else ""
            found = generation_of(name)
            base = found[0] if found else name if release(name) else "0"
        return f"{base}{BROKEN_MARK}"

    def newest_generation(self, version: str) -> int | None:
        """The highest N of the `probe-versions/<version>+g<N>` folders, or None."""
        highest = None
        with contextlib.suppress(OSError):
            for path in self.root.iterdir():
                found = generation_of(path.name)
                if found and found[0] == version and (highest is None or found[1] > highest):
                    highest = found[1]
        return highest

    def next_generation(self, version: str) -> str:
        """The folder name a rebuilt `version` goes to: `<version>+g<N>`, N one
        past the highest of `probe-versions/<version>+g*` (FIRST_GENERATION at
        least). Never a folder that exists."""
        highest = self.newest_generation(version)
        return f"{version}{GENERATION_MARK}{max(FIRST_GENERATION, (highest or 0) + 1)}"

    def dropped_with(self) -> list:
        """The `--with` packages an earlier install had to leave out
        (`active.json` `dropped_with`): tried again first, every install."""
        value = self.record().get("dropped_with")
        return [str(item) for item in value if isinstance(item, str) and item.strip()] \
            if isinstance(value, list) else []


def rejected_at(record: dict, version: str) -> float | None:
    """When `version` was switched back from (`active.json` `rejected`: today's
    `{"at", "reason"}`, or an older bare timestamp), else None."""
    marks = record.get("rejected")
    if not isinstance(marks, dict):
        return None
    mark = marks.get(version)
    if isinstance(mark, dict):
        mark = mark.get("at")
    return float(mark) if isinstance(mark, (int, float)) and not isinstance(mark, bool) else None


def rejected_recently(record: dict, version: str, at: float | None = None) -> bool:
    """Was `version` rejected less than REJECT_TTL_S ago? A rejected version
    never blocks a newer one: only the newest release is ever the target."""
    when = rejected_at(record, version)
    return when is not None and (now() if at is None else at) - when < REJECT_TTL_S


def rescue_version(latest: object, active: object, record: dict, at: float | None = None,
                   held: object = (), absent=None, newest=None, source: str | None = None) -> str | None:
    """What a broken active env is rebuilt as: the newest release when it is
    newer than the active one (or the active one's version cannot be read; a
    `PINNED` one always), else the active version. Passed over: a version rejected < 24 h ago, one
    `held` (a fresh rebuild of it did not start: `held_rebuilds`), and one
    that cannot take an update over (older than ADOPT_SINCE: its exec could
    not adopt). None: no release to rebuild (`no_rebuild` says why).

    v7: `absent(version)` True is a version the index no longer has (pruned: PyPI
    keeps the newest 30), passed over too; when the active version is, `newest()`
    (the index's releases, newest first) gives the newest release not passed over and
    not newer than `latest` (one on the index the manifest has not rolled out yet)."""
    picks = _rescue_picks(latest, active, source)
    for pick in picks:
        if not takes_over(pick) or pick in held or rejected_recently(record, pick, at):
            continue
        if pick != latest and absent is not None and absent(pick):
            _log(f"{pick} is no longer on the index: rebuilding the newest release allowed instead")
            for other in (newest() if newest is not None else ()):
                if other not in picks and takes_over(other) and other not in held \
                        and not newer(other, latest) and not rejected_recently(record, other, at):
                    return other
            continue
        return pick
    return None


def fetch_index_releases(env: dict) -> list:
    """probe-research's releases on the index, newest first (PyPI's JSON `releases`,
    yanked ones left out); [] when it does not answer."""
    data = fetch_json(os.environ.get(PYPI_URL_ENV) or PYPI_URL, env) or {}
    releases = data.get("releases") if isinstance(data.get("releases"), dict) else {}
    found = [version for version, files in releases.items() if release(version) and isinstance(files, list)
             and files and not all(isinstance(f, dict) and f.get("yanked") for f in files)]
    return sorted(found, key=release, reverse=True)


def _rescue_picks(latest: object, active: object, source: str | None = None) -> list:
    picks = []
    if release(latest) and (release(active) is None or is_wanted(latest, active, source)):
        picks.append(latest)
    if release(active):
        picks.append(active)
    return picks


def no_rebuild(latest: object, active: object, record: dict, held: dict, at: float | None = None,
               source: str | None = None) -> dict:
    """Why `rescue_version` found nothing, as `{"result", "detail"}`, each
    release it passed over named with its own reason: no release at all
    (`no_target`); one held after a rebuild that did not start (`held`, until
    when); one rejected < 24 h ago (`rejected`); one older than ADOPT_SINCE
    (`too_old`). The first of these that applies is the result."""
    picks = _rescue_picks(latest, active, source)
    if not picks:
        return {"result": Result.NO_TARGET, "detail": "no release to rebuild it as"}
    found = []
    for pick in picks:
        if not takes_over(pick):
            found.append((Result.TOO_OLD, f"{pick} is older than {ADOPT_SINCE} and cannot take an update over"))
        elif pick in held:
            until = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(held[pick] + REBUILD_HOLD_S))
            found.append((Result.HELD, f"{pick} is held after a rebuild that did not start, until {until}"))
        else:
            found.append((Result.REJECTED, f"{pick} was rejected less than {REJECT_TTL_S // 3600} h ago"))
    order = (Result.HELD, Result.REJECTED, Result.TOO_OLD)
    result = min((kind for kind, _ in found), key=order.index)
    return {"result": result, "detail": "; ".join(said for _, said in found)}


def rebuilds_path() -> Path:
    return lifeboat_dir() / REBUILDS_NAME


def held_rebuilds(at: float | None = None) -> dict:
    """`{version: when}`: the versions a fresh rebuild of which did not
    start less than REBUILD_HOLD_S ago (`L/rebuilds.json`)."""
    at = now() if at is None else at
    failed = _read_json(rebuilds_path()).get("failed")
    found = {}
    for version, mark in (failed.items() if isinstance(failed, dict) else ()):
        when = mark.get("at") if isinstance(mark, dict) else None
        if isinstance(when, (int, float)) and not isinstance(when, bool) and 0 <= at - when < REBUILD_HOLD_S:
            found[version] = float(when)
    return found


def hold_rebuild(version: str, detail: str) -> None:
    """A copy of the active `version` that this rescue installed afresh did
    not start (its import failed: the release, or this machine's Python, not
    the network): none again for REBUILD_HOLD_S. Called for nothing else --
    a timeout, a missing uv, the install's time running out, the network, a
    copy already there are all tried again an hour on (`L/rebuilds.json`; its
    one writer is a rescue's stage 1, under the install lock, so no lifeboat
    run's write of state.json can lose it)."""
    at = now()
    held = held_rebuilds(at)
    failed = _read_json(rebuilds_path()).get("failed")
    kept = {v: m for v, m in failed.items() if v in held} if isinstance(failed, dict) else {}
    kept[version] = {"at": at, "detail": str(detail)[:300]}
    with contextlib.suppress(OSError):
        _write_json(rebuilds_path(), {"v": 1, "failed": kept})


# -- the uninstall barrier ---------------------------------------------------------


def uninstalling() -> str | None:
    """Is an uninstall LIVE (plan clean-uninstall-reinstall, Build contract)?
    `S/uninstall/barrier.json` is LIVE when its owner (`pid` with its `start`)
    still runs, or its `phase` is anything but BARRIER_STALE_PHASES -- a
    later phase, an unknown one or none, whoever owns it (past the point of
    no return: it must be finished, never undone). A file that cannot be read
    is LIVE while it is younger than UNREADABLE_BARRIER_LIVE_S. Only one whose
    owner is gone at one of BARRIER_STALE_PHASES, or an unreadable one older
    than that, is STALE (an install clears it). While one is LIVE neither
    stage 1 nor the lifeboat reads, locks, asks or installs anything.
    Returns why (one line), or None."""
    path = barrier_path()
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        try:
            age = time.time() - path.stat().st_mtime  # a file's age: the real clock, never PROBE_HANDOFF_NOW
        except OSError:
            return None
        if abs(age) < UNREADABLE_BARRIER_LIVE_S:
            return f"an uninstall's barrier cannot be read and is {max(age, 0) / 60:.0f} min old ({path})"
        return None
    phase = data.get("phase")
    if not (isinstance(phase, str) and phase in BARRIER_STALE_PHASES):
        return f"an uninstall is at phase {phase!r} ({path})"
    pid = data.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
        return None
    running = proc_start(pid)
    recorded = data.get("start")
    if running is None or (recorded not in (None, "") and str(recorded) != running):
        return None  # its owner is gone (or the pid is another process now): stale
    return f"an uninstall runs (pid {pid}, phase {phase!r}; {path})"


# -- the network -------------------------------------------------------------------


def _proxies(env: dict, host: str) -> dict:
    if host in _LOOPBACK:
        return {}
    skip = env.get("no_proxy") or env.get("NO_PROXY") or ""
    for entry in (part.strip().lstrip(".") for part in skip.split(",")):
        if entry == "*" or (entry and (host == entry or host.endswith("." + entry))):
            return {}
    found = {}
    for scheme in ("http", "https"):
        value = env.get(f"{scheme}_proxy") or env.get(f"{scheme.upper()}_PROXY") \
            or env.get("all_proxy") or env.get("ALL_PROXY")
        if value:
            found[scheme] = value
    return found


def _contexts(env: dict):
    """TLS contexts to try in turn (made as they are asked for): the configured
    bundle, the interpreter's own store, the system bundles, certifi."""
    import ssl

    cafile = env.get("SSL_CERT_FILE") or env.get("REQUESTS_CA_BUNDLE")
    if cafile and os.path.isfile(cafile):
        with contextlib.suppress(ssl.SSLError, OSError):
            yield ssl.create_default_context(cafile=cafile)
    yield ssl.create_default_context()
    bundles = [path for path in _CA_BUNDLES if os.path.isfile(path)]
    with contextlib.suppress(Exception):
        import certifi  # type: ignore[import-not-found]

        bundles.append(certifi.where())
    for bundle in bundles:
        with contextlib.suppress(ssl.SSLError, OSError):
            yield ssl.create_default_context(cafile=bundle)


def fetch_json(url: str, env: dict, *, timeout: float = HTTP_TIMEOUT_S) -> dict | None:
    """GET `url` as a JSON object (through the proxy `env` names), or None."""
    import ssl
    import urllib.error
    import urllib.parse
    import urllib.request

    try:
        host = urllib.parse.urlsplit(url).hostname or ""
        contexts = _contexts(env) if url.startswith("https:") else [None]
        for context in contexts:
            handlers = [urllib.request.ProxyHandler(_proxies(env, host))]
            if context is not None:
                handlers.append(urllib.request.HTTPSHandler(context=context))
            opener = urllib.request.build_opener(*handlers)
            request = urllib.request.Request(url, headers={
                "Accept": "application/json", "User-Agent": f"probe-handoff/{HANDOFF_VERSION}"})
            try:
                with opener.open(request, timeout=timeout) as answer:
                    data = json.loads(answer.read(MAX_ANSWER_BYTES).decode("utf-8"))
                return data if isinstance(data, dict) else None
            except urllib.error.URLError as exc:
                if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                    continue  # the next store may verify it
                return None
            except ssl.SSLCertVerificationError:
                continue
    except Exception:  # noqa: BLE001 -- http.client's own errors, a bad proxy URL, garbage: no answer
        return None
    return None


def latest_release(base_url: str | None, env: dict, *, is_self_hosted: bool = False) -> tuple[str | None, str]:
    """`(the CLI release to run, its Source)`: the manifest's `cli.pinned` when it says it is a self-hosted server's, else its
    `cli.latest`, else PyPI's `info.version`; `(None, "")` when neither answered with a release. PyPI is never asked for a self-hosted server's
    people: its newest is not theirs."""
    base = (base_url or DEFAULT_BASE_URL).rstrip("/")
    manifest = fetch_json(base + MANIFEST_PATH, env)
    cli = manifest.get("cli") if isinstance(manifest, dict) else None
    cli = cli if isinstance(cli, dict) else {}
    if manifest and manifest.get("operator") == SELF_HOSTED and release(cli.get("pinned")):
        return cli["pinned"], Source.PINNED
    if release(cli.get("latest")):
        return cli["latest"], Source.MANIFEST
    if is_self_hosted:
        return None, ""
    pypi = fetch_json(os.environ.get(PYPI_URL_ENV) or PYPI_URL, env)
    info = pypi.get("info") if isinstance(pypi, dict) else None
    latest = info.get("version") if isinstance(info, dict) else None
    if release(latest):
        return latest, Source.PYPI
    return None, ""


# -- the wheel fetch (v7) ------------------------------------------------------------


def get_wheels_dir() -> Path:
    """`L/wheels`: the Probe wheels as fetched, under their real names."""
    return lifeboat_dir() / WHEELS_DIRNAME


def _get_pypi_root() -> str:
    """The PyPI JSON API's root (`https://pypi.org/pypi`), from PYPI_URL or the test's."""
    url = os.environ.get(PYPI_URL_ENV) or PYPI_URL
    return url.rstrip("/").rsplit("/", 2)[0]


def _is_trusted_url(url: str) -> bool:
    """A wheel URL from the index's JSON: https, or the index's own origin."""
    from urllib.parse import urlsplit

    found, root = urlsplit(url), urlsplit(_get_pypi_root())
    return bool(found.netloc) and (found.scheme == "https" or (found.scheme, found.netloc) == (root.scheme, root.netloc))


def _open(url: str, env: dict, headers: dict, timeout: float):
    """An open HTTP answer for GET `url` (proxies and TLS stores as `fetch_json`), or
    raises. An HTTP error status comes back as the answer (`urllib.error.HTTPError`)."""
    import ssl
    import urllib.error
    import urllib.parse
    import urllib.request

    host = urllib.parse.urlsplit(url).hostname or ""
    contexts = _contexts(env) if url.startswith("https:") else [None]
    last: Exception | None = None
    for context in contexts:
        handlers = [urllib.request.ProxyHandler(_proxies(env, host))]
        if context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=context))
        request = urllib.request.Request(url, headers={"User-Agent": f"probe-handoff/{HANDOFF_VERSION}", **headers})
        try:
            return urllib.request.build_opener(*handlers).open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return exc
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                last = exc
                continue
            raise
        except ssl.SSLCertVerificationError as exc:
            last = exc
    raise last or OSError(f"no TLS store verifies {host}")


def fetch_release_json(name: str, version: str, env: dict) -> tuple[dict | None, bool]:
    """`(PyPI's JSON for name==version, absent)`: absent when the index answered 404
    (a version pruned, or never released); `(None, False)` when it did not answer."""
    url = f"{_get_pypi_root()}/{name}/{version}/json"
    try:
        with contextlib.closing(_open(url, env, {"Accept": "application/json"}, HTTP_TIMEOUT_S)) as answer:
            status = getattr(answer, "status", None) or answer.getcode()
            if status == 404:
                return None, True
            if status != 200:
                return None, False
            data = json.loads(answer.read(MAX_ANSWER_BYTES).decode("utf-8"))
    except Exception:  # noqa: BLE001 -- http.client's own errors, garbage: no answer
        return None, False
    return (data, False) if isinstance(data, dict) else (None, False)


def find_private_index(env: dict) -> str | None:
    """Does this machine install from an index of its own (an index variable, or an
    `index` in a uv.toml)? Then nothing is fetched from PyPI: uv downloads as before."""
    for name in INDEX_ENV_NAMES:
        if env.get(name):
            return name
    if str(env.get("UV_OFFLINE") or "").strip().lower() not in ("", "0", "false", "no", "off"):
        return "UV_OFFLINE"
    config = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    paths = [Path(env["UV_CONFIG_FILE"])] if env.get("UV_CONFIG_FILE") else []
    paths.append(Path(config) / "uv" / "uv.toml")
    paths += [Path(base) / "uv" / "uv.toml" for base in (env.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":") if base]
    paths.append(Path("/etc/uv/uv.toml"))
    for path in paths:
        with contextlib.suppress(OSError):
            text = path.read_text(encoding="utf-8")
            if "index" in text or "find-links" in text or "offline" in text:
                return str(path)
    return None


_FACTS_CODE = (
    "import json, os, platform, sys\n"
    "g = ''\n"
    "try:\n    g = os.confstr('CS_GNU_LIBC_VERSION') or ''\nexcept (AttributeError, ValueError, OSError):\n    pass\n"
    "print(json.dumps({'system': platform.system(), 'machine': platform.machine(), 'mac': platform.mac_ver()[0],"
    " 'glibc': g, 'py': list(sys.version_info[:2]), 'impl': sys.implementation.name}))"
)


def probe_interpreter(python: str | None, uv: str, env: dict) -> dict | None:
    """What a wheel must fit, read from the interpreter the install will use: an
    absolute path as it is, else what `uv python find` names for the request. None
    when it cannot be told (nothing is fetched: uv downloads as before)."""
    path = python if python and os.path.isabs(python) else None
    try:
        if path is None:
            found = subprocess.run([uv, "python", "find", *([python] if python else [])], capture_output=True,
                                   text=True, stdin=subprocess.DEVNULL, env=env, timeout=15, check=False)
            lines = (found.stdout or "").strip().splitlines()
            path = lines[-1] if found.returncode == 0 and lines and os.path.isabs(lines[-1]) else None
        if path is None or not os.path.isfile(path):
            return None
        done = subprocess.run([path, "-I", "-c", _FACTS_CODE], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=15, check=False)
        facts = json.loads((done.stdout or "").strip().splitlines()[-1]) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return facts if isinstance(facts, dict) else None


_LEGACY_MANYLINUX = {"manylinux1": (2, 5), "manylinux2010": (2, 12), "manylinux2014": (2, 17)}


def _to_numbers(text: object) -> tuple:
    found = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in found[:2]) + (0,) * (2 - len(found[:2]))


def _fits_platform(tag: str, facts: dict) -> bool:
    if tag == "any":
        return True
    machine = str(facts.get("machine") or "").lower()
    machine = {"aarch64": "aarch64", "arm64": "arm64", "amd64": "x86_64"}.get(machine, machine)
    system = facts.get("system")
    if system == "Darwin":
        found = re.fullmatch(r"macosx_(\d+)_(\d+)_(\w+)", tag)
        if not found or not facts.get("mac"):
            return False
        arch = found.group(3)
        fits = arch == machine or (arch == "universal2" and machine in ("arm64", "x86_64"))
        return fits and (int(found.group(1)), int(found.group(2))) <= _to_numbers(facts["mac"])
    if system == "Linux":
        glibc = facts.get("glibc") or ""
        if not glibc.startswith("glibc"):
            return False
        found = re.fullmatch(r"manylinux_(\d+)_(\d+)_(\w+)", tag)
        if found:
            need, arch = (int(found.group(1)), int(found.group(2))), found.group(3)
        else:
            legacy = re.fullmatch(r"(manylinux1|manylinux2010|manylinux2014)_(\w+)", tag)
            if not legacy:
                return False
            need, arch = _LEGACY_MANYLINUX[legacy.group(1)], legacy.group(2)
        machine = "aarch64" if machine == "arm64" else machine
        return arch == machine and need <= _to_numbers(glibc)
    return False


def _fits_python(python_tag: str, abi: str, facts: dict) -> bool:
    py = facts.get("py")
    minor = py[1] if isinstance(py, list) and len(py) == 2 and py[0] == 3 else None
    if minor is None:
        return False
    for tag in python_tag.split("."):
        found = re.fullmatch(r"(py|cp)3(\d*)", tag)
        if not found:
            continue
        wanted = int(found.group(2)) if found.group(2) else 0
        if found.group(1) == "py" and abi == "none" and wanted <= minor:
            return True
        if found.group(1) == "cp" and facts.get("impl") == "cpython" and (
                (abi == "abi3" and wanted <= minor) or (abi == f"cp3{minor}" and wanted == minor)):
            return True
    return False


def pick_wheel(files: list, facts: dict) -> dict | None:
    """The wheel of `files` (PyPI's `urls`) this interpreter can install, by its tags;
    a platform's own before `universal2`, before `any`. None when none fits."""
    fitting = []
    for entry in files if isinstance(files, list) else ():
        name = entry.get("filename") if isinstance(entry, dict) else None
        digest = (entry.get("digests") or {}).get("sha256") if isinstance(entry, dict) else None
        if not (isinstance(name, str) and name.endswith(".whl") and "/" not in name and isinstance(digest, str)
                and isinstance(entry.get("url"), str) and isinstance(entry.get("size"), int)):
            continue
        parts = name[:-4].split("-")
        if len(parts) < 5:
            continue
        python_tag, abi, platforms = parts[-3:]
        if _fits_python(python_tag, abi, facts) and any(_fits_platform(p, facts) for p in platforms.split(".")):
            fitting.append(((platforms == "any"), ("universal2" in platforms), entry))
    return min(fitting, key=lambda item: item[:2])[2] if fitting else None


def _hash_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, final: Path, size: int, sha256: str, env: dict, deadline: float) -> tuple[str, int]:
    """Fetch `url` into `final` (via `<final>.part`), resumed with HTTP `Range` from
    what the part holds, until it is whole and its sha256 is `sha256`. `(state, bytes
    added)`: `done`; `stalled` (STALL_S without a byte); `deadline` (the monotonic
    `deadline` came); `failed: why`. The part is kept unless it is wrong: longer than
    `size`, a sha256 that does not match, a range the server would not serve. A server
    that ignores `Range` (200) starts the part again from byte 0."""
    import socket

    part = final.with_name(final.name + ".part")
    added = 0
    errors = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        if have == size:
            if _hash_file(part) != sha256:
                part.unlink()
                return "failed: the download's sha256 does not match the index's; it starts again", added
            os.replace(part, final)
            return "done", added
        if time.monotonic() >= deadline:
            return "deadline", added
        got, mode = 0, None
        try:
            answer = _open(url, env, {"Range": f"bytes={have}-"} if have else {}, STALL_S)
            with contextlib.closing(answer):
                status = getattr(answer, "status", None) or answer.getcode()
                if status == 416:
                    part.unlink(missing_ok=True)  # it cannot be served from there: from byte 0
                    errors += 1
                    if errors >= FETCH_RETRIES:
                        return "failed: the server refused the range", added
                    continue
                if status == 206:
                    first = re.match(r"bytes (\d+)-", answer.headers.get("Content-Range") or "")
                    mode = "ab" if first and int(first.group(1)) == have else None
                elif status == 200:
                    length = answer.headers.get("Content-Length")
                    if length is not None and length.strip() != str(size):
                        # Not this wheel (a captive portal, an error page): the part is kept as it is.
                        raise OSError(f"HTTP 200 with {length.strip()} bytes, not the wheel's {size}")
                    mode = "wb"  # it ignored the range: the whole file, from byte 0
                else:
                    raise OSError(f"HTTP {status}")
                if mode is None:
                    mode = "wb"
                    if have:
                        # A range other than the one asked for: never stitched in.
                        part.unlink()
                        continue
                part.parent.mkdir(parents=True, exist_ok=True)
                # `read1`: what has arrived, at once (`read` waits for a whole block, and a stall would lose it).
                take = getattr(answer, "read1", None) or answer.read
                base = have if mode == "ab" else 0
                with open(part, mode) as out:
                    while True:
                        block = take(FETCH_CHUNK)
                        if not block:
                            break
                        if base + got + len(block) > size:
                            break  # more than the wheel's size: nothing past it is written
                        out.write(block)
                        got += len(block)
                        added += len(block)
                        if time.monotonic() >= deadline:
                            out.flush()
                            return "deadline", added
                if block and base + got + len(block) > size:
                    part.unlink()
                    return "failed: the server sent more than the wheel's size; it starts again", added
        except (socket.timeout, TimeoutError):
            return "stalled", added
        except Exception as exc:  # noqa: BLE001 -- a reset, a 5xx, a proxy: asked again, a few times
            errors = 0 if got and (have if mode == "ab" else 0) + got > have else errors + 1
            if errors >= FETCH_RETRIES:
                return f"failed: {type(exc).__name__}: {exc}"[:300], added
            time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
            continue
        if (have if mode == "ab" else 0) + got > have:
            errors = 0  # the part grew
        else:
            errors += 1
            if errors >= FETCH_RETRIES:
                return "failed: the server sent nothing new", added


def _get_wheel_version(filename: str) -> str | None:
    parts = filename.split("-")
    return parts[1] if len(parts) > 2 else None


def find_kept_target(record: dict, latest: object, active: object, at: float | None = None) -> str | None:
    """A version part-way fetched (`L/wheels/target.json` and its `.part` files) that
    an update goes on with instead of a newer `latest`: newer than `active`, older than
    `latest`, not rejected, chosen less than TARGET_KEEP_S ago. A slow link then
    finishes one release instead of starting every new one again."""
    at = now() if at is None else at
    data = _read_json(get_wheels_dir() / TARGET_NAME)
    version, when = data.get("version"), data.get("at")
    if not (release(version) and newer(version, active) and newer(latest, version)):
        return None
    if not isinstance(when, (int, float)) or not 0 <= at - when < TARGET_KEEP_S:
        return None
    if rejected_recently(record, version, at):
        return None
    with contextlib.suppress(OSError):
        for path in get_wheels_dir().iterdir():
            # A part, or a wheel already whole (fetched, then the install failed): never thrown away for `latest`.
            if path.name.endswith((".whl.part", ".whl")) and _get_wheel_version(path.name) == version \
                    and path.stat().st_size:
                return version
    return None


def prune_wheels(keep: str | None) -> None:
    """L/wheels holds the files of `keep` (the version an install wants) only, at most
    WHEELS_MAX_BYTES, the oldest going first; nothing of any other version. Never raises."""
    with contextlib.suppress(OSError):
        files = [path for path in get_wheels_dir().iterdir() if path.name.endswith((".whl", ".whl.part"))]
        kept = []
        for path in files:
            if _get_wheel_version(path.name) != keep:
                path.unlink(missing_ok=True)
            else:
                kept.append(path)
        kept.sort(key=lambda path: path.stat().st_mtime)
        total = sum(path.stat().st_size for path in kept)
        while kept and total > WHEELS_MAX_BYTES:
            gone = kept.pop(0)
            total -= gone.stat().st_size
            gone.unlink(missing_ok=True)


def fetch_wheels(version: str, facts, env: dict, deadline: float) -> dict:
    """The two Probe wheels of `version` (probe-research and the compiled
    probe-research-cli `[all]` pins) that fit `facts` (`probe_interpreter`, or a callable
    giving them, asked only once the index answered), fetched
    into L/wheels (`download`) until the monotonic `deadline`. Returns `{"state",
    "pins", "bytes", "detail"}`: `local` (every wheel whole: `pins` their paths, for
    uv as direct file requirements), `partial` (some still to fetch: the next try or
    cycle goes on), `failed` (a fetch that failed, kept as it is) or `skipped`
    (nothing fetched: a private index, an interpreter not known, the index not
    answering, no fitting wheel; uv then downloads as it did before v7)."""
    out: dict = {"state": "skipped", "pins": [], "bytes": 0, "detail": ""}
    why = find_private_index(env)
    if why:
        out["detail"] = f"this machine installs from its own index ({why})"
        return out
    answers = []
    for name in (DIST, CLI_DIST):
        data, absent = fetch_release_json(name, version, env)
        if data is None:
            out["detail"] = f"the index has no {name} {version}" if absent else f"the index did not answer for {name}"
            if absent and _read_json(get_wheels_dir() / TARGET_NAME).get("version") == version:
                with contextlib.suppress(OSError):
                    (get_wheels_dir() / TARGET_NAME).unlink()  # pruned meanwhile: never kept as the target
            return out
        if not any(isinstance(f, dict) and str(f.get("filename", "")).endswith(".whl") for f in data.get("urls") or ()):
            out["detail"] = f"the index has no wheel of {name} {version}"
            return out
        answers.append((name, data))
    facts = facts() if callable(facts) else facts
    if not facts:
        out["detail"] = "the interpreter the install uses could not be read"
        return out
    picks = []
    for name, data in answers:
        pick = pick_wheel(data.get("urls"), facts)
        if pick is None:
            out["detail"] = f"no {name} {version} wheel fits this machine"
            return out
        if not _is_trusted_url(pick["url"]):
            out["detail"] = f"the index named {name}'s wheel at a URL that is not https"
            return out
        picks.append(pick)
    folder = get_wheels_dir()
    with contextlib.suppress(OSError):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Chosen when first chosen: a retry never renews TARGET_KEEP_S.
        kept, at = _read_json(folder / TARGET_NAME), now()
        chosen = kept.get("at") if kept.get("version") == version else None
        if not isinstance(chosen, (int, float)) or isinstance(chosen, bool) or not 0 <= at - chosen < TARGET_KEEP_S:
            chosen = at
        _write_json(folder / TARGET_NAME, {"version": version, "at": chosen})
    prune_wheels(version)
    for pick in picks:
        final = folder / pick["filename"]
        if final.is_file() and final.stat().st_size == pick["size"] and _hash_file(final) == pick["digests"]["sha256"]:
            out["pins"].append(str(final))
            continue
        final.unlink(missing_ok=True)
        state, added = download(pick["url"], final, pick["size"], pick["digests"]["sha256"], env, deadline)
        out["bytes"] += added
        if state != "done":
            part = final.with_name(final.name + ".part")
            have = part.stat().st_size if part.exists() else 0
            out["state"] = "failed" if state.startswith("failed") else "partial"
            out["detail"] = (f"{pick['filename']}: {have} of {pick['size']} bytes fetched ({state}); "
                             "the next try goes on from there")
            out["pins"] = []
            return out
        out["pins"].append(str(final))
    out["state"] = "local"
    return out


def _has_unrestated_receipt(env: Path) -> bool:
    """Does `env`'s receipt still name a wheel in L/wheels (not yet restated)?"""
    try:
        return str(get_wheels_dir()) in (env / RECEIPT_NAME).read_text(encoding="utf-8")
    except OSError:
        return False


def rewrite_receipt(env: Path, version: str) -> bool:
    """An install from the fetched wheels records them as paths in uv's receipt; a
    receipt must name `probe-research[...]==<version>` (release code reads it to tell a
    managed install from someone's own build), so probe-research's entry gets back its
    specifier and probe-research-cli's goes (`[all]` pins it). Every other entry stays
    as uv wrote it. The dist-infos' `direct_url.json` go too. True when the receipt names
    no fetched wheel any more."""
    path = env / RECEIPT_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    start = text.find("requirements = [")
    if start < 0:
        return False
    index, entries, end = start + len("requirements = ["), [], None
    while index < len(text):
        char = text[index]
        if char in " \t\r\n,":
            index += 1
        elif char == "]":
            end = index + 1
            break
        elif char == "{":
            close, quoted = index + 1, None
            while close < len(text) and (quoted or text[close] != "}"):
                if quoted and text[close] == "\\":
                    close += 1
                elif text[close] in "\"'" and (quoted is None or quoted == text[close]):
                    quoted = None if quoted else text[close]
                close += 1
            entries.append(text[index:close + 1])
            index = close + 1
        else:
            return False
    if end is None:
        return False
    restated = []
    for entry in entries:
        found = re.search(r'\bname = "([^"]+)"', entry)
        name = requirement_name(found.group(1)) if found else ""
        if " path = " not in entry and "{ path = " not in entry:
            restated.append(entry)
        elif name == DIST:
            restated.append(re.sub(r'path = "(?:[^"\\]|\\.)*"', f'specifier = "=={version}"', entry))
        elif name != CLI_DIST:
            restated.append(entry)
    body = f"[{restated[0]}]" if len(restated) == 1 else "[\n" + "".join(f"    {e},\n" for e in restated) + "]"
    new = text[:start] + "requirements = " + body + text[end:]
    if str(get_wheels_dir()) in new.split("entrypoints", 1)[0]:
        return False
    staged = path.with_name(f"{RECEIPT_NAME}.{os.getpid()}.tmp")
    try:
        staged.write_text(new, encoding="utf-8")
        os.replace(staged, path)
    except OSError:
        with contextlib.suppress(OSError):
            staged.unlink()
        return False
    for site in [*env.glob("lib/python3*/site-packages"), *env.glob("Lib/site-packages")]:
        for pattern in ("probe_research-*.dist-info", "probe_research_cli-*.dist-info"):
            for info in site.glob(pattern):
                with contextlib.suppress(OSError):
                    (info / "direct_url.json").unlink()
    return True


# -- processes ----------------------------------------------------------------------


def proc_start(pid: int) -> str | None:
    """`pid`'s kernel start time (`probe.service.procid`'s rule), or None when
    it is gone (a zombie included: it has exited, only not been reaped)."""
    if pid <= 0:
        return None
    if Path("/proc/self/stat").exists():
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        close = raw.rfind(")")
        fields = raw[close + 2:].split()
        if close < 0 or len(fields) < 20 or fields[0] in ("Z", "X"):
            return None
        return fields[19]
    try:
        out = subprocess.run(["ps", "-ww", "-o", "stat=,lstart=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5, check=False,
                             env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"}).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    tokens = out.split()
    if len(tokens) < 6 or tokens[0].startswith("Z"):
        return None
    return " ".join(tokens[1:6])


def proc_argv(pid: int) -> list | None:
    """`pid`'s argv: /proc's, else `ps`'s command split on spaces. None when unreadable."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part] or None
    except OSError:
        pass
    try:
        out = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out.split() or None


def _own_cmdline() -> str:
    return " ".join(proc_argv(os.getpid()) or getattr(sys, "orig_argv", sys.argv))


#: What holds the install lock, by its argv (`holder_kind`).
UPDATE_CHILD = "update_child"  # `<python> -I -m probe.core.run update`
HANDOFF_RUN = "handoff"  # this file, run as a script
CLI_UPDATE = "cli_update"  # `probe update`, `probe wizard ... --action update`, `version_refresh --apply`
#: The CLI's root options that take a value (skipped to find its command).
_ROOT_VALUE_OPTIONS = ("--base-url", "--spool-dir")


def _cli_update(rest: list) -> bool:
    """`rest` (argv after `probe` / `-m probe.cli`) is an update: `update`, or
    `wizard` with `--action update`."""
    words: list = []
    skip = False
    for token in rest:
        if skip:
            skip = False
            continue
        if token in _ROOT_VALUE_OPTIONS:
            skip = True
            continue
        if not token.startswith("-"):
            words.append(token)
    if not words:
        return False
    if words[0] == "update":
        return True
    if words[0] != "wizard":
        return False
    for index, token in enumerate(rest):
        if token == "--action=update" or (token == "--action" and rest[index + 1: index + 2] == ["update"]):
            return True
    return False


def holder_kind(argv: list | None) -> str | None:
    """Is `argv` one of our updates, and which (matched token by token, never
    as a substring of something else's command line)? None: not ours."""
    if not argv:
        return None
    for index, token in enumerate(argv):
        if token == "-m" and argv[index + 1: index + 3] == ["probe.core.run", "update"]:
            return UPDATE_CHILD
        if os.path.basename(token) == "handoff.py":
            return HANDOFF_RUN
        if token == "-m" and argv[index + 1: index + 2] == ["probe.cli.version_refresh"] \
                and ({"--apply", "--apply-if-newer"} & set(argv[index + 2:])):
            return CLI_UPDATE
        if token == "-m" and argv[index + 1: index + 2] == ["probe.cli"] and _cli_update(argv[index + 2:]):
            return CLI_UPDATE
        if os.path.basename(token) == "probe" and _cli_update(argv[index + 1:]):
            return CLI_UPDATE
    return None


# -- the install lock ----------------------------------------------------------------


#: {lock path: fd} this process holds (re-entrant), the inherited one included.
_held: dict = {}


def lock_path(root: Path) -> Path:
    return Path(root) / LOCK_NAME


def _same_file(fd: int, path: Path) -> bool:
    try:
        a, b = os.fstat(fd), os.stat(path)
    except OSError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _inherited(path: Path) -> int | None:
    """The lock fd an earlier stage handed across the exec, when it is this lock's."""
    raw = os.environ.get(LOCK_FD_ENV, "")
    if not raw.isdigit():
        return None
    fd = int(raw)
    return fd if _same_file(fd, path) else None


def holds(root: Path) -> bool:
    """Does this process hold the install lock (taken here, or inherited)?"""
    path = lock_path(root)
    fd = _held.get(str(path))
    if fd is not None and _same_file(fd, path):
        return True
    return _inherited(path) is not None


def _write_holder(root: Path) -> None:
    """The holder record: who, since when by the wall clock (`at`) and by the
    awake clock (`mono`: time.monotonic(), system-wide since boot on Linux and
    macOS, stopped while the machine sleeps)."""
    with contextlib.suppress(OSError):
        _write_json(Path(root) / LOCK_RECORD_NAME, {
            "pid": os.getpid(), "start": proc_start(os.getpid()), "cmd": _own_cmdline()[:2000],
            "at": time.time(), "mono": time.monotonic()})


def _held_long(record: dict) -> bool:
    """Has the holder held the lock STALE_HOLDER_S both by the wall clock and
    awake (a laptop asleep over a running update does not age it)? A record
    without `mono` is aged by the wall clock alone."""
    try:
        at = float(record.get("at"))
    except (TypeError, ValueError):
        return False
    if time.time() - at < STALE_HOLDER_S:
        return False
    mono = record.get("mono")
    if isinstance(mono, (int, float)) and not isinstance(mono, bool):
        return time.monotonic() - mono >= STALE_HOLDER_S  # negative after a reboot: not stale
    return True


def _stop_stale_holder(root: Path) -> bool:
    """Stop the holder named in the lock record when it is one of our updates
    and has held the lock STALE_HOLDER_S (`_held_long`): SIGTERM, then SIGKILL
    past KILL_GRACE_S -- to its process group only when it leads one of its
    own (the service starts its update child that way), else to it alone (a
    child in the service's group must never take the service with it; the
    CLI's own update, a person's terminal, always alone). True when it did."""
    record = _read_json(Path(root) / LOCK_RECORD_NAME)
    try:
        pid = int(record.get("pid"))
    except (TypeError, ValueError):
        return False
    if pid <= 1 or pid == os.getpid() or not _held_long(record):
        return False
    start = proc_start(pid)
    if start is None or (record.get("start") and record.get("start") != start):
        return False  # gone, or the pid is another process now
    kind = holder_kind(proc_argv(pid))
    if kind is None:
        return False
    _log(f"the install lock's holder {pid} ({kind}) has held it {(time.time() - float(record['at'])) / 60:.0f} min:"
         " stopping it")
    leads = False
    if kind != CLI_UPDATE:
        with contextlib.suppress(OSError):
            leads = os.getpgid(pid) == pid and pid != os.getpgrp()

    def signal_it(sig: int) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            if leads:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)

    signal_it(signal.SIGTERM)
    deadline = time.monotonic() + KILL_GRACE_S
    while time.monotonic() < deadline and proc_start(pid) == start:
        time.sleep(0.2)
    if proc_start(pid) == start:
        signal_it(signal.SIGKILL)
    return True


# -- across hosts: the lease -----------------------------------------------------------------


def _get_host_facts() -> dict:
    """This host's name, boot, pid namespace and machine id: where a lease's pid means a process."""
    facts = {"host": socket.gethostname(), "boot": "", "pidns": "", "machine": ""}
    with contextlib.suppress(OSError):
        facts["boot"] = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    with contextlib.suppress(OSError):
        facts["pidns"] = os.readlink("/proc/self/ns/pid")
    facts["machine"] = _get_machine_id()
    return facts


_machine_id: str | None = None


def _get_machine_id() -> str:
    """/etc/machine-id (Linux); the hardware UUID (macOS, `ioreg`); else "". Read once."""
    global _machine_id
    if _machine_id is None:
        _machine_id = ""
        with contextlib.suppress(OSError):
            _machine_id = Path("/etc/machine-id").read_text(encoding="utf-8").strip()
        if not _machine_id and sys.platform == "darwin":
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                                     text=True, timeout=5, check=False).stdout
                found = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
                _machine_id = found.group(1) if found else ""
    return _machine_id


def _get_uptime_s() -> float | None:
    """How long this host has been up (the kernel's boot clock): no wall clock in it."""
    # Not /proc/uptime: Sysbox and LXCFS show a container's own uptime there, shorter than the host's.
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):  # AttributeError: no CLOCK_BOOTTIME (macOS)
        return None


def _is_this_host(lease: dict) -> bool:
    """Is the lease's pid one of this host's (and pid namespace's)? By boot id where there is one (a renamed
    host stays itself, two hosts named alike stay apart); else (macOS) by name and machine id."""
    facts = _get_host_facts()
    if facts["boot"]:
        return lease.get("boot") == facts["boot"] and lease.get("pidns") == facts["pidns"]
    # No boot id (macOS): the machine id too, or two Macs named alike would read each other's pids here.
    return (bool(facts["machine"]) and lease.get("machine") == facts["machine"]
            and lease.get("host") == facts["host"] and not lease.get("boot"))


def _is_own_lease(lease: dict) -> bool:
    """This very process's, whatever the host is called now (a laptop renamed while it held the lease)."""
    facts = _get_host_facts()
    return (lease.get("pid") == os.getpid() and lease.get("start") == proc_start(os.getpid())
            and lease.get("boot", "") == facts["boot"] and lease.get("pidns", "") == facts["pidns"])


def _is_lease_live(lease: dict, lease_mtime: float, server_now: float) -> bool:
    """This host's (boot, pid namespace): while its holder (pid and start) runs. This machine's from an
    earlier boot (its name and machine id; written before this boot began): gone. Any other (another host, or one read part-written):
    until STALE_HOLDER_S after it was written. Every age is by the file server's clock (`lease_mtime` against
    `server_now`, the mtime of a file this waiter just wrote): no two hosts' clocks are compared."""
    if lease and _is_this_host(lease):
        pid, start = lease.get("pid"), lease.get("start")
        return isinstance(pid, int) and pid > 0 and bool(start) and proc_start(pid) == start
    facts = _get_host_facts()
    uptime = _get_uptime_s()
    if (lease and uptime is not None and facts["machine"] and lease.get("machine") == facts["machine"]
            and lease.get("host") == facts["host"] and lease.get("boot") and lease.get("boot") != facts["boot"]
            and lease_mtime < server_now - uptime):
        return False  # this machine (name and machine id), before its reboot
    return server_now - lease_mtime < STALE_HOLDER_S


def _claim_lease(root: Path) -> bool:
    """Take the lease: True when this process holds it now (a stale one is taken down first), False while
    another live holder does or when the share cannot be written just now."""
    path = Path(root) / LEASE_NAME
    facts = _get_host_facts()
    record = {**facts, "pid": os.getpid(), "start": proc_start(os.getpid()), "at": time.time()}
    unique = f"{socket.gethostname()}.{facts['pidns'].strip('pid:[]') or 0}.{os.getpid()}.{os.urandom(4).hex()}"
    staged = path.with_name(f"{path.name}.{unique}.tmp")
    is_staged = False
    try:
        with open(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
            is_staged = True
            json.dump(record, handle)
        server_now = staged.stat().st_mtime
        if _link_lease(staged, path, record):
            return True
        held = _read_json(path)
        if held and _is_own_lease(held):
            return True
        try:
            judged = path.stat()
        except FileNotFoundError:
            return _link_lease(staged, path, record)  # released meanwhile
        if _is_lease_live(held, judged.st_mtime, server_now):
            return False
        _take_down_stale_lease(path, held, judged, server_now)
        return _link_lease(staged, path, record)  # at once: a caller that waits 0 s is not told busy
    except OSError as exc:
        _log(f"the install lease could not be read or written ({exc}); trying again")
    finally:
        if is_staged:
            with contextlib.suppress(OSError):
                os.unlink(staged)
    return False


def _link_lease(staged: Path, path: Path, record: dict) -> bool:
    """Put the lease in place unless one is there: a hard link (atomic on NFS), else an exclusive create."""
    try:
        os.link(staged, path)
        return True
    except FileExistsError:
        return False
    except OSError:  # no hard links here (s3fs, gcsfuse)
        try:
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            return True
        except FileExistsError:
            return False


def _take_down_stale_lease(path: Path, judged: dict, judged_stat: os.stat_result, server_now: float) -> None:
    """Remove the lease judged stale, one waiter at a time (`install.lock.lease.break`, an exclusive create),
    and only while it is still the very file judged (inode, device, mtime and record): no waiter ever removes
    a lease another wrote after the judgement. A break left by a waiter that died goes after LEASE_BREAK_S."""
    breaker = path.with_name(f"{path.name}.break")
    try:
        handle = os.open(breaker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            own = os.fstat(handle)
        finally:
            os.close(handle)
    except FileExistsError:
        with contextlib.suppress(OSError):
            left = breaker.stat()
            if server_now - left.st_mtime > LEASE_BREAK_S:
                _remove_if_same(breaker, left)
        return
    except OSError:
        return
    try:
        if _read_json(path) == judged and _remove_if_same(path, judged_stat):
            _log(f"the install lease of {judged.get('host') or 'another host'} (pid {judged.get('pid')}) was "
                 "stale: removed")
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            _remove_if_same(breaker, own)  # this waiter's own break, never one taken since


def _remove_if_same(path: Path, judged: os.stat_result) -> bool:
    """Remove `path` while it is still the very file judged (inode, device, mtime): a file put there since
    is left. (Between this stat and the unlink a waiter that stalls can still be overtaken: the module's
    accepted limit.)"""
    now = path.stat()
    if (now.st_ino, now.st_dev, now.st_mtime) != (judged.st_ino, judged.st_dev, judged.st_mtime):
        return False
    os.unlink(path)
    return True


def _drop_lease(root: Path) -> None:
    """Remove the lease when it is this process's (never another's)."""
    path = Path(root) / LEASE_NAME
    held = _read_json(path)
    if held and _is_own_lease(held):
        with contextlib.suppress(OSError):
            os.unlink(path)


def take_lock(root: Path, *, wait_s: float = LOCK_WAIT_S) -> int | None:
    """Take the install lock: its fd, or None when a live holder kept it for
    `wait_s` (a stale one of ours is stopped meanwhile). Not re-entrant: see
    `install_lock`."""
    if fcntl is None:
        return None
    path = lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + max(0.0, wait_s)
    looked = 0.0
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            pass
        except OSError as exc:
            # A filesystem without locks (some NFS homes): the lease below stands in.
            _log(f"the install lock cannot be taken here ({exc}); going on with the lease alone")
            break
        if time.monotonic() - looked >= 5.0:
            looked = time.monotonic()
            if _stop_stale_holder(root):
                continue
        if time.monotonic() >= deadline:
            os.close(fd)
            return None
        time.sleep(LOCK_POLL_S)
    # The lease too, on every filesystem: a flock may stop at this host (NFS `nolock`), and one folder may be
    # local on one host (the file server) and remote on another, so every writer takes both (F12).
    while not _claim_lease(root):
        if time.monotonic() >= deadline:
            os.close(fd)
            return None
        time.sleep(LEASE_POLL_S)
    _held[str(path)] = fd
    _write_holder(root)
    return fd


def release_lock(fd: int | None) -> None:
    if fd is None:
        return
    for key, held in list(_held.items()):
        if held == fd:
            del _held[key]
            _drop_lease(Path(key).parent)
    with contextlib.suppress(OSError):
        os.close(fd)  # the flock goes with its last fd


def release_inherited(root: Path) -> None:
    """Close the lock fd an exec handed over (the switch is done) and forget
    it -- only when it IS `root`'s install lock (an fd number from the
    environment could name anything this process opened since)."""
    raw = os.environ.pop(LOCK_FD_ENV, "")
    if not raw.isdigit():
        return
    fd = int(raw)
    if not _same_file(fd, lock_path(root)):
        return
    for key, held in list(_held.items()):
        if held == fd:
            del _held[key]
    _drop_lease(root)  # taken before the exec, by this same pid
    with contextlib.suppress(OSError):
        os.close(fd)


class LockBusy(RuntimeError):
    """Another live updater holds the install lock."""


@contextlib.contextmanager
def install_lock(root: Path, *, wait_s: float = LOCK_WAIT_S):
    """Hold the install lock for the block. Re-entrant: a process that holds it
    (taken here, or inherited across the hand-off's exec) takes nothing more.
    Raises LockBusy when a live holder kept it for `wait_s`. Without `fcntl`
    (Windows) it holds nothing."""
    if fcntl is None or holds(root):
        yield
        return
    fd = take_lock(root, wait_s=wait_s)
    if fd is None:
        raise LockBusy(f"another update holds {lock_path(root)}")
    try:
        yield
    finally:
        release_lock(fd)


# -- stage 1 -----------------------------------------------------------------------


def _child_env(cfg: dict) -> dict:
    """This process's environment, with what env.json recorded from the login
    shell (index, proxy, CA) for anything it does not set itself."""
    env = dict(os.environ)
    for name, value in (cfg.get("index_env") or {}).items():
        if isinstance(name, str) and isinstance(value, str) and name not in env:
            env[name] = value
    return env


def _is_self_hosted(record: dict) -> bool:
    """Did this computer's server say it is a customer's own (env.json, `lifeboat.write_env`)?"""
    return record.get("is_self_hosted") is True


def _install_inputs(cfg: dict, given: dict | None) -> dict:
    """extras, `--with` packages, the Python request, the fallback Python and
    uv: the caller's, else env.json's (one an older release wrote has no
    `fallback_python`: FALLBACK_PYTHON)."""
    source = given if isinstance(given, dict) else cfg
    extras = [e for e in source.get("extras") or [] if isinstance(e, str) and _EXTRA.match(e)]
    with_ = [w for w in source.get("with") or [] if isinstance(w, str) and w.strip()]
    python = source.get("python_request")
    fallback = source.get("fallback_python")
    return {
        "extras": sorted(set(extras) | {"all"}),
        "with": with_,
        "python_request": python if isinstance(python, str) and python else None,
        "fallback_python": fallback if isinstance(fallback, str) and fallback else FALLBACK_PYTHON,
        "uv": source.get("uv") or cfg.get("uv"),
    }


def install_command(uv: str, version: str, extras: list, with_: list, python: str | None,
                    pins: list | tuple = ()) -> list[str]:
    """`uv tool install probe-research[extras]==version`; with `pins` (the fetched
    wheels, `fetch_wheels`) probe-research is that file and probe-research-cli is
    added as one, so uv downloads neither (`rewrite_receipt` restates them after)."""
    command = [uv, "tool", "install", "--refresh-package", DIST, "--refresh-package", CLI_DIST]
    files = {requirement_name(Path(pin).name.split("-")[0]): Path(pin) for pin in pins}
    if files.get(DIST) and files.get(CLI_DIST):
        command += [f"{DIST}[{','.join(extras)}] @ {files[DIST].as_uri()}",
                    "--with", f"{CLI_DIST} @ {files[CLI_DIST].as_uri()}"]
    else:
        command.append(f"{DIST}[{','.join(extras)}]=={version}")
    for requirement in with_:
        command += ["--with", requirement]
    if python:
        command += ["--python", python]
    return command


def requirement_name(requirement: str) -> str:
    """A requirement's distribution name, normalized (`Foo_Bar>=1` -> `foo-bar`)."""
    found = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement or "")
    return re.sub(r"[-_.]+", "-", found.group(1)).lower() if found else (requirement or "").strip().lower()


def attempts(with_: list, retried: list, pinned: str | None, fallback: str | None = None) -> list:
    """The installs to try, in order, each `(--with packages, --python)`: as
    recorded (the packages an earlier install left out, `retried`, again
    first), then on `fallback` instead of the pin, then without `retried`,
    then without any `--with` -- the last resort on ANY failure (a deleted
    local path, a repository gone, a build that fails, a conflict: the CLI
    must not stay behind for a package of the person's; a wrong drop heals,
    as it is tried again first next time). No pin: `fallback` from the first
    try. `fallback` None is uv's own pick (before HANDOFF_VERSION 4). The
    same one twice is tried once."""
    names = {requirement_name(item) for item in with_}
    every = [*with_, *(item for item in retried if requirement_name(item) not in names)]
    found: list = []
    for packages, python in ((every, pinned or fallback), (every, fallback), (list(with_), fallback),
                             ([], fallback)):
        if (packages, python) not in found:
            found.append((packages, python))
    return found


def _is_active(layout: Layout, env: Path) -> bool:
    try:
        return env.resolve() == layout.tool_env.resolve()
    except OSError:
        return True  # unknown: treated as the active one, never deleted


def discard(layout: Layout, folder: str) -> None:
    """Delete `probe-versions/<folder>` (a failed or broken install: a
    version's folder, or a generation's), never the active env."""
    holder = layout.root / folder
    if not _is_active(layout, holder / DIST):
        shutil.rmtree(holder, ignore_errors=True)


def get_uv_step(said: str) -> str:
    """Where a uv run stopped, read from what it printed: before "Resolved" it was
    resolving, before "Prepared" fetching, before "Installed" installing, else compiling."""
    for word, step in (("Installed", STEP_COMPILE), ("Prepared", STEP_INSTALL), ("Resolved", STEP_FETCH)):
        if word in said:
            return step
    return STEP_RESOLVE


def _decode_said(out: object) -> str:
    if isinstance(out, bytes):
        return out.decode("utf-8", "replace")
    return out if isinstance(out, str) else ""


def install(layout: Layout, version: str, inputs: dict, env: dict,
            folder: str | None = None, report: dict | None = None) -> tuple[Path | None, str, list]:
    """`probe-versions/<folder>/probe-research` (`folder`: the version's own
    name, else a generation's), `version` installed there by uv, a success
    only when uv exits 0 AND leaves a complete env (`complete`), tried in the
    order `attempts` gives (the `--with` packages an earlier install left out,
    `dropped_with`, again first; without any `--with` last), within
    INSTALL_BUDGET_S. The Probe wheels are fetched first (`fetch_wheels`: resumed,
    stopped only by a stall) and handed to uv as files, uv's cap then UV_LOCAL_S; a
    fetch that has not finished ends it (the next one goes on), and a uv that times
    out ends it too. Returns `(env, "", --with left out)` or `(None, what uv said,
    [])`, the folder deleted; `report` gets `failed_step`, `install_s`, `stderr_tail`
    and `fetched_bytes`."""
    report = {} if report is None else report
    began = time.monotonic()
    report.update(failed_step=None, install_s=None, stderr_tail="", fetched_bytes=0)
    folder = folder or version
    holder = layout.root / folder
    target = holder / DIST

    def fail(step: str, said: str, tail: str = "") -> tuple[None, str, list]:
        report.update(failed_step=step, install_s=round(time.monotonic() - began, 1), stderr_tail=tail[-TAIL_CHARS:])
        return None, said, []

    if _is_active(layout, target):
        return fail(STEP_INSTALL, f"{target} is the active environment and not a complete {version}")
    uv = find_uv(inputs.get("uv"), env)
    if uv is None:
        return fail(STEP_RESOLVE, "uv was not found")
    tries = attempts(list(inputs["with"]), layout.dropped_with(), inputs["python_request"],
                     inputs.get("fallback_python") or FALLBACK_PYTHON)
    every = tries[0][0]
    budget_ends = began + INSTALL_BUDGET_S
    known: dict = {}

    def get_facts(python: str | None) -> dict | None:
        if python not in known:
            known[python] = probe_interpreter(python, uv, env)
        return known[python]

    first = tries[0][1]
    fetched = fetch_wheels(version, lambda: get_facts(first), env, budget_ends - UV_LOCAL_S)
    report["fetched_bytes"] = fetched["bytes"]
    if fetched["state"] == "partial":
        _log(f"fetching {version}: {fetched['detail']}")
        return fail(STEP_FETCH, f"fetching CLI {version}: {fetched['detail']}")
    if fetched["state"] in ("skipped", "failed") and fetched["detail"]:
        # A fetch that failed outright (a proxy urllib cannot use, a host it cannot reach): uv's own download.
        _log(f"not fetched ({fetched['detail']}): uv downloads {version}")
    said, tail, step = "", "", STEP_INSTALL
    should_pin = fetched["state"] == "local"
    queue = list(tries)
    while queue:
        packages, pinned = queue.pop(0)
        left = budget_ends - time.monotonic()
        if left <= 0:
            said = f"the install ran out of its {INSTALL_BUDGET_S:g} s ({said})"
            break
        # Another Python may need other wheels (another arch): uv downloads for it.
        pins = fetched["pins"] if should_pin and (pinned == first or get_facts(pinned) == get_facts(first)) else []
        if pins:
            left = min(left, UV_LOCAL_S)
        shutil.rmtree(holder, ignore_errors=True)  # a half-finished earlier try
        holder.mkdir(parents=True, exist_ok=True)
        command = install_command(uv, version, inputs["extras"], packages, pinned, pins)
        child = {**env, "UV_TOOL_DIR": str(holder), "UV_TOOL_BIN_DIR": str(holder / ".bin"),
                 "UV_COMPILE_BYTECODE": "1"}
        _log("running " + " ".join(command[1:]))
        exit_code = None
        try:
            done = subprocess.run(command, env=child, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=left, check=False)
            exit_code = done.returncode
            tail = ((done.stderr or "") + (done.stdout or "")).strip()
            said = tail[-1500:] or f"exit {done.returncode}"
            step = get_uv_step(tail)
        except subprocess.TimeoutExpired as exc:
            tail = (_decode_said(exc.stderr) + _decode_said(exc.stdout)).strip()
            step = get_uv_step(tail)
            said = f"`uv tool install` timed out after {left:.0f} s at its {step} step; the next update tries again"
            _log(said)
            break  # the machine or the network, not the package set: no other try helps now
        except (OSError, subprocess.SubprocessError) as exc:
            said = f"{type(exc).__name__}: {exc}"
        if exit_code == 0 and pins and not rewrite_receipt(target, version):
            said, step, should_pin = f"the receipt of {version} installed from the fetched wheels could not be " \
                                   "restated", STEP_RECEIPT, False
            queue.insert(0, (packages, pinned))  # the same try again, as uv's own download
        elif exit_code == 0 and complete(target, version):
            report.update(install_s=round(time.monotonic() - began, 1), stderr_tail=tail[-TAIL_CHARS:])
            return target, "", [item for item in every if item not in packages]
        elif exit_code == 0:
            said = f"`uv tool install` exited 0 but left no complete {version} env: {said}"
        elif pins:
            should_pin = False
            queue.insert(0, (packages, pinned))  # uv refused the fetched files: the same try as uv's own download
        _log(f"`uv tool install` did not leave {version}: {said}")
    discard(layout, folder)
    return fail(step, said, tail)


def _exec(python: Path, argv: list, env: dict, fd: int, before_exec) -> None:
    """Become `python -I <argv>` (same pid, same stdio), the lock fd inherited."""
    os.set_inheritable(fd, True)
    try:
        if before_exec is not None:
            before_exec()
        with contextlib.suppress(Exception):
            sys.stdout.flush()
        with contextlib.suppress(Exception):
            sys.stderr.flush()
        os.execve(str(python), [str(python), "-I", *argv], env)
    except BaseException:
        with contextlib.suppress(OSError):
            os.set_inheritable(fd, False)
        raise


UPDATE_ARGV = ("-m", "probe.core.run", "update")


def stage1(
    trigger: str,
    *,
    argv: list | tuple | None = None,
    before_exec=None,
    tools: str | os.PathLike | None = None,
    base_url: str | None = None,
    install_inputs: dict | None = None,
    current: str | None = None,
    wait_s: float = LOCK_WAIT_S,
    acted: dict | None = None,
    rescue: bool = False,
) -> dict:
    """Stage 1 of every update: when a release newer than the active one
    exists (and is not rejected < 24 h ago), install it beside the active one
    and exec its `python -I <argv>` (default `-m probe.core.run update`) with
    PROBE_UPDATE_ADOPT, under the install lock, handed over. That never
    returns. Anything else returns `{"result": Result.*, ...}` and the caller
    goes on in-process, as before.

    `rescue` (a lifeboat's `broken_env`): the active env is rebuilt whatever
    the versions say, if it is still broken under the lock (`_rescue`).

    `tools`, `base_url`, `install_inputs` (extras, with, python_request,
    fallback_python, uv)
    and `current` (the caller's own version, when the active one cannot be
    read) override env.json; `before_exec` runs just before the exec (release
    a lock of the caller's, leave a terminal screen); `acted` is written to
    `L/acted.json` just before it (a lifeboat rescue). Nothing at all while
    an uninstall is LIVE (`uninstalling`)."""
    if os.environ.get(ADOPT_ENV):
        return {"result": Result.ADOPT}
    why = uninstalling()
    if why:
        return {"result": Result.UNINSTALLING, "detail": why}
    cfg = read_env()
    env = _child_env(cfg)
    folder = Path(tools) if tools else Path(cfg["tools"]) if isinstance(cfg.get("tools"), str) else _tool_dir(env)
    layout = Layout(folder)
    if not layout.usable():
        return {"result": Result.NOT_MANAGED}
    fd = take_lock(layout.root, wait_s=wait_s)
    if fd is None:
        return {"result": Result.BUSY, "detail": f"another update holds {lock_path(layout.root)}"}
    try:
        why = uninstalling()  # it may have begun while this waited for the lock
        if why:
            return {"result": Result.UNINSTALLING, "detail": why}
        active = layout.active_version() or current
        latest, source = latest_release(base_url or cfg.get("base_url"), env, is_self_hosted=_is_self_hosted(cfg))
        answer = {"latest": latest, "active": active, "source": source}
        handing = _Handing(layout, cfg, env, install_inputs, fd, trigger, active, argv, before_exec, acted, answer)
        if rescue:
            return _rescue(handing)
        if latest is None:
            return {"result": Result.NO_TARGET, **answer}
        if not release(active):
            return {"result": Result.UNKNOWN_ACTIVE, **answer}
        target = find_target(layout.record(), latest, active, source)
        if target is None:
            return {"result": Result.CURRENT, **answer}
        if rejected_recently(layout.record(), latest):
            return {"result": Result.REJECTED, **answer}
        if target != latest:
            answer["kept_target"] = target
            _log(f"going on with {target}, part-way fetched, before {latest}")
        return _hand_over(handing, target, target)
    finally:
        release_lock(fd)


class _Handing:
    """What one stage 1 hands over with: the layout, env.json and the
    environment, the caller's overrides, the lock fd, and what it read.
    `came_from` is what the exec'd release reports it came from
    (`PROBE_HANDOFF_FROM`): the active version, or for a rescue the broken
    env's `Layout.broken_label`."""

    def __init__(self, layout: Layout, cfg: dict, env: dict, install_inputs: dict | None, fd: int, trigger: str,
                 active: str | None, argv, before_exec, acted: dict | None, answer: dict) -> None:
        self.layout, self.cfg, self.env, self.install_inputs, self.fd = layout, cfg, env, install_inputs, fd
        self.trigger, self.active, self.argv, self.before_exec = trigger, active, argv, before_exec
        self.acted, self.answer = acted, answer
        self.came_from = active or ""
        self.rescue = False


def _hand_over(h: _Handing, version: str, folder: str) -> dict:
    """Install `version` at `probe-versions/<folder>/probe-research` unless a
    complete env is there, check its update path imports (`starts`), and exec
    it, the lock handed over -- unless an uninstall began meanwhile. Returns
    only when it did not exec."""
    layout, answer = h.layout, h.answer
    target = layout.root / folder / DIST
    dropped: list = []
    should_install = not complete(target, version)
    if not should_install and _has_unrestated_receipt(target) and not rewrite_receipt(target, version):
        should_install = True  # stopped between uv's receipt and its restating, and it cannot be restated now: again
    if h.acted is not None:
        # Step one of the rescue's record (v7): what it went for, before the install that may take minutes.
        write_acted({**h.acted, "state": ActedState.ATTEMPTED, "from": h.came_from, "to": version})
    if should_install:
        report: dict = {}
        installed, said, dropped = install(layout, version, _install_inputs(h.cfg, h.install_inputs), h.env,
                                           folder=folder, report=report)
        answer.update({key: value for key, value in report.items() if value not in (None, "")})
        if installed is None:
            return {"result": Result.INSTALL_FAILED, "detail": said, **answer}
    problem, broken = starts(target)
    if problem and broken:
        # It would die before it could reject itself: never exec'd, and
        # deleted, so the next update installs it afresh (a rescue deletes
        # only what it installed itself).
        if should_install or not h.rescue:
            discard(layout, folder)
        if h.rescue and should_install and version == h.active:
            # The one failure a rebuild of the active version would repeat
            # an hour on: the copy it just installed does not start either.
            hold_rebuild(version, f"the rebuilt {version} did not start: {problem}")
        return {"result": Result.INSTALL_FAILED, "detail": f"CLI {version} does not start: {problem}", **answer}
    if problem:
        # The check could not finish (a loaded machine): kept, tried next time.
        return {"result": Result.UNCHECKED,
                "detail": f"CLI {version} could not be checked ({problem}); the next update tries again", **answer}
    why = uninstalling()
    if why:
        # It began while this installed: nothing is handed over, and what this
        # run installed goes (the uninstall's list of what to delete was made
        # before it existed).
        if should_install:
            discard(layout, folder)
        return {"result": Result.UNINSTALLING, "detail": why, **answer}
    exec_env = {**h.env, ADOPT_ENV: str(target), LOCK_FD_ENV: str(h.fd), TRIGGER_ENV: h.trigger,
                FROM_ENV: h.came_from}
    exec_env.pop(DROPPED_WITH_ENV, None)
    if dropped:
        exec_env[DROPPED_WITH_ENV] = json.dumps(dropped)

    def before() -> None:
        if h.acted is not None:
            write_acted({**h.acted, "state": ActedState.ATTEMPTED, "from": h.came_from, "to": version,
                         "handed": True})
        if h.before_exec is not None:
            h.before_exec()

    _log(f"CLI {h.came_from or '?'} -> {version} ({answer.get('source') or 'no manifest'}): handing the update "
         f"to {folder}")
    try:
        _exec(env_python(target), list(h.argv or UPDATE_ARGV), exec_env, h.fd, before)
    except OSError as exc:
        return {"result": Result.EXEC_FAILED, "detail": f"{type(exc).__name__}: {exc}", **answer}
    raise AssertionError("unreachable: execve returned")  # pragma: no cover


def _rescue(h: _Handing) -> dict:
    """A lifeboat's `broken_env` (R10): the active env is broken whatever the
    versions say -- gone, without its python, or its update path does not
    import (`Layout.broken`, asked again here, under the lock) -- so it is
    rebuilt: the newest release when the active one is behind it or its
    version cannot be read, else the active version (`rescue_version`),
    installed beside it and handed the update, as any stage 1 hands it, in
    the folder `_rebuild_folder` picks: nothing that exists is replaced or
    deleted. A check that could not finish is no breakage (`Result.HEALTHY`).
    The exec'd release reports it came from `<version>+broken`
    (`Layout.broken_label`): a change, never "already at <version>". A
    fresh copy of the ACTIVE version that does not start either holds that
    version off for REBUILD_HOLD_S (`hold_rebuild`, in `_hand_over`); any
    other failure is tried again an hour on."""
    layout, answer = h.layout, h.answer
    problem, broken = layout.broken()
    answer["problem"] = problem
    if not broken:
        return {"result": Result.HEALTHY, **answer}
    latest, active = answer["latest"], h.active
    record, held, source = layout.record(), held_rebuilds(), answer.get("source")
    version = rescue_version(latest, active, record, held=held, source=source,
                             absent=lambda pick: fetch_release_json(DIST, pick, h.env)[1],
                             newest=lambda: fetch_index_releases(h.env))
    if version is None:
        return {**answer, **no_rebuild(latest, active, record, held, source=source)}
    folder = _rebuild_folder(layout, version)
    answer["folder"] = folder
    h.came_from, h.rescue = layout.broken_label(active), True
    _log(f"the active CLI {h.came_from} is broken ({problem}): rebuilding {version} in {folder}")
    return _hand_over(h, version, folder)


def _usable_copy(layout: Layout, folder: str, version: str) -> bool:
    """Is `probe-versions/<folder>` a complete `version` env, not the active
    one, whose update path imports (or whose check could not finish: it is
    then tried as it is, and kept)?"""
    env = layout.root / folder / DIST
    return not _is_active(layout, env) and complete(env, version) and not starts(env)[1]


def _rebuild_folder(layout: Layout, version: str) -> str:
    """Where a rescue puts `version`, never over anything that exists: the
    version's own folder when there is none, or when it holds a usable copy
    (`_usable_copy`); a folder there in any other state -- the active env, a
    half-finished or broken copy, most often active.json's `previous` -- is
    left as it is. Else the newest generation when it is a usable copy (a
    rescue whose switch did not happen is tried again with it, never with one
    more download every hour); else a new one (`Layout.next_generation`)."""
    own = layout.root / version
    if not _is_active(layout, own / DIST) and (not os.path.lexists(own) or _usable_copy(layout, version, version)):
        return version
    newest = layout.newest_generation(version)
    if newest is not None and _usable_copy(layout, f"{version}{GENERATION_MARK}{newest}", version):
        return f"{version}{GENERATION_MARK}{newest}"
    return layout.next_generation(version)


# -- the lifeboat ------------------------------------------------------------------


def _log_fd() -> int:
    path = lifeboat_dir() / "handoff.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if path.stat().st_size > MAX_LOG_BYTES:
            path.unlink()
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)


def _detach(argv: list, env: dict | None = None) -> bool:
    """Start `argv` in a session of its own, its output to the lifeboat's log."""
    try:
        fd = _log_fd()
    except OSError:
        fd = subprocess.DEVNULL
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=fd, stderr=fd, cwd=str(Path.home()),
                         env=env, close_fds=True, start_new_session=True)
        return True
    except (OSError, ValueError) as exc:
        _log(f"could not start {argv[:3]}: {exc}")
        return False
    finally:
        if isinstance(fd, int) and fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def service_answers(socket_path: object, *, timeout: float = 5.0) -> bool | None:
    """Did the service at `socket_path` answer `service.hello`? None: no path known."""
    import socket

    if not isinstance(socket_path, str) or not socket_path or not hasattr(socket, "AF_UNIX"):
        return None
    hello = {"jsonrpc": "2.0", "id": 1, "method": "service.hello",
             "params": {"client": "cli", "client_version": f"handoff-{HANDOFF_VERSION}", "api": 1}}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(socket_path)
            conn.sendall((json.dumps(hello) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer and len(buffer) < 1024 * 1024:
                chunk = conn.recv(65536)
                if not chunk:
                    return False
                buffer += chunk
        message = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
        return isinstance(message, dict) and message.get("id") == 1
    except (OSError, ValueError):
        return False


def _this_file() -> str:
    return os.path.abspath(__file__)


def _acted_lately(last_act: dict, at: float, target: object) -> bool:
    """Was a rescue started less than ACT_RETRY_S ago that went for `target`
    or a newer release? The hour between rescues is for trying the SAME
    release again: one newer than the last rescue went for (newest wins) is
    tried at once."""
    began = last_act.get("at")
    return isinstance(began, (int, float)) and 0 <= at - began < ACT_RETRY_S and not newer(target, last_act.get("to"))


def _broken_env(state: dict, layout: Layout, at: float, target: str) -> tuple[bool, bool]:
    """(d), a keeper run with the service silent and the machine not behind:
    `(ask, act)`. Ask first, as (b) does: with the active env visibly broken
    (`Layout.structure`, or the last check found it so) and no ask younger
    than ASK_FRESH_S, ask now. Otherwise, once an ask (b's, or (c)'s
    periodic check) is SERVICE_DOWN_ACT_S to ASK_FRESH_S old and the service
    has been silent ever since it (`service_down_since` no later), check the
    env once for that ask (`Layout.broken`: it starts the env's interpreter)
    -- act only when that check says broken, never on a timeout or a kill.
    What it found is `state["env_check"]`."""
    asks = [t for t in (state.get("asked_at"), state.get("last_keeper_check"))
            if isinstance(t, (int, float)) and not isinstance(t, bool) and t <= at]
    asked = max(asks) if asks else None
    age = at - asked if asked is not None else None
    checked = state.get("env_check") if isinstance(state.get("env_check"), dict) else {}
    suspect = layout.structure() is not None or checked.get("broken") is True
    if suspect and (age is None or age >= ASK_FRESH_S):
        state["asked_at"], state["ask_awake_s"] = at, 0.0
        return True, False
    silent_since = state.get("service_down_since")
    awake_since_ask = state.get("ask_awake_s")
    if isinstance(awake_since_ask, (int, float)) and awake_since_ask < SERVICE_DOWN_ACT_S:
        return False, False  # (v7) the service has not had 5 AWAKE minutes since the newest ask
    if age is None or not SERVICE_DOWN_ACT_S <= age < ASK_FRESH_S or checked.get("ask") == asked \
            or not isinstance(silent_since, (int, float)) or silent_since > asked:
        return False, False
    problem, broken = layout.broken()
    state["env_check"] = {"at": at, "ask": asked, "broken": broken, "problem": problem, "target": target}
    if broken:
        _log(f"the active CLI env is broken ({problem}) and the service silent since it was asked: rebuilding "
             f"{target}")
    return False, broken


def count_awake_since(last_run: object, at: float, mono_now: float) -> float:
    """Seconds this machine was AWAKE since the lifeboat's last run (`last_run`: its
    `{"at", "mono"}`), never more: the awake clock's step (it stops while the machine
    sleeps) and never more than the wall clock's, nor AWAKE_STEP_MAX_S. After a reboot
    (the awake clock went back) only the time since that boot counts; no last run: 0."""
    if not isinstance(last_run, dict):
        return 0.0
    then_at, then_mono = last_run.get("at"), last_run.get("mono")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (then_at, then_mono)):
        return 0.0
    wall = at - then_at
    if wall <= 0:
        return 0.0
    step = mono_now - then_mono if mono_now >= then_mono else mono_now
    return max(0.0, min(wall, step, AWAKE_STEP_MAX_S))


def load_updater_record(named: object) -> dict:
    """The normal updater's record (`update.json`): at `named` (env.json's `update_state`), else
    the newest under `S/service/*/` (an env.json from before v7 names none). {}: none."""
    if isinstance(named, str) and named:
        return _read_json(Path(named))
    found = []
    with contextlib.suppress(OSError):
        for path in (state_root() / "service").glob(f"*/{UPDATE_STATE_NAME}"):
            with contextlib.suppress(OSError):
                found.append((path.stat().st_mtime, path))
    return _read_json(max(found)[1]) if found else {}


def get_updater_look(record: dict) -> float | None:
    """When the normal updater last looked (a check or a deferral), from its record; None: never."""
    deferred = record.get("last_deferred") if isinstance(record.get("last_deferred"), dict) else {}
    looked = [value for value in (record.get("last_check"), deferred.get("at"))
              if isinstance(value, (int, float)) and not isinstance(value, bool)]
    return float(max(looked)) if looked else None


def describe_updater_stuck(record: dict, behind_since: object, look_awake_s: object = None) -> str | None:
    """Why the normal updater is not bringing this machine forward, from its own
    record: UPDATER_FAILED_ACT cycles or more in a row ended not ok (online), or it
    has not looked at all (no check, no deferral) since the machine fell behind
    (`behind_since`, wall clock), or not for BEHIND_ACT_S awake seconds (`look_awake_s`).
    None: it runs and has not failed: nothing for the lifeboat to do, however long
    the machine is behind (a release train, a deferral)."""
    streak = record.get("failed_in_a_row")
    if isinstance(streak, int) and not isinstance(streak, bool) and streak >= UPDATER_FAILED_ACT:
        return f"the normal updater failed {streak} cycles in a row"
    look = get_updater_look(record)
    if look is None:
        return "the normal updater has no record of a check"
    if isinstance(behind_since, (int, float)) and look < behind_since:
        return "the normal updater has not run since the machine fell behind"
    if isinstance(look_awake_s, (int, float)) and look_awake_s >= BEHIND_ACT_S:
        return f"the normal updater has not looked for {look_awake_s / 3600:.0f} awake hours"
    return None


def lifeboat(trigger: str) -> int:
    """One lifeboat run (`lifeboat.sh <trigger>`; the keeper's every minute).

    Nothing at all while an uninstall is LIVE (`uninstalling`): not a read of
    env.json, not a write of its own clocks, not an ask. Cheap first: env.json,
    state.json and the tool link. It acts only for a managed CLI with
    automatic updates on:
      (a) behind (`is_wanted`, not rejected) for BEHIND_ACT_S by its own
          clock -> stage 1, detached, trigger `lifeboat`;
      (b) keeper runs, behind, the service silent (no `service.hello`
          answer): ASK first. The service exits when no session needs it, so
          a silent socket is most often an idle machine: with no ask of its
          own younger than ASK_FRESH_S (`asked_at`), it asks the service for a
          check (`probe.service.client check-now --trigger keeper`, which
          starts it) and does nothing else. A healthy service then updates
          the machine itself, the usual way. Only when the ask is
          SERVICE_DOWN_ACT_S to ASK_FRESH_S old, the service silent still and
          the machine still behind does it act: (a) now -- a service that
          cannot start. It only brings the newest release's rescue forward,
          never anything else. (Switching back after a bad switch is the
          guard's, in release code.)
      (c) keeper runs: no check of its own for KEEPER_CHECK_S -> ask the
          service for one (`probe.service.client check-now --trigger keeper`).
      (d) keeper runs, NOT behind (current, or the active version cannot be
          read), the service silent after an ask: the active env may be the
          reason (R10: no version comparison ever sees it). Asked as in (b)
          (`_broken_env`), then checked once per ask; broken -> stage 1,
          detached, `--reason broken_env`, which rebuilds the newest release
          (or the active version, when it is not behind) in a new folder
          beside it and hands that the update (`stage1(rescue=True)`). Never
          as a release older than ADOPT_SINCE, nor one whose own rebuild
          failed in the last REBUILD_HOLD_S (`held_rebuilds`).
    Each rescue waits ACT_RETRY_S before the same release is tried again.
    An uninstall that begins during a run is looked for again before it
    writes or starts anything.
    The clocks are its own (`L/state.json`), never the service's records."""
    if uninstalling():
        return EXIT_OK
    cfg = read_env()
    if not cfg or cfg.get("auto_update") is not True or cfg.get("managed") is not True:
        return EXIT_OK
    at = now()
    state = read_state()
    env = _child_env(cfg)
    layout = Layout(Path(cfg["tools"]) if isinstance(cfg.get("tools"), str) else _tool_dir(env))
    active = layout.active_version()
    last = state.get("last_manifest") if isinstance(state.get("last_manifest"), dict) else None
    latest, source = (last.get("latest"), last.get("source")) if last else (None, None)
    if not last or not isinstance(last.get("at"), (int, float)) or at - last["at"] >= MANIFEST_EVERY_S \
            or at < last["at"]:
        # Tried at most hourly, answered or not: an offline machine must not
        # spend two network timeouts every keeper minute.
        fetched, fetched_from = latest_release(cfg.get("base_url"), env, is_self_hosted=_is_self_hosted(cfg))
        latest, source = (fetched, fetched_from) if fetched else (latest, source)
        state["last_manifest"] = {"latest": latest, "source": source, "at": at}
    known = release(latest) is not None and release(active) is not None
    behind = known and is_wanted(latest, active, source) and not rejected_recently(layout.record(), latest, at)
    mono_now = get_awake_clock()
    awake = count_awake_since(state.get("last_run"), at, mono_now)
    state["last_run"] = {"at": at, "mono": mono_now}
    if isinstance(state.get("asked_at"), (int, float)) or isinstance(state.get("ask_awake_s"), (int, float)):
        # Awake time since the newest ask: b's `asked_at` or the periodic check's (a v6 state has none).
        state["ask_awake_s"] = float(state.get("ask_awake_s") or 0.0) + awake
    if behind:
        updater_record = load_updater_record(cfg.get("update_state"))
        look, looked_so_far = get_updater_look(updater_record), state.get("look_awake_s")
        if look is not None and look == state.get("updater_look") and isinstance(looked_so_far, (int, float)) \
                and not isinstance(looked_so_far, bool):
            state["look_awake_s"] = looked_so_far + awake
        else:
            state["updater_look"], state["look_awake_s"] = look, 0.0
        so_far = state.get("behind_awake_s")
        if state.get("behind_active") == active and isinstance(so_far, (int, float)) and not isinstance(so_far, bool):
            state["behind_awake_s"] = so_far + awake
        else:
            # Behind afresh, or progress (the active version moved): the clock starts again.
            state["behind_awake_s"], state["behind_since"], state["behind_active"] = 0.0, at, active
        # What a v1-v6 copy reads (`known-good/` may be one): its wall-clock start, aged by awake time only.
        state["first_seen_behind"] = at - state["behind_awake_s"]
        state["behind_version"] = latest
    elif known:
        for key in ("first_seen_behind", "behind_version", "behind_awake_s", "behind_since", "behind_active",
                    "updater_look", "look_awake_s"):
            state[key] = None
    last_act = state.get("last_act") if isinstance(state.get("last_act"), dict) else {}
    acted_lately = _acted_lately(last_act, at, latest)
    act: str | None = None
    why: str | None = None
    facts: dict = {}
    target = latest
    if behind and not acted_lately and state["behind_awake_s"] >= BEHIND_ACT_S:
        # (a) behind 12 AWAKE hours, and the normal updater's own record says it is failing or not running.
        record = updater_record
        stuck = describe_updater_stuck(record, state.get("behind_since"), state.get("look_awake_s"))
        if stuck:
            act = Act.BEHIND
            why = f"behind {state['behind_awake_s'] / 3600:.0f} awake hours; {stuck}"
            streak = record.get("failed_in_a_row")
            facts = {"behind_awake_h": round(state["behind_awake_s"] / 3600, 1),
                     "failed_in_a_row": streak if isinstance(streak, int) and not isinstance(streak, bool) else None}
    check = False
    ask = False
    if trigger == Trigger.KEEPER:
        answered = service_answers(cfg.get("socket"))
        if answered is True:
            state["service_down_since"] = None
            state["env_check"] = None  # it started: whatever an earlier check found is past
        elif answered is False:
            since = state.get("service_down_since")
            if not isinstance(since, (int, float)) or since > at:
                state["service_down_since"] = at
            if act is None and behind and not acted_lately:
                # (b): ask first (it wakes an idle service, which updates the
                # usual way); act only on an ask SERVICE_DOWN_ACT_S to
                # ASK_FRESH_S old that the service has not answered.
                asked = state.get("asked_at")
                age = at - asked if isinstance(asked, (int, float)) and asked <= at else None
                if age is None or age >= ASK_FRESH_S:
                    ask = True
                    state["asked_at"], state["ask_awake_s"] = at, 0.0
                elif age >= SERVICE_DOWN_ACT_S and float(state.get("ask_awake_s") or 0.0) >= SERVICE_DOWN_ACT_S:
                    # Gated on its own (not on the version lag's 12 h): silent for 5 AWAKE minutes after the ask.
                    act = Act.SERVICE_DOWN
                    why = f"the Probe service did not answer for {age / 60:.0f} min after it was asked to start"
                    facts = {"service_down_s": int(at - state["service_down_since"])}
            elif act is None and not behind:
                # (d): no version comparison sees a broken env at the latest.
                rebuild = rescue_version(latest, active, layout.record(), at, held=held_rebuilds(at), source=source)
                if rebuild is not None and not _acted_lately(last_act, at, rebuild):
                    ask, broken = _broken_env(state, layout, at, rebuild)
                    if broken:
                        act, target = Act.BROKEN_ENV, rebuild
                        found = state["env_check"].get("problem") if isinstance(state.get("env_check"), dict) else None
                        why = f"the active CLI env is broken ({found})" if found else "the active CLI env is broken"
                        facts = {}
        last_check = state.get("last_keeper_check")
        if act is None and (not isinstance(last_check, (int, float)) or at - last_check >= KEEPER_CHECK_S
                            or at < last_check):
            check = True
            state["last_keeper_check"], state["ask_awake_s"] = at, 0.0
    if act is not None:
        state["last_act"] = {"at": at, "reason": act, "from": active, "to": target, "why": (why or "")[:300],
                             "ran_by": trigger, "facts": {k: v for k, v in facts.items() if v is not None}}
    if uninstalling():
        # It began while this run read the network and the env (a minute or
        # more): nothing written, asked or started after all.
        return EXIT_OK
    write_state(state)
    if act is not None:
        _detach([sys.executable or "python3", "-I", _this_file(), "--stage1", "--trigger", Trigger.LIFEBOAT,
                 "--reason", act])
    elif check or ask:
        active_python = cfg.get("active_python")
        if isinstance(active_python, str) and os.path.isfile(active_python):
            _detach([active_python, "-I", "-m", "probe.service.client", "check-now", "--trigger", Trigger.KEEPER],
                    env)
    return EXIT_OK


# -- the command line ----------------------------------------------------------------


def selftest() -> int:
    """It parses, its constants are what they say, and what its modes import loads."""
    import socket  # noqa: F401
    import ssl  # noqa: F401
    import urllib.request  # noqa: F401

    assert isinstance(HANDOFF_VERSION, int) and HANDOFF_VERSION >= 1
    assert newer("1.0.10", "1.0.9") and not newer("1.0.0rc1", "0.9.0")
    assert generation_of("1.0.0+g2") == ("1.0.0", 2) and release("1.0.0+g2") is None
    if os.name != "nt" and fcntl is None:
        return EXIT_FAILED
    return EXIT_OK


def _arg(args: list, name: str) -> str | None:
    if name in args:
        index = args.index(name)
        if index + 1 < len(args):
            return args[index + 1]
    return None


def main(argv: list | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if "--selftest" in args:
            return selftest()
        trigger = _arg(args, "--trigger") or Trigger.CLI
        if "--lifeboat" in args:
            if trigger not in LIFEBOAT_TRIGGERS:
                _log(f"unknown trigger {trigger!r}")
                return EXIT_USAGE
            return lifeboat(trigger)
        if "--stage1" in args:
            reason = _arg(args, "--reason")
            acted = None
            if reason:
                # Why the lifeboat run that started this acted (its `last_act`): the alert names it.
                last = read_state().get("last_act")
                last = last if isinstance(last, dict) and last.get("reason") == reason else {}
                acted = {"at": now(), "reason": reason, "trigger": trigger,
                         **{key: last[key] for key in ("why", "ran_by", "facts") if key in last}}
            answer = stage1(trigger, acted=acted, rescue=reason == Act.BROKEN_ENV)
            _log(f"stage 1: {answer}")
            if acted is not None and _read_json(acted_path()).get("at") == acted["at"]:
                # Not handed over (an exec never returns): the record's last step is here.
                write_acted({**_read_json(acted_path()), "state": ActedState.FAILED,
                             "outcome": str(answer.get("result")),
                             "detail": str(answer.get("detail") or answer.get("problem") or "")[-300:],
                             **{key: answer[key] for key in ("failed_step", "install_s") if key in answer}})
            failed = answer.get("result") in (Result.INSTALL_FAILED, Result.EXEC_FAILED)
            return EXIT_FAILED if failed else EXIT_OK
        _log("usage: handoff.py --selftest | --stage1 --trigger T [--reason R] | --lifeboat --trigger T")
        return EXIT_USAGE
    except Exception as exc:  # noqa: BLE001 -- its own bug: the wrapper tries known-good
        _log(f"internal error: {type(exc).__name__}: {exc}")
        return EXIT_INTERNAL


if __name__ == "__main__":
    raise SystemExit(main())

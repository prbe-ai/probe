"""This machine's id as the CLI keeps it, read only: twin of `probe.sdk.settings.device_identity`.

Canonical in `probe/foundation/machine_slot/`, byte-copied into the tap and beside the hooks: stdlib only, no
`probe` or `tap` imports (each copy loads alone). It never mints or stamps: where the CLI would mint, this answers
None. A home copied to another machine holds the first machine's id, and an upload
naming that id would retire the first machine's capture keys (D19), so the CLI's witness rules apply here too.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import socket
import stat
import sys
from pathlib import Path

FILENAME = "device.json"
#: The server's `^[A-Za-z0-9_-]{16,128}$` (`request_identity._DEVICE_INSTANCE_RE`).
_DEVICE_INSTANCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
#: `probe.foundation.identity.machine`: a machine id names ONE machine (not `uninitialized`, not all zeros).
_MACHINE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_DEGENERATE_MACHINE_IDS = frozenset({"0" * 32})
_MACHINE_ID_FILES = ("/etc/machine-id", "/var/lib/dbus/machine-id")
_UUID_BYTES = 16
_UUID_WAIT_SECONDS = 2
_WITNESS_HEX_LEN = 32
_MAX_DEVICE_FILE_BYTES = 64 * 1024
#: `probe.foundation.identity.environment`'s container signals (a cgroup path word names a runtime).
_CGROUP_WORDS = ("kubepods", "crio", "libpod", "docker", "containerd", "lxc")

#: Cached only when non-empty, as the CLI does: a cached failure would pin a long-lived recorder to "no witness".
_machine_id_cache = ""


def load_device_instance_id() -> str | None:
    """The id the CLI's `device_instance_id()` answers on this machine without minting, else None."""
    try:
        home = Path.home()
    except (RuntimeError, KeyError, OSError):
        return None
    try:
        path = get_device_file(home)
    except OSError:  # a state folder this user cannot search: no id, never an upload stripped of its limit
        return None
    fingerprint = _get_home_fingerprint(home)
    witness = _get_machine_witness(home)
    canonical = _read(path)
    claimed = _get_claimed(canonical, witness)
    if claimed is not None:
        return claimed
    namespaced = _get_namespaced(path, witness) if witness is not None else None
    if namespaced is not None:
        claimed = _get_claimed(_read(namespaced), witness)
        if claimed is not None:
            return claimed
    current = _get_ours(canonical, witness, fingerprint)
    if current is not None:
        return current
    if _get_valid_id(canonical.get("device_instance_id")) is None:
        return None
    # Another machine's file on this home: only this machine's own sibling, never the other's id.
    return _get_ours(_read(namespaced or _get_namespaced(path, fingerprint)), witness, fingerprint)


def get_device_file(home: Path) -> Path:
    """`device_identity.device_file`: `PROBE_DEVICE_ID_PATH`, else beside an isolated `PROBE_CONFIG_PATH`, else
    the state-dir file (or the one beside the default config, where only that one exists)."""
    override = os.environ.get("PROBE_DEVICE_ID_PATH")
    if override:
        return Path(override)
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    default_config = (Path(xdg_config) if xdg_config else home / ".config") / "probe" / "config.json"
    config_override = os.environ.get("PROBE_CONFIG_PATH")
    if config_override and not _is_same_path(Path(config_override).expanduser(), default_config):
        return Path(config_override).parent / FILENAME
    beside = (Path(config_override).expanduser() if config_override else default_config).parent / FILENAME
    xdg_state = os.environ.get("XDG_STATE_HOME")
    state = (Path(xdg_state) if xdg_state else home / ".local" / "state") / "probe" / FILENAME
    return beside if not state.exists() and beside.exists() else state


def _is_same_path(left: Path, right: Path) -> bool:
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except (OSError, ValueError):
        return False


def _get_valid_id(value: object) -> str | None:
    return value if isinstance(value, str) and _DEVICE_INSTANCE_RE.fullmatch(value) else None


def _get_claimed(payload: dict, witness: str | None) -> str | None:
    """The id when the file records THIS machine's witness."""
    value = _get_valid_id(payload.get("device_instance_id"))
    recorded = payload.get("machine")
    if value is None or witness is None or not isinstance(recorded, str) or not recorded:
        return None
    return value if recorded == witness else None


def _get_ours(payload: dict, witness: str | None, fingerprint: str) -> str | None:
    """The id when this machine may claim it: by witness where the file has one, else by `home` (none = ours)."""
    value = _get_valid_id(payload.get("device_instance_id"))
    if value is None:
        return None
    if witness is not None and payload.get("machine"):
        return _get_claimed(payload, witness)
    if payload.get("home") not in (None, fingerprint):
        return None
    return value


def _get_namespaced(path: Path, witness: str) -> Path:
    digest = hashlib.sha256(witness.encode()).hexdigest()[:12]
    return path.with_name(f"{path.stem}-{digest}{path.suffix}")


def _get_home_fingerprint(home: Path) -> str:
    """The legacy witness, `<hostname>:<$HOME>`."""
    try:
        host = socket.gethostname().split(".")[0].strip()
    except OSError:
        host = ""
    return f"{host or 'unknown-host'}:{home}"


def _get_machine_witness(home: Path) -> str | None:
    machine = _load_machine_id()
    if not machine:
        return None
    digest = hashlib.sha256(f"{machine}:{home}".encode()).hexdigest()
    return f"m1:{digest[:_WITNESS_HEX_LEN]}"


def _load_machine_id() -> str:
    """`/etc/machine-id` outside a container, the macOS hardware UUID, else ""."""
    global _machine_id_cache
    if _machine_id_cache:
        return _machine_id_cache
    if not is_in_container():
        for candidate in _MACHINE_ID_FILES:
            try:
                value = Path(candidate).read_text(encoding="utf-8").strip()
            except (OSError, ValueError):
                continue
            if is_usable_machine_id(value):
                _machine_id_cache = value
                return value
    if sys.platform == "darwin":
        found = _load_darwin_host_uuid()
        _machine_id_cache = found if is_usable_machine_id(found) else ""
        return _machine_id_cache
    return ""


def is_usable_machine_id(value: str) -> bool:
    return bool(_MACHINE_ID_RE.fullmatch(value)) and value not in _DEGENERATE_MACHINE_IDS


def is_in_container(environ=None, root: str = "/") -> bool:
    """`probe.foundation.identity.environment.read_environment(...).has_runtime_mark`."""
    env = os.environ if environ is None else environ
    if env.get("KUBERNETES_SERVICE_HOST"):
        return True
    has_containerenv, has_dockerenv, cgroups = _load_file_facts(root)
    if has_containerenv or has_dockerenv or (env.get("container") or "").strip():
        return True
    return any(word in cgroups for word in _CGROUP_WORDS)


@functools.cache
def _load_file_facts(root: str) -> tuple[bool, bool, str]:
    """What a runtime leaves on disk, once per process."""
    base = Path(root)

    def read(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            return ""

    return (os.path.exists(base / "run" / ".containerenv"), os.path.exists(base / ".dockerenv"),
            read(base / "proc" / "self" / "cgroup") + "\n" + read(base / "proc" / "1" / "cgroup"))


def _load_darwin_host_uuid() -> str:
    """`gethostuuid(2)` with a finite wait (`{0, 0}` waits forever), lower-case hex, or ""."""
    try:
        import ctypes

        libc = ctypes.CDLL("libc.dylib")

        class _Timespec(ctypes.Structure):
            _fields_ = (("tv_sec", ctypes.c_int64), ("tv_nsec", ctypes.c_long))

        buffer_type = ctypes.c_ubyte * _UUID_BYTES
        libc.gethostuuid.argtypes = (buffer_type, ctypes.POINTER(_Timespec))
        libc.gethostuuid.restype = ctypes.c_int
        buffer = buffer_type()
        if libc.gethostuuid(buffer, ctypes.byref(_Timespec(_UUID_WAIT_SECONDS, 0))) != 0:
            return ""
        return bytes(buffer).hex()
    except (OSError, AttributeError, ValueError, ImportError):
        return ""


def _read(path: Path) -> dict:
    """The file as a dict, or {}: no symlink, regular files only, bounded (a shared home is untrusted)."""
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        return {}
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0))
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        raw = os.read(fd, _MAX_DEVICE_FILE_BYTES)
    except OSError:
        return {}
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}

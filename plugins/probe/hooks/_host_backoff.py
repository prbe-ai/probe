"""A hook's network call fails fast with no internet (hooks-never-block D5): its DNS and connect share one
CONNECT_S budget, and a host that would not resolve or connect in time is skipped by every hook for BACKOFF_S.

`probe.foundation.tls.network_down` counts a timeout as "not offline" on purpose, so a black-holed network
(dropped packets, an unanswered resolver: 10 s of DNS before urllib's own timeout starts) is never offline
there. This is the hooks' own rule. A skipped call fails as an unreachable host does: the caller's failure
path, as before. STDLIB ONLY, PYTHON 3.9, FAIL-OPEN.
"""

from __future__ import annotations

import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.request

#: DNS and connect together, seconds: past this the host counts as down.
CONNECT_S = 1.0
#: A down host is skipped this long, by every hook on the computer.
BACKOFF_S = 60.0
#: The skipped hosts' folder under the Probe state folder: one empty file per host, its mtime the failure.
FOLDER_NAME = "net-backoff"
_UNSAFE = re.compile(r"[^A-Za-z0-9.-]")


class HostSkipped(OSError):
    """The host failed within the last BACKOFF_S: not tried."""


class HostBackoff:
    """The hosts every hook skips for now, in files every process shares (a hook is a process per event)."""

    def __init__(self, folder: "str | None" = None) -> None:
        self._folder = folder

    def get_folder(self) -> str:
        if self._folder is not None:
            return self._folder
        state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
        return os.path.join(state, "probe", FOLDER_NAME)

    def _path(self, host: str) -> str:
        # Prefixed: a host of ".." must never name the folder above.
        return os.path.join(self.get_folder(), "host-" + _UNSAFE.sub("_", host.lower())[:200])

    def is_skipped(self, host: str, now: "float | None" = None) -> bool:
        try:
            age = (time.time() if now is None else now) - os.stat(self._path(host)).st_mtime
        except (OSError, ValueError):
            return False
        return 0 <= age < BACKOFF_S

    def mark_down(self, host: str) -> None:
        path = self._path(host)
        try:
            os.makedirs(os.path.dirname(path), 0o700, exist_ok=True)
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
            os.utime(path)
        except (OSError, ValueError):
            pass


BACKOFF = HostBackoff()


def _resolve(host: str, port: int, limit: float) -> list:
    """getaddrinfo within `limit` (it has no timeout of its own); socket.timeout past it."""
    found: list = []

    def lookup() -> None:
        try:
            found.append(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
        except OSError as exc:
            found.append(exc)

    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(limit)
    if not found:
        raise socket.timeout(f"{host}: no DNS answer in {limit:g} s")
    if isinstance(found[0], OSError):
        raise found[0]
    return found[0]


def connect(address: tuple, timeout: object = None, source_address: "tuple | None" = None) -> socket.socket:
    """`socket.create_connection`, its DNS and connect within CONNECT_S (or `timeout` when shorter), the
    host skipped while down; the socket then reads with `timeout`."""
    host, port = address[0], address[1]
    if BACKOFF.is_skipped(host):
        raise HostSkipped(f"{host}: down within the last {BACKOFF_S:g} s")
    # urllib passes socket's "no timeout given" sentinel when its caller gave none: the default then.
    read_timeout = timeout if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) \
        else socket.getdefaulttimeout()
    limit = min(CONNECT_S, read_timeout) if read_timeout else CONNECT_S
    deadline = time.monotonic() + limit
    try:
        addresses = _resolve(host, port, limit)
    except OSError:
        BACKOFF.mark_down(host)
        raise
    error: OSError = socket.timeout(f"{host}: no connect in {limit:g} s")
    timed_out = not addresses
    for index, (family, kind, proto, _name, sockaddr) in enumerate(addresses):
        left = deadline - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        sock = socket.socket(family, kind, proto)
        try:
            # Each address left gets an even share: a dead IPv6 route never eats a working IPv4's time.
            sock.settimeout(left / (len(addresses) - index))
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            sock.settimeout(read_timeout)
            return sock
        except socket.timeout as exc:
            timed_out, error = True, exc
        except OSError as exc:
            error = exc
        sock.close()
    if timed_out:
        BACKOFF.mark_down(host)
    raise error


class _Guarded:
    """An urllib handler whose connections open through `connect`."""

    def do_open(self, http_class, req, **kwargs):  # noqa: ANN001, ANN201
        def build(host, **options):  # noqa: ANN001, ANN202
            conn = http_class(host, **options)
            conn._create_connection = connect  # http.client's own seam for opening the socket
            return conn

        return super().do_open(build, req, **kwargs)


class GuardedHTTPHandler(_Guarded, urllib.request.HTTPHandler):
    pass


class GuardedHTTPSHandler(_Guarded, urllib.request.HTTPSHandler):
    pass


def _load_sibling(name: str):  # noqa: ANN202
    """A file beside this one by its path (`_hook_harness.load_sibling`, which is not always loadable from here)."""
    import importlib.util  # noqa: PLC0415

    key = f"_probe_hooks.{name}"
    if key not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(key, None)
            raise
    return sys.modules[key]


def make_server_context() -> "ssl.SSLContext | None":
    """TLS trust with the CA saved for the person's own server (`_server_ca.py`); None where there is none, or
    where SSL_CERT_FILE or SSL_CERT_DIR names every CA: urllib's default then, as before. Never raises."""
    if any(os.path.exists(os.environ.get(name) or "") for name in ("SSL_CERT_FILE", "SSL_CERT_DIR")):
        return None
    try:
        from pathlib import Path  # noqa: PLC0415

        server_ca = _load_sibling("_server_ca")
        cas = server_ca.choose_server_cas(server_ca.load_saved_servers(os.environ, Path.home), os.environ,
                                          _load_sibling("_machine_slot").is_our_address)
        return server_ca.make_trust(ssl.create_default_context, cas) if cas else None
    except Exception:  # noqa: BLE001 -- a hook never fails on it: the public CAs still verify
        return None


def make_https_handler() -> "GuardedHTTPSHandler | type":
    """The HTTPS handler for `urllib.request.build_opener`: `make_server_context`'s trust, connecting through
    `connect`."""
    context = make_server_context()
    return GuardedHTTPSHandler if context is None else GuardedHTTPSHandler(context=context)


def build_opener(*handlers) -> urllib.request.OpenerDirector:  # noqa: ANN002
    """`urllib.request.build_opener(*handlers)`, its HTTP and HTTPS connections through `connect`."""
    return urllib.request.build_opener(GuardedHTTPHandler, make_https_handler(), *handlers)

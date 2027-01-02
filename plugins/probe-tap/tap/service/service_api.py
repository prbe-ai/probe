"""Connect to the Probe service, starting it when nobody has (API v1, "Lifecycle").

    ensure()    connect; else take start.lock, try again, else spawn the CLI's
                python `-m probe.service` detached. Never waits for readiness
                unless asked: a hook's budget is a connect() and a fork.
    register()  session.register over one short connection (hello first).
    queue_hook() hooks.queue: a hook event's record-keeping routes, run once (D36).
    end()       session.end, likewise.
    check_now() ensure the service (waiting for it), then update.check_now:
                what the CLI and the plugin hook do instead of spawning an
                updater of their own while the switch is on (plan Q4)
    finish_recorders()  recorders.finish: one agent's streaming stops (`capture.turn_off`)
    hold_run() / release_run()  run.hold / run.release: a `probe exec`'s run
    add_tunnel() / remove_tunnel() / get_tunnels()  tunnel.add / .remove / .state:
                the loopback forwards to queue servers (IQ E5a)
    refresh_manifest()  manifest.refresh: a stale release-manifest cache
    drain_outbox() / watch_box() / send_telemetry()  outbox.drain, box.watch,
                telemetry.send: a training process's background work (plan
                Q5), each within one short budget (`call_within`)
    refresh_statusline() / sync_notes()  statusline.refresh / notes.sync: a
                hook's status-line read and team-note sync
    start_import()  import.start: an approved import's worker
                Never start the service: each is for a service that already
                runs (OSError when none answers), and the caller falls back.
    locations() where this machine's service keeps its socket and files
                (`python -m probe.service.client socket` prints them)
    call()      any method, for the CLI and tests.
    call_within()  one request, hello pipelined with it, under ONE deadline.
    Connection  a kept connection: the tap's registration thread holds one, so
                a restarted service is noticed (EOF) and re-told at once.

ONE source, byte-identical copies: the tap (`tap/service/`) and, through the
tap's `python -m tap service ...`, pi carry this folder's ten files because
neither can import `probe` (it lives in the CLI's uv tool env, they run under
the system python). `make sync-service-client` copies them under the same
names; `tests/test_service_client_sync.py` fails on drift. Stdlib only,
imports between the ten relative.

There is no switch: the service runs on every Linux and macOS machine with a new enough CLI (Probe does
not run on Windows, service-only D16). A session whose Probe mode is `off` never starts or holds it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

from . import paths
from .vocabularies import Client
from .wire import API_VERSION as API_VERSION  # a name the old module served
from .wire import JSONRPC, MAX_LINE_BYTES, Method, build_hello, encode, request

#: Every socket operation's deadline (plan X6: the registrant's own 2 s).
TIMEOUT_S = 2.0
#: What a training process waits for the service, at most, all told (connect,
#: hello, the call; plan Q5): a hand-off never holds a training loop longer.
HANDOFF_BUDGET_S = 0.25


class Unanswered(ConnectionError):
    """`call_within`: the request went out (or may have, in part) and no
    answer came back: the connection closed, or broke. The service may have
    acted on it."""


class AnswerTimeout(Unanswered, TimeoutError):
    """`call_within`: the request went out and no answer came in time."""


class ServiceError(Exception):
    """A JSON-RPC error answer: `code` is API v1's error code."""

    def __init__(self, code: int, message: str, data: object = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data


# -- connections --------------------------------------------------------------


class Connection:
    """One connection to the service: line-framed JSON-RPC, one call at a time."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._buffer = b""
        self._next_id = 0
        #: Notifications that arrived while waiting for an answer, oldest first.
        self.events: list = []

    @classmethod
    def open(cls, timeout: float = TIMEOUT_S) -> Connection:
        """Connect, or raise OSError (FileNotFoundError / ConnectionRefusedError
        when no service runs; PermissionError when the socket's folder is not
        this user's alone, so what answers there could be anyone's).

        Each of `get_socket_paths` in turn: a CLI that is not updated yet
        starts an older service, and this client must still find it. "None
        runs" (the first error) only when every one is absent or unlistened;
        a timeout or a foreign folder is raised as itself, never read as no
        service. A fallback's foreign folder (`/tmp/probe-<uid>`, made first by
        another user: `paths.ForeignFolder`) is skipped: no service of this user
        listens there. A connect a sandbox refused (EACCES, EPERM) is raised."""
        first = None
        for index, path in enumerate(get_socket_paths()):
            try:
                return cls._at(path, timeout)
            except (FileNotFoundError, ConnectionRefusedError) as exc:
                first = first or exc
            except paths.ForeignFolder:
                if index == 0:
                    raise
        raise first

    @classmethod
    def _at(cls, path, timeout: float) -> Connection:
        paths.require_private(path.parent)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(str(path))
        except BaseException:
            sock.close()
            raise
        return cls(sock)

    def fileno(self) -> int:
        return self.sock.fileno()

    def wait_readable(self, timeout: float) -> bool:
        """Has the service sent something (or closed), within `timeout`? (`select`)"""
        if self._buffer:
            return True
        import select

        readable, _, _ = select.select([self.sock.fileno()], [], [], max(0.0, timeout))
        return bool(readable)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _read_message(self, deadline: float | None = None) -> dict:
        """The next line's message; each read waits the socket's timeout. `deadline` (monotonic): none waits past it
        either, however the line comes in (TimeoutError), and the socket's timeout is as it was after."""
        silence = self.sock.gettimeout()
        try:
            while b"\n" not in self._buffer:
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError("the caller's deadline passed")
                    self.sock.settimeout(left if silence is None else min(silence, left))
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionResetError("the service closed the connection")
                self._buffer += chunk
                if len(self._buffer) > MAX_LINE_BYTES + 1 and b"\n" not in self._buffer:
                    raise ConnectionError("the service sent a line over 1 MiB")
        finally:
            if deadline is not None:
                self.sock.settimeout(silence)
        line, self._buffer = self._buffer.split(b"\n", 1)
        message = json.loads(line.decode("utf-8"))
        if not isinstance(message, dict):
            raise ConnectionError("the service sent something other than a JSON object")
        return message

    def call(self, method: str, params: dict | None = None, fds=()) -> object:
        """Send one request and return its `result`; ServiceError for an `error`.
        `fds`: file descriptors sent with the request's first bytes (SCM_RIGHTS)."""
        self._next_id += 1
        id_ = self._next_id
        line = encode(request(id_, method, params))
        if fds:
            sent = socket.send_fds(self.sock, [line], list(fds))
            line = line[sent:]
        if line:
            self.sock.sendall(line)
        while True:
            message = self._read_message()
            if message.get("method") == "event" and "id" not in message:
                self.events.append(message.get("params") or {})
                continue
            if message.get("jsonrpc") != JSONRPC or message.get("id") != id_:
                continue
            if "error" in message:
                err = message["error"] or {}
                raise ServiceError(int(err.get("code", 0)), str(err.get("message", "")), err.get("data"))
            return message.get("result")

    def hello(self, client: str, client_version: str, *, keepalive: bool = False) -> dict:
        answer = self.call(Method.HELLO, build_hello(client, client_version, is_keepalive=keepalive))
        return answer if isinstance(answer, dict) else {}

    def next_event(self, timeout: float) -> dict | None:
        """The next notification (after `events.subscribe`), or None by `timeout`."""
        if self.events:
            return self.events.pop(0)
        previous = self.sock.gettimeout()
        self.sock.settimeout(timeout)
        try:
            message = self._read_message()
        except socket.timeout:
            return None
        finally:
            self.sock.settimeout(previous)
        if message.get("method") == "event":
            return message.get("params") or {}
        return None


def get_socket_paths() -> list:
    """Where this machine's service may listen, in order: its socket; where a release before the
    `socket-dir` link (0.406.0 and older) put it when that path is too long,
    `/tmp/probe-<uid>/service-<hash of the folder>.sock`. Never another computer's: no shared
    socket in the root (F1 N1). A path too long to connect to is left out: with no link yet,
    `socket_path()` is one, and an older service still runs at the second (T9 manual C cells)."""
    found = []
    folder = paths.service_dir()  # read once: another thread may move the root (`handoff.prepare_state_root`)
    own = paths._socket_in(folder)  # noqa: SLF001
    if len(os.fsencode(str(own))) <= paths.MAX_SOCKET_PATH:
        found.append(own)
    if len(os.fsencode(str(folder / paths.SOCKET_NAME))) > paths.MAX_SOCKET_PATH:
        digest = hashlib.sha256(os.fsencode(str(folder))).hexdigest()[:16]
        found.append(Path("/tmp") / f"probe-{os.getuid()}" / f"service-{digest}.sock")
    return list(dict.fromkeys(found))


def connect(timeout: float = TIMEOUT_S) -> Connection | None:
    """A connection, or None when no service answers."""
    try:
        return Connection.open(timeout)
    except OSError:
        return None


def call(
    method: str,
    params: dict | None = None,
    *,
    client: str = Client.CLI,
    client_version: str = "unknown",
    timeout: float = TIMEOUT_S,
) -> object:
    """One request on its own connection (hello first). OSError when no service runs."""
    with Connection.open(timeout) as conn:
        conn.hello(client, client_version)
        return conn.call(method, params)


def call_within(
    method: str,
    params: dict | None = None,
    *,
    budget: float = HANDOFF_BUDGET_S,
    deadline: float | None = None,
    on_sent: Callable[[], None] | None = None,
    on_hello: Callable[[], None] | None = None,
    client: str = Client.SDK,
    client_version: str = "unknown",
) -> object:
    """One request on its own connection, its hello sent in the same write,
    the answer by `deadline` (monotonic; default `budget` seconds from now)
    all told (`call`'s timeout is per socket operation; here every operation
    gets what is left). OSError when no service answers in time;
    `Unanswered` (`AnswerTimeout` for time) once the request may have gone
    out, so a caller can tell "it may have it" from "it never got it";
    ServiceError for an error answer, the hello's included (a service from
    before the client kind or the method). `on_sent` is called just before
    the request is written; `on_hello` when the hello's answer comes."""
    if deadline is None:
        deadline = time.monotonic() + budget

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("the service did not answer in time")
        return remaining

    with Connection.open(left()) as conn:
        hello = build_hello(client, client_version)
        conn.sock.settimeout(left())
        if on_sent is not None:
            on_sent()
        buffer = b""
        try:
            conn.sock.sendall(encode(request(1, Method.HELLO, hello)) + encode(request(2, method, params)))
            conn._next_id = 2
            while True:
                while b"\n" not in buffer:
                    conn.sock.settimeout(left())
                    chunk = conn.sock.recv(65536)
                    if not chunk:
                        raise ConnectionResetError("the service closed the connection")
                    buffer += chunk
                    if len(buffer) > MAX_LINE_BYTES + 1 and b"\n" not in buffer:
                        raise ConnectionError("the service sent a line over 1 MiB")
                line, buffer = buffer.split(b"\n", 1)
                message = json.loads(line.decode("utf-8"))
                if not isinstance(message, dict) or message.get("jsonrpc") != JSONRPC:
                    continue
                if message.get("id") not in (1, 2):
                    continue  # an event (none before a subscribe), or not ours
                if "error" in message:
                    err = message["error"] or {}
                    raise ServiceError(int(err.get("code", 0)), str(err.get("message", "")), err.get("data"))
                if message.get("id") == 1 and on_hello is not None:
                    on_hello()
                if message.get("id") == 2:
                    return message.get("result")
        except socket.timeout as exc:
            raise AnswerTimeout(str(exc) or "the service did not answer in time") from None
        except (OSError, ValueError) as exc:  # closed, reset, or not an answer
            raise Unanswered(f"no answer: {exc!r}") from None

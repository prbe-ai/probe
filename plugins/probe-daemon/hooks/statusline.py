#!/usr/bin/env python3
"""Probe status-line segment: the command that prints what the Probe service draws (service-only D14).

Reads the status-line payload on stdin, hands it to this machine's Probe service
(`statusline.render`, drawn by `probe.service.jobs.statusline_render`), prints the ONE line
it answers, exits 0. When no service answers it asks for one (`probe.service.client ensure`,
detached, at most every ENSURE_EVERY_S) and, under Claude Code, waits for it (START_WAIT_S); still
no answer, it prints what the service is doing instead (`_service_state.py`: `  ● Probe service busy`,
updating, starting, not responding, down). Nothing here reads a chat's state or decides what to show.

CONTRACT — this runs on a RENDER PATH, once per status-line update:

  * NO NETWORK, and no `probe` subprocess on the way to an answer: one local socket
    round trip. `_service_paths.py` (copied beside this file) says where the socket is; only a draw
    with no answer loads `_service_state.py`.
  * SILENT ON EVERY FAILURE. Exit 0; a traceback here is a broken prompt.
  * ONE LINE, NEVER A NEWLINE. Claude Code renders each stdout line as its own row.

KIMI CODE (`$KIMI_CODE_HOME/tui.toml` `[status_line] command`) runs this too, with
`KIMI_CODE_STATUS_LINE=1` set: the service then draws Kimi's whole footer line 1. Kimi
kills the command after 300 ms (TIMEOUT_S stays inside it).

THE CURSOR CLI (`cli-config.json` `statusLine`) runs this too, through Probe's chain script, which
exports `PROBE_STATUS_LINE=cursor_agent` (a `_STATUS_LINE` variable: it travels to the service).

THE WAIT (Claude Code only): Claude Code draws the line once when a session opens and again only on
its next event or `refreshInterval`, so a first draw that gave up at TIMEOUT_S showed no status
for seconds while the service came up (1-2 s cold) or answered late. A draw with no answer:

  * nothing listening: asks again every RETRY_EVERY_S until START_WAIT_S after the last start was
    asked (a dead service costs one wait per ENSURE_EVERY_S, not one per draw);
  * the socket took the connection and is slow (a service busy, or launchd starting it): holds that
    connection, one draw per ENSURE_EVERY_S on this machine (HOLD_STAMP; a draw during a hold joins
    it). launchd takes every connection for a service that cannot start, and Claude Code cancels a
    draw on each update: a hold on every draw froze the line on its last text;
  * the connection closed unanswered (a service restarting): asks again, backing off to RETRY_MAX_S,
    under the same one-per-ENSURE_EVERY_S hold (a service that crashes on every start closes them all).

None waits past START_WAIT_S after its own start. Kimi (300 ms kill) and the Cursor chain (its own
`timeoutMs`) never wait.

STDIN MAY BE EMPTY (a chained command before this one drained it): the service then finds the
session in the environment this hands over (RENDER_ENV).
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time

#: The whole exchange (connect, hello, render), at most: inside Kimi's 300 ms.
TIMEOUT_S = 0.25
#: What the command prints with no line to show: a dot (unless NO_COLOR: red, or yellow for a state that ends by
#: itself), then the state's words.
LINE = "  ● {words}"
LINE_RED = "  \033[31m●\033[0m {words}"
LINE_YELLOW = "  \033[33m●\033[0m {words}"
#: The words when `_service_state.py` is missing or fails (`LINE_WORDS`' twins: an older CLI copied two files here).
DOWN_WORDS = "Probe service down"
UNAVAILABLE_WORDS = "Probe status unavailable"
#: The last time no service answered, for `probe statusline show`: `{"error", "state", "socket", "at"}`.
LASTFAIL_NAME = "statusline.lastfail"
#: Since when nothing answers (`_service_state.SILENT_NAME`, its twin): any answer removes it.
SILENT_STAMP = "statusline.silent"
#: The service's "too many requests" (`wire.ErrorCode.BUSY`).
BUSY_CODE = -32010


class _Unusable:
    """A reply arrived with no line: the service is up, so never "down", never a start, never a wait."""

    def __init__(self, is_busy: bool = False):
        self.is_busy = is_busy


UNUSABLE = _Unusable()
BUSY = _Unusable(is_busy=True)
#: The variables the service's renderer reads (`statusline_render.py`): the prefix, colour, the home
#: folder, and the caller's own Probe credential and config file (D11: they travel with the request;
#: the service never reads its own environment's); by suffix, every agent's session or thread
#: variable for a drained stdin and an agent's status-line switch, named by no agent here.
RENDER_ENV = ("PROBE_SL_PREFIX", "NO_COLOR", "HOME", "PROBE_TOKEN", "PROBE_MCP_TOKEN", "PROBE_CONFIG_PATH")
RENDER_ENV_SUFFIX = ("_SESSION_ID", "_THREAD_ID", "_STATUS_LINE")
MAX_PAYLOAD = 256 * 1024
#: A detached `ensure` is started at most this often (its stamp beside the service's folder: `_ensure_stamp`).
ENSURE_EVERY_S = 30.0
ENSURE_STAMP = "statusline.ensured"
#: Under Claude Code, how long a draw waits for a service that is starting or busy (THE WAIT).
START_WAIT_S = 5.0
RETRY_EVERY_S = 0.1
RETRY_MAX_S = 1.0
#: When a draw last held a connection the service was slow to answer; gone once one is answered.
HOLD_STAMP = "statusline.held"
#: The callers that never wait: Kimi's footer and a Probe-written chain (`statusline_render.py`
#: KIMI_STATUS_LINE_ENV and AGENT_ENV hold the same names).
KIMI_ENV = "KIMI_CODE_STATUS_LINE"
AGENT_ENV = "PROBE_STATUS_LINE"


class Unanswered(ConnectionError):
    """The socket took the connection and gave no line: it closed it first (`closed`: a service
    restarting or stopping), or nothing came in time (a service starting, busy or stuck).
    `greeted`: it answered hello before that, so it runs."""

    def __init__(self, closed: bool, greeted: bool = False):
        super().__init__("closed before answering" if closed else "no answer in time")
        self.closed = closed
        self.greeted = greeted


def _load_sibling(name: str):
    """A module beside this file, by EXPLICIT path only (never a bare import: a same-named module in
    the user's project would run on every render)."""
    import importlib.util  # noqa: PLC0415

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_probe_statusline{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render_env(environ) -> dict:
    return {k: v for k, v in environ.items()
            if (k in RENDER_ENV or k.endswith(RENDER_ENV_SUFFIX)) and len(v) <= 4096 and "\0" not in v}


def ask_service(paths, raw: str, deadline: float, hold=None, on_late=None) -> "str | _Unusable":
    """`statusline.render`'s line ("" when Probe draws nothing for this caller), or UNUSABLE: a reply
    with no line, or one this cannot read (BUSY: it has too many requests). OSError: no answer
    (Unanswered once the socket took the connection). `hold`, asked once when nothing has come by
    `deadline`, says how much longer to wait (Hold.until); `on_late(has_greeted)` is told first."""
    path = paths.socket_path()
    paths.require_private(path.parent)
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "service.hello",
         "params": {"client": "cli", "client_version": "statusline", "api": 1}},
        {"jsonrpc": "2.0", "id": 2, "method": "statusline.render",
         "params": {"payload": raw[:MAX_PAYLOAD], "env": render_env(os.environ)}},
    ]
    unsent = memoryview(b"".join(json.dumps(line).encode("utf-8") + b"\n" for line in lines))
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(max(deadline - time.monotonic(), 0.01))
        sock.connect(str(path))
        greeted = False
        try:
            buffer = b""
            while True:
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    try:
                        message = json.loads(line.decode("utf-8"))
                    except ValueError:  # not JSON or not UTF-8: a reply all the same, with no line
                        return UNUSABLE
                    if isinstance(message, dict) and message.get("id") == 1:
                        greeted = "result" in message
                    if isinstance(message, dict) and message.get("id") == 2:
                        error = message.get("error")
                        if isinstance(error, dict) and error.get("code") == BUSY_CODE:
                            return BUSY
                        result = message.get("result")
                        text = result.get("text") if isinstance(result, dict) else None
                        return text if isinstance(text, str) else UNUSABLE
                if len(buffer) > 1 << 20:
                    return UNUSABLE
                sock.settimeout(max(deadline - time.monotonic(), 0.01))
                try:
                    if unsent:  # a request past the socket's buffer waits for a service that reads
                        unsent = unsent[sock.send(unsent):]
                        continue
                    chunk = sock.recv(65536)
                except socket.timeout:
                    if on_late is not None:
                        on_late(greeted)
                    later = hold() if hold is not None else None
                    if later is None or later <= time.monotonic():
                        raise Unanswered(closed=False, greeted=greeted) from None
                    deadline, hold = later, None
                    continue
                if not chunk:
                    raise Unanswered(closed=True, greeted=greeted)
                buffer += chunk
        except Unanswered:
            raise
        except OSError as exc:  # reset or broken pipe: the service went away mid-request
            raise Unanswered(closed=True, greeted=greeted) from exc
    finally:
        sock.close()


def start_service(paths) -> "float | None":
    """Ask for a service (`probe.service.client ensure`, the CLI's own way), detached and never
    waited on, at most every ENSURE_EVERY_S. When the last start was asked (`time.time()`), or
    None: no CLI is installed here to start one."""
    import subprocess  # noqa: PLC0415

    stamp = _ensure_stamp(paths)
    now = time.time()
    try:
        age = now - os.stat(stamp).st_mtime
        if 0 <= age < ENSURE_EVERY_S:  # dated ahead (the clock stepped back): stale
            return now - age
    except OSError:
        pass
    python = None
    try:
        with open(paths.runtime_path(), encoding="utf-8") as handle:
            python = paths.find_this_machines_python(json.load(handle).get("python"))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    if not (isinstance(python, str) and os.path.isabs(python) and os.access(python, os.X_OK)
            and paths.has_its_probe(python)):
        fallback = str(paths.fallback_python())
        python = fallback if os.access(fallback, os.X_OK) else None
    if python is None or not _touch(stamp, now):
        return None  # a stamp that cannot be written cannot hold the starts to one per ENSURE_EVERY_S
    try:
        subprocess.Popen(  # noqa: S603 -- the CLI's own interpreter and client
            [python, "-I", "-m", "probe.service.client", "ensure"], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/", close_fds=True, start_new_session=True,
        )
    except OSError:
        return None
    return now


def _ensure_stamp(paths) -> str:
    """ENSURE_STAMP beside this machine's service folder, named by the machine: there before a
    service ever made that folder (a machine's first session: `ensure` makes it)."""
    return str(paths.root_dir() / f"{ENSURE_STAMP}.{paths.machine_key()}")


def _touch(path: str, now: float) -> bool:
    """Create or re-date `path` at `now` by THIS machine's clock, which every age here is read by (an
    NFS server dates a bare `os.utime(path, None)` by its own). False: it cannot be written."""
    try:
        with open(path, "a"):
            pass
        os.utime(path, (now, now))
    except OSError:
        return False
    return True


class Hold:
    """THE WAIT's hold on a connection the service is slow to answer, shared by this machine's draws
    through HOLD_STAMP: younger than START_WAIT_S, a hold under way (join it, to its end); younger than
    ENSURE_EVERY_S, one that got no answer (hold nothing); else take one."""

    def __init__(self, paths, started: float):
        self.stamp = os.path.join(str(paths.service_dir()), HOLD_STAMP)
        self.started = started
        self.held = False

    def until(self) -> "float | None":
        """When this draw may hold its connection until (`time.monotonic()`), or None. Too near this
        draw's end, or with a stamp that cannot be written, it holds nothing and writes nothing (a
        stamp would read as a hold that got no answer)."""
        now = time.time()
        try:
            age = now - os.stat(self.stamp).st_mtime
        except OSError:
            age = -1.0
        joining = 0 <= age < START_WAIT_S
        if not joining and 0 <= age < ENSURE_EVERY_S:
            return None
        end = self.started + START_WAIT_S
        if joining:
            end = min(end, time.monotonic() + START_WAIT_S - age)
        if end - time.monotonic() < RETRY_EVERY_S or not (joining or _touch(self.stamp, now)):
            return None
        self.held = True
        return end

    def answered(self) -> None:
        """A held connection was answered, with a line or not: the next slow draw may hold again."""
        if self.held:
            try:
                os.unlink(self.stamp)
            except OSError:
                pass


def can_wait(environ) -> bool:
    """Only Claude Code's own `statusLine` waits (THE WAIT)."""
    return not (environ.get(KIMI_ENV) or environ.get(AGENT_ENV))


def wait_for_service(paths, raw: str, started: float, asked_at: "float | None", failure: OSError,
                     hold: Hold) -> "tuple[str | _Unusable | None, OSError]":
    """THE WAIT after a first ask that got no answer (`failure`): what a later ask was answered (None:
    nothing), and the last ask's failure. Nothing listened to that ask: a service binds its socket
    before it can answer, so a slow connection then is held to the end of the start's window (already
    one per ENSURE_EVERY_S), whatever HOLD_STAMP says."""
    own_end = started + START_WAIT_S
    starting = not isinstance(failure, Unanswered)
    if not starting:
        end = hold.until() if failure.closed else None
        if end is None:
            return None, failure  # held to its end, or a hold got no answer lately
    elif asked_at is not None:
        end = min(own_end, time.monotonic() + (asked_at + START_WAIT_S - time.time()))
    else:
        return None, failure

    def window_end() -> float:
        return end

    delay = RETRY_EVERY_S
    while time.monotonic() + delay < end:
        time.sleep(delay)
        try:
            out = ask_service(paths, raw, min(end, time.monotonic() + TIMEOUT_S),
                              window_end if starting else hold.until)
            hold.answered()
            return out, failure
        except Unanswered as exc:
            failure = exc
            if exc.greeted:
                end_silence(paths)
            later = end if starting else hold.until()
            if not exc.closed or later is None:
                break
            end, delay = later, min(delay * 2, RETRY_MAX_S)
        except OSError as exc:
            failure = exc
    return None, failure


def end_silence(paths) -> None:
    """The service answered (its hello is enough): the next failed draw starts a new silence."""
    try:
        os.unlink(str(paths.root_dir() / f"{SILENT_STAMP}.{paths.machine_key()}"))
    except OSError:
        pass


class Outage:
    """A service that gives this draw no line: since when it is silent, and what it is doing (`_service_state.py`,
    loaded only once an ask got no answer)."""

    def __init__(self, paths):
        self.paths = paths
        self.states = None
        self.is_kept = None  # the silence is written down; None: not tried yet
        self.has_ended = False  # hello's end of it is written down: once, or it wipes a later draw's silence

    def note_late(self, has_greeted: bool) -> None:
        """No line so far. Written down before any wait (Claude Code may kill a draw that waits): a silence, or, once
        hello came, its end."""
        if has_greeted:
            if not self.has_ended:
                self.has_ended = True
                end_silence(self.paths)
            return
        if self.is_kept is not None:
            return
        self.is_kept = False
        try:
            self.is_kept = self._load_states().note_silence(self.paths) is not None
        except Exception:  # noqa: BLE001 -- see find_state
            pass

    def find_state(self, failure: "BaseException | None", asked_at: "float | None"):
        """The state behind the last ask's failure. Raises when `_service_state.py` cannot say (an older CLI copied
        no such file here, or it is half-written)."""
        states = self._load_states()
        has_greeted = isinstance(failure, Unanswered) and failure.greeted
        since = states.load_silent_since(self.paths) if self.is_kept else None
        # One that said hello and then closed the connection is on its way out: its files say why.
        return states.get_service_state(self.paths, failure, has_greeted=has_greeted and not failure.closed,
                                        asked_at=asked_at, silent_since=since)

    def _load_states(self):
        if self.states is None:
            self.states = _load_sibling("_service_state")
        return self.states


def make_line(words: str, *, is_passing: bool, color: bool) -> str:
    return (LINE if not color else LINE_YELLOW if is_passing else LINE_RED).format(words=words)


def make_unusable_line(reply: _Unusable, color: bool) -> str:
    """The line for a reply with no line in it."""
    if reply.is_busy:
        try:
            states = _load_sibling("_service_state")
            return make_line(states.LINE_WORDS[states.ServiceState.BUSY], is_passing=True, color=color)
        except Exception:  # noqa: BLE001
            pass
    return make_line(UNAVAILABLE_WORDS, is_passing=False, color=color)


def make_outage_line(outage: Outage, failure: "BaseException | None", asked_at: "float | None", color: bool) -> str:
    """The line for a service that gave none, and its record for `probe statusline show`. Never raises."""
    try:
        state = outage.find_state(failure, asked_at)
        line = make_line(outage.states.LINE_WORDS[state], is_passing=state in outage.states.PASSING_STATES, color=color)
    except Exception:  # noqa: BLE001 -- a render path may never traceback
        is_down = isinstance(failure, (FileNotFoundError, ConnectionRefusedError))  # `is_unlistened`, near enough
        state, line = None, make_line(DOWN_WORDS if is_down else UNAVAILABLE_WORDS, is_passing=False, color=color)
    _note_failure(outage.paths, failure, state)
    return line


def _note_failure(paths, failure, state) -> None:
    """Leave the last failed draw's cause beside the service's stamps for `probe statusline show`. Never raises."""
    try:
        error = type(failure).__name__ if failure is not None else "no answer"
        if isinstance(failure, OSError) and failure.errno:
            import errno as _errno  # noqa: PLC0415

            error = _errno.errorcode.get(failure.errno, error)
        record = {"error": error, "state": None if state is None else state.value,
                  "socket": str(paths.socket_path()), "at": time.time()}
        path = os.path.join(str(paths.service_dir()), LASTFAIL_NAME)
        temp = f"{path}.{os.getpid()}.tmp"  # two draws at once never share a temp file
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
            os.replace(temp, path)
        finally:
            if os.path.lexists(temp):  # a full disk is when the service is down: leave no temp per draw
                os.unlink(temp)
    except Exception:  # noqa: BLE001 -- a render path may never traceback
        pass


def main() -> int:
    started = time.monotonic()
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    except (OSError, ValueError):
        raw = ""
    try:
        out = draw(raw, started, color=not os.environ.get("NO_COLOR"))
    except Exception:  # noqa: BLE001 -- a render path may never traceback
        out = make_line(UNAVAILABLE_WORDS, is_passing=False, color=not os.environ.get("NO_COLOR"))
    if out:
        # No newline: the caller joins segments, and a newline would become a row.
        sys.stdout.write(out.replace("\n", " "))
    return 0


def draw(raw: str, started: float, *, color: bool) -> str:
    """The line to print: the service's, else what the service is doing."""
    out = failure = asked_at = None
    paths = _load_sibling("_service_paths")
    hold = Hold(paths, started) if can_wait(os.environ) else None
    outage = Outage(paths)
    try:
        out = ask_service(paths, raw, started + TIMEOUT_S, hold.until if hold else None, outage.note_late)
        if hold is not None:
            hold.answered()
    except Exception as exc:  # noqa: BLE001 -- OSError: no answer; anything else, waiting will not mend
        failure = exc
    if out is None:
        try:
            if isinstance(failure, OSError) and not isinstance(failure, PermissionError):
                # (a socket this draw may not open says nothing of the service)
                outage.note_late(isinstance(failure, Unanswered) and failure.greeted)
            asked_at = start_service(paths)
            if hold is not None and isinstance(failure, OSError):
                out, failure = wait_for_service(paths, raw, started, asked_at, failure, hold)
        except Exception:  # noqa: BLE001
            pass
    if out is None:
        return make_outage_line(outage, failure, asked_at, color)
    end_silence(paths)
    return make_unusable_line(out, color) if isinstance(out, _Unusable) else out


if __name__ == "__main__":
    sys.exit(main())

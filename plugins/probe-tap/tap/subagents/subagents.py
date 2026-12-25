"""Sends Claude sub-agents' chats on a thread of their own, so a chat's own capture never waits for them."""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from tap import threadenv
from tap.subagents.parent_chat import SUBAGENT_SOURCE
from tap.subagents.sweep import ServerTrouble, Sweep, SweepResult
from tap.transcripts.journal import SubagentsNotTaken, Wire

log = logging.getLogger("probe-research-tap.subagents")

#: How long after one pass began the next may.
SWEEP_EVERY_SECONDS = 60
#: The longest wait between passes while the server cannot be reached.
MAX_SERVER_WAIT_SECONDS = 600
#: How long a server with no door for sub-agents is left alone.
NO_DOOR_WAIT_SECONDS = 3600
#: How long a pass of a chat holds a sub-agent's next batch up at most.
MAX_CHAT_PASS_SECONDS = 10
#: The thread's name before its chat's id: its log lines go to that chat's log (`hosted._ThisThread`).
THREAD_NAME = "probe-subagents-"


class SubagentUploads:
    """The sub-agents' passes of one server, team and agent in this process. A thread runs while something is
    left to send, also after the chat whose recorder started it ended; `poke` starts it again."""

    def __init__(self, journal_folder: Path) -> None:
        self._sweep_folder = journal_folder
        self._sweep: Sweep | None = None
        self._thread: threading.Thread | None = None
        self._not_before = 0.0
        #: A pass is asked for, or bytes went and more wait: a Probe service stays for them (`is_sending`).
        self.is_sending = False
        #: A recorder ended: the next pass does not wait its turn (what its chat's sub-agents wrote last).
        self._is_hurried = False
        self._lock = threading.Lock()

    def start(self, session_id: str, make_wire: Callable[[], Wire], should_stop: Callable[[], bool], *,
              is_last: bool = False) -> None:
        """`is_last`: the recorder ends, so one more pass runs now, unless the server is being left alone."""
        with self._lock:
            wait = self._not_before - time.monotonic()
            if wait > (SWEEP_EVERY_SECONDS if is_last else 0):
                return
            if is_last:
                self._is_hurried = self.is_sending = True
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._run_in_env, args=(dict(os.environ), make_wire, should_stop),
                name=f"{THREAD_NAME}{session_id[:12]}", daemon=True)
            self.is_sending = True
            self._thread.start()

    def _run_in_env(self, env: dict, make_wire: Callable[[], Wire], should_stop: Callable[[], bool]) -> None:
        """Under the environment of the recorder that started it (`threadenv`: one per thread)."""
        environ = os.environ
        with environ.session(env) if isinstance(environ, threadenv.ThreadEnviron) else contextlib.nullcontext():
            try:
                self._run(make_wire, should_stop)
            except Exception:
                log.warning("sub-agents' chats: this pass failed; tried again later", exc_info=True)
            finally:
                self._end()

    def _end(self, *, is_done: bool = False) -> bool:
        """The thread ends; with `is_done`, only when no recorder asked for one more pass."""
        with self._lock:
            if self._thread is not threading.current_thread():
                return True  # it ended already, and another may run by now
            if is_done and self._is_hurried:
                return False
            self._thread, self._is_hurried = None, False
            was_sending, self.is_sending = self.is_sending, False
        if was_sending:
            _tell_idle()
        return True

    def _set_sending(self, is_sending: bool) -> None:
        with self._lock:
            was_sending, self.is_sending = self.is_sending, is_sending or self._is_hurried
            is_idle = was_sending and not self.is_sending
        if is_idle:
            _tell_idle()

    def _run(self, make_wire: Callable[[], Wire], should_stop: Callable[[], bool]) -> None:
        def rest(seconds: float) -> None:
            _wait(seconds, should_stop)  # as long as it worked: half of one core at most
            _wait(MAX_CHAT_PASS_SECONDS, lambda: not _is_chat_passing() or should_stop())

        # What it remembers of finished chats outlives the thread; the rest is this recorder's.
        previous = self._sweep
        self._sweep = sweep = Sweep(self._sweep_folder, make_wire, should_stop, rest)
        if previous is not None:
            sweep.finder, sweep.parked = previous.finder, previous.parked
            sweep.troubled, sweep.dropped = previous.troubled, previous.dropped

        def is_called() -> bool:
            return self._is_hurried or should_stop()

        wait = SWEEP_EVERY_SECONDS
        while not should_stop():
            began, self._is_hurried = time.monotonic(), False
            self._not_before = began + wait
            try:
                result, wait = sweep.run(), SWEEP_EVERY_SECONDS
            except SubagentsNotTaken as exc:
                log.info("sub-agents' chats wait: %s", exc)
                self._not_before = began + NO_DOOR_WAIT_SECONDS
                return
            except ServerTrouble as exc:
                result, wait = SweepResult(has_more=True), min(wait * 2, MAX_SERVER_WAIT_SECONDS)
                log.warning("sub-agents' chats wait %d s: %s", wait, exc)
            self._not_before = began + wait
            self._set_sending(result.is_sending)
            if not result.has_more and self._end(is_done=True):
                return
            _wait(began + wait - time.monotonic(), is_called)


_uploads: dict[str, SubagentUploads] = {}
_uploads_lock = threading.Lock()
#: A host's call when nothing is being sent any more (`watch_sending`).
_handle_idle: Callable[[], None] | None = None


#: When the pass each recorder of this process is in began: `{chat: time.monotonic()}`.
_chat_passes: dict[str, float] = {}


def note_chat_pass(session_id: str) -> None:
    """A recorder begins a pass over its own chat; its next `poke` says it is over. They share one interpreter."""
    _chat_passes[session_id] = time.monotonic()


def _is_chat_passing() -> bool:
    now = time.monotonic()
    return any(now - began < MAX_CHAT_PASS_SECONDS for began in list(_chat_passes.values()))


def is_sending() -> bool:
    """Are sub-agents' bytes going now, with more to follow? Their chat may have ended: a Probe service that
    hosts this tap stays until they are sent. False while the server cannot be reached."""
    return any(uploads.is_sending for uploads in list(_uploads.values()))


def watch_sending(handle_idle: Callable[[], None]) -> None:
    """Call `handle_idle` (any thread) each time `is_sending` may have turned False."""
    global _handle_idle
    _handle_idle = handle_idle


def _tell_idle() -> None:
    if _handle_idle is not None:
        with contextlib.suppress(Exception):
            _handle_idle()


def poke(journal_folder: Path, source: str, session_id: str, make_wire: Callable[[], Wire],
         should_stop: Callable[[], bool], *, is_last: bool = False) -> None:
    """Called by a recorder every few seconds, with the journal its chat is in: starts the sub-agents' pass when
    one is due and none runs. Never raises, never waits. `should_stop`: capture is off, or this process leaves.
    `is_last`: this recorder ends; what its chat's sub-agents wrote last goes too."""
    _chat_passes.pop(session_id, None)
    if source != SUBAGENT_SOURCE:
        return
    try:
        with _uploads_lock:
            uploads = _uploads.setdefault(str(journal_folder), SubagentUploads(Path(journal_folder)))
        uploads.start(session_id, make_wire, should_stop, is_last=is_last)
    except Exception:
        log.debug("sub-agents' pass not started", exc_info=True)


def _wait(seconds: float, should_end: Callable[[], bool]) -> None:
    until = time.monotonic() + seconds
    event = threading.Event()
    while (left := until - time.monotonic()) > 0 and not should_end():
        event.wait(min(left, 1.0))

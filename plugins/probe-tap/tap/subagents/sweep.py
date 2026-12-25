"""One pass over the sub-agents' chats waiting to go: which, in what order, how much."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from tap import config as cfg
from tap.subagents.finder import SubagentFile, SubagentFinder
from tap.subagents.parent_chat import ParentChat, begin_timing, load_parent_chats, load_vouch
from tap.transcripts import pinned
from tap.transcripts.journal import (
    DESTINATION_NAME,
    PARENT_STATE,
    DeliveryPending,
    Journal,
    ProtocolRestarted,
    ReconciliationRequired,
    SessionDeleted,
    SubagentsNotTaken,
    Wire,
    recoverable,
)
from tap.transcripts.off_times import LineJudge
from tap.transcripts.session_identity import validate_identity

log = logging.getLogger("probe-research-tap.subagents")

#: One pass: the chats' own budget (4 files, 8 MB in 10 minutes) is not touched.
MAX_FILES_PER_SWEEP = 50
MAX_BYTES_PER_SWEEP = 64 * 1024 * 1024
#: A long chat takes turns with the others.
MAX_BATCHES_PER_FILE = 4
#: A sub-agent that wrote nothing for this long is finished; one that goes on after it is sent on.
QUIET_SECONDS = 10 * 60
#: A file is looked at again this long after its last write (it may go on without its chat writing a line).
LOOK_AGAIN_SECONDS = 3600
#: After this many files in a row met server trouble, the trouble is the server's: the pass ends.
MAX_TROUBLES_IN_A_ROW = 3
#: How long a file that met it, or a passing failure here, waits, doubling: it never holds up the others.
TROUBLE_WAIT_SECONDS = 60
MAX_TROUBLE_WAIT_SECONDS = 3600


class ServerTrouble(Exception):
    """The server did not take or answer a request for now; nothing is lost."""


class LocalTrouble(Exception):
    """The disk or the journal failed for now; the file is as it was."""


@dataclass(frozen=True)
class SweepResult:
    #: Something is left, or a sub-agent is still at work: another pass is worth it.
    has_more: bool = False
    #: Bytes went and others wait only for the next pass's budget.
    is_sending: bool = False


@dataclass
class Sweep:
    """The passes of one server, team and agent. `journal_folder`: the chats' own journal, only read here."""

    journal_folder: Path
    make_wire: Callable[[], Wire]
    should_stop: Callable[[], bool]
    #: Called with the CPU seconds the last batch took.
    rest: Callable[[float], None]
    finder: SubagentFinder = field(default_factory=SubagentFinder)
    #: Files nothing can be done for until they change: `{sub-agent's id: SubagentFile.signature}`.
    parked: dict[str, tuple] = field(default_factory=dict)
    #: Files the server, or this computer, failed on: `{sub-agent's id: (times, not before)}`.
    troubled: dict[str, tuple[int, float]] = field(default_factory=dict)
    #: Deleted chats whose sub-agents' waiting batches are dropped.
    dropped: set[str] = field(default_factory=set)

    def run(self) -> SweepResult:
        """Send what fits in one pass. ServerTrouble
        when the server cannot be asked, SubagentsNotTaken when it has no door for them."""
        begin_timing()
        chats = list(load_parent_chats(self.journal_folder))
        found: list[tuple[ParentChat, list[SubagentFile], tuple]] = []
        for chat in chats:
            if chat.is_sending():
                files, look = self.finder.find_files(chat)
                if files:
                    found.append((chat, files, look))
                else:
                    self.finder.set_settled(chat, look)
        root = get_journal_root(self.journal_folder)
        deleted = {chat.session_id for chat in chats if chat.is_deleted} - self.dropped
        if not found and not (deleted and (root / self.journal_folder.name).is_dir()):
            return SweepResult()
        journal = _open_journal(self.journal_folder, root)
        try:
            if not journal.claim_live(_PASS_CLAIM):
                return SweepResult()  # another process of this computer is at it
            _drop_deleted(journal, deleted)
            self.dropped |= deleted
            return self._send_files(journal, found)
        finally:
            journal.close()

    def _send_files(self, journal: Journal, found: list[tuple[ParentChat, list[SubagentFile], tuple]]) -> SweepResult:
        now = time.time()
        waiting, unsent = set(), []
        for chat, files, _look in found:
            is_known = load_vouch(chat) is not None  # else its files take no place in the pass
            for file in files:
                state = journal.get(file.session_id)
                if self._is_at_rest(file, state):
                    if _is_looked_at(file, now):
                        waiting.add(file.session_id)
                    continue
                waiting.add(file.session_id)
                if is_known and self._is_due(file, state, now) and journal.conflict_retry_in(file.session_id) <= 0:
                    unsent.append(file)
        is_sending = self._send_in_turn(journal, sorted(unsent, key=lambda file: file.mtime, reverse=True), waiting, now)
        for chat, files, look in found:
            if not any(file.session_id in waiting for file in files):
                self.finder.set_settled(chat, look)
        return SweepResult(bool(waiting), is_sending)

    def _send_in_turn(self, journal: Journal, files: list[SubagentFile], waiting: set[str], now: float) -> bool:
        """Send `files` within the pass's budget; the ones done leave `waiting`. Whether bytes went and more wait."""
        wire, sent, troubles, is_cut = self.make_wire() if files else None, 0, 0, len(files) > MAX_FILES_PER_SWEEP
        for file in files[:MAX_FILES_PER_SWEEP]:
            if self.should_stop() or sent >= MAX_BYTES_PER_SWEEP:
                is_cut = True
                break
            try:
                read, is_done = self._send_file(journal, wire, file, is_quiet=_is_quiet(file, now))
            except (ServerTrouble, LocalTrouble) as exc:
                times = self.troubled.get(file.session_id, (0, 0.0))[0] + 1
                wait = min(TROUBLE_WAIT_SECONDS * 2 ** min(times - 1, 16), MAX_TROUBLE_WAIT_SECONDS)
                self.troubled[file.session_id] = (times, now + wait)
                if isinstance(exc, LocalTrouble):
                    log.warning("sub-agent chat %s waits %d s: %s", file.session_id, wait, exc)
                    continue
                troubles += 1
                if troubles >= MAX_TROUBLES_IN_A_ROW:
                    raise
                continue
            troubles = 0
            self.troubled.pop(file.session_id, None)
            sent += read
            is_cut = is_cut or (read > 0 and not is_done)  # a long one's next turn
            if is_done and not _is_looked_at(file, now):
                waiting.discard(file.session_id)
        return is_cut and sent > 0

    def _is_at_rest(self, file: SubagentFile, state: dict | None) -> bool:
        """Is nothing of it left to send while its file stays as it is?"""
        if not file.size or self.parked.get(file.session_id) == file.signature:
            return True
        return state is not None and bool(state.get("deleted") or (
            state.get("finalized") and state["source_byte_end"] == file.size))

    def _is_due(self, file: SubagentFile, state: dict | None, now: float) -> bool:
        """Has it bytes the server has not taken, or its end to say, and is no wait of its own running?"""
        if self.troubled.get(file.session_id, (0, 0.0))[1] > now:
            return False
        return state is None or state["source_byte_end"] != file.size or _is_quiet(file, now)

    def _send_file(self, journal: Journal, wire: Wire, file: SubagentFile, *, is_quiet: bool) -> tuple[int, bool]:
        """Send up to MAX_BATCHES_PER_FILE batches of it: `(bytes sent of it, are its lines so far all sent)`."""
        try:
            with pinned.hold_scoped_pin(file.path, file.identity):
                return self._send_batches(journal, wire, file, is_quiet=is_quiet)
        except SessionDeleted as exc:
            if journal.mark_deleted(file.session_id, file.path) or exc.newly:
                log.info("sub-agent chat %s was deleted with the chat that started it; not sent again", file.session_id)
            return 0, True
        except pinned.TranscriptSwapped:
            return 0, False  # another file stands there now: looked at afresh next time
        except SubagentsNotTaken:
            raise
        except ReconciliationRequired as exc:
            return 0, self._park(journal, file, exc)
        except (DeliveryPending, OSError, sqlite3.Error) as exc:
            raise LocalTrouble(str(exc)) from exc

    def _park(self, journal: Journal, file: SubagentFile, exc: ReconciliationRequired) -> bool:
        """A 409 waits its turn (`Journal.defer_conflict`); anything else until the file changes. Said once."""
        if exc.status_code == 409:
            journal.defer_conflict(file.session_id, exc.body_sha256)
            log.debug("sub-agent chat %s waits: %s", file.session_id, exc)
            return False
        self.parked[file.session_id] = file.signature
        log.warning("sub-agent chat %s is not sent until it changes: %s", file.session_id, exc)
        return True

    def _send_batches(self, journal: Journal, wire: Wire, file: SubagentFile, *, is_quiet: bool) -> tuple[int, bool]:
        vouch = _load_current_vouch(journal, file)
        if vouch is None:
            return 0, False
        state = journal.get(file.session_id)
        if state is None or not state["source_byte_end"] or state["path"] != str(file.path):
            if state is None and not _has_line_to_send(file, vouch):
                self.parked[file.session_id] = file.signature  # all of it is from an off time
                return 0, True
            self._adopt(journal, wire, file)
        start = journal.get(file.session_id)["source_byte_end"]
        settled: set[int] = set()
        for _ in range(MAX_BATCHES_PER_FILE):
            vouch = _load_current_vouch(journal, file)
            if vouch is None or self.should_stop():
                return _get_read(journal, file, start), False
            began = time.thread_time()
            try:
                is_staged_before = journal.pending(file.session_id) is not None
                body = journal.stage(file.session_id, cwd="", finalize=is_quiet,
                                     pasted_images=cfg.pasted_images_on(), parent_vouch=vouch)
                if body is None:
                    return _get_read(journal, file, start), True  # (quiet with a last line cut short: that too)
                # Asked again: a line written since `vouch` was read may be in it, and nothing goes once it is off.
                current = _load_current_vouch(journal, file)
                if current != vouch and not is_staged_before:
                    journal.drop_staged(file.session_id)
                    continue
                if current is None or self.should_stop():
                    return _get_read(journal, file, start), False
                _ask(journal.deliver, file.session_id, wire)
            except ProtocolRestarted:
                continue
            except ReconciliationRequired as exc:
                state = journal.get(file.session_id) or {}
                if not recoverable(exc) or state.get("last_seq") in settled:
                    raise
                settled.add(state.get("last_seq"))
                if _ask(journal.reconcile_pending, file.session_id, wire) is None:
                    raise
            finally:
                self.rest(time.thread_time() - began)
        state = journal.get(file.session_id) or {}
        return _get_read(journal, file, start), bool(state.get("finalized"))

    def _adopt(self, journal: Journal, wire: Wire, file: SubagentFile) -> None:
        """Its row, from what the server holds of it: an import of it is gone on with, never sent twice."""
        provenance = validate_identity(file.path, wire.source, file.session_id)
        if provenance.get("observed_lineage") != [file.parent.session_id]:
            raise ReconciliationRequired("its lines name another chat as the one that started it")
        cwd = provenance.get("source_cwd") or file.parent.cwd
        if not cwd or not Path(cwd).is_absolute():
            raise ReconciliationRequired("its working folder is not known")
        if cfg.cwd_disabled(Path(cwd)):
            raise LocalTrouble("capture is off for its folder")
        journal.ensure(
            file.session_id, file.path, _ask(wire.receipts, file.session_id), historical=False,
            provenance=provenance, cwd=cwd, parent_session_id=file.parent.session_id)


#: The journal claim one pass holds: one process of this computer at a time, let go of when it dies.
_PASS_CLAIM = "subagents-pass"


def get_journal_root(journal_folder: Path) -> Path:
    """Where the sub-agents' own journals are, beside the chats': an older tap drains every row of a journal it
    can see, and would send these without their parent."""
    return journal_folder.parent / "subagents"


def _open_journal(journal_folder: Path, root: Path) -> Journal:
    destination = json.loads((journal_folder / DESTINATION_NAME).read_text(encoding="utf-8"))
    return Journal(destination["base_url"], destination["customer_id"], destination["source"], directory=root)


def _ask(request: Callable, *args):
    """A request to the server: its answer, or ServerTrouble when it is the server's side that has to change
    (unreachable, refusing this computer's key), not the file."""
    try:
        return request(*args)
    except (SessionDeleted, ProtocolRestarted, SubagentsNotTaken):
        raise
    except DeliveryPending as exc:
        raise ServerTrouble(str(exc)) from exc


def _load_current_vouch(journal: Journal, file: SubagentFile) -> dict | None:
    """`load_vouch`, or None once capture is off for its chat's folder or its own."""
    cwd = (journal.get(file.session_id) or {}).get("cwd")
    if not file.parent.is_sending() or (cwd and cfg.cwd_disabled(Path(cwd))):
        return None
    return load_vouch(file.parent)


def _is_looked_at(file: SubagentFile, now: float) -> bool:
    return now - file.mtime < LOOK_AGAIN_SECONDS


def _is_quiet(file: SubagentFile, now: float) -> bool:
    return now - file.mtime >= QUIET_SECONDS


def _has_line_to_send(file: SubagentFile, vouch: dict) -> bool:
    """Was any line of it written while Probe was on for its parent? A chat of nothing is not begun."""
    since = vouch.get("since")
    if since is not None and file.mtime < since:
        return False
    judge = LineJudge(vouch)
    with pinned.open_transcript(file.path) as handle:
        return any(not judge.is_off(line) for line in handle)


def _get_read(journal: Journal, file: SubagentFile, start: int) -> int:
    return max(0, (journal.get(file.session_id) or {}).get("source_byte_end", start) - start)


def _drop_deleted(journal: Journal, chats: set[str]) -> None:
    """A deleted chat's sub-agents are deleted with it: what waits of them goes."""
    for state in journal.sessions() if chats else ():
        if state.get(PARENT_STATE) in chats and not state.get("deleted"):
            journal.mark_deleted(state["session_id"])

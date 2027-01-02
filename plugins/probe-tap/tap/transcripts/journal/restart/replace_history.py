"""Send a finished past chat again whole, in place of a server copy its first read cut short (the import's form of a
restart: `restart_stream` reads past every line from before Probe timed the chat, which for a past chat is all)."""

from __future__ import annotations

import hashlib
import json
import tempfile
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from ...pinned import open_transcript
from ...transcripts import nesting_exceeds

#: The stream a whole history was sent again as (`replace_history`): never judged cut short again.
REPLACED_STATE = "history_replaced"
#: The server's stream it would not let this computer replace, another one having sent it: not asked again.
REPLACE_REFUSED_STATE = "replace_refused"
#: The engine's 409 for a batch of another stream, one that would replace it among them (prbe-knowledge
#: `engine/sessions/receipts.py`): it does not say which of its rules was broken (`is_other_device_refusal`).
OWNED_BY_ANOTHER_STREAM = "session owned by another stream; reconcile receipts first"
#: The most receipts the server gives at once.
RECEIPTS_PAGE = 1000


@dataclass(frozen=True)
class CutHistory:
    """The bytes to send in place of a copy cut short: all the server holds of the file, as `path` has them."""

    path: Path
    size: int
    sha256: str
    #: It is being sent already: these are the bytes its first batch froze.
    is_started: bool
    #: Where this journal had the chat when it was judged (`_get_place`).
    place: tuple


@dataclass(frozen=True)
class Rehearsal:
    """What sending a `CutHistory` takes (`make_rehearsal`)."""

    #: The bytes of its batches. Not to be told from the file's size: what a parent wrote goes as nothing, and a server
    #: may take each line twice (protocol 3 with events).
    weight: int
    #: The frozen bytes they were made from.
    size: int
    sha256: str


class ReplaceHistoryMixin:
    """Part of Journal: its methods run with `self` the Journal; compose() folds them into Journal."""

    def find_cut_history(self, session_id: str, path: Path, remote: dict, wire) -> CutHistory | None:
        """What to send in place of the server's finished copy of a sub-agent's chat that an older release read from
        the start its header names, past its own first turns (`read_inherited_ends`). One already being sent comes
        first, whatever `path` holds by now. None when that copy stays for good: whole, not this file's, or one the
        server would not let this computer replace. Raises CutUnknown when that cannot be said, or done, now, and
        OSError when `path` cannot be read. `remote`: the receipts `wire` just gave."""
        stream, state = remote.get("stream"), self.get(session_id) or {}
        stream = stream if isinstance(stream, dict) else {}
        if _get_inherited_end_reader(self.source) is None or state.get("deleted"):
            return None
        if stream and _is_replacing(state, stream):
            snapshot, end = Path(state.get("snapshot_path") or path), state["historical_end"]
            return CutHistory(snapshot if snapshot.exists() else path, end, state["historical_hash"], True,
                              _get_place(state))
        stream_id = stream.get("stream_id")
        if stream and stream_id in (state.get(REPLACED_STATE), state.get(REPLACE_REFUSED_STATE)):
            return None
        with open_transcript(path) as handle:
            if not has_moved_start(handle, self.source) or remote.get("state") in ("legacy", "absent"):
                return None  # "absent": nothing of it is there to replace
        if remote.get("state") != "ready" or not stream:
            raise CutUnknown("the server does not say what it holds of this chat now")
        if stream.get("finalized") is not True:
            raise CutUnknown("this chat is still being sent to the server")
        read_to = state.get(INHERITED_END_STATE) if state.get(INHERITED_STREAM_STATE) == stream_id else None
        if not _is_cut_short(path, self.source, stream, read_to):
            return None
        if state.get(CARRIED_GAPS_STATE) or _has_kept_previous(
                state if state.get("stream_id") == stream_id else {}, session_id, path, remote, wire):
            return None
        accepts = remote.get("accepts")
        if not (isinstance(accepts, dict) and accepts.get("restart") is True):
            raise CutUnknown("the server does not take a chat again yet")
        if state.get(PARENT_STATE):
            # Its parent's recording sends it, by when Probe was on for the parent: an import never knows that.
            raise CutUnknown("this chat is sent with its parent's")
        if self.pending(session_id) is not None:
            raise CutUnknown("a batch of this chat waits on this computer", is_waiting=True)
        return CutHistory(path, stream["source_byte_end"], stream["prefix_sha256"], False, _get_place(state))

    def make_rehearsal(self, session_id: str, path: Path, remote: dict, cut: CutHistory, *, provenance: dict,
                       cwd: str | None, packing_cap: int | None = None) -> Rehearsal:
        """Make every batch that sends `cut`, all of it or the rest of one begun, in a journal thrown away: raises what
        would stop one, before the first drops the server's copy. Nothing is sent."""
        # Beside the journal, whose disk must have the room anyway: a system's temporary folder may be tiny.
        with tempfile.TemporaryDirectory(prefix=REHEARSAL_PREFIX, dir=self.directory) as folder, closing(type(self)(
                self.base_url, self.customer_id, self.source, directory=Path(folder))) as trial:
            state = self.get(session_id) if cut.is_started else None
            if state is not None:
                with trial.transaction():
                    trial._save(state)
                    if (body := self.pending(session_id)) is not None:  # its answer was lost: it goes again
                        trial._save_pending(session_id, body)
            trial.replace_history(session_id, path, remote, replace(cut, place=_get_place(state or {})),
                                  provenance=provenance, cwd=cwd)
            frozen, weight = trial.get(session_id), 0
            while (body := trial.stage(
                    session_id, cwd=cwd or "", historical_only=True, packing_cap=packing_cap)) is not None:
                weight += len(body)
                trial.acknowledge(session_id, _make_answer(body))
            return Rehearsal(weight, frozen["historical_end"], frozen["historical_hash"])

    def replace_history(self, session_id: str, path: Path, remote: dict, cut: CutHistory, *, provenance: dict,
                        cwd: str | None, rehearsed: Rehearsal | None = None) -> None:
        """Freeze `path` as a new stream whose first batch replaces the server's (`cut`: `find_cut_history` said so);
        one already begun goes on. DeliveryPending when the chat moved since it was judged or `rehearsed`;
        ReconciliationRequired when `path` does not begin with what the server's copy was read from."""
        stream = remote["stream"]
        with self.transaction():
            state = self.get(session_id) or {}
            if _get_place(state) != cut.place or not cut.is_started and self.pending(session_id) is not None:
                raise DeliveryPending("this chat moved while it was looked at", retryable=True)
            if cut.is_started:
                self.ensure(session_id, path, remote, historical=True, provenance=provenance, cwd=cwd)
                return
            kept = {key: state[key] for key in _KEPT_ON_REBASE if key in state}
            self._drop_session(session_id)
            fresh = self.ensure(session_id, path, {**remote, "stream": None}, historical=True, provenance=provenance,
                                cwd=cwd, sweep=False)
            _check_frozen(fresh, cut, rehearsed)
            with open_transcript(path) as handle:
                start, _named = _read_ends(handle, self.source)
            fresh.update(kept)
            fresh.update({
                "last_seq": stream["last_seq"],
                "protocol_version": _stream_protocol(fresh),
                RESTART_STATE: {"replaces": stream["stream_id"], "seq": stream["last_seq"] + 1},
                REPLACED_STATE: fresh["stream_id"],
                # Kept from its first byte: an older tap that sends this stream on reads the same lines.
                INHERITED_END_STATE: start, INHERITED_STREAM_STATE: fresh["stream_id"],
                INHERITED_PINNED_STATE: fresh["stream_id"],
            })
            self._save(fresh)

    def keep_server_history(self, session_id: str, path: Path, remote: dict, *, is_final: bool, provenance: dict,
                            cwd: str | None) -> None:
        """The server would not take the replacement: go on from the copy it holds. `is_final`: it never will
        (`is_other_device_refusal`), so it is not asked again for this stream."""
        stream = remote["stream"]
        with self.transaction():
            state = {**self.get(session_id), "snapshot_path": None}  # its own frozen copy is for nothing now
            kept = self._rebuild_from_server(
                session_id, state, path, remote, historical=True, complete_lines_only=False,
                provenance=provenance, cwd=cwd)
            if is_final:
                kept[REPLACE_REFUSED_STATE] = stream["stream_id"]
                self._save(kept)


def is_other_device_refusal(exc: RestartRefused, body: bytes, remote: dict) -> bool:
    """Was the replacing batch `body` refused because another computer sent the chat? The server has one answer for
    that, for a stream that moved on and for a wrong place in it (`_restart_stream`): only the first is left when
    `remote`, read after it, still holds the stream and the place the batch named (neither ever goes back)."""
    sent, stream = json.loads(body), remote.get("stream") or {}
    return OWNED_BY_ANOTHER_STREAM in str(exc) and (stream.get("stream_id"), stream.get("last_seq")) == (
        sent["replaces_stream_id"], sent["batch_seq"] - 1)


def _check_frozen(state: dict, cut: CutHistory, rehearsed: Rehearsal | None) -> None:
    """Are the bytes just frozen the ones the server's copy was read from, and the ones rehearsed? The file may have
    been written anew since it was approved, or go on now. Else the copy goes, and it raises."""
    frozen = Path(state["snapshot_path"])
    try:
        if prefix_hash(frozen, cut.size) != cut.sha256:
            raise ReconciliationRequired("the server holds another version of this chat")
        if rehearsed is not None and (state["historical_end"], state["historical_hash"]) != (
                rehearsed.size, rehearsed.sha256):
            raise DeliveryPending("this chat moved while it was looked at", retryable=True)
    except BaseException:
        frozen.unlink(missing_ok=True)
        raise


def _make_answer(body: bytes) -> dict:
    """What the server answers when it takes the batch `body`."""
    sent = json.loads(body)
    return {"protocol_version": sent["protocol_version"], "receipt": {
        **{key: sent[key] for key in _RECEIPT_RANGE}, "body_sha256": hashlib.sha256(body).hexdigest(),
        "finalized": bool(sent.get("finalize"))}}


def _get_place(state: dict) -> tuple:
    return tuple(state.get(key) for key in ("stream_id", "last_seq", "source_byte_end", "deleted"))


def _is_replacing(state: dict, stream: dict) -> bool:
    """Is its history being sent again, not all of it there yet?"""
    if state.get(REPLACED_STATE) != state.get("stream_id", "") or state.get("historical_complete"):
        return False
    return stream.get("stream_id") == state["stream_id"] or (
        is_restart_waiting(state, stream) and not is_restart_refused(state))


def _has_kept_previous(state: dict, session_id: str, path: Path, remote: dict, wire) -> bool:
    """Does the server's copy hold an earlier stream's lines beside this one's (a keeping restart)? Codex may have
    deleted them from the file since. Said by the journal that restarted it; else by the receipts, each with the hash
    of its file up to its end: one that is not `path`'s, or goes back in it, is another file's. Which kind of restart
    came between is not said, so any may have kept its lines."""
    restart = state.get(RESTART_STATE)
    if isinstance(restart, dict):
        return is_keeping(restart)
    digest, end, last = build_prefix_digest(path, 0), 0, remote["stream"]["source_byte_end"]
    while rows := remote.get("receipts"):
        for row in rows:
            if not end <= row["source_byte_end"] <= last:
                return True
            _hash_range(digest, path, end, row["source_byte_end"])
            end = row["source_byte_end"]
            if digest.hexdigest() != row["prefix_sha256"]:
                return True
        if not remote.get("more"):
            break
        remote = wire.receipts(session_id, after=rows[-1]["batch_seq"], limit=RECEIPTS_PAGE)
    return False


def has_moved_start(handle, source: str) -> bool:
    """Does the transcript of `source`, `handle` open at its first line, hold turns of its own before the start its
    header names?"""
    start, named = _read_ends(handle, source)
    return start < named


def _read_ends(handle, source: str) -> tuple[int, int]:
    """`read_inherited_ends`; (0, 0) for a header not whole, or a harness that copies no history in."""
    read_inherited_end = _get_inherited_end_reader(source)
    return read_inherited_end is not None and read_inherited_ends(handle, read_inherited_end) or (0, 0)


def _is_cut_short(path: Path, source: str, stream: dict, read_to: int | None) -> bool:
    """Do `path`'s first bytes, all the server's copy covers, hold events of its own that copy lacks? `read_to`: the
    line its stream was read from, when this journal sent it; else by count: no more events than that read gives."""
    with open_transcript(path) as handle:
        start, named = _read_ends(handle, source)
    if start == named:
        return False
    end = stream["source_byte_end"]
    try:
        if prefix_hash(path, end) != stream["prefix_sha256"]:
            return False
    except ReconciliationRequired:  # shorter than what the server holds: rewritten
        return False
    read_from = read_to if type(read_to) is int and read_to > start else named
    missing, sent = _count_events(path, source, end, start, read_from)
    return missing > 0 and (read_from == read_to or stream["event_end"] <= sent)


def _count_events(path: Path, source: str, end: int, start: int, read_from: int) -> tuple[int, int]:
    """`(events in lines from start to read_from, all others a read from read_from sends)` of the first `end` bytes."""
    sanitize, get_ordinal = _sanitizer(source), _get_line_ordinal_reader(source)
    missing = sent = at = 0
    with open_transcript(path) as handle:
        for line_no, raw in enumerate(_read_whole_lines(handle)):
            if at >= end:
                break
            at = handle.tell()
            number = _get_line_number(raw, line_no, get_ordinal) if line_no else 0
            if line_no == 0 or number >= read_from:
                sent += _count_line(raw, sanitize)
            elif number >= start:
                missing += _count_line(raw, sanitize)
    return missing, sent


def _count_line(raw: bytes, sanitize) -> int:
    """How many events a line gives, as `stage` reads it."""
    if len(raw) > MAX_SOURCE_LINE:
        return 1  # its placeholder (`oversize_line_event`)
    try:
        value = sanitize(json.loads(raw))
        if value is None or nesting_exceeds(value):
            return 0
    except Exception:  # noqa: BLE001 -- a line the sanitizer trips on is sent as nothing
        return 0
    return len(value) if isinstance(value, list) else 1


from .restart import RESTART_STATE, is_keeping, is_restart_refused, is_restart_waiting  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..ensure import CARRIED_GAPS_STATE, PARENT_STATE, REHEARSAL_PREFIX  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..errors import CutUnknown, DeliveryPending, ReconciliationRequired, RestartRefused  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..harness import _get_inherited_end_reader, _get_line_ordinal_reader, _sanitizer  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..integrity import _hash_range, build_prefix_digest, prefix_hash  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..media.media import MAX_SOURCE_LINE  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..reconcile import _KEPT_ON_REBASE, _RECEIPT_RANGE  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..stage import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    INHERITED_END_STATE,
    INHERITED_PINNED_STATE,
    INHERITED_STREAM_STATE,
    _get_line_number,
    _read_whole_lines,
    read_inherited_ends,
)
from ..stream_protocol import _stream_protocol  # noqa: E402 -- pieces need each other; the front door loads this one first

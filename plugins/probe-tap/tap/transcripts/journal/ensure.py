"""open or resume a session's source reservation and negotiate its stream."""

from __future__ import annotations
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path

from ..pinned import open_transcript

# Raw history can be much larger than its sanitized pending delivery. Its
# immutable disk copy needs space for the source, not the upload queue limit.
SNAPSHOT_FREE_RESERVE_BYTES = 100 * 1024 * 1024
#: Where a session's state keeps the byte ranges of this chat that this computer already sent to ANOTHER team
#: (an account switch, fixes-1107b T7): `[[from, to], ...]`. `stage` reads lines starting in them past as
#: nothing, as it does an off stretch, so they stay in that team.
CARRIED_GAPS_STATE = "carried_gaps"
#: Where a sub-agent's chat keeps the chat that started it; named as the batch field it fills.
PARENT_STATE = "parent_session_id"
#: `get_rewrite_facts`' `failure`: the file ends before what was sent or staged, or its bytes differ.
REWRITE_SHORTER = "shorter"
REWRITE_CHANGED = "changed"
#: How often one process sweeps a journal's leftover snapshots (`ensure`): reading every row on every
#: ensure cost each settle try time that grew with the journal.
SNAPSHOT_SWEEP_INTERVAL_S = 600.0
#: A folder `Journal.make_rehearsal` works in, and how old one is that a killed process left.
REHEARSAL_PREFIX = "rehearsal-"
REHEARSAL_LEFT_AFTER_S = 86_400.0
#: The journals this process swept, and when (monotonic). Bounded: past it the oldest entry goes, so that
#: journal is swept again at its next ensure.
_SWEPT: dict[str, float] = {}
_SWEPT_MAX = 64
_SWEPT_LOCK = threading.Lock()


class EnsureMixin:
    """Part of Journal: its methods run with `self` the Journal; compose() folds them into Journal."""

    def _get_checked_range(self, state: dict, *, is_scanned_checked: bool = True) -> tuple[int, str]:
        """`(end, prefix hash)` the session's file must still hold: its staged batch's when one
        waits, else its acknowledged cursor's; a restarted stream's scanned bytes while further
        (`get_restart_scanned`: its off lines were found there by position)."""
        body = self.pending(state["session_id"])
        if body:
            payload = json.loads(body)
            checked = payload["source_byte_end"], payload["prefix_sha256"]
        else:
            checked = state["source_byte_end"], state["prefix_sha256"]
        scanned = get_restart_scanned(state) if is_scanned_checked else None
        return scanned if scanned is not None and scanned[0] > checked[0] else checked

    def is_same_source(self, session_id: str, path: Path) -> bool:
        """Does `path` still hold what this journal sent or staged of the session (`_validate_source`)?
        False when it differs, is shorter or cannot be read, or the journal has no row for it."""
        state = self.get(session_id)
        if state is None:
            return False
        try:
            self._validate_source(state, path)
        except Exception:  # noqa: BLE001 -- any refusal or failed read: not the same file
            return False
        return True

    def get_rewrite_facts(self, session_id: str, path: Path) -> dict:
        """Why `_validate_source` refuses `path` (`SourceRewritten`), in plain numbers, never a path:
        `failure` (REWRITE_SHORTER when the file ends before the checked end, else REWRITE_CHANGED),
        `acked_end` (the server's cursor here), `checked_end` (the staged end when a batch waits),
        `size` (None: unreadable) and `same_path` (the journal's saved file is `path`). Never raises."""
        state = self.get(session_id) or {}
        try:
            checked = int(self._get_checked_range(state)[0])
        except Exception:  # noqa: BLE001 -- no row, or a pending batch that does not read
            checked = None
        try:
            size = os.stat(path).st_size
        except (OSError, TypeError, ValueError):
            size = None
        acked = state.get("source_byte_end")
        is_shorter = size is not None and checked is not None and size < checked
        return {
            "failure": REWRITE_SHORTER if is_shorter else REWRITE_CHANGED,
            "acked_end": acked if type(acked) is int else None,
            "checked_end": checked,
            "size": size,
            "same_path": state.get("path") == str(path),
        }

    def _validate_source(self, state: dict, path: Path, *, is_scanned_checked: bool = True):
        """Refuse `path` when it no longer holds what was sent or staged (`SourceRewritten`). Returns
        `(end, digest)`: the checked end and the prefix hash there, still open (`extend_prefix_hash`)."""
        end, expected = self._get_checked_range(state, is_scanned_checked=is_scanned_checked)
        try:
            digest = build_prefix_digest(path, end)
        except ReconciliationRequired as exc:  # shorter than what was already sent
            raise SourceRewritten(str(exc)) from exc
        if digest.hexdigest() != expected:
            raise SourceRewritten("source changed inside an acknowledged or pending range")
        return end, digest

    def _reconcile_finalization(self, state: dict, remote: dict) -> bool:
        """Retire only a no-data completion whose exact boundary is accepted.

        Called after source validation, inside ensure's write transaction. A
        different producer can finalize the same prefix with another envelope;
        that does not authorize acknowledging different transcript event bytes.
        """
        stream = remote.get("stream") or {}
        protocol = _stream_protocol(state)
        if (remote.get("protocol_version") != protocol or remote.get("state") != "ready"
                or stream.get("finalized") is not True):
            return False
        row = self.conn.execute(
            "SELECT body,digest FROM pending WHERE session_id=?", (state["session_id"],)
        ).fetchone()
        if row is None:
            return False
        body, digest = bytes(row[0]), row[1]
        if hashlib.sha256(body).hexdigest() != digest:
            return False
        payload = json.loads(body)
        sequence, remote_sequence = payload.get("batch_seq"), stream.get("last_seq")
        if (
            payload.get("protocol_version") != protocol or payload.get("finalize") is not True
            or payload.get("events") not in (None, [])
            or payload.get("fragments") not in (None, [])
            or payload.get("session_id") != state["session_id"]
            or payload.get("stream_id") != state["stream_id"]
            or stream.get("stream_id") != state["stream_id"]
            or type(sequence) is not int or sequence != state["last_seq"] + 1
            or type(remote_sequence) is not int or remote_sequence < sequence
            or payload.get("prefix_sha256") != state["prefix_sha256"]
            or stream.get("prefix_sha256") != state["prefix_sha256"]
        ):
            return False
        for cursor in ("source_byte", "source_line", "event"):
            end = state[cursor + "_end"]
            if (type(end) is not int or end < 0
                    or any(type(item) is not int for item in (
                        payload.get(cursor + "_start"), payload.get(cursor + "_end"),
                        stream.get(cursor + "_end"),
                    ))
                    or payload.get(cursor + "_start") != end
                    or payload.get(cursor + "_end") != end
                    or stream.get(cursor + "_end") != end):
                return False
        removed = self.conn.execute(
            "DELETE FROM pending WHERE session_id=? AND digest=? AND body=?",
            (state["session_id"], digest, body),
        )
        if removed.rowcount != 1:
            return False
        self._drop_media(state["session_id"])
        state.update(last_seq=remote_sequence, finalized=True, error=None)
        if (state.get("historical_end") == state["source_byte_end"]
                and state.get("historical_hash") == state["prefix_sha256"]):
            state["historical_complete"] = True
        return True

    def _update_carried_gaps(self, state: dict, path: Path) -> None:
        """Mark, from the session's cursor, what this computer's journals for OTHER teams on the same server
        and agent already sent of this chat (their confirmed cursor, where the transcript up to it is
        unchanged). A batch waiting there is not counted: if that account never signs in again, those lines
        go on with the chat rather than to nobody. Nothing pending here; one that cannot be read carries nothing."""
        session_id, start = state["session_id"], state["source_byte_end"]
        if self.pending(session_id):
            return
        gaps = state.get(CARRIED_GAPS_STATE) or []
        for end, digest in sorted(self._load_other_team_ends(session_id), reverse=True):
            if end <= start or any(gap[0] <= start and gap[1] >= end for gap in gaps):
                return  # the furthest is behind the cursor or already carried
            try:
                if prefix_hash(path, end) == digest:
                    state[CARRIED_GAPS_STATE] = [*gaps, [start, end]]
                    return
            except ReconciliationRequired:  # the transcript is shorter there: rewritten
                continue

    def _load_other_team_ends(self, session_id: str) -> list[tuple[int, str]]:
        """`(confirmed cursor, prefix hash there)` of this chat in each journal on this computer for another
        team on the same server and agent."""
        from .journal import DESTINATION_NAME

        ends = []
        for named in self.directory.parent.glob(f"*/{DESTINATION_NAME}"):
            if named.parent == self.directory:
                continue
            try:
                destination = json.loads(named.read_text(encoding="utf-8"))
                if not isinstance(destination, dict) or destination.get("customer_id") == self.customer_id or (
                    str(destination.get("base_url") or "").rstrip("/"), destination.get("source")
                ) != (self.base_url, self.source):
                    continue
                found = _load_sent_end(named.parent / "state.sqlite3", session_id)
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                continue
            if found is not None:
                ends.append(found)
        return ends

    def ensure(
        self,
        session_id: str,
        path: Path,
        remote: dict,
        *,
        historical: bool,
        provenance: dict | None = None,
        cwd: str | None = None,
        complete_lines_only: bool = False,
        reconcile_body: bytes | None = None,
        expected_history: tuple[int, str] | None = None,
        sweep: bool = True,
        carried_history: dict | None = None,
        continue_server_stream: bool = False,
        parent_session_id: str | None = None,
    ) -> dict:
        """`parent_session_id`: this is a sub-agent's chat, started by that one (every batch names it)."""
        if (remote.get("customer_id"), remote.get("source"), remote.get("session_id")) != (
            self.customer_id,
            self.source,
            session_id,
        ):
            raise ReconciliationRequired(
                "refusing adoption across transcript destination identities"
            )
        # Final, and before anything else is looked at: a deleted session is
        # never reserved, snapshotted or staged again, whatever else is true.
        self._deleted_remote(session_id, remote, path)
        self._refuse_deleted(session_id)
        if remote.get("state") == "legacy":
            raise ReconciliationRequired(
                "legacy transcript coverage is unverified; reconcile before replay"
            )
        with self.transaction():
            if reconcile_body is not None and (
                self.get(session_id) is None or self.pending(session_id) != reconcile_body
            ):
                raise ReconciliationRequired("pending reservation changed before reconciliation")
            # A process may die between snapshot fsync and the SQLite commit.
            # The write lock proves no other producer is still creating these.
            # Not inside a rebuild (`sweep=False`): it can still roll back to
            # the state that names the snapshot it would find unreferenced.
            if sweep and _is_sweep_due(self.directory):
                states = self.sessions()
                for item in states:
                    if item.get("historical_complete") and not self.pending(item["session_id"]):
                        snapshot_path = item.get("snapshot_path")
                        if snapshot_path:
                            Path(snapshot_path).unlink(missing_ok=True)
                referenced = {item.get("snapshot_path") for item in states}
                for suffix in _SNAPSHOT_SUFFIXES.values():
                    for orphan in self.directory.glob("*" + suffix):
                        if str(orphan) not in referenced:
                            orphan.unlink(missing_ok=True)
                for orphan in self.directory.glob("tmp*"):
                    if orphan.is_file():
                        orphan.unlink(missing_ok=True)
                for orphan in self.directory.glob(REHEARSAL_PREFIX + "*"):
                    with suppress(OSError):
                        if time.time() - orphan.stat().st_mtime > REHEARSAL_LEFT_AFTER_S:
                            shutil.rmtree(orphan, ignore_errors=True)
                _save_swept(self.directory, is_done=True)  # only once it went through: a failed one runs again
            state = self.get(session_id)
            if state is None:
                stream = remote.get("stream") or {}
                state = {
                    "session_id": session_id,
                    "stream_id": stream.get("stream_id") or str(uuid.uuid4()),
                    "source_byte_end": stream.get("source_byte_end", 0),
                    "source_line_end": stream.get("source_line_end", 0),
                    "event_end": stream.get("event_end", 0),
                    "last_seq": stream.get("last_seq", -1),
                    "prefix_sha256": stream.get("prefix_sha256", EMPTY_HASH),
                    "finalized": bool(stream.get("finalized")),
                    "path": str(path),
                    "provenance": provenance or {},
                    "digest_state": "not_requested",
                    "error": None,
                }
                if remote.get("stream"):
                    # The server holds this stream (another device, or a journal
                    # lost here): it keeps the protocol the server pinned it to,
                    # whatever is offered today, and sends events if asked today.
                    state["protocol_version"] = remote.get("protocol_version")
                    accepts = remote.get("accepts")
                    state["send_events"] = (
                        state["protocol_version"] == PROTOCOL_FRAGMENTS
                        and isinstance(accepts, dict)
                        and accepts.get("events") is True
                    )
                else:
                    state["protocol_offer"], state["send_events"] = negotiate(remote)
                if carried_history:
                    # The frozen history a rebuilt session already had
                    # (`_rebuild_from_server`): the same pin, the same copy.
                    state.update(carried_history, historical_complete=False)
                elif not historical and not remote.get("stream"):
                    # A live chat this computer was sending to another team: its earlier lines stay
                    # there. Imports (`historical`) send a chat whole, as asked.
                    self._update_carried_gaps(state, path)
                _record_terms(state, remote)
                self._validate_source(state, path)
                if not remote.get("stream"):
                    begin_copy(state, path)  # what a later restart judges the server's copy by
            else:
                self._validate_source(state, path)
                # Fresh terms for the next batches: a fragment version and
                # pasted images follow the server, batch by batch (the engine
                # folds mixed versions); the protocol never does.
                _record_terms(state, remote)
                if is_restart_waiting(state, remote.get("stream")):
                    if state[RESTART_STATE].get("refused"):
                        # The server would not take it (`refuse_restart`): tried again by the next restart only.
                        raise RestartRefused(RESTART_REFUSED, "the server would not take its restart")
                    # Its restart batch is not taken yet (`restart_stream`): the server's stream is the one it replaces.
                    remote = {**remote, "stream": None}
                stream = remote.get("stream")
                if stream and stream["stream_id"] != state["stream_id"]:
                    if not continue_server_stream or reconcile_body is not None:
                        raise ReconciliationRequired(
                            "server stream changed; existing pending bytes retained"
                        )
                    # The tap's orphan and stopping passes (`continue_server_stream`)
                    # meet another journal's stream here, before any batch is
                    # posted, so no 409 ever reaches `reconcile_pending`:
                    # continue that stream, as `_rebuild_from_server` proves safe.
                    return self._rebuild_from_server(
                        session_id,
                        state,
                        path,
                        remote,
                        historical=historical,
                        complete_lines_only=complete_lines_only,
                        provenance=provenance or state.get("provenance"),
                        cwd=cwd or state.get("cwd"),
                        expected_history=expected_history,
                    )
                if stream:
                    served, pinned = remote.get("protocol_version"), state.get("protocol_version")
                    if pinned is not None and pinned != served:
                        raise ReconciliationRequired(
                            "server stream uses another upload protocol; pending bytes retained"
                        )
                    if pinned is None and (served == _stream_protocol(state) or not self.pending(session_id)):
                        # The server holds this stream, so its protocol is settled:
                        # record it. An unacknowledged protocol-3 batch 0 the server
                        # will refuse is left to delivery, which restarts it on 2.
                        state["protocol_version"] = served
                        if served != PROTOCOL_FRAGMENTS:
                            state["send_events"] = False
                reconciled = self._reconcile_finalization(state, remote)
                if reconcile_body is not None and not reconciled:
                    raise ReconciliationRequired("pending finalization does not match accepted coverage")
                if (
                    stream
                    and stream["last_seq"] > state["last_seq"]
                    and not self.pending(session_id)
                ):
                    # Another compatible device continued this exact source. Receipt adoption
                    # requires matching its acknowledged raw prefix, not cwd/name similarity.
                    if prefix_hash(path, stream["source_byte_end"]) != stream["prefix_sha256"]:
                        raise ReconciliationRequired(
                            "remote stream advanced over a different source prefix"
                        )
                    state.update(
                        {
                            k: stream[k]
                            for k in (
                                "last_seq",
                                "source_byte_end",
                                "source_line_end",
                                "event_end",
                                "prefix_sha256",
                                "finalized",
                            )
                        }
                    )
                state["path"] = str(path)
                # Re-pointed (a resumed chat, a re-staged import copy): its file is here again.
                state.pop(SOURCE_GONE_AT, None)
                state.pop(SOURCE_GONE_NOTE, None)
                if not historical:
                    # Signed in to this team again (A, B, A): what went to the other one meanwhile stays there.
                    self._update_carried_gaps(state, path)
            if parent_session_id is not None:
                state[PARENT_STATE] = parent_session_id
            if not historical:
                state["live_enabled"] = True
                state["finalize_requested"] = False
            if not state.get("cwd"):
                pending = self.pending(session_id)
                pending_cwd = json.loads(pending).get("cwd") if pending else None
                for candidate in (pending_cwd, cwd, (provenance or {}).get("source_cwd")):
                    if isinstance(candidate, str) and Path(candidate).is_absolute():
                        state["cwd"] = candidate
                        break
            remote_stream = remote.get("stream") or {}
            remote_snapshot = (
                remote_stream.get("snapshot_byte_end")
                if not remote_stream.get("finalized")
                else None
            )
            freeze_history = historical or remote_snapshot is not None
            extended = (
                historical
                and state.get("historical_complete")
                and path.stat().st_size > state.get("historical_end", 0)
            )
            pinned_end = (
                state.get("historical_end")
                if not state.get("historical_complete") else None
            )
            if remote_snapshot is not None and pinned_end is not None and (
                remote_snapshot != pinned_end
                or remote_stream.get("snapshot_sha256") != state.get("historical_hash")
            ):
                raise ReconciliationRequired(
                    "remote historical snapshot differs from the local pinned prefix"
                )
            if freeze_history and (
                not state.get("snapshot_path")
                or not Path(state["snapshot_path"]).exists()
                or extended
            ):
                before = path.stat()
                # Losing a copy (for example after a crash) must not silently
                # extend the previously pinned history to a later live tail.
                snapshot_end = (
                    remote_snapshot if remote_snapshot is not None
                    else pinned_end if pinned_end is not None else before.st_size
                )
                expected_snapshot_hash = (
                    remote_stream.get("snapshot_sha256") if remote_snapshot is not None
                    else state.get("historical_hash") if pinned_end is not None else None
                )
                if complete_lines_only and remote_snapshot is None and pinned_end is None:
                    # A killed producer may leave half a JSONL record. Freeze
                    # only complete records, so the original partial tail can
                    # be completed and consumed after this prefix is finalized.
                    snapshot_end = complete_line_end(path, snapshot_end)
                    pending = self.pending(session_id)
                    pending_end = json.loads(pending)["source_byte_end"] if pending else 0
                    if snapshot_end < max(state["source_byte_end"], pending_end):
                        raise ReconciliationRequired(
                            "complete source prefix ends before an acknowledged or pending cursor"
                        )
                if (
                    state["finalized"]
                    and state["source_byte_end"] >= snapshot_end
                    and not self.pending(session_id)
                ):
                    # Receipt/source validation above already proved coverage.
                    # A completed retry needs no second copy of its raw history.
                    snapshot_hash = prefix_hash(path, snapshot_end)
                    if expected_snapshot_hash and snapshot_hash != expected_snapshot_hash:
                        raise ReconciliationRequired(
                            "source differs from the pinned historical snapshot"
                        )
                    state.update(
                        historical_end=snapshot_end,
                        historical_hash=snapshot_hash,
                        historical_complete=True,
                    )
                    _validate_history(state, expected_history)
                    self._save(state)
                    return state
                if (
                    shutil.disk_usage(self.directory).free
                    < snapshot_end + SNAPSHOT_FREE_RESERVE_BYTES
                ):
                    _save_swept(self.directory, is_done=False)  # leftovers may be what fills it: swept next try
                    raise DeliveryPending(
                        "not enough free disk space for the transcript snapshot; "
                        "source and pending uploads retained. Free disk space, then resume"
                    )
                snapshot = self.directory / (
                    f"{state['stream_id']}-{uuid.uuid4().hex}"
                    + _SNAPSHOT_SUFFIXES[_stream_protocol(state)]
                )
                fd, temporary = tempfile.mkstemp(dir=self.directory)
                try:
                    with os.fdopen(fd, "wb") as target, open_transcript(path) as source:
                        left = snapshot_end
                        while left:
                            chunk = source.read(min(left, 1024 * 1024))
                            if not chunk:
                                raise ReconciliationRequired(
                                    "source truncated while freezing historical prefix"
                                )
                            target.write(chunk)
                            left -= len(chunk)
                        target.flush()
                        os.fsync(target.fileno())
                    after = path.stat()
                    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                    ):
                        raise ReconciliationRequired(
                            "transcript changed while freezing its historical prefix"
                        )
                    snapshot_hash = prefix_hash(Path(temporary), snapshot_end)
                    if expected_snapshot_hash and snapshot_hash != expected_snapshot_hash:
                        raise ReconciliationRequired(
                            "copied source differs from the pinned historical snapshot"
                        )
                    os.replace(temporary, snapshot)
                    _sync_directory(self.directory)
                finally:
                    Path(temporary).unlink(missing_ok=True)
                state["snapshot_path"] = str(snapshot)
                state["historical_end"] = snapshot.stat().st_size
                state["historical_hash"] = snapshot_hash
                state["historical_complete"] = bool(
                    state["finalized"] and state["source_byte_end"] >= state["historical_end"]
                )
                if extended:
                    state.update(digest_state="not_requested", pending_digest=None)
            _validate_history(state, expected_history)
            self._save(state)
            return state


def _is_sweep_due(directory: Path) -> bool:
    """Has this process not swept `directory` in SNAPSHOT_SWEEP_INTERVAL_S? The first ensure of a process
    sweeps: a tap pass is a new process."""
    with _SWEPT_LOCK:
        last = _SWEPT.get(str(directory))
    return last is None or time.monotonic() - last >= SNAPSHOT_SWEEP_INTERVAL_S


def _save_swept(directory: Path, *, is_done: bool) -> None:
    """Note `directory` swept now, or (`is_done=False`) due at its next ensure."""
    key = str(directory)
    with _SWEPT_LOCK:
        _SWEPT.pop(key, None)
        if is_done:
            _SWEPT[key] = time.monotonic()
            while len(_SWEPT) > _SWEPT_MAX:
                del _SWEPT[next(iter(_SWEPT))]


def _load_sent_end(db_path: Path, session_id: str) -> tuple[int, str] | None:
    """One journal's confirmed cursor for `session_id` and the prefix hash there, or None. Each state table
    is asked on its own: a journal last opened by a tap before protocol 3 has no fragment table."""
    if not db_path.is_file():
        return None
    connection = sqlite3.connect(db_path, timeout=1)
    try:
        for table in (_FRAGMENT_SESSIONS, "sessions"):
            try:
                row = connection.execute(f"SELECT state FROM {table} WHERE session_id=?", (session_id,)).fetchone()
            except sqlite3.OperationalError:  # no such table
                continue
            if row:
                state = json.loads(row[0])
                return int(state["source_byte_end"]), str(state["prefix_sha256"])
    finally:
        connection.close()
    return None


from .errors import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    DeliveryPending,
    ReconciliationRequired,
    RestartRefused,
    SourceRewritten,
    _validate_history,
)
from .integrity import EMPTY_HASH, complete_line_end, build_prefix_digest, prefix_hash  # noqa: E402 -- pieces need each other; the front door loads this one first
from .lock import _sync_directory  # noqa: E402 -- pieces need each other; the front door loads this one first
from .stream_protocol import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    PROTOCOL_FRAGMENTS,
    _SNAPSHOT_SUFFIXES,
    _record_terms,
    _stream_protocol,
    negotiate,
)
from .stream_protocols.fragments import _FRAGMENT_SESSIONS  # noqa: E402 -- pieces need each other; the front door loads this one first
from .missing_source import SOURCE_GONE_AT, SOURCE_GONE_NOTE  # noqa: E402 -- pieces need each other; the front door loads this one first
from .restart.restart import RESTART_REFUSED, RESTART_STATE, begin_copy, get_restart_scanned, is_restart_waiting  # noqa: E402 -- pieces need each other; the front door loads this one first

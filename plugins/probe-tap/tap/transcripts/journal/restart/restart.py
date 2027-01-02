"""send a rewritten chat again from its first byte, as a new stream that replaces the server's (12-02 plan T5)."""

from __future__ import annotations
import contextlib
import hashlib
import math
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ... import capture_gate, off_times
from ...line_identity import get_canonical_digest
from ...pinned import open_transcript

#: A session's state while its stream is (or was last) restarted: `{"replaces": the server's stream id a whole
#: restart replaces, or "keeps": the one a restart that keeps the server's copy replaces, "seq": the restart
#: batch's batch_seq, "skipped": the off-time byte ranges it read past, "vouch": what `stage` judges each timed
#: line by again (`off_times.get_vouch`), "refused": the server's 409,
#: "scanned": `{"stream_id", "end", "sha256"}` the bytes "skipped" and "vouch" were read from,
#: "timed_off": `{"at", "off"}` whether the last timed line before byte "at" was off (`get_timed_off`)}`.
#: Tap 0.10.92 saved a keeping restart as `"replaces"` with `"keeps_previous": true`.
RESTART_STATE = "restart"
#: A restart's scanned bytes (`get_restart_scanned`), and the verdict a line naming no time takes (`get_timed_off`).
SCANNED = "scanned"
TIMED_OFF = "timed_off"
#: A keeping restart's replaced stream: a tap before 0.10.94 reads only `replaces`, so it never sends this
#: restart as a whole one, which would drop the server's kept copy (Codex review of #6503).
KEEPS_STATE = "keeps"
#: The restart batch's flag, and the receipts' `accepts` key that offers it (prbe-knowledge, 12-02 plan D2 = C).
KEEPS_PREVIOUS = "keeps_previous"
KEEPS_PREVIOUS_OFFER = "restart_keeps_previous"
#: When the server's copy of a chat began, as this journal began it: its earliest line's time for a chat new to
#: the server, `since` for a whole restart. Absent: the copy may hold lines from before Probe timed the chat
#: here (a kept copy, another device's stream, a journal before tap 0.10.94), so every restart keeps it.
COPY_BEGUN_STATE = "copy_begun"
#: Why a rewritten chat stays parked (`RestartRefused.reason`), as the doctor row shows it.
RESTART_NOT_OFFERED = "not_offered"  # the server's receipts do not say `accepts.restart`
RESTART_NO_STREAM = "no_stream"  # the server or this journal holds nothing of it to replace
RESTART_GAP_OPEN = "gap_open"  # Probe is off for it now
RESTART_ACCOUNT_SWITCH = "account_switch"  # lines it sent another team are byte ranges of the old file
RESTART_UNTIMED = "off_times_unreadable"  # its `.offtimes` is there and does not read
RESTART_WRONG_FILE = "wrong_file"  # another file of it is there too (R8): which one is the chat is not known
RESTART_REFUSED = "refused"  # the server's 409 for the restart batch (another device's session, ...)
RESTART_NOTHING_VOUCHED = "nothing_vouched"  # every line would be read past: the server keeps what it has
#: Its agent ended while Probe is off, and no anchor line ties the new file's bytes to the part written before Probe
#: went off (alerts 12-07 T12): no line of it is sent; the caller finalizes the server's copy as it is.
RESTART_UNTIED = "untied"
#: Lines from before Probe kept off times would be read past while the server holds a copy, and the server
#: cannot keep its copy under the new stream (no `accepts.restart_keeps_previous`): the new stream would
#: hide what the server already has, so the server keeps it (12-02 plan T5, D2).
RESTART_KEEPS_HISTORY = "keeps_history"
#: Reasons a later write to the chat's file can change (a line after `since`, its gap closed, its file now the one
#: its agent writes, a server that keeps copies now): a live chat parked so is tried once more each time its file
#: is written after the parked try, never on a timer. The rest change with no write and stay parked.
RESTART_ON_WRITE = frozenset({RESTART_NOTHING_VOUCHED, RESTART_GAP_OPEN, RESTART_WRONG_FILE, RESTART_KEEPS_HISTORY})
#: Each reason in plain words, as `probe doctor`'s row for a stopped chat says it.
RESTART_WORDS = {
    RESTART_NOT_OFFERED: "the server does not take a fresh copy yet",
    RESTART_NO_STREAM: "the server holds nothing of it to replace",
    RESTART_GAP_OPEN: "Probe is off for it now",
    RESTART_ACCOUNT_SWITCH: "part of it went to another team on this computer",
    RESTART_UNTIMED: "its off times cannot be read",
    RESTART_WRONG_FILE: "another file of it is there too",
    RESTART_REFUSED: "the server refused the fresh copy",
    RESTART_NOTHING_VOUCHED: "every line may have been written while Probe was off",
    RESTART_UNTIED: "its new file cannot be tied to what was written before Probe went off",
    RESTART_KEEPS_HISTORY: "the server keeps its earlier copy",
}


class RestartMixin:
    """Part of Journal: its methods run with `self` the Journal; compose() folds them into Journal."""

    def restart_stream(
        self,
        session_id: str,
        path: Path,
        remote: dict,
        *,
        gaps: list,
        cwd: str,
        should_finalize: bool = False,
        should_send_images: bool = False,
        should_keep: bool = False,
        is_ended_off: bool = False,
    ) -> bytes | None:
        """The session's file changed under what was sent (`SourceRewritten`): send it whole again as a new
        stream naming the server's (`replaces_stream_id`, its first batch only). Every line Probe cannot
        vouch was written while on is read past (`off_times.find_off_ranges`). A server copy that may hold
        lines from before Probe timed the chat here (`COPY_BEGUN_STATE`, or such a line in the file) is kept:
        the restart asks the server to add the new lines after it (`keeps_previous`), when it offers that. The new identity and its first batch are saved in one transaction,
        so a retry after a crash sends that same batch. `should_keep`: kept whatever its times say (its stream
        was sent from another file). `should_finalize`: its agent ended, so the chat is finalized once sent
        (saved as its `finalize_requested`: a request an earlier loop left never carries on). Returns it (None:
        nothing to send yet). `is_ended_off`: its agent ended while Probe is off for it (alerts 12-07 T12): its
        off stretch stays open, only lines before its anchor line AND stamped before the stretch's padded start
        are sent, and the gap must reopen at the file's end before any upload (`GAP_REOPEN_STATE`).
        RestartRefused (`RESTART_*`) when it cannot be done: parked (`RESTART_UNTIED`/`RESTART_NOTHING_VOUCHED`
        with `is_ended_off`: finalized as sent, `finalize_as_sent`)."""
        accepts = remote.get("accepts")
        if not (isinstance(accepts, dict) and accepts.get("restart") is True):
            raise RestartRefused(RESTART_NOT_OFFERED)
        stream = remote.get("stream")
        state = self.get(session_id)
        if (remote.get("state") != "ready" or not isinstance(stream, dict) or not stream.get("stream_id")
                or type(stream.get("last_seq")) is not int or state is None):
            raise RestartRefused(RESTART_NO_STREAM)
        # The gap file too: a verdict that stood down (an older service gates) carries none of its gaps.
        gaps = capture_gate.normalized([*gaps, *capture_gate.read_gaps(session_id)])
        is_off_now = capture_gate.is_open(gaps) or capture_gate.is_off(session_id)
        if is_off_now and not is_ended_off:
            raise RestartRefused(RESTART_GAP_OPEN)
        is_held = is_off_now and is_ended_off
        if state.get("deleted"):
            raise SessionDeleted(session_id, newly=False)
        previous = state.get(RESTART_STATE) if isinstance(state.get(RESTART_STATE), dict) else {}
        carried = capture_gate.normalized(state.get(CARRIED_GAPS_STATE) or [])
        if (carried and carried != capture_gate.normalized(previous.get("skipped") or [])) or \
                self._load_other_team_ends(session_id):
            # Lines of it went to another team on this computer: as the old file's bytes, not this one's.
            raise RestartRefused(RESTART_ACCOUNT_SWITCH)
        size = complete_line_end(path, path.stat().st_size)  # a line still being written is read later
        begun = state.get(COPY_BEGUN_STATE)
        is_known = type(begun) in (int, float) and math.isfinite(begun)
        since, stretches, anchors, folded = _load_vouched_times(session_id, gaps, is_held=is_held)
        scanned = prefix_hash(path, size)
        # Stretches that ended by `since` hold no line `since` does not (in any file): dropped here, and from
        # the record once this restart is saved.
        dead = stretches[:off_times.count_dead(stretches, since)]
        stretches, anchors = stretches[len(dead):], anchors[len(dead):]
        # Where each stretch began, by position, when its anchor line is there once (the time rule else).
        anchor_ends = off_times.find_anchor_ends(path, anchors, size)
        held = None
        if is_held and stretches and stretches[-1][1] is None:
            # Still off (T12): a line goes only when the open stretch's anchor ties it to before Probe went off,
            # and stamped before the stretch's padded start (no anchor lifts that); the rest is read past.
            held = get_held_from(anchor_ends)
            if held is None:
                raise RestartRefused(RESTART_UNTIED)
            anchor_ends = [*anchor_ends[:-1], None]  # earlier stretches keep their anchors; the open one its pad
        elif is_held:
            raise RestartRefused(RESTART_NOTHING_VOUCHED)  # off, and no stretch here times when it went off
        skipped = off_times.find_off_ranges(path, stretches, since, anchor_ends, size)
        if held is not None and held < size:
            skipped = capture_gate.normalized([*skipped, [held, size]])
        if size and is_covered(skipped, size):
            raise RestartRefused(RESTART_NOTHING_VOUCHED)
        # The server's copy holds lines from before `since` (by when it began, else by this file): a whole
        # restart would drop them, so it keeps that copy, however the file reads now.
        # A held restart reads past lines the server holds (inside the off stretch's pad): it keeps that copy too.
        # A sub-agent whose own lines' start is only estimated keeps it where the server can (never parked on it).
        inherited_end, is_estimated = get_restart_inherited_end(state, path, self.source)
        keeps_previous = int(stream.get("source_byte_end") or 0) > 0 and (
            should_keep or held is not None or not is_known or begun < since
            or (is_estimated and accepts.get(KEEPS_PREVIOUS_OFFER) is True)
            or (bool(skipped) and off_times.is_begun_before(path, since, size)))
        if keeps_previous and accepts.get(KEEPS_PREVIOUS_OFFER) is not True:
            # Lines from before `since` are read past: the engine would rebuild the chat without them (DESIGN.md, D2).
            raise RestartRefused(RESTART_KEEPS_HISTORY)
        judged = state
        with self.transaction():
            state = self.get(session_id)
            if state is None:
                raise RestartRefused(RESTART_NO_STREAM)
            if any(state.get(key) != judged.get(key) for key in ("stream_id", "last_seq", RESTART_STATE)):
                # Another process restarted or moved it while this one judged it: judged again on the next pass.
                raise ReconciliationRequired("the session moved while its restart was judged")
            self.conn.execute("DELETE FROM pending WHERE session_id=?", (session_id,))
            self._drop_media(session_id)
            for key in (
                "snapshot_path", "historical_end", "historical_hash", "historical_complete", "conflict_wait",
                "rebased_at", "pending_digest", CALL_MODELS_STATE, SOURCE_GONE_AT, SOURCE_GONE_NOTE,
            ):
                state.pop(key, None)
            protocol, send_events = negotiate(remote)
            state.update(
                stream_id=str(uuid.uuid4()),
                last_seq=stream["last_seq"],
                source_byte_end=0,
                source_line_end=0,
                event_end=0,
                prefix_sha256=EMPTY_HASH,
                finalized=False,
                path=str(path),
                protocol_version=protocol,
                send_events=send_events,
                digest_state="not_requested",
                error=None,
                # Its finalize is this restart's to ask, never one an earlier loop left (a live loop's restart
                # would finalize after every catch-up while its agent runs, as `ensure` clears for a live loop).
                finalize_requested=should_finalize,
            )
            if inherited_end is not None:
                # Where a sub-agent's own lines start in this file, by what its stream sent (a migration renumbers it).
                state.update({INHERITED_END_STATE: inherited_end, INHERITED_STREAM_STATE: state["stream_id"],
                              INHERITED_PINNED_STATE: state["stream_id"]})
            if is_estimated:
                state[INHERITED_ESTIMATED_STATE] = state["stream_id"]  # said by `get_restart_text`
            else:
                state.pop(INHERITED_ESTIMATED_STATE, None)
            # Read past by every tap that knows carried ranges (fixes-1107b T7), an older one too.
            state[CARRIED_GAPS_STATE] = skipped
            # Kept: the server keeps what it has and adds these lines after it (identical ones dropped).
            state[RESTART_STATE] = {KEEPS_STATE if keeps_previous else "replaces": stream["stream_id"],
                                    "seq": stream["last_seq"] + 1, "skipped": skipped,
                                    "vouch": off_times.get_vouch(since, stretches, anchor_ends), "stale": gaps,
                                    off_times.FOLDED_KEY: folded + len(dead),
                                    SCANNED: {"stream_id": state["stream_id"], "end": size, "sha256": scanned},
                                    TIMED_OFF: {"at": 0, "off": False}}
            if held is not None:
                # Nothing past the scanned end is sent while the stretch stays open (`get_restart_held`), and the
                # caller reopens the gap there before any upload (`GAP_REOPEN_STATE`, `clear_gap_reopen`).
                state[RESTART_STATE][HELD_STATE] = {"from": size, "off_at": stretches[-1][0]}
                state[GAP_REOPEN_STATE] = {"stream_id": state["stream_id"], "at": size}
            if keeps_previous:
                state.pop(COPY_BEGUN_STATE, None)  # kept for good: every later restart keeps it too
            else:
                state[COPY_BEGUN_STATE] = since
            _record_terms(state, remote)
            self._save(state)
            try:
                body = self.stage(session_id, cwd=cwd, finalize=should_finalize, pasted_images=should_send_images)
            except SourceRewritten as exc:  # its scanned bytes changed under it: tried again, never parked
                raise ReconciliationRequired("the transcript changed while its restart was read") from exc
            if prefix_hash(path, size) != scanned:
                # Changed again while it was read: its ranges may name other lines (rolled back, tried again).
                raise ReconciliationRequired("the transcript changed while its restart was read")
        if dead:
            with contextlib.suppress(OSError), capture_gate.locked(session_id):
                off_times.save_folded(session_id, dead, folded)  # not folded: kept, the next restart folds
        return body


    def finalize_as_sent(self, session_id: str) -> bytes | None:
        """Its agent ended while Probe is off and its rewritten file cannot be tied to what was sent (T12,
        `RESTART_UNTIED`/`RESTART_NOTHING_VOUCHED`): stage a batch finalizing the server's copy as it is,
        sending no line. A batch already pending goes first. None: finalized already, or nothing sent."""
        with self.transaction():
            state = self.get(session_id)
            if state is None or state.get("finalized") or state.get("last_seq", -1) < 0:
                return None
            if state.get("deleted"):
                raise SessionDeleted(session_id, newly=False)
            pending = self.pending(session_id)
            if pending:
                return pending
            protocol = _stream_protocol(state)
            module = self._fragment_builder(protocol)
            version = _stream_fragment_version(state, module) if module is not None else None
            encoded = canonical_payload(_scrub_content(make_finalize_body(state, protocol, version)))
            self._save_pending(session_id, encoded)
            state["finalize_requested"] = True
            self._save(state)
            return encoded

    def clear_gap_reopen(self, session_id: str, stream_id: str) -> None:
        """The gap of restarted stream `stream_id` reopened at its scanned end (`GAP_REOPEN_STATE`): uploads go on."""
        with self.transaction():
            state = self.get(session_id)
            reopen = state.get(GAP_REOPEN_STATE) if state is not None else None
            if isinstance(reopen, dict) and reopen.get("stream_id") == stream_id:
                state.pop(GAP_REOPEN_STATE, None)
                self._save(state)

    def refuse_restart(self, session_id: str, body: bytes) -> None:
        """The server answered the restart batch `body` 409: drop it and say so in its restart state, so
        `ensure` refuses the session (no batch is sent on every pass) until `restart_stream` runs again."""
        with self.transaction():
            state = self.get(session_id)
            restart = state.get(RESTART_STATE) if state is not None else None
            if not isinstance(restart, dict) or self.pending(session_id) != body:
                return
            restart["refused"] = True
            self._save(state)
            self.conn.execute("DELETE FROM pending WHERE session_id=?", (session_id,))
            self._drop_media(session_id)


def is_restart_waiting(state: dict, stream: dict | None) -> bool:
    """Is the server's `stream` the one this session's restart replaces, its restart batch not taken yet?"""
    restart = state.get(RESTART_STATE)
    return (
        isinstance(restart, dict) and isinstance(stream, dict)
        and stream.get("stream_id") == _get_replaced(restart) != state.get("stream_id")
        and stream.get("last_seq") == state.get("last_seq") and restart.get("seq") == state.get("last_seq", -2) + 1
    )


def is_restart_refused(state: dict) -> bool:
    """Is its next batch a restart batch the server refused (`refuse_restart`)? Then none is staged."""
    restart = state.get(RESTART_STATE)
    return isinstance(restart, dict) and bool(restart.get("refused")) and \
        restart.get("seq") == state.get("last_seq", -2) + 1


def get_stale_gaps(state: dict, path: Path) -> list:
    """The gaps a restart read past by their times: the old file's bytes, never this one's. Not one an off
    stretch begun since may have opened again at the same bytes (its anchor line ends where the gap starts,
    or it has none): that gap is this file's. None when the off times since cannot be told apart."""
    restart = state.get(RESTART_STATE)
    stale = restart.get("stale") if isinstance(restart, dict) else None
    vouch = restart.get("vouch") if isinstance(restart, dict) else None
    if not (isinstance(stale, list) and stale and isinstance(vouch, dict)):
        return []
    known = len(vouch.get("stretches") or ())
    try:
        record = off_times.load_off_times(state["session_id"])
    except (OSError, ValueError):
        return []
    folded = record.get(off_times.FOLDED_KEY, 0) if record is not None else 0
    folded_then = restart.get(off_times.FOLDED_KEY, 0)
    if type(folded) is not int or type(folded_then) is not int or folded < folded_then:
        return []  # an older writer dropped its count: how many folded since is not known
    new_from = known - (folded - folded_then)  # where the stretches begun since start, once older ones folded
    if record is None or new_from < 0 or len(record["stretches"]) < new_from:
        return []  # started again: which stretches are new is not known
    if new_from > 0 and record["stretches"][new_from - 1][1] != vouch["stretches"][known - 1][1]:
        return []  # its last vouched stretch grew since (an older restart left it open to a merge)
    anchors = off_times.get_anchors(record)[new_from:]
    if not anchors:
        return stale
    if None in anchors:
        return []
    # A gap start whose line cannot be read now (None) may be a new gap's: kept.
    return [gap for gap in stale if (found := off_times.load_anchor(path, gap[0])) is not None and found not in anchors]


def get_timed_off(state: dict, at: int) -> bool:
    """Was the last timed line before byte `at` of a restarted stream off (`save_timed_off`)? A line naming no
    time goes with it. True when not known there (an older tap staged it, or the cursor moved otherwise)."""
    restart = state.get(RESTART_STATE)
    carry = restart.get(TIMED_OFF) if isinstance(restart, dict) else None
    if isinstance(carry, dict) and carry.get("at") == at and type(carry.get("at")) is int:
        return carry.get("off") is True
    return True


def save_timed_off(state: dict, at: int, is_off: bool) -> None:
    """Keep the last timed line's verdict at byte `at`, where the next batch starts (`get_timed_off`)."""
    restart = state.get(RESTART_STATE)
    if isinstance(restart, dict):
        restart[TIMED_OFF] = {"at": at, "off": bool(is_off)}


def get_restart_scanned(state: dict) -> tuple[int, str] | None:
    """`(end, prefix hash)` of the bytes its restart read the off lines of, while this is that stream: an edit
    there before they are all sent moves an untimed off line out of "skipped", so the file must still hold
    them (`_get_checked_range`); a change sends it again whole (`SourceRewritten`)."""
    restart = state.get(RESTART_STATE)
    scanned = restart.get(SCANNED) if isinstance(restart, dict) else None
    if not (isinstance(scanned, dict) and scanned.get("stream_id") == state.get("stream_id")
            and type(scanned.get("end")) is int and isinstance(scanned.get("sha256"), str)):
        return None
    return scanned["end"], scanned["sha256"]


def get_restart_vouch(state: dict) -> dict | None:
    """What a restarted stream's timed lines are judged by again as they are staged (`off_times.is_time_off`)."""
    restart = state.get(RESTART_STATE)
    vouch = restart.get("vouch") if isinstance(restart, dict) else None
    return get_closed_vouch(state, vouch) if isinstance(vouch, dict) else None


def add_replaced_stream(state: dict, body: dict) -> None:
    """A restarted stream's first batch names the stream it replaces, and whether the server keeps its copy;
    no later one may (the engine's 409)."""
    restart = state.get(RESTART_STATE)
    if isinstance(restart, dict) and restart.get("seq") == body["batch_seq"] and _get_replaced(restart):
        body["replaces_stream_id"] = _get_replaced(restart)
        if is_keeping(restart):
            body[KEEPS_PREVIOUS] = True


def begin_copy(state: dict, path: Path) -> None:
    """A chat new to the server: its copy begins at its earliest line's time (now, when none names one yet)."""
    begun = off_times.get_earliest_time(path)
    state[COPY_BEGUN_STATE] = time.time() if begun is None else begun


def _get_replaced(restart: dict) -> str | None:
    """The server's stream id a restart replaces, kept or not."""
    return restart.get(KEEPS_STATE) or restart.get("replaces")


def is_keeping(restart: dict) -> bool:
    """Does the restart keep the server's copy (this tap's `keeps`, or tap 0.10.92's flag)?"""
    return bool(restart.get(KEEPS_STATE)) or restart.get(KEEPS_PREVIOUS) is True


#: A whole restart's log line (`get_restart_text`), and the line when the journal cannot be read.
RESTART_WHOLE_TEXT = "sent again whole as a new stream, its off times read past"
#: Added when a sub-agent's own lines were placed by its new header alone (`get_restart_inherited_end`).
INHERITED_ESTIMATED_TEXT = ("; inherited start estimated from header: a few of its first own lines may be missing "
                            "(the server's earlier copy is kept where it can be)")


def get_restart_text(state: dict) -> str:
    """How its last restart sent the chat again, in plain words (the tap's and the service's log line)."""
    stream = state.get("stream_id")
    estimated = INHERITED_ESTIMATED_TEXT if stream and state.get(INHERITED_ESTIMATED_STATE) == stream else ""
    return _get_restart_kind_text(state) + estimated


def _get_restart_kind_text(state: dict) -> str:
    restart = state.get(RESTART_STATE)
    if not (isinstance(restart, dict) and is_keeping(restart)):
        return RESTART_WHOLE_TEXT
    vouch = restart.get("vouch")
    since = vouch.get("since") if isinstance(vouch, dict) else None
    when = "Probe began timing it here"
    if isinstance(since, (int, float)) and not isinstance(since, bool):
        try:
            when = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (OverflowError, OSError, ValueError):
            pass  # a time no clock names: said in words
    return (f"sent again with the server's earlier copy kept; only the lines written since {when} are added, "
            "its off times read past")


def _load_vouched_times(session_id: str, gaps: list, *, is_held: bool = False) -> tuple[float, list, list, int]:
    """`(since, stretches, anchors, folded)` of the session's `.offtimes`, under its gap-file lock. A gap it
    never timed (an older writer's, or a time not kept) moves `since` to now; a stretch still open there
    (closed by a writer that did not time it) closes now. Saved, so a later restart vouches no further
    and no stretch vouched here grows; used as computed even when the save fails. RestartRefused when a
    gap opened since the restart looked (`RESTART_GAP_OPEN`): its stretch is not closed here. `is_held` (its
    agent ended while off, T12): an open stretch stays open, here and in the record."""
    with capture_gate.locked(session_id):
        if not is_held and (capture_gate.is_open(capture_gate.read_gaps(session_id)) or capture_gate.is_off(session_id)):
            raise RestartRefused(RESTART_GAP_OPEN)
        try:
            record = off_times.load_off_times(session_id)
        except (OSError, ValueError) as exc:
            raise RestartRefused(RESTART_UNTIMED) from exc
        now = time.time()
        marks = set(record["marks"]) if record else set()
        is_untimed = any(gap[0] not in marks for gap in capture_gate.normalized(gaps))
        stretches = [list(s) for s in record["stretches"]] if record else []
        anchors = off_times.get_anchors(record) if record else []
        folded = record.get(off_times.FOLDED_KEY, 0) if record else 0
        is_open = bool(stretches) and stretches[-1][1] is None and not is_held
        since = now if is_untimed else float(record["since"]) if record else off_times.save_off_times_start()
        saved = off_times.save_off_time(session_id, since=since, on_at=now if is_open else None, is_restarted=True)
        if saved is not None:
            return (saved["since"], [list(s) for s in saved["stretches"]], off_times.get_anchors(saved),
                    saved[off_times.FOLDED_KEY])
        if is_open:
            held = record.get(off_times.HELD_UNTIL_KEY)
            stretches[-1][1] = max(now, held if type(held) in (int, float) else now)
        return since, stretches, anchors, folded if type(folded) is int else 0

def get_restart_inherited_end(state: dict, path: Path, source: str) -> tuple[int | None, bool]:
    """Where the own lines of a sub-agent's rewritten file start, by what its stream sent, and whether that line may be
    gone from it (so the server's fuller copy is kept). (None, False): its harness copies no history in, or the stream
    read no header. The header alone does not say: a Codex migration renames it to the line count and drops lines. Its
    first own line (`INHERITED_ANCHOR_STATE`) is found by what it says, and its first turn of its own by its date
    (`read_inherited_ends`): the earlier of the two (an older tap anchored a migrated file at its end). A file
    numbered on past the old start (a revert's: its header's `ordinal` is its base's end) holds none of the parent's
    lines. Its first own line not there once (rewritten before this tap read it, gone, or found twice): the first dated
    turn, else the header's start, capped at the old one (a migration only drops lines, so the true start is never past
    it). It may read past a few of the first own lines, never a parent's; the chat keeps being sent
    (`INHERITED_ESTIMATED_STATE`)."""
    read_inherited_end, sent = _get_inherited_end_reader(source), state.get(INHERITED_END_STATE)
    if read_inherited_end is None or type(sent) is not int:
        return None, False
    if sent == 0:
        return 0, False  # nothing was read past: none is now
    get_ordinal = _get_line_ordinal_reader(source) or (lambda raw, line_no: line_no)
    anchor = state.get(INHERITED_ANCHOR_STATE)
    with open_transcript(path) as handle:
        header = handle.readline(MAX_SOURCE_LINE + 1)
        if get_ordinal(header, 0) + 1 >= sent:
            return sent, False
        found = []  # a parent line identical to it would be found too: placed only when found once
        for line_no in range(1, sent + 1 if isinstance(anchor, str) else 1):  # a migration only drops lines
            raw = handle.readline(MAX_SOURCE_LINE + 1)
            if not raw.endswith(b"\n"):
                break
            if get_canonical_digest(raw) == anchor:
                found.append(get_ordinal(raw, line_no))
        handle.seek(0)
        start, named = read_inherited_ends(handle, read_inherited_end) or (sent, sent)
    if len(found) == 1:
        return min(found[0], start) if start < named else found[0], False
    return min(sent, start), True


from .ended_off import GAP_REOPEN_STATE, HELD_STATE, get_closed_vouch, get_held_from, is_covered, make_finalize_body  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..ensure import CARRIED_GAPS_STATE  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..errors import ReconciliationRequired, RestartRefused, SessionDeleted, SourceRewritten  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..harness import CALL_MODELS_STATE, _get_inherited_end_reader, _get_line_ordinal_reader  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..integrity import EMPTY_HASH, _scrub_content, canonical_payload, complete_line_end, prefix_hash  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..media.media import MAX_SOURCE_LINE  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..missing_source import SOURCE_GONE_AT, SOURCE_GONE_NOTE  # noqa: E402 -- pieces need each other; the front door loads this one first
from ..stage import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    INHERITED_ANCHOR_STATE,
    INHERITED_END_STATE,
    INHERITED_ESTIMATED_STATE,
    INHERITED_PINNED_STATE,
    INHERITED_STREAM_STATE,
    read_inherited_ends,
)
from ..stream_protocol import _record_terms, _stream_fragment_version, _stream_protocol, negotiate  # noqa: E402 -- pieces need each other; the front door loads this one first

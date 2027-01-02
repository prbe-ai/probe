"""reserve the session's next batch (scrub, gate, pack) or return the one still pending."""

from __future__ import annotations
import hashlib
import json
from contextlib import nullcontext, suppress
from pathlib import Path

from .. import capture_gate, off_times
from ..sanitizers.claude_code import call_models
from ..transcripts import nesting_exceeds
from ..off_times import LineJudge
from ..pinned import open_transcript
MEDIA_SPOOL_CAP_BYTES = 512 * 1024 * 1024
#: A batch ends once it is this far on in the transcript, however little of it was kept.
MAX_READ_BYTES = 4 * 1024 * 1024


class StageMixin:
    """Part of Journal: its methods run with `self` the Journal; compose() folds them into Journal."""

    def stage(
        self,
        session_id: str,
        *,
        cwd: str,
        finalize: bool = False,
        historical_only: bool = False,
        max_body_bytes: int | None = None,
        solo_limit: int | None = None,
        packing_cap: int | None = None,
        require_no_pending: bool = False,
        expected_history: tuple[int, str] | None = None,
        pasted_images: bool = False,
        parent_vouch: dict | None = None,
    ) -> bytes | None:
        """Reserve the session's next batch, or return the one still pending.

        `parent_vouch`: a sub-agent's chat (`PARENT_STATE`) takes on none without it: when Probe was on for the
        chat that started it (`off_times.get_vouch`), so its lines from an off time go as nothing.

        `pasted_images`: this machine lets images the researcher pasted be
        uploaded (the tap reads `defaults.pasted_images` in the Probe config
        each pass). They are, only where the session's state also says the
        server takes them (`media`) and, on protocol 3, the stream builds a
        fragment version that carries them.
        """
        with self.transaction():
            state = self.get(session_id)
            if state is None:
                raise ReconciliationRequired("session has no validated source reservation")
            if state.get("deleted"):
                raise SessionDeleted(session_id, newly=False)
            _validate_history(state, expected_history)
            if not state.get("cwd") and cwd and Path(cwd).is_absolute():
                state["cwd"] = cwd
            # A restarted stream's scanned bytes: checked once, after this batch is read (below).
            checked_end, checked = self._validate_source(state, Path(state["path"]), is_scanned_checked=False)
            pending = self.pending(session_id)
            if pending:
                _require_safe_pending(pending)
                if require_no_pending:
                    raise ReconciliationRequired("another transcript delivery was reserved during reconciliation")
                return pending
            # Probe off: nothing new while the switch reads `off` (or an off
            # stretch is still open); the lines of its stretches go as nothing.
            parent = state.get(PARENT_STATE)
            if parent is not None and parent_vouch is None:
                return None  # when its parent was off is not known here: nothing new of it
            # A sub-agent has no switch of its own: its caller asked its parent's, and `judge` leaves lines out.
            judge = LineJudge(parent_vouch, _get_judge_memory(state)) if parent is not None else None
            gate = capture_gate.verdict(session_id) if parent is None else capture_gate.Verdict(False, [])
            if gate.blocked or is_restart_refused(state):
                return None  # (or the server refused its restart: none is sent until the next one)
            historic = bool(state.get("snapshot_path") and not state.get("historical_complete"))
            if historical_only and state.get("historical_complete"):
                return None
            path = Path(state["snapshot_path"] if historic else state["path"])
            stale = get_stale_gaps(state, path)
            # A restarted stream's older gaps are the old file's bytes: read past here by their times.
            skip = [gap for gap in gate.gaps if gap not in stale] if stale else gate.gaps
            held = get_restart_held(state)
            if held is not None:
                # An ended chat restarted while Probe is off (T12): nothing past its scanned end while it stays off.
                skip = capture_gate.normalized([*skip, [held, None]])
            carried = capture_gate.normalized(state.get(CARRIED_GAPS_STATE) or [])
            if carried:
                # An account switch: what this computer sent another team of this chat stays there.
                skip = capture_gate.normalized([*skip, *carried])
            if historic and prefix_hash(path, state["historical_end"]) != state["historical_hash"]:
                raise ReconciliationRequired("historical snapshot changed")
            protocol = _stream_protocol(state)
            # Protocol 3: the fragment builder, and whether events go beside it.
            module = self._fragment_builder(protocol)
            send_events = module is None or bool(state.get("send_events"))
            version = _stream_fragment_version(state, module) if module is not None else None
            # Rows an older tap left when it delivered the batch naming them
            # (it knows no `media`): no pending batch names them any more.
            self.conn.execute("DELETE FROM media WHERE session_id NOT IN (SELECT session_id FROM pending)")
            extract = _pasted_extractor(self.source) if pasted_images else None
            images_since = getattr(module, "IMAGES_SINCE", None) if module is not None else None
            if extract is not None and state.get("media") is True and (
                module is None or (images_since is not None and version >= images_since)
            ):
                spool: dict[str, tuple[str, bytes]] = {}
                room = MEDIA_SPOOL_CAP_BYTES - self.conn.execute(
                    "SELECT COALESCE(sum(size),0) FROM media"
                ).fetchone()[0]
            else:
                extract = None
                spool, room = {}, 0  # unread without `extract`; passed to the line reader
            # A lone event may use the whole ROUTE budget (the protocol's); a
            # packed batch may only use the packing target. A caller that lowers
            # `max_body_bytes` to exercise batching still gets the real solo
            # allowance unless it says otherwise, because the two answer
            # different questions: how much to pack, versus what the server
            # will take.
            if max_body_bytes is None:
                max_body_bytes = MAX_BODY_BYTES if module is None else MAX_FRAGMENT_BODY_BYTES
                if module is not None and packing_cap is not None:
                    # A caller's byte budget (`probe import --transcripts-budget-mb`)
                    # below protocol 3's larger target would otherwise never
                    # see one batch fit. The solo ceiling is unchanged.
                    max_body_bytes = min(max_body_bytes, packing_cap)
            if solo_limit is None:
                solo_limit = max(
                    max_body_bytes,
                    MAX_SOLO_EVENT_BYTES if module is None else MAX_SOLO_FRAGMENT_BYTES,
                )
            end = state["source_byte_end"]
            lines = state["source_line_end"]
            event_no = state["event_end"]
            events: list[dict] = []
            size = 2048  # envelope + bounded source provenance
            records = 0  # source lines that retained an event
            marks: list[_Mark] = []  # after each packed line, to give lines back
            sanitize = _sanitizer(self.source)  # an unknown source refuses, never guesses
            read_title = _title_reader(self.source)
            markers = _call_model_markers(self.source)
            # A call's usage line names no model; an earlier line does. Kept
            # per session, saved with the cursor, and one copy per packed
            # line, so a line given back is read again from the models before it.
            models = _resume_call_models(state, path, sanitize, markers, end) if markers else None
            models_at_start = models.snapshot() if models is not None else None
            kept_models: list[dict | None] = []
            kept_offs: list = []  # per packed line: the last timed line's verdict after it (`judge`: its memory)
            inherited_before = _get_inherited_view(state)
            end, event_no, lines, records = self._read_batch_lines(
                end=end, event_no=event_no, events=events, extract=extract, historic=historic,
                get_ordinal=_get_line_ordinal_reader(self.source), kept_models=kept_models, kept_offs=kept_offs, lines=lines, marks=marks,
                max_body_bytes=max_body_bytes, models=models, module=module, path=path,
                read_inherited_end=_get_inherited_end_reader(self.source), read_title=read_title, records=records, room=room, sanitize=sanitize,
                send_events=send_events, size=size, skip=skip, solo_limit=solo_limit, spool=spool,
                state=state, version=version, judge=judge,
            )
            scanned = get_restart_scanned(state)
            if scanned is not None and state["source_byte_end"] < scanned[0] and \
                    prefix_hash(path, scanned[0]) != scanned[1]:
                # Changed while this batch was read: its lines may not be the ones "skipped" names.
                raise SourceRewritten("source changed inside a restarted stream's scanned bytes")
            at_end = end == path.stat().st_size
            final = (
                not events and end == state["source_byte_end"] and at_end and (finalize or historic)
            )
            if end == state["source_byte_end"] and not final:
                if _get_inherited_view(state) != inherited_before:
                    self._save(state)  # its start or first own line, read for an older store (`_load_inherited_end`)
                return None
            if final and state["finalized"]:
                if historic:
                    state["historical_complete"] = True
                if historic or _get_inherited_view(state) != inherited_before:
                    self._save(state)
                return None
            while True:
                body = {
                    "protocol_version": protocol,
                    "session_id": session_id,
                    "stream_id": state["stream_id"],
                    "batch_seq": state["last_seq"] + 1,
                    "source_byte_start": state["source_byte_end"],
                    "source_byte_end": end,
                    "source_line_start": state["source_line_end"],
                    "source_line_end": lines,
                    "event_start": state["event_end"],
                    "event_end": event_no,
                    # Live: on from the prefix just checked, never the whole file again per batch.
                    "prefix_sha256": prefix_hash(path, end) if historic else extend_prefix_hash(
                        checked, path, checked_end, end),
                }
                if module is not None:
                    # Every protocol-3 batch, finalize included: the gateway requires it.
                    body["fragment_version"] = version
                if final:
                    body["finalize"] = True
                else:
                    body["cwd"] = state.get("cwd") or cwd
                    if state["last_seq"] == -1 and state.get("provenance"):
                        body["provenance"] = state["provenance"]
                if historic:
                    body["snapshot_byte_end"] = state["historical_end"]
                    body["snapshot_sha256"] = state["historical_hash"]
                if parent is not None:
                    body[PARENT_STATE] = parent  # every batch: one without it would be listed as a chat of its own
                add_replaced_stream(state, body)
                if module is None:
                    if not final:
                        body["events"] = events
                    content = _scrub_content(body)
                    saved = content.get("events", [])
                    encoded = canonical_payload(content)
                    # One event that could not be packed is allowed the route's budget;
                    # anything packed stays inside the smaller target.
                    envelope_limit = solo_limit if len(events) <= 1 else max_body_bytes
                    break
                envelope_limit = solo_limit if records <= 1 else max_body_bytes
                if final:
                    saved = []
                    encoded = canonical_payload(_scrub_content(body))
                    break
                # The batch's events are scrubbed TOGETHER first (adjacent
                # messages are scanned as one text, as protocol 2 does), each
                # fragment is built from its scrubbed event, and the fragments
                # are then scrubbed to their own fixed point. Scrubbing a body
                # without its events gives the same fragments: the scrubber
                # never joins text across keys.
                saved = scrubbed = _scrub_content({"events": events})["events"]
                body["fragments"] = [_fragment(module, event, version) for event in scrubbed]
                content = _scrub_content(body)
                if send_events:
                    content["events"] = scrubbed
                encoded = canonical_payload(content)
                if len(encoded) > envelope_limit and records <= 1 and send_events:
                    # One record whose event does not fit beside its fragments:
                    # this batch goes without events (optional per batch) rather
                    # than not at all.
                    del content["events"]
                    encoded = canonical_payload(content)
                if len(encoded) <= envelope_limit or records <= 1:
                    break
                # Lines were packed by an estimate (their unscrubbed records);
                # the built batch is what counts. Give back trailing lines
                # worth the overshoot and build it again.
                over = len(encoded) - envelope_limit
                while len(marks) > 1 and over > 0:
                    over -= marks.pop().size - marks[-1].size
                    kept_models.pop()
                    kept_offs.pop()
                count, end, lines, event_no, size, records = marks[-1]
                del events[count:]
            if len(encoded) > envelope_limit:
                raise DeliveryPending("transcript envelope exceeds the batch budget")
            used = self.conn.execute(
                "SELECT COALESCE(sum(length(body)),0) FROM pending"
            ).fetchone()[0]
            if used + len(encoded) > self.cap_bytes:
                raise DeliveryPending("transcript queue full; pending bytes preserved")
            self._save_pending(session_id, encoded)
            if extract is not None and spool:
                # The bytes of exactly the images this batch names (lines
                # given back above name theirs again in the next batch).
                for digest in sorted(named_media(json.loads(encoded)).intersection(spool)):
                    media_type, data = spool[digest]
                    self.conn.execute(
                        "INSERT INTO media(session_id,sha256,media_type,size,bytes) VALUES(?,?,?,?,?)",
                        (session_id, digest, media_type, len(data), data),
                    )
            if models is not None:
                # The models at this batch's end: the next batch starts there.
                state[CALL_MODELS_STATE] = {
                    "at": end,
                    "models": kept_models[-1] if kept_models else models_at_start,
                }
            if judge is not None and kept_offs:
                # The memory it began with is kept beside it: this batch may be taken back (`drop_staged`).
                state[JUDGE_STATE] = {"at": end, **kept_offs[-1], "before": _get_judge_memory(state)}
            # A sub-agent's hidden values are told to nobody: no chat could ask for them to be shown.
            if events and not historical_only and parent is None:
                record_hidden_values(session_id, state, path, events, saved,
                                     [(mark.events, mark.end) for mark in marks], sanitize,
                                     lambda: find_root_chat(session_id, path, self.source, self._find_path))
            if kept_offs and get_restart_vouch(state) is not None:
                save_timed_off(state, end, kept_offs[-1])
            # The reservation is represented by this row. It is committed together
            # with state; no source cursor can pass it until its receipt arrives.
            self._save(state)
            return encoded

    def _find_path(self, session_id: str) -> Path | None:
        """A chat's file, None when this journal has never held it."""
        state = self.get(session_id)
        return Path(state["path"]) if state is not None else None

    def _read_batch_lines(
        self, *, end, event_no, events, extract, get_ordinal, historic, kept_models, kept_offs, lines,
        marks, max_body_bytes, models, module, path, read_inherited_end, read_title, records, room, sanitize,
        send_events, size, skip, solo_limit, spool, state, version, judge=None,
    ):
        """Read the transcript from the cursor into this batch: its events, until the batch is full.
        Returns (end, event_no, lines, records) where the read stopped."""
        vouch = get_restart_vouch(state)
        timed_off = get_timed_off(state, end) if vouch is not None else False
        seen_version, seen = (models.version, models.snapshot()) if models is not None else (None, None)
        with call_models(models) if models is not None else nullcontext(), open_transcript(path) as handle:
            # Its header from the handle its lines come from: a file renamed over it in between is not mixed in.
            inherited_end = _load_inherited_end(state, handle, read_inherited_end, get_ordinal, lines)
            handle.seek(end)
            while True:
                gap_end = capture_gate.get_gap_end(skip, end) if skip and vouch is None and judge is None and (
                    not inherited_end or INHERITED_ANCHOR_STATE in state) else None
                if gap_end is not None:
                    # The whole off stretch in this batch, no line of it parsed. In 4 MB batches, each hashing the
                    # file from its first byte, a 2 GB chat needed about 40 minutes to turn Probe on.
                    passed, count = count_whole_lines(handle, end, gap_end)
                    handle.seek(passed)
                    if count:
                        end, lines = passed, lines + count
                        marks.append(_Mark(len(events), end, lines, event_no, size, records))
                        kept_models.append(seen)
                        kept_offs.append(timed_off)
                        if end - state["source_byte_end"] >= MAX_READ_BYTES:
                            break
                        continue
                # Written while Probe was off, or history a sub-agent was given from its
                # parent (`inherited_end`): read past, sent as nothing.
                in_gap = bool(skip) and capture_gate.in_gap(skip, end)
                raw = handle.readline(MAX_SOURCE_LINE + 1)
                number = _get_line_number(raw, lines, get_ordinal) if inherited_end and lines else 0
                skipped = in_gap or 0 < number < inherited_end
                if number == inherited_end > 0 and INHERITED_ANCHOR_STATE not in state:
                    # Its first own line, found by what it says in a rewritten file (`get_restart_inherited_end`).
                    state[INHERITED_ANCHOR_STATE] = get_canonical_digest(raw)  # a long line's prefix: None
                length = len(raw)
                if length > MAX_SOURCE_LINE:
                    # Too long to read (D16): skipped to its newline and
                    # said, never held, so the capture goes on. It used to
                    # stop this session's capture for good.
                    if not raw.endswith(b"\n"):
                        length = _rest_of_line(handle, length)
                    raw = b""
                    if length is None:
                        if historic:
                            raise DeliveryPending(
                                "historical transcript has an incomplete trailing line"
                            )
                        break  # still being written: read it whole next pass
                    retained = [] if skipped else [oversize_line_event(length)]
                    if judge is not None and judge.is_off(raw, end):
                        retained = []
                    timed_off = timed_off or vouch is not None  # its time is not read: the lines after it are held
                else:
                    if not raw:
                        break
                    if not raw.endswith(b"\n"):
                        if historic:
                            raise DeliveryPending(
                                "historical transcript has an incomplete trailing line"
                            )
                        break
                    if vouch is not None:
                        # A restarted stream: a line whose own time says it may have been written while
                        # off goes as nothing, wherever it now sits in the file (T5); a line naming no time
                        # goes with the timed line before it (`off_times.find_off_ranges`).
                        moment = off_times.get_line_time(raw)
                        if moment is None:
                            skipped = skipped or timed_off
                        else:
                            is_off = in_gap or off_times.is_time_off(moment, vouch, end)
                            skipped, timed_off = skipped or is_off, is_off
                    if judge is not None:
                        skipped = judge.is_off(raw, end) or skipped
                    line = None
                    try:
                        if skipped:
                            value = None
                        else:
                            line = json.loads(raw) if raw.strip() else None
                            value = sanitize(line) if raw.strip() else None
                        if value is not None and nesting_exceeds(value):
                            value = None  # the redactor below would hit the recursion limit
                    except (ValueError, UnicodeDecodeError):
                        value = None
                    except MemoryError:
                        raise  # may pass; never drop a line for it
                    except Exception:  # noqa: BLE001
                        # A sanitizer that trips on one hostile or unforeseen
                        # line costs that line, never the session: the cursor
                        # never moves past an exception, so raising here would
                        # stop this session's capture for good.
                        value = None
                    if read_title is not None and line is not None:
                        named = read_title(line)
                        if named is not None:
                            # Kept beside the batch, never in it (`send_title`).
                            # A /rename outranks the generated title lines that
                            # keep following it.
                            state["custom_title" if named[1] else "ai_title"] = named[0]
                    retained = (
                        value if isinstance(value, list) else ([] if value is None else [value])
                    )
                    if extract is not None and retained:
                        # A shape the reader did not foresee costs the
                        # line's images (placeholders), never the line.
                        with suppress(ValueError, TypeError, KeyError, AttributeError, IndexError):
                            room = _attach_pasted(extract(line), retained, spool, room)
                additions = [
                    {"line_no": event_no + i, "raw": event} for i, event in enumerate(retained)
                ]
                if module is None:
                    increment = len(json.dumps(additions, separators=(",", ":")).encode())
                    solo = increment
                else:
                    fragment_bytes, event_bytes = _record_bytes(additions)
                    increment = fragment_bytes + (event_bytes if send_events else 0)
                    # Events are optional per protocol-3 batch: a record
                    # that must go alone is held to the budget by its
                    # fragments, and goes without its events if need be.
                    solo = fragment_bytes
                if size + increment > max_body_bytes:
                    if not events:
                        # NOTHING TO PACK IT BESIDE, so the packing target
                        # does not apply -- only what the route will take.
                        # Refusing here on `max_body_bytes` rejected batches
                        # the server would have accepted, and did it
                        # permanently: one such event stranded its whole
                        # session on every retry forever.
                        if solo > solo_limit and module is not None:
                            # Rare, so exact: the estimate may be high.
                            solo = _encoded_bytes(
                                [_fragment(module, event, version) for event in additions]
                            )
                        if solo > solo_limit:
                            raise DeliveryPending(
                                "sanitized event exceeds the gateway batch budget; "
                                "source retained"
                            )
                    else:
                        break
                events.extend(additions)
                event_no += len(additions)
                size += increment
                end += length
                lines += 1
                records += bool(additions)
                marks.append(_Mark(len(events), end, lines, event_no, size, records))
                if models is not None and models.version != seen_version:
                    # One copy per change, shared by the lines after it: never one per line.
                    seen_version, seen = models.version, models.snapshot()
                kept_models.append(seen)
                kept_offs.append(timed_off if judge is None else judge.get_memory())
                # Bound reads even when the sanitizer drops everything.
                if end - state["source_byte_end"] >= MAX_READ_BYTES:
                    break
        return end, event_no, lines, records
#: Where a sub-agent's state keeps what its line judge knew at byte "at" (`LineJudge.get_memory`).
JUDGE_STATE = "line_judge"
#: Where a session's state keeps the line its own records start at (`_load_inherited_end`).
INHERITED_END_STATE = "inherited_end"
#: The stream it was read for: a restart's new stream reads its file's header again (tap 0.10.105).
INHERITED_STREAM_STATE = "inherited_end_stream"
#: The stream a restart set it for (`restart.get_restart_inherited_end`): kept from its first byte.
INHERITED_PINNED_STATE = "inherited_end_pinned"
#: The canonical digest (`line_identity`) of the stream's first own line: found again in a rewritten file.
INHERITED_ANCHOR_STATE = "inherited_anchor"
#: The stream whose start a restart took from the new header alone (`restart.get_restart_inherited_end`).
INHERITED_ESTIMATED_STATE = "inherited_end_estimated"
#: The longest first line read for it: a Codex header is ~50 KB (`session_kind.LINE_CAP_BYTES`).
INHERITED_HEADER_MAX_BYTES = 4 * 1024 * 1024


def _load_inherited_end(state: dict, handle, read_inherited_end, get_ordinal, cursor: int) -> int:
    """The line the session's own records start at, past the history its producer copied in from another chat
    (`_get_inherited_end_reader`; 0 when none), read off the first line of `handle` (the transcript, open at
    byte 0, the one its lines are read from). Kept in its state while this stream's (`_is_inherited_end_kept`),
    else read again: a Codex migration renumbers it. Tied to its stream there, once: a stream past its first own
    line with none saved gets it then (`_backfill_inherited_anchor`); a kept one saves it as the read reaches it.
    Neither is read from bytes the stream sent unless `handle` still holds
    them (`prefix_sha256`): a file renamed over the path after its check would give a wrong start or line."""
    if read_inherited_end is None:
        return 0
    known = state.get(INHERITED_END_STATE)
    if type(known) is int and _is_inherited_end_kept(state):
        return known  # its first own line, if not saved yet, is saved when the read gets there
    # Tied to this stream here, once: the bytes it sent are proved (whole) only on this pass.
    is_proven = not state.get("source_byte_end") or _is_prefix_held(handle, state)
    handle.seek(0)
    if not is_proven:  # read as before, nothing saved: tried again next pass
        return known if type(known) is int else read_header_inherited_end(handle, read_inherited_end) or 0
    end = read_header_inherited_end(handle, read_inherited_end)
    if end is None:
        return 0  # not whole yet: read again next pass
    state.pop(INHERITED_ANCHOR_STATE, None)  # its first own line is read again with it
    state[INHERITED_END_STATE] = end
    state[INHERITED_STREAM_STATE] = state.get("stream_id")
    if end and cursor:
        _backfill_inherited_anchor(state, handle, end, cursor, get_ordinal)
    return end


def _get_judge_memory(state: dict) -> dict | None:
    """What the line judge knew where the next batch starts; None when it was kept for another place."""
    memory = state.get(JUDGE_STATE)
    for kept in (memory, memory.get("before")) if isinstance(memory, dict) else ():
        if isinstance(kept, dict) and kept.get("at") == state["source_byte_end"]:
            return {key: value for key, value in kept.items() if key != "before"}
    return None


def _is_prefix_held(handle, state: dict) -> bool:
    """Does `handle` hold the bytes the stream sent (its `prefix_sha256` at `source_byte_end`)?"""
    digest, left = hashlib.sha256(), int(state["source_byte_end"])
    handle.seek(0)
    while left:
        chunk = handle.read(min(left, 1024 * 1024))
        if not chunk:
            return False
        digest.update(chunk)
        left -= len(chunk)
    return digest.hexdigest() == state.get("prefix_sha256")


def _get_inherited_view(state: dict) -> tuple:
    """What `_load_inherited_end` may change: saved even when no batch is."""
    return tuple(state.get(key, "-") for key in (INHERITED_END_STATE, INHERITED_STREAM_STATE, INHERITED_ANCHOR_STATE))


def read_header_inherited_end(handle, read_inherited_end) -> int | None:
    """Where the own records of the transcript start, `handle` open at its first line; None while that line is not
    whole."""
    found = read_inherited_ends(handle, read_inherited_end)
    return None if found is None else found[0]


def read_inherited_ends(handle, read_inherited_end) -> tuple[int, int] | None:
    """`(start, named)`: where the own records start, and where the header alone says so; `start` is less only in a
    file whose agent moved what the header names (`read_inherited_end`). None while the header is not whole. One longer
    than INHERITED_HEADER_MAX_BYTES names none (0)."""
    raw = handle.readline(INHERITED_HEADER_MAX_BYTES + 1)
    if len(raw) > INHERITED_HEADER_MAX_BYTES:
        return 0, 0
    if not raw.endswith(b"\n"):
        return None
    try:
        header = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        header = None
    named = read_inherited_end(header)
    return (read_inherited_end(header, _read_whole_lines(handle)) if named else 0), named


def _read_whole_lines(handle):
    """The whole lines `handle` still holds, one at a time; of one over MAX_SOURCE_LINE, its beginning."""
    while True:
        raw = handle.readline(MAX_SOURCE_LINE + 1)
        if not raw.endswith(b"\n") and (
                len(raw) <= MAX_SOURCE_LINE or _rest_of_line(handle, len(raw)) is None):
            return
        yield raw


def _is_inherited_end_kept(state: dict) -> bool:
    """Is the kept start this stream's? Read from a header it sent (the prefix check proves it unchanged),
    or placed by its restart."""
    stream, end = state.get("stream_id"), state.get("source_byte_end")
    return state.get(INHERITED_STREAM_STATE) == stream and (
        (type(end) is int and end > 0) or state.get(INHERITED_PINNED_STATE) == stream)


def _backfill_inherited_anchor(state: dict, handle, inherited_end: int, cursor: int, get_ordinal) -> None:
    """Save the first own line's digest (`INHERITED_ANCHOR_STATE`) of a stream already past it with none saved (a
    tap before 0.10.105 saved none): read from the lines before the cursor, which `handle` was just proved to hold.
    A file numbered past `inherited_end` (a revert's) has none: saved as None."""
    handle.seek(0)
    for line_no, raw in zip(range(cursor), _read_whole_lines(handle)):
        number = _get_line_number(raw, line_no, get_ordinal) if line_no else 0
        if number == inherited_end:
            state[INHERITED_ANCHOR_STATE] = get_canonical_digest(raw)  # None for a line cut short
            return
        if number > inherited_end:
            state[INHERITED_ANCHOR_STATE] = None
            return


def _get_line_number(raw: bytes, line_no: int, get_ordinal) -> int:
    """Line `line_no` as its harness counts `inherited_end` (`get_line_ordinal`: a reverted rollout
    numbers on from its base), else its place."""
    return line_no if get_ordinal is None else get_ordinal(raw, line_no)


from .ensure import CARRIED_GAPS_STATE, PARENT_STATE  # noqa: E402 -- pieces need each other; the front door loads this one first
from .errors import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    DeliveryPending,
    ReconciliationRequired,
    SessionDeleted,
    SourceRewritten,
    _validate_history,
)
from .harness import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    CALL_MODELS_STATE,
    _call_model_markers,
    _get_inherited_end_reader,
    _get_line_ordinal_reader,
    _pasted_extractor,
    _resume_call_models,
    _sanitizer,
    _title_reader,
)
from ..hidden_values import find_root_chat, record_hidden_values  # noqa: E402 -- the front door loads this one first
from ..line_identity import get_canonical_digest  # noqa: E402 -- stdlib only
from .integrity import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    _require_safe_pending,
    _scrub_content,
    canonical_payload,
    count_whole_lines,
    extend_prefix_hash,
    prefix_hash,
)
from .media.media import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    MAX_SOURCE_LINE,
    _attach_pasted,
    _rest_of_line,
    named_media,
    oversize_line_event,
)
from .restart.ended_off import get_restart_held  # noqa: E402 -- pieces need each other
from .restart.restart import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    add_replaced_stream,
    get_restart_scanned,
    get_restart_vouch,
    get_stale_gaps,
    get_timed_off,
    is_restart_refused,
    save_timed_off,
)
from .stream_protocol import _stream_fragment_version, _stream_protocol  # noqa: E402 -- pieces need each other; the front door loads this one first
from .stream_protocols.events import MAX_BODY_BYTES, MAX_SOLO_EVENT_BYTES  # noqa: E402 -- pieces need each other; the front door loads this one first
from .stream_protocols.fragments import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    MAX_FRAGMENT_BODY_BYTES,
    MAX_SOLO_FRAGMENT_BYTES,
    _Mark,
    _encoded_bytes,
    _fragment,
    _record_bytes,
)

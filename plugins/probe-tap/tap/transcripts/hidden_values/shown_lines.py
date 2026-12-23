"""The uploader's side of `probe session keep-secrets`: the events a person asked back, saved again as typed.

Beside the chat's batches, never in them: the server replaces those lines alone, so a chat still being written loses
nothing and every other hidden value stays hidden. An event sent again in a new stream (a restarted chat) is shown
again there by itself. What fails for now is tried again; nothing here ever stops the chat's upload.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..capture_gate import get_file_signature
from .hidden_values import (
    HiddenValue,
    KeepRequest,
    Outcome,
    get_keep_requests_file,
    load_hidden_record,
    load_keep_requests,
    save_outcomes,
    save_unanswered,
)
from .root_chat import find_root_chat
from .source_lines import find_source_line

if TYPE_CHECKING:
    from ..journal import Journal, Wire

#: The server's bound on one request's lines (research-os `requests.MAX_SHOWN_LINES`), and the bytes one aims under:
#: it checks every line against its saved batch, and must be done well inside the 15 s its gateway waits.
MAX_LINES = 100
MAX_BODY_BYTES = 512 * 1024
#: Its answers that will not change: the events are not asked for again until the person asks again.
_FINAL_REFUSALS = frozenset({400, 403, 410, 413, 422})
#: Between tries of what the server does not take yet (it is older, down, or has not saved the line).
RETRY_MIN_SECONDS = 15.0
RETRY_MAX_SECONDS = 600.0
#: How long after its first missing answer a line is given up, alone in a request and without an answer again while the
#: server answers a read of the chat; `UNANSWERED` is why (the prompt hook and the command say so).
GIVE_UP_SECONDS = 24 * 3600.0
#: ... and how often this uploader asked by then: one failure the day after is not a day of them.
GIVE_UP_MISSES = 3
UNANSWERED = "unanswered"
#: Why, of a line that is here and that this version no longer saves.
NOT_SAVED = "not-saved"

log = logging.getLogger(__name__)


@dataclass
class _Miss:
    """One line the server gave no answer for."""

    #: How often: it goes after the lines with fewer.
    count: int = 0
    #: The most lines a request with it holds, halved each time the server answered others and not this one.
    max_lines: int = MAX_LINES


@dataclass
class _Wait:
    """One chat's requests as last read, and when what is left of them is tried again."""

    signature: tuple | None
    delay: float = 0.0
    until: float = 0.0
    #: By place.
    misses: dict[tuple[str, int], _Miss] = field(default_factory=dict)
    #: Nothing was answered last time: the next pass starts with one line, to tell a server that is down from a line it
    #: cannot answer for.
    is_server_silent: bool = False

    def start(self, *, is_any_settled: bool) -> None:
        """Wait before what is left is tried again: longer each time, short again once something was answered."""
        delay = 0.0 if is_any_settled else self.delay * 2
        self.delay = min(max(delay, RETRY_MIN_SECONDS), RETRY_MAX_SECONDS)
        self.until = time.monotonic() + self.delay


class ShownLineSender:
    """One uploader's sender: it keeps only when each chat is due."""

    def __init__(self) -> None:
        self._waits: dict[str, _Wait] = {}
        #: Each chat's requests as `is_new_ask` or a pass last saw them.
        self._seen: dict[str, tuple | None] = {}

    def is_new_ask(self, session_id: str) -> bool:
        """Has the person asked for something since this was last asked, or a pass last read it? Once for each ask:
        a pass that fails before it gets here (the server is down) is tried again when the chat's batches are."""
        signature = get_file_signature(get_keep_requests_file(session_id))
        is_new = signature is not None and self._seen.get(session_id) != signature
        self._seen[session_id] = signature
        return is_new

    def send(self, journal: Journal, session_id: str, wire: Wire) -> None:
        """Show again what was asked back and is saved by now. Never raises."""
        try:
            self._send(journal, session_id, wire)
        except Exception:  # noqa: BLE001 -- see the docstring; tried again on the next pass
            log.warning("session %s: lines to show again were not sent", session_id, exc_info=True)

    def _send(self, journal: Journal, session_id: str, wire: Wire) -> None:
        signature = get_file_signature(get_keep_requests_file(session_id))
        self._seen[session_id] = signature
        if signature is None:
            return
        wait = self._waits.get(session_id)
        if wait is None or wait.signature != signature:
            wait = self._waits[session_id] = _Wait(signature)
        if time.monotonic() < wait.until:
            return
        state = journal.get(session_id)
        if state is None:
            return
        due = _find_due(session_id, state)
        if not due:
            return
        if not os.path.exists(state["path"]):  # deleted, or being moved: sent if it comes back
            wait.start(is_any_settled=False)
            return
        is_left = is_any_settled = False
        root = _find_root(journal, session_id, state)
        for reason, sent, lines in _make_requests(session_id, state, journal.source, due, wait, root):
            code, answer = wire.show_lines(session_id, state["stream_id"], lines, reason)
            if code == 200:
                _save_answer(session_id, sent, answer, root)
                is_any_settled = True
            elif code in _FINAL_REFUSALS:
                save_outcomes(session_id, sent, Outcome.REFUSED, why=str(code), root=root)
                log.warning("session %s: the server refused lines to show again (http %d)", session_id, code)
                is_any_settled = True
            else:  # one a pass: each can take the whole time limit, and the chat's batches wait behind it
                is_left = True
                is_reached = code != 0 or not getattr(wire, "is_last_request_unreached", False)
                _save_misses(wait, sent, is_server_up=is_any_settled and is_reached)
                if is_reached:
                    _save_no_answer(session_id, wait, sent, dict((v.place, r.asked_at) for v, r in due), wire, root)
                break
        if is_left:
            wait.start(is_any_settled=is_any_settled)
        else:
            wait.is_server_silent, wait.delay = False, 0.0


def _find_root(journal: Journal, session_id: str, state: dict) -> str:
    """The chat whose agent is told what became of a line: a helper's chat has nobody to tell."""
    try:
        return find_root_chat(session_id, Path(state["path"]), journal.source, journal._find_path)
    except Exception:  # noqa: BLE001 -- the lines are sent whether or not this is known
        return session_id


def _save_misses(wait: _Wait, sent: list[HiddenValue], *, is_server_up: bool) -> None:
    """No answer for `sent`. Only a server that answered others in this pass makes their next request smaller: one
    that is down says nothing of them."""
    wait.is_server_silent = not is_server_up
    for value in sent:
        miss = wait.misses.setdefault(value.place, _Miss())
        miss.count += 1
        if is_server_up:
            miss.max_lines = max(1, len(sent) // 2)


def _save_no_answer(
    session_id: str, wait: _Wait, sent: list[HiddenValue], asked_at: Mapping[tuple[str, int], float], wire: Wire,
    root: str,
) -> None:
    """Keep when the server first gave no answer for each of `sent`; a line alone is given up a day after that."""
    record = load_hidden_record(session_id)
    since = {value.place: record.get_unanswered_since(value, asked_at[value.place]) for value in sent}
    save_unanswered(session_id, [value for value in sent if since[value.place] is None])
    value, first = sent[0], since[sent[0].place]
    if (len(sent) == 1 and first is not None and time.time() - first >= GIVE_UP_SECONDS
            and wait.misses[value.place].count >= GIVE_UP_MISSES and _is_server_up(session_id, wire)):
        save_outcomes(session_id, [value], Outcome.REFUSED, why=UNANSWERED, root=root)
        log.warning("session %s: no answer for a line to show again for a day; it stays hidden", session_id)


def _is_server_up(session_id: str, wire: Wire) -> bool:
    """Does it answer a read of this chat, which goes to the same engine? While the engine is down no line is given up."""
    try:
        wire.receipts(session_id, limit=1)
    except Exception:  # noqa: BLE001 -- any failure is a no
        return False
    return True


def _save_answer(session_id: str, sent: list[HiddenValue], answer: dict, root: str) -> None:
    """`refused`: `{"line_no", "reason"}` of each line the server left hidden. Only the others were stored."""
    refused: dict[str, list[HiddenValue]] = {}
    reasons = {line["line_no"]: str(line["reason"]) for line in answer.get("refused") or ()}
    for value in sent:
        if value.line_no in reasons:
            refused.setdefault(reasons[value.line_no], []).append(value)
    shown = [value for value in sent if value.line_no not in reasons]
    save_outcomes(session_id, shown, Outcome.SHOWN, root=root)
    for why, values in refused.items():
        save_outcomes(session_id, values, Outcome.REFUSED, why=why, root=root)
    log.info("session %s: %d of %d line(s) saved again as typed", session_id, len(shown), len(sent))


def _find_due(session_id: str, state: dict) -> list[tuple[HiddenValue, KeepRequest]]:
    """What is asked back, saved in the chat's current stream, and not settled since it was asked."""
    requests = load_keep_requests(session_id)
    record = load_hidden_record(session_id)
    return [
        (value, requests[value.key]) for value in record.values
        if value.key in requests and value.stream == state["stream_id"] and value.line_no < state["event_end"]
        and record.get_outcome(value, since=requests[value.key].asked_at) is None
    ]


def _make_requests(
    session_id: str, state: dict, source: str, due: list[tuple[HiddenValue, KeepRequest]], wait: _Wait, root: str,
) -> Iterator[tuple[str, list[HiddenValue], list[dict]]]:
    """What is due, as (why, the events, their lines), in requests the server takes: first what missed an answer least,
    so one line the server cannot answer for ends up alone and holds back no other."""
    new = _Miss()
    due = sorted(due, key=lambda pair: wait.misses.get(pair[0].place, new).count)
    groups: list[tuple[int, str, list[HiddenValue]]] = []
    if wait.is_server_silent:  # the trial is the one of all that missed least: each gets its turn
        (value, request), *due = due
        groups.append((1, request.reason, [value]))
    sized: dict[tuple[int, str], list[HiddenValue]] = {}
    for value, request in due:
        sized.setdefault((wait.misses.get(value.place, new).max_lines, request.reason), []).append(value)
    groups += [(size, reason, sized[size, reason]) for size, reason in sorted(sized, key=lambda key: -key[0])]
    for max_lines, reason, values in groups:
        for sent, lines in _split_lines(session_id, state, values, source, min(max_lines, MAX_LINES), root):
            yield reason, sent, lines


def _split_lines(
    session_id: str, state: dict, values: list[HiddenValue], source: str, max_lines: int, root: str,
) -> Iterator[tuple[list[HiddenValue], list[dict]]]:
    """The events and their lines as sent. One whose line is gone, or no longer saved, is settled so."""
    sent: list[HiddenValue] = []
    lines: list[dict] = []
    size = 0
    for value in values:
        event = make_typed_event(state, value, source)
        if event is None:
            is_here = find_source_line(state["path"], value.at, value.digest) is not None
            outcome, why = (Outcome.REFUSED, NOT_SAVED) if is_here else (Outcome.GONE, "")
            save_outcomes(session_id, [value], outcome, why=why, root=root)
            continue
        line = {"line_no": value.line_no, "raw": event, "rules": list(value.rules)[:16]}
        length = len(json.dumps(line, ensure_ascii=False).encode())
        if lines and (len(lines) >= max_lines or size + length > MAX_BODY_BYTES):
            yield sent, lines
            sent, lines, size = [], [], 0
        sent.append(value)
        lines.append(line)
        size += length
    if lines:
        yield sent, lines


def make_typed_event(state: dict, value: HiddenValue, source: str) -> Any | None:
    """The event as the batch was staged (`journal.stage`), before its scrub. None: its line is gone, or is no
    longer one Probe saves."""
    from ..journal.harness import (  # noqa: PLC0415 -- the journal imports this folder
        CALL_MODELS_STATE,
        _call_model_markers,
        _pasted_extractor,
        _resume_call_models,
        _sanitizer,
    )
    from ..journal.media.media import _attach_pasted  # noqa: PLC0415
    from ..sanitizers.claude_code import CallModels, call_models  # noqa: PLC0415

    path = Path(state["path"])
    found = find_source_line(path, value.at, value.digest)
    if found is None:
        return None
    at, raw = found
    line = json.loads(raw)
    sanitize, markers = _sanitizer(source), _call_model_markers(source)
    unsaved = {key: kept for key, kept in state.items() if key != CALL_MODELS_STATE}
    models = _resume_call_models(unsaved, path, sanitize, markers, at) if markers else CallModels()
    with call_models(models):
        events = sanitize(line)
    events = events if isinstance(events, list) else [events]
    if value.has_pictures and (extract := _pasted_extractor(source)) is not None:
        _attach_pasted(extract(line), events, {}, len(raw))
    return events[value.index] if value.index < len(events) else None

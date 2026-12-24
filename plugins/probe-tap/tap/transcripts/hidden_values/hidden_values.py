"""What was hidden in a saved chat (`<sid>.hidden`) and which of it a person says is no key (`<sid>.keeps`).

`.hidden` is written by uploaders alone (the chat's, and its helpers' for their own chats), one JSON object a line, and never holds a value: an event that
had one hidden (its place, turn and rules), what became of one asked back (`outcome`), or that the server gave no
answer for it (`unanswered_at`). The prompt hook tells the
agent about it (`sdk/marker/hidden_values.py`); `probe session keep-secrets` reads it and writes `.keeps`, replaced
whole, which the uploader reads. Both 0600, in the sessions folder. Stdlib only (vendored into the tap).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from .event_ids import make_short_id

HIDDEN_VALUES_SUFFIX = ".hidden"
KEEP_REQUESTS_SUFFIX = ".keeps"


class Outcome(str, Enum):
    """What became of an event asked back."""

    SHOWN = "shown"  #: the saved chat reads as typed there
    GONE = "gone"  #: its line is no longer on this machine
    REFUSED = "refused"  #: the server will never take it


@dataclass(frozen=True)
class Settled:
    """What became of an event, when, and for one refused why: the server's word, or its status (`403`)."""

    outcome: Outcome
    at: float
    why: str = ""


@dataclass(frozen=True)
class HiddenValue:
    """One saved event that had a value hidden, in one stream of its chat."""

    #: The same event wherever it is sent again, and never another (`event_ids.make_event_key`); a prompt written twice
    #: has one key (`queued_prompts`).
    key: str
    #: The chat that saved it: the record's own, or a helper agent's.
    chat: str
    stream: str
    line_no: int
    #: Which of the person's prompts it follows, from 1.
    turn: int
    rules: tuple[str, ...]
    count: int
    #: Its source line: the file, the byte it starts at, its digest; `index`: which of the line's events.
    path: str
    at: int
    digest: str
    index: int
    #: The event names a picture that was uploaded.
    has_pictures: bool = False
    #: What a person types for it, and whether a helper agent's chat saved it: given by the record it is saved in.
    id: str = ""
    is_helpers: bool = False

    @property
    def place(self) -> tuple[str, int]:
        return self.stream, self.line_no


@dataclass
class HiddenRecord:
    """Everything `<sid>.hidden` says."""

    values: list[HiddenValue] = field(default_factory=list)
    #: By place.
    settled: dict[tuple[str, int], Settled] = field(default_factory=dict)
    #: By place, when the server first gave no answer for it.
    unanswered: dict[tuple[str, int], float] = field(default_factory=dict)

    def get_latest(self) -> dict[str, HiddenValue]:
        """Each event once by its id, where the newest stream has it. An id stays with the first event that had it."""
        latest: dict[str, HiddenValue] = {}
        for value in self.values:
            if latest.setdefault(value.id, value).key == value.key:
                latest[value.id] = value
        return latest

    def find_replaced(self) -> dict[str, list[HiddenValue]]:
        """By id, each event that is another one since its chat was sent again (its line has nothing of its own, see
        `event_ids.make_event_key`), and the events with its words now. One the new stream has not come to is not here."""
        newest = {value.chat: value.stream for value in self.values}
        now: dict[tuple[str, str, int], list[HiddenValue]] = {}
        for value in self.values:
            if value.stream == newest[value.chat]:
                now.setdefault((value.chat, value.digest, value.index), []).append(value)
        return {
            value.id: now[words] for value in self.get_latest().values()
            if value.stream != newest[value.chat] and (words := (value.chat, value.digest, value.index)) in now
        }

    def get_settled(self, value: HiddenValue, since: float = 0) -> Settled | None:
        """What became of it; a failure from before `since` (it was asked again) is none."""
        settled = self.settled.get(value.place)
        return settled if settled and (settled.outcome is Outcome.SHOWN or settled.at >= since) else None

    def get_unanswered_since(self, value: HiddenValue, since: float = 0) -> float | None:
        """When the server first gave no answer for it, asked back at `since`."""
        first = self.unanswered.get(value.place)
        return first if first is not None and first >= since else None

    def get_rows(self, value: HiddenValue) -> list[HiddenValue]:
        """Every row with its key in the newest stream that has one: a prompt written twice has two."""
        rows = [row for row in self.values if (row.chat, row.key) == (value.chat, value.key)]
        return [row for row in rows if row.stream == rows[-1].stream]

    def get_all_settled(self, value: HiddenValue, since: float = 0) -> Settled | None:
        """What became of all its rows (`get_rows`): none while one is open, a failure when one failed."""
        settled = [self.get_settled(row, since) for row in self.get_rows(value)]
        if not settled or None in settled:
            return None
        return next((one for one in settled if one.outcome is not Outcome.SHOWN), settled[-1])

    def get_failures(self, value: HiddenValue, since: float = 0) -> list[tuple[str, int, float]]:
        """Its rows that stay hidden, as (stream, line_no, when it was settled)."""
        settled = [(row, self.get_settled(row, since)) for row in self.get_rows(value)]
        return [(*row.place, one.at) for row, one in settled if one and one.outcome is not Outcome.SHOWN]

    def get_outcome(self, value: HiddenValue, since: float = 0) -> Outcome | None:
        settled = self.get_settled(value, since)
        return settled.outcome if settled else None


@dataclass(frozen=True)
class KeepRequest:
    """One event to show again: why, as it goes on the wire (`X-Probe-Keep-Secrets`), and when that was asked."""

    reason: str
    asked_at: float


def get_hidden_values_file(sid: str, sessions: Path | None = None) -> Path:
    return _get_sessions(sessions) / f"{sid}{HIDDEN_VALUES_SUFFIX}"


def get_keep_requests_file(sid: str, sessions: Path | None = None) -> Path:
    return _get_sessions(sessions) / f"{sid}{KEEP_REQUESTS_SUFFIX}"


def _get_sessions(sessions: Path | None) -> Path:
    from ..capture_gate import sessions_dir

    return sessions_dir() if sessions is None else sessions


def load_hidden_record(sid: str, sessions: Path | None = None) -> HiddenRecord:
    """The chat's record, empty without one. A line that does not read (cut by a crash) is passed over."""
    record = HiddenRecord()
    try:
        lines = get_hidden_values_file(sid, sessions).read_bytes().splitlines()
    except OSError:
        return record
    for line in lines:
        try:
            entry = json.loads(line)
            if "outcome" in entry:
                place = (str(entry["stream"]), int(entry["line_no"]))
                record.settled[place] = Settled(
                    Outcome(entry["outcome"]), float(entry["at"]), str(entry.get("why") or ""))
            elif "unanswered_at" in entry:
                record.unanswered[str(entry["stream"]), int(entry["line_no"])] = float(entry["unanswered_at"])
            else:
                record.values.append(HiddenValue(
                    id=str(entry["id"]), key=str(entry["key"]), chat=str(entry["chat"]),
                    stream=str(entry["stream"]), line_no=int(entry["line_no"]), turn=int(entry["turn"]), rules=tuple(map(str, entry["rules"])), count=int(entry["count"]),
                    path=str(entry["path"]), at=int(entry["at"]), digest=str(entry["digest"]),
                    index=int(entry["index"]), has_pictures=bool(entry.get("has_pictures")),
                    is_helpers=bool(entry.get("is_helpers"))))
        except (ValueError, KeyError, TypeError):
            continue
    return record


def save_hidden_values(sid: str, values: Iterable[HiddenValue], sessions: Path | None = None) -> None:
    """Add what a batch hid, each event under the id it has or is now given. A place already there is not added again
    (a batch staged twice). OSError when it cannot be written."""
    saved = load_hidden_record(sid, sessions).values
    places = {value.place for value in saved}
    keys = {value.id: value.key for value in reversed(saved)}
    named = []
    for value in values:
        if value.place not in places:
            named.append(replace(value, id=make_short_id(value.key, keys), is_helpers=value.chat != sid))
            keys[named[-1].id] = value.key
    _append(sid, sessions, [{
        "id": value.id, "key": value.key, "chat": value.chat, "stream": value.stream, "line_no": value.line_no, "turn": value.turn,
        "rules": list(value.rules), "count": value.count, "path": value.path, "at": value.at,
        "digest": value.digest, "index": value.index, "has_pictures": value.has_pictures,
        "is_helpers": value.is_helpers,
    } for value in named])


def save_outcomes(
    sid: str, values: Iterable[HiddenValue], outcome: Outcome, *, why: str = "", root: str = "",
    sessions: Path | None = None,
) -> None:
    """Add what became of `values`, and `why` when they were refused; for a helper's chat to the record of `root` too,
    the chat whose agent is told."""
    entries = [
        {"stream": value.stream, "line_no": value.line_no, "outcome": outcome.value, "at": time.time()}
        | ({"why": why} if why else {})
        for value in values]
    for chat in dict.fromkeys((sid, root or sid)):
        _append(chat, sessions, entries)


def save_unanswered(sid: str, values: Iterable[HiddenValue], sessions: Path | None = None) -> None:
    """Add that the server gave no answer for `values`, now for the first time since they were asked back."""
    _append(sid, sessions, [
        {"stream": value.stream, "line_no": value.line_no, "unanswered_at": time.time()} for value in values])


def _append(sid: str, sessions: Path | None, entries: list[dict]) -> None:
    if not entries:
        return
    path = get_hidden_values_file(sid, sessions)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+b") as handle:
        body = "".join(json.dumps(entry, separators=(",", ":")) + "\n" for entry in entries).encode()
        size = handle.seek(0, os.SEEK_END)
        if size:
            handle.seek(size - 1)
            if handle.read(1) != b"\n":  # a line a crash cut: the next one starts on its own
                body = b"\n" + body
        handle.write(body)


def load_keep_requests(sid: str, sessions: Path | None = None) -> dict[str, KeepRequest]:
    """The events asked back, by key. Empty without a file, or with one that does not read."""
    try:
        entries = json.loads(get_keep_requests_file(sid, sessions).read_text(encoding="utf-8"))["keeps"]
        return {str(key): KeepRequest(str(entry["reason"]), float(entry["asked_at"])) for key, entry in entries.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def save_keep_requests(
    sid: str, requests: Mapping[str, KeepRequest], sessions: Path | None = None,
) -> dict[str, KeepRequest]:
    """Ask `requests` back too, beside what was asked before, and give them back as they now stand: the first reason
    given for an event stays its reason, unless what was asked then failed. OSError when it cannot be written."""
    from ..capture_gate import locked

    path = get_keep_requests_file(sid, sessions)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(sid, sessions):
        keeps = load_keep_requests(sid, sessions)
        record = load_hidden_record(sid, sessions)
        latest = {value.key: value for value in record.values}
        standing = {}
        for key, request in requests.items():
            first = keeps.get(key)
            settled = record.get_all_settled(latest[key], since=first.asked_at) if first and key in latest else None
            is_first_kept = first is not None and (settled is None or settled.outcome is Outcome.SHOWN)
            standing[key] = replace(request, reason=first.reason) if is_first_kept else request
        keeps.update(standing)
        partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"v": 1, "keeps": {
                key: {"reason": request.reason, "asked_at": request.asked_at} for key, request in keeps.items()}}, handle)
        os.replace(partial, path)
    return standing

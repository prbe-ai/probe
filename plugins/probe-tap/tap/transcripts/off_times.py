"""When a session was off, as times: its `<sid>.offtimes` record and the byte ranges they cover in a file.

A gap file holds off stretches as byte ranges of the transcript, which point at the wrong lines once
earlier bytes change. A rewritten chat sent again from byte 0 (`Journal.restart_stream`) maps these
times onto its new file instead, by each line's own `timestamp` (12-02 plan T5, Codex OV1).

The record: `{"v": 1, "sid", "since", "stretches": [[off_at, on_at|null], ...], "marks": [...],
"anchors": [anchor|null, ...], "last_mark", "held_until", "folded", "transcript": path|null}`, epoch
seconds, 0600, replaced whole under the session's gap-file lock (`capture_gate.locked`).
`since`: Probe vouches for this chat's off times from then on (this machine's `off-times-since` when
it began, later when a gap no writer here timed turned up). `marks`: where the gaps this record
timed start (transcript bytes), so a gap it did not time is told apart. `anchors`, one per stretch: the
line that ended where its gap began (`load_anchor`), so a restart finds that place by position, not
time; a key older readers never look at, and older writers drop (the time rule then). `last_mark`,
`held_until` and `folded` are newer keys too (older writers drop them: no merge, nothing folded since).

Bounded by the chat's own activity, never losing a line (A18). An off whose gap starts where the last
stretch's did, after the same line, reopens that stretch instead of adding one: no byte was written
between, so no line lies in the on time that disappears (`last_mark`); it never closes before the end
it had (`held_until`: a clock set back). A restart judges the record (`last_mark` cleared: a stretch it
vouched for never grows) and, once its new stream is saved, drops the stretches that ended by `since`
(a gap no writer here timed moves it): `since` holds their lines back anyway, in any file (`save_folded`).
Past MAX_STRETCHES (thousands of on-periods, each with chat activity, in one chat) the oldest fold
into `since`: lines from then are held back, never sent; `marks` keeps as many of the latest.
`folded` counts the stretches folded off its head, so a restart's count of them still finds the newer
ones (`restart.get_stale_gaps`). `session_marker.prune` keeps a record holding a stretch or a later
`since` whatever its age, so a restart never forgets an off stretch.

Stdlib only; imports between the tap-core modules stay relative.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .line_identity import get_canonical_digest, get_unmigrated_bytes
from .pinned import open_transcript

OFF_TIMES_SUFFIX = ".offtimes"
OFF_TIMES_VERSION = 1
#: Beside the sessions folder: when this machine's Probe began timing off stretches (epoch seconds).
OFF_TIMES_START_NAME = "off-times-since"
#: A line starting with this names its time first (Codex): read without parsing the rest.
_TIMESTAMP_FIRST = b'{"timestamp":'
#: Top-level keys naming a line's time, in the order they are asked.
_TIME_KEYS = ("timestamp", "time", "created_at")
_FRACTION = re.compile(r"\.(\d+)")
#: Epoch values past this are milliseconds.
_MILLISECONDS_FROM = 10**11
#: The record's key for each stretch's anchor line (`load_anchor`).
ANCHORS_KEY = "anchors"
#: A line longer than this is never an anchor: hashing it would stall the look that opens a gap.
MAX_ANCHOR_BYTES = 4 * 1024 * 1024
#: How much longer (or shorter) a rewritten anchor line may read than the line saved (alerts 12-07 T12).
MIGRATION_SLACK_BYTES = 512
_ANCHOR_CHUNK = 64 * 1024
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
#: The record's key for where its last stretch's gap began, while a later off may reopen that stretch.
LAST_MARK_KEY = "last_mark"
#: The record's key for how many stretches were folded into `since` off its head.
FOLDED_KEY = "folded"
#: The record's key for the end a reopened last stretch had: it never closes sooner (a clock set back).
HELD_UNTIL_KEY = "held_until"
#: An anchor's key for its line's canonical digest (`line_identity`): the same line in a migrated copy.
CANONICAL_KEY = "canonical"
#: Past this many stretches the oldest fold into `since` (their lines held back, never sent).
MAX_STRETCHES = 4096

log = logging.getLogger(__name__)
_has_logged_cap = False


def get_off_times_file(sid: str, sessions: Path | None = None) -> Path:
    from .capture_gate import sessions_dir

    return (sessions_dir() if sessions is None else sessions) / f"{sid}{OFF_TIMES_SUFFIX}"


def load_off_times(sid: str, sessions: Path | None = None) -> dict | None:
    """The session's record, or None without one. ValueError or OSError when it is there and does not read."""
    try:
        data = json.loads(get_off_times_file(sid, sessions).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not (
        isinstance(data, dict) and data.get("v") == OFF_TIMES_VERSION and _is_time(data.get("since"))
        and isinstance(data.get("stretches"), list) and isinstance(data.get("marks"), list)
        and all(_is_stretch(s) for s in data["stretches"])
    ):
        raise ValueError("not an off-times record this reader knows")
    return data


def save_off_times_start(sessions: Path | None = None) -> float:
    """When this machine began timing off stretches: read, or written now on the first call. Never raises
    (a start that cannot be kept is now: Probe vouches for nothing before it)."""
    from .capture_gate import sessions_dir

    path = (sessions_dir() if sessions is None else sessions).parent / OFF_TIMES_START_NAME
    now = time.time()
    with contextlib.suppress(OSError, ValueError):
        return float(path.read_text(encoding="utf-8").strip())
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(repr(now))
    with contextlib.suppress(OSError, ValueError):
        return float(path.read_text(encoding="utf-8").strip())  # another writer's, when it won the race
    return now


def save_off_time(
    sid: str, *, off_at: float | None = None, mark: int | None = None, anchor: dict | None = None,
    on_at: float | None = None, since: float | None = None, sessions: Path | None = None,
    transcript: object = None, is_restarted: bool = False,
) -> dict | None:
    """Add to the session's record, under its gap-file lock: a stretch that opened at `off_at` (its gap
    starting at byte `mark`, after the line `anchor` names), the open one closing at `on_at` (none open:
    Probe vouches from `on_at`), or `since` moved later; `transcript` names its file (kept while that
    file is there). A restart passes `is_restarted`: no stretch it vouched for grows. A record that does
    not read starts again from now. The record written, or None when not written."""
    now = time.time()
    try:
        record = load_off_times(sid, sessions)
    except (OSError, ValueError):
        record = {"since": now}
    if record is None:
        record = {"since": save_off_times_start(sessions)}
    stretches = [list(s) for s in record.get("stretches") or []]
    anchors = get_anchors(record)
    marks = [m for m in record.get("marks") or [] if type(m) is int]
    last_mark = record.get(LAST_MARK_KEY) if type(record.get(LAST_MARK_KEY)) is int and stretches else None
    held = record.get(HELD_UNTIL_KEY) if _is_time(record.get(HELD_UNTIL_KEY)) and stretches else None
    folded = record.get(FOLDED_KEY) if type(record.get(FOLDED_KEY)) is int else 0
    vouched = float(record["since"])
    is_open = bool(stretches) and stretches[-1][1] is None
    if off_at is not None and not is_open:
        kept = anchor if _is_anchor(anchor) and type(mark) is int and mark > 0 else None
        if kept is not None and mark == last_mark and _is_same_anchor(kept, anchors[-1]):
            # Its gap starts where the last one's did, after the same line: nothing was written between.
            # Its end stays held: a clock set back never ends it sooner than it did.
            held = max(float(held or 0), float(stretches[-1][1]))
            stretches[-1] = [min(stretches[-1][0], float(off_at)), None]
        else:
            stretches.append([float(off_at), None])
            anchors.append(kept)
            last_mark, held = (mark if type(mark) is int else None), None
    if off_at is not None and type(mark) is int and mark not in marks:
        marks = [*marks, mark][-MAX_STRETCHES:]  # an older mark dropped: its gap reads untimed (`since` moves)
    if on_at is not None:
        if is_open or (off_at is not None and stretches):
            stretches[-1][1] = max(float(on_at), stretches[-1][0], float(held or 0))
            held = None
        else:
            vouched = max(vouched, float(on_at))  # its opening was not timed here
    if since is not None:
        vouched = max(vouched, float(since))
    if len(stretches) > MAX_STRETCHES:
        count = len(stretches) - MAX_STRETCHES
        _log_cap(sid)
        vouched = max(vouched, *(now if s[1] is None else float(s[1]) for s in stretches[:count]))
        stretches, anchors, folded = stretches[count:], anchors[count:], folded + count
    if is_restarted or not stretches:
        last_mark = None  # a stretch a restart vouched for never grows (`restart.get_stale_gaps`)
    return _save(sid, record, sessions, transcript, {
        "since": vouched, "stretches": stretches, "marks": marks, ANCHORS_KEY: anchors,
        LAST_MARK_KEY: last_mark, HELD_UNTIL_KEY: held if last_mark is not None else None, FOLDED_KEY: folded})


def save_folded(sid: str, dead: list, folded: int, sessions: Path | None = None) -> bool:
    """Drop the leading stretches `dead` (ended by `since`, `count_dead`: a restart judged them), under the
    session's gap-file lock, when the record still starts with them after `folded` others. Left as it is
    otherwise (it changed since: the next restart judges it). Written or not."""
    try:
        record = load_off_times(sid, sessions)
    except (OSError, ValueError):
        return False
    if not dead or record is None or record.get(FOLDED_KEY, 0) != folded or record["stretches"][:len(dead)] != dead \
            or any(s[1] is None for s in dead):
        return False
    if len(record["stretches"]) == len(dead):
        record[LAST_MARK_KEY] = None
    return _save(sid, record, sessions, None, {
        "since": max(float(record["since"]), *(float(s[1]) for s in dead)),
        "stretches": record["stretches"][len(dead):], ANCHORS_KEY: get_anchors(record)[len(dead):],
        FOLDED_KEY: folded + len(dead)}) is not None


def _save(sid: str, record: dict, sessions: Path | None, transcript: object, changed: dict) -> dict | None:
    named = str(transcript) if transcript is not None and str(transcript) else record.get("transcript")
    kept = {key: record.get(key) for key in ("marks", LAST_MARK_KEY, HELD_UNTIL_KEY, FOLDED_KEY)}
    written = {"v": OFF_TIMES_VERSION, "sid": sid, **kept, **changed,
               "transcript": named if isinstance(named, str) else None}
    return written if _write(sid, written, sessions) else None


def count_dead(stretches: list, before: float | None) -> int:
    """How many leading stretches closed at or before `before`: a line naming a time from then on is in
    none of them, by its time or the latest before it (`find_off_ranges`). None: not known, none."""
    count = 0
    while before is not None and count < len(stretches) and stretches[count][1] is not None \
            and stretches[count][1] <= before:
        count += 1
    return count


def _log_cap(sid: str) -> None:
    global _has_logged_cap
    if not _has_logged_cap:
        _has_logged_cap = True
        log.warning("session %s's off times passed %d stretches: the oldest fold into its `since` "
                    "(their lines are held back, never sent)", sid, MAX_STRETCHES)


def get_anchors(record: dict) -> list:
    """The record's anchor per stretch (None: none kept, the time rule). None for all when they do not
    line up with its stretches (an older writer dropped them, or they do not read)."""
    stretches = record.get("stretches") if isinstance(record.get("stretches"), list) else []
    anchors = record.get(ANCHORS_KEY)
    if not isinstance(anchors, list) or len(anchors) != len(stretches):
        return [None] * len(stretches)
    return [anchor if _is_anchor(anchor) else None for anchor in anchors]


def load_anchor(path: object, mark: object) -> dict | None:
    """The complete line of `path` ending at byte `mark` (where a gap begins), as `{"sha256", "length"}`.
    None at 0, mid-line, past MAX_ANCHOR_BYTES, naming no time, or unreadable. Never raises (a gap
    opens anyway)."""
    if not isinstance(path, (str, Path)) or type(mark) is not int or mark <= 0:
        return None
    try:
        with open_transcript(Path(path)) as handle:
            handle.seek(mark - 1)
            if handle.read(1) != b"\n":
                return None
            start = _find_line_start(handle, mark - 1)
            if start is None:
                return None
            handle.seek(start)
            line = handle.read(mark - start)
    except Exception:  # noqa: BLE001 -- an anchor not kept is the time rule, never a gap not opened
        return None
    if len(line) != mark - start or get_line_time(line) is None:
        return None  # a line naming no time (a blank, `{}`) is too easily another line
    anchor = {"sha256": hashlib.sha256(line).hexdigest(), "length": len(line)}
    canonical = get_canonical_digest(line)
    if canonical is not None:
        anchor[CANONICAL_KEY] = canonical  # found again in a copy Codex rewrote (`find_anchor_ends`, T12)
    return anchor


def _find_line_start(handle, newline: int) -> int | None:
    """Where the line whose newline is at byte `newline` starts; None past MAX_ANCHOR_BYTES."""
    position = newline
    while position > 0:
        if newline - position > MAX_ANCHOR_BYTES:
            return None
        size = min(_ANCHOR_CHUNK, position)
        handle.seek(position - size)
        chunk = handle.read(size)
        found = chunk.rfind(b"\n")
        if found >= 0:
            start = position - size + found + 1
            return start if newline + 1 - start <= MAX_ANCHOR_BYTES else None
        position -= size
    return 0 if newline + 1 <= MAX_ANCHOR_BYTES else None


def _is_anchor(value: object) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("sha256"), str)
            and _SHA256_HEX.fullmatch(value["sha256"]) is not None
            and type(value.get("length")) is int and 0 < value["length"] <= MAX_ANCHOR_BYTES)


def _write(sid: str, record: dict, sessions: Path | None) -> bool:
    path = get_off_times_file(sid, sessions)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temporary)


def _is_time(value: object) -> bool:
    return type(value) in (int, float) and value >= 0


def _is_stretch(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2 and _is_time(value[0])
            and (value[1] is None or _is_time(value[1])))


# -- a file's lines against those times ------------------------------------------------

#: A stretch counts as off from this long before its `off_at`: a message stamped when it began may be
#: written after the switch moved, and clocks step. Not for the lines up to a stretch's anchor line when
#: it is found once (`find_anchor_ends`): their position says they came before it began.
OFF_PAD_SECONDS = 60.0
#: Lines longer than this are never held to read a time (the stage reader's own limit).
MAX_LINE_BYTES = 64 * 1024 * 1024
#: A line naming none of these keys names no time: not parsed.
_TIME_KEY_BYTES = (b'"timestamp"', b'"time"', b'"created_at"')
#: The keys whose ISO-8601 string is a line's own time.
_ISO_TIME_KEYS = frozenset({"timestamp", "created_at"})


def get_line_time(line: bytes) -> float | None:
    """A transcript line's own time (finite epoch seconds), or None: its top-level `timestamp` (ISO-8601 or
    epoch: Codex, Claude Code), else Kimi Code's `time` or `created_at` (epoch milliseconds), or Antigravity's
    `created_at` (ISO-8601: an ISO `time` is no line's own time anywhere, so it stays unread)."""
    if line.startswith(_TIMESTAMP_FIRST):
        return _to_epoch(_read_leading_value(line[len(_TIMESTAMP_FIRST):]))
    if not any(key in line for key in _TIME_KEY_BYTES):
        return None
    try:
        parsed = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    for key in _TIME_KEYS:
        if key in parsed:
            is_read = key in _ISO_TIME_KEYS or type(parsed[key]) in (int, float)
            moment = _to_epoch(parsed[key]) if is_read else None
            if moment is not None:
                return moment
    return None


def _read_leading_value(rest: bytes) -> object:
    """The JSON value at the start of `rest` (a string or a number), or None."""
    rest = rest.lstrip()
    if rest.startswith(b'"'):
        end = rest.find(b'"', 1)
        return rest[1:end].decode("utf-8", "replace") if end > 0 else None
    match = re.match(rb"-?\d+(\.\d+)?", rest)
    return float(match.group(0)) if match else None


def _to_epoch(value: object) -> float | None:
    if type(value) in (int, float):
        seconds = float(value)
        seconds = seconds / 1000 if seconds >= _MILLISECONDS_FROM else seconds
        return seconds if math.isfinite(seconds) else None
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00").replace("z", "+00:00")
    # Python 3.10 reads 3 or 6 fraction digits only.
    text = _FRACTION.sub(lambda m: "." + (m.group(1) + "000000")[:6], text, count=1)
    try:
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            return None  # whose clock it is cannot be told
        return moment.astimezone(timezone.utc).timestamp()
    except (ValueError, OverflowError):  # OverflowError: a time at the calendar's edge (year 1, 9999)
        return None


def get_vouch(since: float | None, stretches: list, anchor_ends: list | None = None) -> dict:
    """What a restarted stream judges each line by (`is_time_off`): `since`, the stretches padded, and
    where each one's anchor line ends in the file (`find_anchor_ends`) when any was found."""
    vouch = {"since": since,
             "stretches": [[float(s[0]) - OFF_PAD_SECONDS, None if s[1] is None else float(s[1])] for s in stretches]}
    if anchor_ends and any(type(end) is int for end in anchor_ends):
        vouch["anchor_ends"] = list(anchor_ends)
    return vouch


def is_time_off(moment: float, vouch: dict, offset: int | None = None) -> bool:
    """Was a line stamped `moment`, starting at byte `offset`, maybe written while off: before `since`, or
    inside a stretch? Without an anchor end (or an `offset`), a stretch holds its padded times. With
    one, a line after the anchor is held until `on_at`; a line up to it only by the stretch's own times,
    unpadded (its position says it came before the gap; a time inside the stretch says otherwise)."""
    since = vouch.get("since")
    if since is not None and moment < since:
        return True
    for stretch, end in _get_anchor_ends(vouch, offset):
        is_before_on = stretch[1] is None or moment < stretch[1]
        if end is None:
            starts = stretch[0]
        elif offset >= end:
            starts = -math.inf
        else:
            starts = stretch[0] + OFF_PAD_SECONDS  # its `off_at`
        if is_before_on and starts <= moment:
            return True
    return False


def _get_anchor_ends(vouch: dict, offset: int | None) -> list[tuple[list, int | None]]:
    """`(stretch, anchor end or None)` of each of the vouch's stretches; None too without an `offset`."""
    ends = vouch.get("anchor_ends") if offset is not None and isinstance(vouch.get("anchor_ends"), list) else []
    return [(stretch, ends[index] if index < len(ends) and type(ends[index]) is int else None)
            for index, stretch in enumerate(vouch.get("stretches") or ())]


def _is_same_anchor(anchor: dict, other: dict | None) -> bool:
    """One line's anchor, whichever tap saved it (one before 0.10.104 kept no canonical digest)."""
    drop = lambda a: {k: v for k, v in (a or {}).items() if k != CANONICAL_KEY}  # noqa: E731
    return other is not None and drop(anchor) == drop(other)


def find_anchor_ends(path: Path, anchors: list, size: int | None = None) -> list:
    """Where each anchor line (`load_anchor`) ends in `path`'s first `size` bytes when it is there exactly
    once; None when it is not, or twice or more (which one is not known: the time rule). A line Codex
    rewrote (`codex migrate-rollouts`) is the same line by its canonical digest, or its bytes without what
    the migration inserted (`line_identity`, alerts 12-07 T12)."""
    by_bytes: dict[tuple[int, str], list[int]] = {}
    by_canonical: dict[str, list[int]] = {}
    for index, anchor in enumerate(anchors):
        if _is_anchor(anchor):
            by_bytes.setdefault((anchor["length"], anchor["sha256"]), []).append(index)
            if isinstance(anchor.get(CANONICAL_KEY), str):
                by_canonical.setdefault(anchor[CANONICAL_KEY], []).append(index)
    ends: list = [None] * len(anchors)
    if not by_bytes:
        return ends
    lengths = {length for length, _sha in by_bytes}
    # A migration grows a line by a few bytes (`ordinal`, a `null` or two): only lines near an anchor's length
    # are parsed for their canonical digest.
    shortest, longest = min(lengths) - MIGRATION_SLACK_BYTES, max(lengths) + MIGRATION_SLACK_BYTES
    counts = [0] * len(anchors)
    with open_transcript(path) as handle:  # a pinned one: never a link or FIFO (`pinned`)
        for offset, line, length in _read_lines(handle):
            if size is not None and offset + length > size:
                break
            if len(line) != length or not shortest <= length <= longest:
                continue
            found: set[int] = set()
            if length in lengths:
                found.update(by_bytes.get((length, hashlib.sha256(line).hexdigest()), ()))
            unmigrated = get_unmigrated_bytes(line)
            if unmigrated != line and len(unmigrated) in lengths:
                found.update(by_bytes.get((len(unmigrated), hashlib.sha256(unmigrated).hexdigest()), ()))
            if by_canonical and line.startswith(b"{"):
                found.update(by_canonical.get(get_canonical_digest(line) or "", ()))
            for index in found:  # one line counts once per anchor, however it matched
                counts[index] += 1
                ends[index] = offset + length
    return [end if counts[index] == 1 else None for index, end in enumerate(ends)]


class LineJudge:
    """A file's lines in order, each judged off or not by `find_off_ranges`' rule. `memory`: what an earlier
    judge of the same file knew where this one goes on (`get_memory`); None: a line naming no time is off
    until one names one."""

    def __init__(self, vouch: dict, memory: dict | None = None):
        self._vouch = vouch
        self._is_bounded = vouch.get("since") is not None or bool(vouch.get("stretches"))
        memory = memory if isinstance(memory, dict) else {}
        latest = memory.get("latest")
        self._latest: float | None = float(latest) if type(latest) in (int, float) else None
        self._is_timed_off = memory.get("off") is True  # the last timed line's verdict

    def is_off(self, line: bytes, offset: int | None = None) -> bool:
        moment = get_line_time(line)
        if moment is not None:
            self._latest = moment if self._latest is None else max(self._latest, moment)
            self._is_timed_off = (is_time_off(moment, self._vouch, offset)
                                  or is_time_off(self._latest, self._vouch, offset))
            return self._is_timed_off
        if self._latest is None:
            return self._is_bounded
        # Anchored or not: no time says where it falls, so its position lifts nothing.
        return self._is_timed_off or is_time_off(self._latest, self._vouch, offset) or any(
            s[1] is None or s[1] > self._latest for s in self._vouch.get("stretches") or ())

    def get_memory(self) -> dict:
        return {"latest": self._latest, "off": self._is_timed_off}


def find_off_ranges(
    path: Path, stretches: list, since: float | None, anchor_ends: list | None = None, size: int | None = None,
) -> list[list]:
    """The byte ranges `[from, to)` of `path`'s lines Probe cannot vouch were written while on. A timed line
    is off when its time, or the latest time any line before it named (clocks step, lines are copied in),
    is before `since` or inside a stretch (`is_time_off`). An untimed line is off when no line before it
    named a time, the timed line before it is off (copied in with it, wherever the latest time is), or a
    stretch reaches past the latest one (it may have been written in it), anchored or not. A stretch with
    an anchor end (`find_anchor_ends`) holds a timed line up to it only by its unpadded times, and every
    line after it until `on_at`. Only the lines in the first `size` bytes (those a restart hashed)."""
    judge = LineJudge(get_vouch(since, stretches, anchor_ends))
    ranges: list[list] = []
    with open_transcript(path) as handle:  # a pinned one: never a link or FIFO (`pinned`)
        for offset, line, length in _read_lines(handle):
            if size is not None and offset + length > size:
                break
            if judge.is_off(line, offset):
                end = offset + length
                if ranges and ranges[-1][1] == offset:
                    ranges[-1][1] = end
                else:
                    ranges.append([offset, end])
    return ranges


def is_begun_before(path: Path, since: float, size: int) -> bool:
    """Does a line in `path`'s first `size` bytes name a time before `since` (the chat began before Probe
    timed it here)? A line naming no time never decides: it is off only after such a line."""
    with open_transcript(path) as handle:
        for offset, line, _length in _read_lines(handle):
            if offset >= size:
                return False
            moment = get_line_time(line)
            if moment is not None and moment < since:
                return True
    return False


def get_earliest_time(path: Path) -> float | None:
    """The earliest time a line of `path` names (lines copied in or a clock stepping back can come later), or
    None: none names one yet."""
    earliest = None
    with open_transcript(path) as handle:
        for _offset, line, _length in _read_lines(handle):
            moment = get_line_time(line)
            if moment is not None and (earliest is None or moment < earliest):
                earliest = moment
    return earliest


def _read_lines(handle):
    """`(offset, line, length)` of each line, its newline included; the last may lack one. A line longer
    than MAX_LINE_BYTES yields only its head (read past, never held)."""
    offset = 0
    while True:
        line = handle.readline(MAX_LINE_BYTES)
        if not line:
            return
        length = len(line)
        if length == MAX_LINE_BYTES and not line.endswith(b"\n"):
            while True:
                rest = handle.readline(MAX_LINE_BYTES)
                length += len(rest)
                if not rest or rest.endswith(b"\n"):
                    break
        yield offset, line, length
        offset += length

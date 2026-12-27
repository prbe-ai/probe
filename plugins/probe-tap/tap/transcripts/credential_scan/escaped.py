"""text inside a JSON string (`{"cmd": "API_KEY=\\"...\\""}`), at any depth: its escapes undone one level at a time and
read again near a secret's name, what is found mapped back to the text as sent."""

from __future__ import annotations

import bisect
import functools
import itertools
import json
import re
from collections.abc import Callable, Iterable, Iterator

#: What JSON writes for a character inside a string. A string in a string escapes the backslash too, so each level
#: doubles them: `"`, `\"`, `\\\"`.
_JSON_ESCAPE = re.compile(r"\\(?:[\"'\\/bfnrt]|u[0-9a-fA-F]{4})")
#: The rest of a string, up to the quote that closes it.
_TO_QUOTE = re.compile(r"[^\"\\]*(?:\\.[^\"\\]*)*", re.DOTALL)
_AFTER_STRING = re.compile(r"\s*(?:[,:}\]]|\Z)")
_CONTROL = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
#: Rule keywords that find no value an escape can hide: one with these is read as written (an address), or has a
#: secret's name beside them, which is a keyword too (`getenv("API_KEY", ...)`).
_IDLE_KEYWORDS = frozenset({
    "://", "-----begin", ".get(", "getenv", "setdefault", "environ.get", "process.env", "add_argument", "option(",
    "- name", "env ", "env\t", "machine", "default login",
})  # fmt: skip
#: How far before a word its shape can open: a netrc entry at `machine`, a settings block at `wandb:`.
_BEFORE_WORD = 128
_BEFORE_WORDS = {"password": 512, "key": 256}
#: Where an escape can keep the word's value from being read: this near, with no more plain quotes between them than
#: `NAME","value":"` has. Past those the escape is in another string (`"output_tokens":9,...,"text":"a\\nb"`).
_ESCAPE_BEFORE, _ESCAPE_AFTER = 128, 640
_QUOTES_BEFORE, _QUOTES_AFTER = 1, 4
#: No keyword is longer.
_WORD_CHARS = 64
#: The most read as one level (every escape in it is held, ~200 bytes each), and what the next one reads again.
_LEVEL_CHARS, _LEVEL_OVERLAP = 262_144, 34_816
#: A quote this deep has 65,535 backslashes. A bound, because `\\u005cu005cu005c...` is one level per 5 characters.
_MAX_LEVELS = 16
#: Marks from five levels down: not counted in how far a word reaches, or they would use all of it.
_LONG_RUN = re.compile(r"\\{16,}")
#: A spelling longer than this, and than four times the longest secret, is not spelled a level deeper: of 8,192
#: backslashes the last is 512 MB.
_LONGEST_SPELLING = 1_000_000
#: A string opens a line for the shapes that must start one.
_LINE_IN_STRING = re.compile(
    r"\"(?=[ \t]*(?:-[ \t]?name[ \t]*:|ENV[ \t]|password[ \t]+[\"']|_auth[ \t]*=|//\S{1,253}:_auth))"
)

#: Where it starts and ends, and whether each end cuts a word.
Stretch = tuple[int, int, bool, bool]
#: What one level holds, at its places in `Level.text`.
ReadLevel = Callable[["Level"], "Iterable[Finding]"]


class Level:
    """Stretches of a text with one level of escapes undone, a line each, and where every character of them was."""

    def __init__(self, source: str, stretches: list[Stretch], outer: Level | None = None) -> None:
        self._source, self._outer = source, outer
        self._starts: list[int] = []
        self._stretches: list[tuple[int, bool, bool, Callable[[int], tuple[int, int]]]] = []
        views: list[str] = []
        length = 0
        for lo, hi, is_lo_cut, is_hi_cut in stretches:
            escapes = list(_JSON_ESCAPE.finditer(source, lo, hi))
            view, original = _decoded_view(source, escapes, lo, hi, _decode_json_escape)
            self._starts.append(length)
            self._stretches.append((length + len(view), is_lo_cut, is_hi_cut, original))
            views.append(view)
            length += len(view) + 1
        self.text = _LINE_IN_STRING.sub("\n", "\n".join(views))

    @functools.cached_property
    def index(self) -> _KeywordIndex:
        return _KeywordIndex(self.text)

    def locate(self, start: int, end: int) -> tuple[int, int] | None:
        """Where `text[start:end]` was; None for what no text held: it runs into the next stretch, or against an edge
        that cut a word."""
        at = bisect.bisect_right(self._starts, start) - 1
        first = self._starts[at]
        last, is_lo_cut, is_hi_cut, original = self._stretches[at]
        if end > last or (is_lo_cut and start == first) or (is_hi_cut and end == last):
            return None
        return original(start - first)[0], original(end - 1 - first)[1]

    def is_plain(self, at: int) -> bool:
        """Whether `text[at]` was written as itself in the outermost text, with no escape of any level."""
        place = self.locate(at, at + 1)
        return place is not None and self._source[place[0]] != "\\" and (
            self._outer is None or self._outer.is_plain(place[0]))

    def has_escape(self, start: int, end: int) -> bool:
        """Whether an escape was in `text[start:end]` or right beside it."""
        at = bisect.bisect_right(self._starts, start) - 1
        first = self._starts[at]
        last, _, _, original = self._stretches[at]
        start, end = max(first, start - 1), min(last, end + 1)
        return original(end - 1 - first)[1] - original(start - first)[0] > end - start


@functools.cache
def _get_rule_words() -> dict[str, tuple[int, bool]]:
    """The rules' keywords, each without one that holds another: how far past one its rules read, and whether it is only
    looked for inside a long run of token characters. In a string `auth":` is written `auth\\":`."""
    tails: dict[str, int] = {}
    outside_runs: set[str] = set()
    for pattern, (words, tail) in _quick_reach().items():
        for word in words:
            if word not in _IDLE_KEYWORDS:
                bare = word.rstrip("\"':")
                tails[bare] = max(tail, tails.get(bare, 0))
                if not _is_run_gated(pattern):
                    outside_runs.add(bare)
    return {
        word: (max(tails[other] for other in tails if word in other), not any(word in other for other in outside_runs))
        for word in tails if not any(other != word and other in word for other in tails)
    }


def find_escaped(
    text: str, read_level: ReadLevel, index: _KeywordIndex | _EscapePlaces | None = None, more_words: dict[str, int] | None = None,
    *, levels: int = _MAX_LEVELS, outer: Level | None = None, is_hidden: Callable[[str], bool] | None = None,
    reader: str = "",
) -> Iterator[Finding]:
    """What ``read_level`` finds in the strings inside ``text``, at its places in ``text``. ``index``: that of ``text``,
    when the caller has one. ``more_words``: what ``read_level`` looks for besides the rules' keywords, and how far past
    each. ``is_hidden``: whether a find is no secret but what hid one. ``reader``: a name for these three, under which
    `remember_windows` keeps the stretches they find nothing in."""
    if not levels or "\\" not in text or _JSON_ESCAPE.search(text) is None:
        return
    index = index or _find_escape_places(text) or _KeywordIndex(text)
    more_words = more_words or {}
    words = [(word, tail) for word, (tail, is_in_run) in _get_rule_words().items()
             if word not in more_words and (not is_in_run or index.has_run_with(word))]
    reach = _Reach(text)
    near: list[tuple[int, int]] = []
    for word, tail in [*words, *more_words.items()]:
        before, first = _BEFORE_WORDS.get(word, _BEFORE_WORD), len(near)
        for at in index.find_keyword(word):
            if _has_escape_near(text, at):
                lo, hi = max(0, reach.move(at, -before)), min(len(text), reach.move(at, tail))
                if len(near) > first and lo <= near[-1][1]:
                    near[-1] = (near[-1][0], hi)  # one word's places are in order: merged as they come
                else:
                    near.append((lo, hi))
    clean_windows = _get_open_windows() if reader else None
    for batch in _split_levels(_merge(near)):
        stretches = [_fit_stretch(text, lo, hi) for lo, hi in batch]
        digest = clean_windows and _make_digest(text, stretches, reader)
        if clean_windows is not None and clean_windows.is_known(digest):
            continue
        is_clean = True
        level = Level(text, stretches, outer)
        inner = find_escaped(level.text, read_level, level.index, more_words, levels=levels - 1, outer=level)
        for finding in itertools.chain(read_level(level), inner):
            place = level.locate(finding.start, finding.end)
            if place is None:
                continue
            start, end = place[0], _find_string_end(text, *place)
            if is_hidden is None or not is_hidden(text[start:end]):
                is_clean = False
                yield Finding(finding.rule, start, end)
        if clean_windows is not None and is_clean:
            clean_windows.add(digest)


def _find_string_end(text: str, start: int, end: int) -> int:
    """``end``, or the quote before it that closes the string ``start`` is in: with its escapes undone, `"a\\\\", "n"`
    reads `"a\\", "n"`, one long value."""
    rest = _TO_QUOTE.match(text, start, end)
    if rest is None or not start < rest.end() < end or text[rest.end()] != "\"":  # one that starts at it holds its name
        return end
    if text[start - 1:start] == "'" and _AFTER_STRING.match(text, rest.end() + 1) is None:
        return end  # a shell's string (`'a"b'`): a quote in it closes nothing
    return rest.end()


class _EscapePlaces:
    """The keywords beside the few escapes of a long text, at their places in it: a `_KeywordIndex` of the whole of a
    binary file took longer than the rest of its scan."""

    def __init__(self, text: str, stretches: list[tuple[int, int]]) -> None:
        self._index = _KeywordIndex("\n".join(text[lo:hi] for lo, hi in stretches))
        self._starts = [0, *itertools.accumulate(hi - lo + 1 for lo, hi in stretches)]
        self._moved = [lo - start for (lo, _), start in zip(stretches, self._starts, strict=False)]

    def find_keyword(self, keyword: str) -> list[int]:
        return [at + self._moved[bisect.bisect_right(self._starts, at) - 1] for at in self._index.find_keyword(keyword)]

    def has_run_with(self, keyword: str) -> bool:
        """As far as this knows: a stretch can cut the run."""
        return True


def _find_escape_places(text: str) -> _EscapePlaces | None:
    """None for a text that is short, or that has escapes all over: one index of it all is quicker."""
    if len(text) < _LEVEL_CHARS:
        return None
    spread = _ESCAPE_AFTER + _ESCAPE_BEFORE + _WORD_CHARS
    stretches: list[tuple[int, int]] = []
    for count, escape in enumerate(_JSON_ESCAPE.finditer(text), 1):
        at = escape.start()
        if count % 256 == 0 and count * spread * 2 > at:
            return None
        lo, hi = max(0, at - _ESCAPE_AFTER), min(len(text), at + _ESCAPE_BEFORE + _WORD_CHARS)
        if stretches and lo <= stretches[-1][1]:
            stretches[-1] = (stretches[-1][0], hi)
        else:
            stretches.append((lo, hi))
    return _EscapePlaces(text, stretches)


class _Reach:
    """Distances in a text that leave its long runs of backslashes out."""

    def __init__(self, text: str) -> None:
        runs = [run.span() for run in _LONG_RUN.finditer(text)] if "\\" * 16 in text else []
        self._starts = [start for start, _ in runs]
        self._left_out = [0, *itertools.accumulate(end - start for start, end in runs)]
        #: Each run's start with the runs before it left out.
        self._places = [start - left_out for start, left_out in zip(self._starts, self._left_out, strict=False)]

    def move(self, at: int, distance: int) -> int:
        """The place ``distance`` past ``at``, a place in no run. A run it ends at is read whole."""
        if not self._starts:
            return at + distance
        place = at - self._left_out[bisect.bisect_right(self._starts, at)] + distance
        find = bisect.bisect_left if distance < 0 else bisect.bisect_right
        return place + self._left_out[find(self._places, place)]


def _split_levels(stretches: list[tuple[int, int]]) -> Iterator[list[tuple[int, int]]]:
    """``stretches`` in order, as many at once as one level reads."""
    batch: list[tuple[int, int]] = []
    size = 0
    for lo, hi in stretches:
        while lo < hi:
            end = min(hi, lo + _LEVEL_CHARS)
            if batch and size + end - lo > _LEVEL_CHARS:
                yield batch
                batch, size = [], 0
            batch.append((lo, end))
            size += end - lo
            lo = end if end == hi else end - _LEVEL_OVERLAP
    if batch:
        yield batch


def _fit_stretch(text: str, lo: int, hi: int) -> Stretch:
    lo, hi, is_lo_cut, is_hi_cut = _snap(text, lo, hi)
    lo -= _count_backslashes(text, lo) % 2 ** _MAX_LEVELS  # half a run reads as another level
    return lo, hi, is_lo_cut, is_hi_cut


def _make_digest(text: str, stretches: list[Stretch], reader: str) -> bytes:
    """All that a `Level` of these stretches, the levels in it and what ``reader`` finds there depend on. Past a stretch
    that is what `_find_string_end` reads: whether a string could have ended at it."""
    shape = ",".join(f"{hi - lo}:{is_lo_cut:d}{is_hi_cut:d}{_AFTER_STRING.match(text, hi) is not None:d}"
                     for lo, hi, is_lo_cut, is_hi_cut in stretches)
    return CleanWindows.make_digest("".join(text[lo:hi] for lo, hi, *_ in stretches), f"{reader} {shape}")


def _has_escape_near(text: str, at: int) -> bool:
    """Whether an escape is in or next to the pair of the word at ``at``."""
    after = text.find("\\", at, at + _ESCAPE_AFTER)
    if after >= 0 and text.count('"', at, after) <= _QUOTES_AFTER:
        return True
    before = text.rfind("\\", max(0, at - _ESCAPE_BEFORE), at)
    return before >= 0 and text.count('"', before + 2, at) <= _QUOTES_BEFORE


def _decode_json_escape(escape: str) -> str:
    return chr(int(escape[2:], 16)) if escape[1] == "u" else _CONTROL.get(escape[1], escape[1])


def list_spellings(secrets: Iterable[str]) -> list[str]:
    """Known ``secrets`` and how each is written in a JSON string (`a"b` is `a\\"b`), in a string in that one, and so
    on, longest first: what to replace in a text to hide them. Most hold nothing to escape and have one spelling."""
    found = level = set(secrets)
    longest = max([_LONGEST_SPELLING, *(4 * len(secret) for secret in found)])
    for _ in range(_MAX_LEVELS):
        level = {json.dumps(secret, ensure_ascii=is_ascii)[1:-1] for secret in level for is_ascii in (True, False)
                 if len(secret) <= longest}
        found = found | level
    return sorted(found, key=len, reverse=True)


def fit_to_escapes(text: str, start: int, end: int) -> tuple[int, int] | None:
    """``text[start:end]`` without half an escape at either end, so what is left around it still parses; None when it
    held nothing else (`PASSWORD=\\"...`: as written the value is the backslash)."""
    if text[end:end + 1] in ("\"", "'", "\\", "") and text[end - 1] == "\\":
        size = _count_backslashes(text, end)
        if size % 2 or text[end:end + 1] in ("\\", ""):  # a window can end inside the run
            end = max(start, end - size)
            end = start + len(text[start:end].rstrip())
    if start and text[start - 1] == "\\" and _count_backslashes(text, start) % 2:
        escape = _JSON_ESCAPE.match(text, start - 1)
        start = start if escape is None else escape.end()
    return (start, end) if start < end else None


def _count_backslashes(text: str, end: int) -> int:
    """How many stand right before ``end``."""
    start = end
    while start and text[start - 1] == "\\":
        start -= 1
    return end - start


from .credential_scan import Finding  # noqa: E402 -- pieces need each other; the front door loads this one first
from .decoding import _decoded_view, _snap  # noqa: E402 -- pieces need each other; the front door loads this one first
from .quick import _is_run_gated, _KeywordIndex, _merge, _quick_reach  # noqa: E402 -- pieces need each other; the front door loads this one first
from .windows import CleanWindows, _get_open_windows  # noqa: E402 -- pieces need each other; the front door loads this one first

"""where a pattern's matches can start: the positions a keyword index tries it at instead of every character."""

from __future__ import annotations

import functools
import itertools
import os
import re
import string
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

try:  # Python 3.11+ names
    from re import _constants as _sre_constants  # type: ignore[attr-defined]
    from re import _parser as _sre_parse  # type: ignore[attr-defined]
except ImportError:  # Python 3.10: only the top-level modules exist
    import sre_constants as _sre_constants  # type: ignore[no-redef]
    import sre_parse as _sre_parse  # type: ignore[no-redef]

# A pattern with no literal first character makes the regex engine try a match at every character:
# `_ANCHORED` costs ~120 ns a character that way. Its matches start only where its anchor words do,
# so a keyword index (`quick._KeywordIndex`) finds those words with `str.find` and tries the pattern
# there alone (`windows._matches`). Same matches: a superset of every possible start is tried.

#: Farthest a lead may sit from the match start, most spellings one lead may have, and most
#: characters one `[...]` in it may stand for (`gh[pousr]_` is 5 spellings).
_MAX_LEAD_OFFSET = 64
_MAX_SPELLINGS = 16
_MAX_CLASS_CHARS = 8
#: Characters other than ASCII letters that a case-insensitive ASCII letter matches (dotted I,
#: dotless i, long s, Kelvin sign).
#: Lowering a text with one of these would hide a match from `str.find`, so such a text gets no
#: starts. Pinned against every code point by test_starts.py.
FOLDS_TO_ASCII = "\u0130\u0131\u017f\u212a"

_ZERO_WIDTH = frozenset({_sre_constants.AT, _sre_constants.ASSERT, _sre_constants.ASSERT_NOT})
_REPEATS = frozenset({_sre_constants.MAX_REPEAT, _sre_constants.MIN_REPEAT})


@dataclass(frozen=True)
class Lead:
    """Every match holds one of ``spellings`` between ``nearest`` and ``farthest`` characters
    after its start. A caseless lead's spellings are lower case."""

    spellings: tuple[str, ...]
    is_caseless: bool
    nearest: int
    farthest: int


@functools.cache
def get_leads(pattern: re.Pattern[str]) -> tuple[Lead, ...] | None:
    """The leads of a pattern's matches, read from its parse tree; None when they cannot be bounded
    (no literal within `_MAX_LEAD_OFFSET` characters on every path, or a match may be empty)."""
    parsed = _sre_parse.parse(pattern.pattern, pattern.flags)
    if parsed.getwidth()[0] == 0:
        return None  # `finditer` steps past an empty match; the start loop does not
    leads = _walk(list(parsed.data), parsed.state.flags, parsed.state)
    return tuple(leads) if leads else None


def _walk(items: list, flags: int, state: object) -> list[Lead] | None:
    """The leads of a sequence: the first literal run every path through it passes, with the
    widths of what comes before it. None when no such run is found."""
    nearest = farthest = 0
    for index, (op, av) in enumerate(items):
        if op in _ZERO_WIDTH:
            continue
        run = _get_run_spellings(items[index:], flags)
        if run is not None:
            return [Lead(run[0], run[1], nearest, farthest)]
        inner: list[list[Lead] | None] = []
        if op is _sre_constants.SUBPATTERN:
            _group, add_flags, del_flags, sub = av
            inner = [_walk(list(sub.data), (flags | add_flags) & ~del_flags, state)]
        elif op is _sre_constants.BRANCH:
            inner = [_walk(list(alternative.data), flags, state) for alternative in av[1]]
        if inner and all(leads is not None for leads in inner):
            return [
                Lead(lead.spellings, lead.is_caseless, nearest + lead.nearest, farthest + lead.farthest)
                for leads in inner for lead in leads  # type: ignore[union-attr]
            ]
        low, high = _sre_parse.SubPattern(state, [(op, av)]).getwidth()
        nearest, farthest = nearest + low, farthest + high
        if farthest > _MAX_LEAD_OFFSET:
            return None
    return None


def _get_run_spellings(items: list, flags: int) -> tuple[tuple[str, ...], bool] | None:
    """Every spelling of the literal run at the head of ``items`` (`api[_ -]?key` is 4) and
    whether it is caseless; None when ``items`` does not open with a character it must match."""
    spellings = [""]
    is_caseless = False
    for op, av in items:
        chars = _get_chars(op, av) if op is not _sre_constants.BRANCH else _get_branch_spellings(av)
        is_optional = False
        if chars is None and op in _REPEATS and av[0] == 0 and av[1] == 1 and len(av[2].data) == 1:
            chars = _get_chars(*av[2].data[0])
            is_optional = True
        if chars is None or (is_optional and spellings == [""]):
            break
        if not all(char.isascii() or char.lower() == char == char.upper() for char in chars):
            break  # lowering keeps a needle's offsets and spelling only for ASCII or caseless ones
        cased = flags & _sre_constants.SRE_FLAG_IGNORECASE and any(c.lower() != c.upper() for c in chars)
        grown = [spelling + char for spelling in spellings for char in chars]
        if is_optional:
            grown += spellings
        if len(grown) > _MAX_SPELLINGS:
            break
        spellings = grown
        is_caseless = is_caseless or bool(cased)
    if "" in spellings:
        return None
    if is_caseless:
        spellings = [spelling.lower() for spelling in spellings]
    return tuple(dict.fromkeys(spellings)), is_caseless


def _get_branch_spellings(av: tuple) -> list[str] | None:
    """The strings a branch of plain literals matches (the parser turns `password|passwd` into
    `passw(?:ord|d)`), or None."""
    options: list[str] = []
    for alternative in av[1]:
        if not alternative.data or any(op is not _sre_constants.LITERAL for op, _ in alternative.data):
            return None
        options.append("".join(chr(code) for _, code in alternative.data))
    return options if len(options) <= _MAX_SPELLINGS else None


def _get_chars(op: object, av: object) -> list[str] | None:
    """The characters one LITERAL or small `[...]` matches, or None."""
    if op is _sre_constants.LITERAL:
        return [chr(av)]  # type: ignore[arg-type]
    if op is not _sre_constants.IN:
        return None
    chars: list[str] = []
    for item_op, item_av in av:  # type: ignore[attr-defined]
        if item_op is _sre_constants.LITERAL:
            chars.append(chr(item_av))
        elif item_op is _sre_constants.RANGE and item_av[1] - item_av[0] < _MAX_CLASS_CHARS:
            chars.extend(chr(code) for code in range(item_av[0], item_av[1] + 1))
        else:
            return None  # a negation, a category or a wide range
    return chars if 0 < len(chars) <= _MAX_CLASS_CHARS else None


# The key-name passes read every word of a text for the few that count: a name needs a separator after it, an address a
# `://`, a secret's name one of a few words. These find that mark first and try the pattern once, from the only place a
# match with it can start. The same matches, at a tenth of the time, and never a list of a whole text's places.

#: Characters of a name (`redaction._KEY`) and of an address's scheme: no match of theirs starts after one.
_NAME_CHARS = string.ascii_letters + string.digits + "_.-"
_SCHEME_CHARS = string.ascii_letters + string.digits + "+.-"
#: The first of a run is the only one with a name before it.
_SEPARATORS = re.compile(r"[:=]+")
#: Characters of a key that may hold Markdown escapes, with its quotes (`redaction._ESCAPED_KEY`): it crosses no other.
_KEY_RUN = re.compile(r"[A-Za-z0-9_.\\'\"-]*")
_KEY_RUN_CHARS = _NAME_CHARS + "\\'\""
#: As much of a text as is lowered at once: a copy of one with an emoji takes 4 bytes a character, and lowering it 12.
_BLOCK_CHARS = 1_048_576
#: Below this length the regex engine is as quick.
_SHORT_CHARS = 2_048


def _find_run_start(text: str, end: int, chars: str, floor: int = 0) -> int:
    """Where the run of ``chars`` that ends at ``end`` starts, ``floor`` at the earliest."""
    reach = 64
    while True:
        lo = max(floor, end - reach)
        start = lo + len(text[lo:end].rstrip(chars))
        if start > lo or lo == floor:
            return start
        reach *= 8


def search_name(pattern: re.Pattern[str], text: str, pos: int) -> re.Match[str] | None:
    """`pattern.search(text, pos)` for a name and its separator (`redaction._KEYED_NAME`)."""
    while (separators := _SEPARATORS.search(text, pos)) is not None:
        end = at = separators.start()
        while end > pos and text[end - 1].isspace():
            end -= 1
        is_quoted = end > pos and text[end - 1] in "\"'"
        start = _find_run_start(text, end - is_quoted, _NAME_CHARS, pos) - is_quoted
        if pos <= start < at and (name := pattern.match(text, start)) is not None:
            return name
        pos = separators.end()
    return None


def find_addresses(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """`pattern.finditer(text)` for an address with a scheme (`redaction._EMBEDDED_URL`)."""
    read_to = 0
    at = text.find("://")
    while at >= 0:
        match = pattern.match(text, _find_run_start(text, at, _SCHEME_CHARS, read_to))
        if match is not None:
            yield match
            read_to = match.end()
        at = text.find("://", max(at + 1, read_to))


def find_words(text: str, words: Iterable[str], *, is_caseless: bool = True) -> Iterator[int]:
    """Every place of one of ``words`` (lower case if caseless) in ``text``, in order."""
    words = tuple(words)
    overlap = max(map(len, words)) - 1
    for base in range(0, len(text), _BLOCK_CHARS):
        block = text[base:base + _BLOCK_CHARS + overlap]
        block = get_lowered(block) if is_caseless else block
        places: list[int] = []
        for word in words:
            at = block.find(word)
            while 0 <= at < _BLOCK_CHARS:
                places.append(base + at)
                at = block.find(word, at + 1)
        yield from sorted(places)


def find_names_with(words: Iterable[str], pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """`pattern.finditer(text)` for keys (`redaction._ESCAPED_KEY`), without those in a run of key characters that holds
    none of ``words``."""
    read_to = 0
    for at in find_words(text, words):
        if at >= read_to:
            start = _find_run_start(text, at, _KEY_RUN_CHARS, read_to)
            read_to = _KEY_RUN.match(text, at).end()  # type: ignore[union-attr]  # it matches empty too
            yield from pattern.finditer(text, start, read_to)


@functools.cache
def _get_openings(pattern: re.Pattern[str]) -> tuple[tuple[str, ...], bool] | None:
    """What every match of ``pattern`` opens on and whether its case is ignored, or None. `ghp_`, `gho_`, ... are one
    `gh`: each opening is a search of the whole text."""
    leads = get_leads(pattern)
    if leads is None or any(lead.farthest for lead in leads):
        return None
    is_caseless = any(lead.is_caseless for lead in leads)
    spellings = sorted({spelling.lower() if is_caseless else spelling for lead in leads for spelling in lead.spellings})
    groups = itertools.groupby(spellings, key=lambda spelling: spelling[:2])
    return tuple(os.path.commonprefix(list(group)) for _, group in groups), is_caseless


def find_led(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """`pattern.finditer(text)`, tried only where one of its openings is."""
    openings = _get_openings(pattern) if len(text) >= _SHORT_CHARS else None
    # Letters of `FOLDS_TO_ASCII` match an ASCII letter and do not lower to it.
    if openings is None or (openings[1] and any(char in text for char in FOLDS_TO_ASCII)):
        yield from pattern.finditer(text)
        return
    words, is_caseless = openings
    read_to = 0
    for at in find_words(text, words, is_caseless=is_caseless):
        if at >= read_to and (match := pattern.match(text, at)) is not None:
            yield match
            read_to = match.end()


def replace_matches(text: str, matches: Iterable[re.Match[str]], show: Callable[[re.Match[str]], str]) -> str:
    """``text`` with each of ``matches`` (in order, apart) as ``show`` has it: `pattern.sub(show, text)` for all of a
    pattern's."""
    out: list[str] = []
    cursor = 0
    for match in matches:
        out += text[cursor:match.start()], show(match)
        cursor = match.end()
    if not out:
        return text
    out.append(text[cursor:])
    return "".join(out)


#: `_BASE64`'s run characters: its lookbehind's class. Every match starts a maximal run of these
#: that is at least `BASE64_MIN_RUN` long (the lookbehind rules out every other position).
_BASE64_RUN_CHARS = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_-"
BASE64_MIN_RUN = 24
#: Shortest run `find_base64_runs` reports: an AWS key id (`AKIA` + 16) is 20 long.
MIN_RUN = 20
#: Byte -> `a` when it is a run character, else NUL; `str.find` on that finds runs at C speed.
_RUN_TABLE = bytes(0x61 if byte in _BASE64_RUN_CHARS else 0 for byte in range(256))


def find_base64_runs(text: str) -> list[tuple[int, int]]:
    """Every maximal run of `_BASE64_RUN_CHARS` at least `MIN_RUN` long, as `(start, end)`: those of
    `BASE64_MIN_RUN` and more are where `_BASE64` can match, and every match of a run-only pattern
    (`is_run_only`) lies in one. Latin-1 with `?` for anything wider keeps one byte per character,
    and `?` is not a run character."""
    flags = text.encode("latin-1", "replace").translate(_RUN_TABLE)
    needle = b"a" * MIN_RUN
    runs: list[tuple[int, int]] = []
    at = flags.find(needle)
    while at >= 0:
        end = flags.find(b"\0", at + MIN_RUN)
        if end < 0:
            runs.append((at, len(flags)))
            break
        runs.append((at, end))
        at = flags.find(needle, end)
    return runs


@functools.cache
def is_run_only(pattern: re.Pattern[str]) -> bool:
    """Whether every match is a stretch of `_BASE64_RUN_CHARS` at least `MIN_RUN` long, so lies inside
    one of `find_base64_runs`: case-sensitive, and every character it can consume is a run one."""
    parsed = _sre_parse.parse(pattern.pattern, pattern.flags)
    if parsed.state.flags & _sre_constants.SRE_FLAG_IGNORECASE or parsed.getwidth()[0] < MIN_RUN:
        return False
    return _is_run_chars_only(list(parsed.data))


def _is_run_chars_only(items: list) -> bool:
    for op, av in items:
        if op in _ZERO_WIDTH:
            continue  # reads around, consumes nothing
        if op is _sre_constants.LITERAL:
            if av >= 256 or av not in _BASE64_RUN_CHARS:
                return False
        elif op is _sre_constants.IN:
            for item_op, item_av in av:
                if item_op is _sre_constants.LITERAL:
                    codes = [item_av]
                elif item_op is _sre_constants.RANGE:
                    codes = list(range(item_av[0], item_av[1] + 1))
                else:
                    return False  # a negation or a category
                if any(code >= 256 or code not in _BASE64_RUN_CHARS for code in codes):
                    return False
        elif op is _sre_constants.SUBPATTERN:
            if av[1] or av[2] or not _is_run_chars_only(list(av[3].data)):
                return False  # a flag change could turn on case folding
        elif op is _sre_constants.BRANCH:
            if not all(_is_run_chars_only(list(alternative.data)) for alternative in av[1]):
                return False
        elif op in _REPEATS:
            if not _is_run_chars_only(list(av[2].data)):
                return False
        else:
            return False
    return True


from .quick import get_lowered  # noqa: E402 -- pieces need each other; the front door loads this one first

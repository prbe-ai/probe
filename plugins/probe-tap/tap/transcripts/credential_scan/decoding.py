"""one bounded decoding layer: escapes decoded around a hit, offsets mapped back to the original text."""

from __future__ import annotations

import base64
import binascii
import bisect
import codecs
import io
import re
from collections.abc import Callable, Iterable, Iterator


#: One alternative per zero-width character, not `[\u200b-\u200d\ufeff]`: with every alternative
#: opening on a literal, the regex engine skips straight to those characters instead of trying
#: each one (~4x faster on source text). The same matches.
_ENCODED_CHAR = re.compile(r"%[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}|\x1b\[[0-?]*[ -/]*[@-~]|\u200b|\u200c|\u200d|\ufeff")
#: What the notes editor writes for a typed character: `\_` for `_` (two backslashes inside JSON), `&amp;` for `&`. Only
#: characters a key or its name holds or sits beside. At most 4, so a run of backslashes is not read again from each one.
#: `\\\\{0,3}`, not `\\{1,4}`: as with `_ENCODED_CHAR`, each alternative opens on a literal.
_MARKDOWN_ESCAPE = re.compile(r"\\\\{0,3}[`*_~\[\]\-.+=/]|&(?:amp|lt|gt|quot);")
_ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}
_ANY_ESCAPE = re.compile(f"{_ENCODED_CHAR.pattern}|{_MARKDOWN_ESCAPE.pattern}")
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/_-]{24,16384}={0,2}(?![A-Za-z0-9+/=_-])")


#: How far a decoded credential can reach from an escape that hid part of it,
#: when an accelerator limits decoding to escapes' neighbourhoods. A credential
#: ENCODED as a whole (a URL-encoded PEM: `%2B`, `%2F`, `%0A` every line) is
#: covered end to end by the merged neighbourhoods; one isolated escape only has
#: to reach across a token, and the longest structured one short of a PEM or
#: JWT is ~250 characters. Accepted: a PEM or JWT longer than this whose ONLY
#: escape sits far from its ends is found by the plain path and not here.
#: Decoding the whole text instead re-indexes every nested view of a binary
#: file (random bytes carry an accidental `%xx` every ~30 KB): 5.6 s became
#: 95 s on a 32 MB checkpoint.
_ESCAPE_REACH = 2_048
#: How far a neighbourhood's edge moves to reach whitespace (`_snap`).
_SNAP = 256
_SPACE = re.compile(r"\s")
_LAST_SPACE = re.compile(r".*\s", re.DOTALL)


def _snap(text: str, lo: int, hi: int) -> tuple[int, int, bool, bool]:
    """`(lo, hi, lo_cut, hi_cut)`: a neighbourhood's edges moved out to the
    nearest whitespace, so `\\b` and lookbehinds at an edge see what they see
    in `text`. Cut in the middle of a word, `AKIA...` inside a longer run reads
    as a key on its own. `*_cut` says an edge found no whitespace in `_SNAP`
    characters and still splits the text."""
    if lo > 0:
        before = text[max(0, lo - _SNAP):lo]
        found = _LAST_SPACE.match(before)
        if found is not None:
            lo -= len(before) - found.end()
    if hi < len(text):
        found = _SPACE.search(text, hi, min(len(text), hi + _SNAP))
        if found is not None:
            hi = found.start()
    lo_cut = lo > 0 and not text[lo - 1].isspace()
    hi_cut = hi < len(text) and not text[hi].isspace()
    return lo, hi, lo_cut, hi_cut


def _encoded_findings(
    text: str, windows: Windows | None = None, accel: Accelerator | None = None, *,
    should_read_encoded: bool = True, should_read_markdown: bool = True,
) -> list[Finding]:
    """One bounded decoding layer; offsets always refer to original text.

    Only a positive credential rule on the decoded view permits replacement.
    Opaque blobs, source escapes and hashes alone are never findings.
    """
    found: list[Finding] = []
    encoded = list(_matches(_ENCODED_CHAR, text, windows)) if should_read_encoded else []
    if encoded:
        found.extend(_scan_view(text, encoded, windows, accel))
    if should_read_markdown and next(_matches(_MARKDOWN_ESCAPE, text, windows), None) is not None:
        # A second view, so that nothing the first one finds is lost.
        escapes = _matches(_ANY_ESCAPE if encoded else _MARKDOWN_ESCAPE, text, windows)
        found.extend(_scan_view(text, escapes, windows, accel))
    for match in _matches(_BASE64, text, windows) if should_read_encoded else ():
        value = match.group()
        if low_diversity(value):
            continue
        try:
            decoded = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True).decode('utf-8')
        except (ValueError, UnicodeDecodeError, binascii.Error):
            continue
        if scan(decoded, _decode=False):
            found.append(Finding('encoded-secret', match.start(), match.end()))
    return found


#: A secret's name from its secret word to its value (`secret = `), and the characters before that word (`client\_`).
_NEXT_SECRET = re.compile(
    r"(?i)(?:key|token|passw|pwd|secret|credential|cookie|authorization|sig)[\w\\.-]{0,64}[\"'\]]{0,2}\s{0,8}[:=]"
)
_NAME_START = re.compile(r"[\w\\.-]{0,64}\Z")
#: The end of a base64 key that has a secret word's letters (`Vb3Nc8sig2RwK5zP=`).
_PADDED_KEY = re.compile(r"(?=[^=]*[0-9])(?=[^=]*[A-Z])(?=[^=]*[a-z])[^\s:=\"']{16,}=")
_NAME_REACH = 96
_BEFORE_VALUE = re.compile(r"[\s\"'`]{0,8}")


def find_typed(text: str) -> list[Finding]:
    """The keys ``text`` shows only when read through its Markdown escapes, never over the next secret's name."""
    return extend_findings(text, [], _encoded_findings(text, lambda _pattern: None, should_read_encoded=False))


def extend_findings(text: str, found: list[Finding], decoded: list[Finding]) -> list[Finding]:
    """``found`` and what ``decoded`` reads through escapes. As written a rule stops at the first backslash, so a key
    is hidden to its decoded end; never over the name of the next secret, whose value would then stay."""
    out = list(found)
    plain = iter(found)
    finding = next(plain, None)
    for key in decoded:
        while finding is not None and finding.end <= key.start:
            finding = next(plain, None)
        # What `found` hides of it already is no part of a name to keep.
        start = key.start if finding is None or finding.start > key.start else min(finding.end, key.end)
        for index, (at, end) in enumerate(_split_at_names(text, start, key.end)):
            is_same_key = index == 0 and at == start  # one hidden stretch with what `found` hides of it
            out.append(Finding(key.rule, key.start if is_same_key else at, end))
    return _dedupe(out)


def _split_at_names(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """The stretches of ``text[start:end]`` that are no secret's name, with the marks around one left beside it."""
    limit = min(len(text), end + _NAME_REACH)
    for name in _NEXT_SECRET.finditer(text, start, limit):
        if name.start() >= end:
            break
        before = max(start, name.start() - 64)
        stop = before + _NAME_START.search(text[before:name.start()]).start()
        if _PADDED_KEY.fullmatch(text, stop, name.end()):
            continue
        stop = start + len(text[start:stop].rstrip(" \t\r\n&,;|#?/"))
        if stop > start:
            yield start, stop
        start = _BEFORE_VALUE.match(text, name.end()).end()
    if start < end:
        yield start, end


#: Most of a text decoded at once with windows, as every escape in it is held (~200 bytes each), and what the next
#: part reads again: the longest login token (`JWT_START`).
_REGION_CHARS = 262_144
_REGION_OVERLAP = 34_816


def _find_regions(
    text: str, matches: Iterable[re.Match[str]], windows: Windows | None
) -> Iterator[tuple[int, int, list[re.Match[str]]]]:
    """The parts of ``text`` to decode, each with the escapes in it."""
    if windows is None:
        yield 0, len(text), list(matches)
        return
    start = stop = 0
    inside: list[re.Match[str]] = []
    for match in matches:
        lo, hi = max(0, match.start() - _ESCAPE_REACH), min(len(text), match.end() + _ESCAPE_REACH)
        if inside and (lo > stop or match.end() - start > _REGION_CHARS):
            yield start, stop, inside
            if lo <= stop:
                lo = max(start + 1, match.start() - _REGION_OVERLAP)
            inside = [seen for seen in inside if seen.start() >= lo - _SNAP]
            start = lo
        elif not inside:
            start = lo
        inside.append(match)
        stop = hi
    if inside:
        yield start, stop, inside


def _scan_view(
    text: str, matches: Iterable[re.Match[str]], windows: Windows | None, accel: Accelerator | None
) -> Iterator[Finding]:
    """What `text` holds with its escapes `matches` decoded, at its offsets in `text`.

    Without windows the whole text is decoded and rescanned, as it always was.
    With them only the neighbourhood of each escape is (`_ESCAPE_REACH`): text
    far from every escape decodes to itself, and the plain pass already read it.
    """
    for lo, hi, inside in _find_regions(text, matches, windows):
        lo, hi, lo_cut, hi_cut = (lo, hi, False, False) if windows is None else _snap(text, lo, hi)
        decoded, original = _decoded_view(text, [match for match in inside if match.start() >= lo], lo, hi)
        # `%5C%22` is the `\\"` of a JSON string in an address.
        is_escaped = any(match[0] in ("%5C", "%5c") for match in inside)
        for finding in scan(
            decoded, _decode=False, should_read_markdown=False, should_read_escaped=is_escaped, _accel=accel
        ):
            if (lo_cut and finding.start == 0) or (hi_cut and finding.end == len(decoded)):
                continue  # read against a cut edge, not against the text
            yield Finding(finding.rule, original(finding.start)[0], original(finding.end - 1)[1])


def _decode_escape(value: str) -> str:
    """The character behind one `_ANY_ESCAPE`; none for ANSI formatting and zero-width separators."""
    if value.startswith('%'):
        return chr(int(value[1:], 16))
    if value.startswith(('\\u', '\\x')):
        return chr(int(value[2:], 16))
    return _ENTITIES.get(value, value[-1]) if value.startswith(('\\', '&')) else ''


def _decoded_view(
    text: str, matches: list[re.Match[str]], lo: int, hi: int, undo: Callable[[str], str] = _decode_escape
) -> tuple[str, Callable[[int], tuple[int, int]]]:
    """`text[lo:hi]` with each escape in `matches` decoded by `undo`, and a map from a
    decoded index back to the original characters behind it.

    Built from slices, one per run of plain text, so the cost follows the number
    of escapes rather than the length of the text.
    """
    parts: list[str] = []
    starts: list[int] = []  # decoded offset where each part begins
    sources: list[tuple[int, int | None]] = []  # (original start, original end | None=plain)
    cursor, length = lo, 0
    for match in matches:
        if match.start() > cursor:
            parts.append(text[cursor:match.start()])
            starts.append(length)
            sources.append((cursor, None))
            length += match.start() - cursor
        decoded = undo(match.group())
        if decoded:
            parts.append(decoded)
            starts.append(length)
            sources.append((match.start(), match.end()))
            length += 1
        cursor = match.end()
    if hi > cursor:
        parts.append(text[cursor:hi])
        starts.append(length)
        sources.append((cursor, None))

    def original(index: int) -> tuple[int, int]:
        part = bisect.bisect_right(starts, index) - 1
        start, end = sources[part]
        if end is None:
            position = start + index - starts[part]
            return position, position + 1
        return start, end

    return "".join(parts), original


def decode_escapes(text: str) -> str:
    """``text`` with its escapes decoded (`_ENCODED_CHAR`), twice: `\\u200b` decodes to a zero-width character,
    which is itself removed."""
    for _ in range(2):
        matches = list(_ENCODED_CHAR.finditer(text))
        if not matches:
            break
        text = _decoded_view(text, matches, 0, len(text))[0]
    return text


def decode_markdown(text: str) -> str:
    """``text`` as it was typed, without its Markdown escapes."""
    return _MARKDOWN_ESCAPE.sub(lambda match: _ENTITIES.get(match[0], match[0][-1]), text)


def read_markdown(text: str) -> tuple[str, Callable[[int], tuple[int, int]]] | None:
    """`decode_markdown`, and where each of its characters is in ``text``; None when there is nothing to decode."""
    matches = list(_MARKDOWN_ESCAPE.finditer(text))
    return _decoded_view(text, matches, 0, len(text)) if matches else None


_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_HEX_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")
#: At most this many escapes of a `%XX` run per match. Unbounded, `(?:...)+`
#: made the regex engine keep backtracking state for every escape of the run
#: (~140 bytes each: 182 MB for 4 MiB of `%41`). A longer run arrives as
#: consecutive matches, decoded as one (`decode_percent`).
_PERCENT_RUN_MAX = 4_096
_PERCENT_RUN = re.compile(rf"(?:%[0-9A-Fa-f]{{2}}){{1,{_PERCENT_RUN_MAX}}}")
_UTF8_REPLACE = codecs.getincrementaldecoder("utf-8")


def decode_percent(value: str) -> str:
    """`urllib.parse.unquote`, the same answer in one regex pass: `unquote` splits at every non-ASCII character, millions
    of pieces per megabyte on the `errors="replace"` view of binary data. A run longer than `_PERCENT_RUN_MAX` escapes
    spans several matches, read through one incremental decoder.
    """
    if "%" not in value:
        return value
    out = io.StringIO()
    decoder = None
    cursor = 0
    at = value.find("%")
    while at >= 0:  # `finditer` tries every character: 5 times as long
        match = _PERCENT_RUN.match(value, at)
        if match is None:
            at = value.find("%", at + 1)
            continue
        start, end = match.span()
        at = value.find("%", end)
        if start != cursor:
            if decoder is not None:
                out.write(decoder.decode(b"", final=True))
                decoder = None
            out.write(value[cursor:start])
        data = bytes.fromhex(match.group().replace("%", ""))
        if decoder is None and end - start < 3 * _PERCENT_RUN_MAX:
            out.write(data.decode("utf-8", "replace"))
        else:
            if decoder is None:
                decoder = _UTF8_REPLACE("replace")
            out.write(decoder.decode(data))
        cursor = end
    if decoder is not None:
        out.write(decoder.decode(b"", final=True))
    out.write(value[cursor:])
    return out.getvalue()


def decode_layer(value: str) -> str:
    """One layer of the escapes the key names are read through (`redaction._ENCODED_ESCAPE`): `%XX`, then `\\uXXXX`.

    `_UNICODE_ESCAPE.sub` with a function, written out as it goes: `sub` holds
    every replacement until the end, and a character past U+00FF is a new
    string each (~70 bytes: 20 MB for 1.8 MB of `\\u4e00`)."""
    value = decode_percent(value)
    if "\\u" not in value:
        return value
    out = io.StringIO()
    cursor = 0
    for match in _UNICODE_ESCAPE.finditer(value):
        out.write(value[cursor:match.start()])
        out.write(chr(int(match.group(1), 16)))
        cursor = match.end()
    out.write(value[cursor:])
    return out.getvalue()


def decode_all(text: str) -> str:
    """The text with `%XX`, `\\uXXXX` and `\\xNN` decoded, however nested, and without NULs (they split words)."""
    for _ in range(6):
        decoded = _HEX_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), decode_layer(text)).replace("\x00", "")
        if decoded == text:
            return text
        text = decoded
    raise ValueError("encoded content exceeds scrubber nesting limit")


#: A marker with what can be the rest of its key, or the next one's value, right after it.
_BEFORE_REST = re.compile(r"<redacted[:a-z0-9-]*>(?=[\\&;\"'\s])")
#: A rest is found by its first characters, among this many that start the same.
_REST_START, _REST_TRIES = 4, 64


def hide_rests(value: str, clean: str, spans: Iterable[tuple[int, int]]) -> str:
    """`clean`, the scrubbed `value`, without what a hidden key left after its marker: one of ``spans`` of `value`."""
    rests: dict[str, list[tuple[int, int]]] = {}
    for start, end in spans:
        rests.setdefault(value[start:start + _REST_START], []).append((start, end))
    out: list[str] = []
    cursor = 0
    for marker in _BEFORE_REST.finditer(clean):
        at = marker.end()
        for start, end in rests.get(clean[at:at + _REST_START], ())[:_REST_TRIES]:
            if at >= cursor and clean.startswith(value[start:end], at):
                out.append(clean[cursor:at])
                cursor = at + end - start
                break
    return "".join([*out, clean[cursor:]])


from .credential_scan import Accelerator, Finding, Windows, scan  # noqa: E402 -- pieces need each other; the front door loads this one first
from .values import low_diversity  # noqa: E402 -- pieces need each other; the front door loads this one first
from .windows import _dedupe, _matches  # noqa: E402 -- pieces need each other; the front door loads this one first

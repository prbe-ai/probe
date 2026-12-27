"""read a pattern only where the windows say, scan long texts in overlapping windows, keep the outermost spans."""

from __future__ import annotations
import bisect
import contextlib
import hashlib
import os
import re
import sys
import threading
from operator import itemgetter
from collections.abc import Iterable, Iterator, Sequence

#: Overlap between consecutive scan windows. Must exceed the longest span any
#: rule can match (the private-key block, at ~33K) plus the pair window, so a
#: credential straddling a seam is still seen whole in one window.
_WINDOW_OVERLAP = 34_000


def _matches(
    pattern: re.Pattern[str],
    text: str,
    windows: Windows | None = None,
    *,
    skip_markers: bool = False,
    skip_values: Sequence[tuple[int, int]] = (),
) -> Iterator[re.Match[str]]:
    """`pattern.finditer(text)`, read only where `windows` says to look.

    With no windows (and no markers to skip) this IS `finditer`. With windows,
    each stretch is searched separately. A match that reaches a stretch's end
    before the text's end may be a truncation (`endpos` reads as end-of-text to
    lookaheads and `\\b`), so its start is matched again against the whole
    text and that answer is the one kept. Under the `Windows` contract every
    real match is strictly inside a stretch and this never fires; the quick
    check's keyword windows are not that exact, and a long bearer token is
    exactly what it would otherwise cut. Like `finditer`, a stretch resumes
    after the previous match, never inside it.

    An accelerator that knows where a pattern can start (`_KeywordIndex.starts`)
    has it tried only there (`_StartSearch`): the same matches, without the
    regex engine trying every character.

    `skip_markers` drops any match that touches a redaction marker. Without it,
    scanning already-redacted text is not stable: the "secret" in
    `<redacted:anchored-secret>` anchors the next value, whose own marker then
    anchors the one after, one more value per pass. A skipped match resumes the
    search just past the marker, so a real key name that the skipped match's
    gap covered is still seen.

    `skip_values` drops any match whose value (its last group) starts in one of
    these stretches (sorted, apart) and resumes past it: a plain number under a
    `token` name (`_find_counts`).
    """
    spans = windows(pattern) if windows is not None else None
    if spans and sum(hi - lo for lo, hi in spans) * 2 >= len(text):
        # Stretches covering half the text are cheaper read as one: a search
        # per stretch costs more than the C loop they would skip.
        spans = None
    markers = (
        [(m.start(), m.end()) for m in _MARKER.finditer(text)]
        if skip_markers and "<redacted:" in text
        else []
    )
    get_starts = getattr(windows, "starts", None)
    starts = get_starts(pattern) if get_starts is not None else None
    search = pattern.search if starts is None else _StartSearch(pattern, starts).search
    end = len(text)
    if spans is None and not markers and not skip_values:
        if starts is None:
            yield from pattern.finditer(text)
            return
        pos = 0
        while (match := search(text, pos, end)) is not None:
            yield match  # `get_leads` refuses a pattern that can match empty: `end` always moves
            pos = match.end()
        return
    resume = 0
    for lo, hi in spans if spans is not None else [(0, end)]:
        pos = max(lo, resume)
        while pos <= hi:
            match = search(text, pos, hi)
            if match is None:
                break
            if hi < end and match.end() >= hi:
                start = match.start()
                match = pattern.match(text, start)
                if match is None:
                    pos = start + 1
                    continue
            at = bisect.bisect_right(markers, match.start(), key=itemgetter(1))  # the first that ends past its start
            crossed = markers[at][1] if at < len(markers) and markers[at][0] < match.end() else None
            if crossed is None and skip_values:
                value_start = match.start(match.lastgroup or 0)
                last = bisect.bisect_right(skip_values, value_start, key=itemgetter(0)) - 1
                if last >= 0 and value_start < skip_values[last][1]:
                    crossed = skip_values[last][1]
            if crossed is None:
                yield match
                pos = max(match.end(), match.start() + 1)
            else:
                pos = max(crossed, match.start() + 1)
            resume = pos


class _StartSearch:
    """`pattern.search`, trying only the offsets in ``starts`` (sorted; every offset the pattern
    can match at is in it). `search(text, pos, endpos)` tries each offset from `pos` to `endpos`
    with that `endpos`, and lookbehinds read before `pos` either way: the same first match."""

    def __init__(self, pattern: re.Pattern[str], starts: list[int]) -> None:
        self.match = pattern.match
        self.starts = starts

    def search(self, text: str, pos: int, endpos: int) -> re.Match[str] | None:
        starts, match = self.starts, self.match
        for index in range(bisect.bisect_left(starts, pos), len(starts)):
            at = starts[index]
            if at > endpos:
                return None
            found = match(text, at, endpos)
            if found is not None:
                return found
        return None


class CleanWindows:
    """A window's scan depends on its characters, `mode` and Python's character tables alone: one known here has no
    finding, whatever is around it.

    Digests, never text, and never of a window with a finding. The caller keeps them with ONE text's owner, not for the
    process (a hit would tell one tenant what another sent), and drops them when the scanner's source changes.
    """

    def __init__(self, known: Iterable[bytes] = ()) -> None:
        self._known = frozenset(known)
        self.used: set[bytes] = set()  # what this scrub read or skipped: the next one needs no other
        self.skipped = 0

    @staticmethod
    def make_digest(window: str, mode: str) -> bytes:
        return hashlib.sha256(f"{sys.version}\n{mode}\n{window}".encode("utf-8", "surrogatepass")).digest()

    def is_known(self, digest: bytes) -> bool:
        if digest not in self._known and digest not in self.used:  # one scrub reads several views of its text
            return False
        self.used.add(digest)
        self.skipped += 1
        return True

    def add(self, digest: bytes) -> None:
        self.used.add(digest)


#: The block open in this thread. Not a ContextVar: a task or thread started inside would take that along, past its end.
_open_block = threading.local()


@contextlib.contextmanager
def remember_windows(windows: CleanWindows) -> Iterator[CleanWindows]:
    """Every scrub and scan this thread runs inside the block skips the windows known to `windows` and adds the clean
    ones it reads. No `await` inside: another task's scan would do the same."""
    outer = getattr(_open_block, "owner", None)
    _open_block.owner = (os.getpid(), windows)
    try:
        yield windows
    finally:
        _open_block.owner = outer


def _get_open_windows() -> CleanWindows | None:
    process, windows = getattr(_open_block, "owner", None) or (None, None)
    return windows if process == os.getpid() else None  # a child forked inside the block is not in it


def _scan_windowed(text: str, *, _decode: bool = True, should_read_markdown: bool = True) -> list[Finding]:
    """`scan` over overlapping windows, with spans mapped back to absolute
    offsets. Linear in input length; one 64K window costs a few milliseconds.

    `_decode` and `should_read_markdown` pass through: a decoded view longer than one window used to be
    decoded AGAIN here, so a doubly-escaped credential was found or missed
    depending on whether its decoded neighbourhood crossed 64K characters.

    Inside `remember_windows` a window known to be clean is not scanned again."""
    findings: list[Finding] = []
    step = MAX_SCAN_CHARS - _WINDOW_OVERLAP
    clean_windows = _get_open_windows()
    for base in range(0, len(text), step):
        window = text[base:base + MAX_SCAN_CHARS]
        digest = clean_windows and clean_windows.make_digest(window, f"{_decode:d}{should_read_markdown:d}")
        if clean_windows is None or not clean_windows.is_known(digest):
            found = scan(  # `scan` read what is escaped in the whole text
                window, _decode=_decode, should_read_markdown=should_read_markdown, should_read_escaped=False)
            findings.extend(Finding(f.rule, f.start + base, f.end + base) for f in found)
            if clean_windows is not None and not found:
                clean_windows.add(digest)
        if base + MAX_SCAN_CHARS >= len(text):
            break
    return _dedupe(findings)


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """Drop spans fully contained in another, keeping the outermost.

    Two rules legitimately match the same credential (a structured rule and
    pair promotion, say). Redacting both would corrupt the replacement.
    """
    if not findings:
        return []
    ordered = sorted(findings, key=lambda f: (f.start, -(f.end - f.start)))
    kept: list[Finding] = []
    for finding in ordered:
        if kept and finding.start >= kept[-1].start and finding.end <= kept[-1].end:
            continue
        if kept and finding.start < kept[-1].end:
            # Keep the union: first-wins can expose a suffix when two rules
            # recognize overlapping credential representations.
            previous = kept[-1]
            kept[-1] = Finding(previous.rule, previous.start, max(previous.end, finding.end))
            continue
        kept.append(finding)
    return kept
def find_neighbourhoods(
    matches: Iterator[re.Match[str]], length: int, reach: int
) -> Iterator[tuple[int, int]]:
    """`quick._merge` of each match's span widened by `reach`, for matches in text order, one merged span at a time. Never a
    list: a text of escapes has a match per three characters, ~260 bytes each (343 MB for 4 MiB of `%41`)."""
    lo = hi = -1
    for match in matches:
        start, end = max(0, match.start() - reach), min(length, match.end() + reach)
        if hi >= 0 and start <= hi:
            hi = max(hi, end)
            continue
        if hi >= 0:
            yield lo, hi
        lo, hi = start, end
    if hi >= 0:
        yield lo, hi


from .credential_scan import Finding, MAX_SCAN_CHARS, Windows, _MARKER, scan  # noqa: E402 -- pieces need each other; the front door loads this one first

"""the quick check (the QuickScanner): the same rules read only around keyword occurrences, no decoding."""

from __future__ import annotations
import functools
import os
import re
from collections.abc import Callable


# ---------------------------------------------------------------------------
# The quick check -- what the artifact gate runs on a researcher's machine
# ---------------------------------------------------------------------------
# The full scan above decodes escapes and base64 and reads whole texts rule by
# rule; on a 20 MB file that is tens of seconds of pure Python. A researcher's
# upload only needs the OBVIOUS credentials replaced before it leaves the
# machine -- the server reads every upload again in full (Hyperscan) and records
# what it finds. So the quick check runs the same rules and the same filters,
# with no decoding layer, and reads each rule only next to its own keywords,
# found with `str.find`. Standard library only.

#: How far before a keyword a match can start. Every rule's keyword sits within
#: its first ~25 characters (`sk-...T3BlbkFJ`, `https://hooks.slack.com`).
_KEYWORD_LEAD = 64
#: How far past a keyword to read for a rule whose width has no bound -- the
#: anchored values: anchor, a 24-character gap, separator, quote, up to 512
#: characters, and room for some spaces. Longer is not "obvious".
_QUICK_TAIL = 640


def get_lowered(text: str) -> str:
    """``text`` in lower case with every character at its own place: only its ASCII letters when `str.lower` would
    change the length (`İ`)."""
    lowered = text.lower()
    if len(lowered) == len(text):
        return lowered
    # `bytes.lower` changes ASCII letters alone, at 4 times the speed of `str.translate`: binary files are full of such.
    return text.encode("utf-8", "surrogatepass").lower().decode("utf-8", "surrogatepass")


@functools.lru_cache(maxsize=1)
def _quick_reach() -> dict[re.Pattern[str], tuple[tuple[str, ...], int]]:
    """Each quick-check pattern: its keywords and how far past one to read."""
    try:  # Python 3.11+ names
        from re import _constants as sre_constants  # type: ignore[attr-defined]
        from re import _parser as sre_parse  # type: ignore[attr-defined]
    except ImportError:  # Python 3.10 (plan 2.11): only the top-level modules exist
        import sre_constants
        import sre_parse

    def tail(pattern: re.Pattern[str]) -> int:
        width = sre_parse.parse(pattern.pattern, pattern.flags).getwidth()[1]
        return (_QUICK_TAIL if width >= sre_constants.MAXREPEAT else width) + 2

    reach = {rule.pattern: (rule.keywords, tail(rule.pattern)) for rule in _RULES if rule.keywords}
    reach[_COUNT_ASSIGNMENT] = (("token",), tail(_COUNT_ASSIGNMENT))
    reach[_PASSWORD_ASSIGNMENT] = (("password", "passwd"), 4_096)  # the one value with no longest: hidden whole or not
    reach[_ANCHORED] = (_LONG_ANCHOR_KEYWORDS, _QUICK_TAIL)
    reach[_SHORT_ANCHORED] = (_ANCHOR_KEYWORDS, _QUICK_TAIL)
    reach[_ENV_DEFAULT] = (("setdefault", "getenv", ".get("), _QUICK_TAIL)
    reach[_ENV_FALLBACK] = (("getenv", "environ.get", "process.env"), _QUICK_TAIL)
    reach[_CLI_DEFAULT] = (("add_argument", "option("), tail(_CLI_DEFAULT))
    reach[_ENV_PAIR] = (("- name",), _QUICK_TAIL)
    reach[_DOCKERFILE_ENV] = (_DOCKERFILE_ENV_KEYWORDS, tail(_DOCKERFILE_ENV))
    reach[_DSL_PASSWORD] = (("password",), tail(_DSL_PASSWORD))
    reach[_NETRC_PASSWORD] = (_NETRC_KEYWORDS, tail(_NETRC_PASSWORD))
    reach[_XML_PASSWORD] = (("<password>",), tail(_XML_PASSWORD))
    reach[_DOCKER_AUTH] = (_DOCKER_AUTH_KEYWORDS, tail(_DOCKER_AUTH))
    reach[_NPMRC_AUTH] = (("_auth",), tail(_NPMRC_AUTH))
    reach[_DOCKER_IDENTITY_TOKEN] = (("identitytoken",), tail(_DOCKER_IDENTITY_TOKEN))
    # The match holds "key", not "wandb" (the block opens above it).
    reach[_YAML_WANDB_KEY] = (("key",), tail(_YAML_WANDB_KEY))
    return reach


def _keyword_windows(text: str) -> _KeywordIndex:
    """`Windows` from `str.find`: a stretch around every keyword occurrence.

    A rule's match always contains one of its keywords, so these stretches
    hold every match the rule has. `_QUICK_TAIL` bounds the unbounded ones.
    """
    return _KeywordIndex(text)


class _KeywordIndex:
    """One text's keyword occurrences, found once and shared by every rule: as `Windows` (call it
    with a pattern), as `has_keyword` for `scan`'s keyword gates, and as `starts`, the only places
    a pattern with leads (`starts.get_leads`) can match, for `_matches` to try instead of every
    character. A keyword holding a shorter one (`auth_token`, `token`) is found from the shorter
    one's hits when those are sparse, not by one more pass over the text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lowered = get_lowered(text)
        self._found: dict[str, list[int]] = {}
        self._windows: dict[re.Pattern[str], list[tuple[int, int]] | None] = {}
        self._starts: dict[re.Pattern[str], list[int] | None] = {}
        self._runs: list[tuple[int, int]] | None = None
        self._run_text: str | None = None

    def __call__(self, pattern: re.Pattern[str]) -> list[tuple[int, int]] | None:
        if pattern not in self._windows:
            spec = _quick_reach().get(pattern)
            if spec is None:
                self._windows[pattern] = None
            elif _is_run_gated(pattern) and not any(self.has_run_with(k) for k in spec[0]):
                self._windows[pattern] = []  # no keyword inside a run, so no match anywhere
            else:
                self._windows[pattern] = self._find_windows(*spec)
        return self._windows[pattern]

    def _find_windows(self, keywords: tuple[str, ...], tail: int) -> list[tuple[int, int]] | None:
        """The merged stretches around ``keywords``' hits, or None once they cover half the text:
        `_matches` reads such a text whole, and more hits only widen them. Shortest (most common)
        keywords first, so a dense text stops early."""
        size = len(self.text)
        raw: list[tuple[int, int]] = []
        covered = 0  # the raw stretches' total: never less than their union
        ordered = _get_short_first(keywords)
        for index, keyword in enumerate(ordered):
            for at in self.find_keyword(keyword):
                lo, hi = max(0, at - _KEYWORD_LEAD), min(size, at + tail)
                raw.append((lo, hi))
                covered += hi - lo
            is_wide = covered * 2 >= size and index + 1 < len(ordered)
            if is_wide and sum(hi - lo for lo, hi in _merge(raw)) * 2 >= size:
                return None
        spans = _merge(raw)
        return None if spans and sum(hi - lo for lo, hi in spans) * 2 >= size else spans

    def _get_runs(self) -> list[tuple[int, int]]:
        if self._runs is None:
            self._runs = find_base64_runs(self.text)
        return self._runs

    def _get_run_text(self) -> str:
        """The lowered runs `find_base64_runs` finds, NUL between them (no keyword holds a NUL)."""
        if self._run_text is None:
            self._run_text = "\0".join(self.lowered[start:end] for start, end in self._get_runs())
        return self._run_text

    def has_run_with(self, keyword: str) -> bool:
        """Whether a run holds ``keyword`` (lower case): a rule that is run-gated needs one."""
        return keyword in self._get_run_text()

    def find_keyword(self, keyword: str) -> list[int]:
        """Every offset of ``keyword`` (lower case) in the lowered text, overlapping ones too."""
        hits = self._found.get(keyword)
        if hits is None:
            hits = self._derive(keyword)
            if hits is None:
                hits = []
                at = self.lowered.find(keyword)
                while at != -1:
                    hits.append(at)
                    at = self.lowered.find(keyword, at + 1)
            self._found[keyword] = hits
        return hits

    def _derive(self, keyword: str) -> list[int] | None:
        """``keyword``'s hits read off a shorter keyword inside it, or None when it has none or its
        hits are dense enough that one more `str.find` pass is cheaper."""
        base = _get_base(keyword)
        if base is None:
            return None
        inner, offset = base
        hits = self.find_keyword(inner)
        if len(hits) * _DERIVE_SPACING > len(self.text):
            return None
        startswith = self.lowered.startswith
        return [at - offset for at in hits if at >= offset and startswith(keyword, at - offset)]

    def has_keyword(self, keyword: str) -> bool:
        """`keyword in lowered`, answered from hits already found when there are some."""
        hits = self._found.get(keyword)
        return bool(hits) if hits is not None else keyword in self.lowered

    def starts(self, pattern: re.Pattern[str]) -> list[int] | None:
        """`find_starts` for the patterns it is worth it for in this index, else None."""
        return self.find_starts(pattern) if pattern is _BASE64 or pattern in _LED_PATTERNS else None

    def make_search(self, pattern: re.Pattern[str]) -> Callable[[str, int, int], re.Match[str] | None]:
        """`pattern.search` for this index's text, tried only at `find_starts`."""
        starts = self.find_starts(pattern)
        return pattern.search if starts is None else _StartSearch(pattern, starts).search

    def find_starts(self, pattern: re.Pattern[str]) -> list[int] | None:
        """Every offset where ``pattern`` can match, sorted (a superset), or None when unknown."""
        if pattern not in self._starts:
            self._starts[pattern] = self._find_starts(pattern)
        return self._starts[pattern]

    def _find_starts(self, pattern: re.Pattern[str]) -> list[int] | None:
        if pattern is _BASE64:
            return [start for start, end in self._get_runs() if end - start >= BASE64_MIN_RUN]
        leads = get_leads(pattern)
        if leads is None:
            return None
        if any(lead.is_caseless for lead in leads) and any(char in self.text for char in FOLDS_TO_ASCII):
            return None  # these match ASCII letters caselessly but do not lower to them
        startswith = self.text.startswith
        found: list[tuple[Lead, list[int]]] = []
        count = 0
        for lead in leads:
            for spelling in lead.spellings:
                hits = self.find_keyword(spelling.lower())
                if not lead.is_caseless:
                    hits = [at for at in hits if startswith(spelling, at)]
                found.append((lead, hits))
                count += len(hits) * (lead.farthest - lead.nearest + 1)
        if count * _START_SPACING > len(self.text):
            return None  # dense: one `match` call per start costs more than the C loop (and memory)
        candidates: list[int] = []
        for lead, hits in found:
            if lead.nearest == lead.farthest:
                candidates.extend(at - lead.nearest for at in hits if at >= lead.nearest)
            else:
                for at in hits:
                    candidates.extend(range(max(0, at - lead.farthest), at - lead.nearest + 1))
        return sorted(set(candidates))


class WholeTextIndex(_KeywordIndex):
    """The index of a text that is read whole, for the full scan: it names no stretch (a value can be any distance from
    its keyword), only where a pattern can start and which keywords are there. The same matches as with no index."""

    def __call__(self, pattern: re.Pattern[str]) -> list[tuple[int, int]] | None:
        return None

    starts = _KeywordIndex.find_starts


#: Below this length the index of a text costs more than it saves.
INDEX_MIN_CHARS = 2_048


@functools.lru_cache(maxsize=1)
def _get_rule_words() -> tuple[str, ...]:
    """Every keyword `scan` asks for before it runs a pattern, without those that hold a shorter one."""
    words = {word for words, _ in _quick_reach().values() for word in words} | {"default", "wandb"}
    return tuple(sorted(word for word in words if not any(other != word and other in word for other in words)))


def find_rule_words(lowered: str) -> list[str]:
    """The words of `_get_rule_words` in a text in lower case: with none, no rule finds anything in it."""
    return [word for word in _get_rule_words() if word in lowered]


@functools.cache
def get_words_inside(keywords: tuple[str, ...]) -> frozenset[str]:
    """The words of `_get_rule_words` in ``keywords``: a text with none of these holds none of those."""
    return frozenset(word for word in _get_rule_words() if any(word in keyword for keyword in keywords))


@functools.cache
def _get_short_first(keywords: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(keywords, key=len))


def _merge(stretches: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """``stretches`` sorted, overlapping or touching ones joined."""
    spans: list[tuple[int, int]] = []
    for lo, hi in sorted(stretches):
        if spans and lo <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], hi))
        else:
            spans.append((lo, hi))
    return spans


#: A pattern is tried at its starts only while they number fewer than one per this many characters:
#: a `match` call per start costs several times what the regex engine's own scan spends a character.
#: Past it (a 1 MiB window dense in `_KEY` had 7M starts, 350 MB) the text is read whole, as before.
_START_SPACING = 16


#: A keyword is derived from a shorter one only while that one has fewer hits than one per this
#: many characters: each hit costs a `startswith`, a pass costs ~0.5 ns a character.
_DERIVE_SPACING = 64


@functools.cache
def _get_base(keyword: str) -> tuple[str, int] | None:
    """The longest known keyword or shared prefix inside ``keyword`` and where it sits, or None."""
    inside = [k for k in _known_keywords() | _get_prefixes() if k != keyword and k in keyword]
    if not inside:
        return None
    inner = max(inside, key=len)
    return inner, keyword.find(inner)


@functools.lru_cache(maxsize=1)
def _get_prefixes() -> frozenset[str]:
    """The longest prefix shared by each group of 2+ keywords that open on the same
    `_PREFIX_GROUP` characters and hold no shorter keyword (`probe_` for `probe_pat_`,
    `probe_svc_`, ...): one pass finds the whole group."""
    known = _known_keywords()
    groups: dict[str, list[str]] = {}
    for keyword in known:
        if len(keyword) >= _PREFIX_GROUP and not any(o != keyword and o in keyword for o in known):
            groups.setdefault(keyword[:_PREFIX_GROUP], []).append(keyword)
    return frozenset(os.path.commonprefix(group) for group in groups.values() if len(group) > 1)


#: How many opening characters make a group; three put `probe_` beside `process.env`.
_PREFIX_GROUP = 4


@functools.cache
def _is_run_gated(pattern: re.Pattern[str]) -> bool:
    """Whether a text with none of ``pattern``'s keywords inside a run has no match: every match
    lies in a run (`is_run_only`) and holds a lead that holds a keyword. Most vendor shapes."""
    if not is_run_only(pattern):
        return False
    keywords = _quick_reach()[pattern][0]
    leads = get_leads(pattern)
    return leads is not None and all(
        any(keyword in spelling.lower() for keyword in keywords) for lead in leads for spelling in lead.spellings
    )


@functools.lru_cache(maxsize=1)
def _known_keywords() -> frozenset[str]:
    """Every keyword the windows look for and every lead spelling, lower case."""
    words = {keyword for keywords, _ in _quick_reach().values() for keyword in keywords}
    for pattern in _LED_PATTERNS:
        for lead in get_leads(pattern) or ():
            words.update(spelling.lower() for spelling in lead.spellings)
    return frozenset(words)


def scan_quick(text: str) -> list[Finding]:
    """The researcher-side check: `scan`'s rules and filters, no decoding
    layer, each rule read only near its keywords. What it does not look for --
    escaped or base64-encoded credentials, the key-name flag -- the server's
    full inspection still records."""
    return scan(text, _decode=False, _accel=_keyword_windows)


def redact_quick(text: str) -> tuple[str, list[str]]:
    """`redact`, with `scan_quick`."""
    return _replaced(text, scan_quick(text))
from .credential_scan import Finding, scan  # noqa: E402 -- pieces need each other; the front door loads this one first
from .events import _replaced  # noqa: E402 -- pieces need each other; the front door loads this one first
from .rules import _RULES  # noqa: E402 -- pieces need each other; the front door loads this one first
from .shapes import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    _ANCHORED,
    _ANCHOR_KEYWORDS,
    _CLI_DEFAULT,
    _DOCKERFILE_ENV,
    _DOCKERFILE_ENV_KEYWORDS,
    _DOCKER_AUTH,
    _DOCKER_AUTH_KEYWORDS,
    _DOCKER_IDENTITY_TOKEN,
    _DSL_PASSWORD,
    _ENV_DEFAULT,
    _ENV_FALLBACK,
    _ENV_PAIR,
    _NETRC_KEYWORDS,
    _NETRC_PASSWORD,
    _NPMRC_AUTH,
    _PASSWORD_ASSIGNMENT,
    _SHORT_ANCHORED,
    _XML_PASSWORD,
    _YAML_WANDB_KEY,
)
from .counts import _COUNT_ASSIGNMENT  # noqa: E402 -- pieces need each other; the front door loads this one first
from .values import _LONG_ANCHOR_KEYWORDS  # noqa: E402 -- pieces need each other; the front door loads this one first
from .decoding import _BASE64  # noqa: E402 -- pieces need each other; the front door loads this one first
from .windows import _StartSearch  # noqa: E402 -- pieces need each other; the front door loads this one first
from .starts import BASE64_MIN_RUN, FOLDS_TO_ASCII, Lead, find_base64_runs, get_leads, is_run_only  # noqa: E402 -- pieces need each other; the front door loads this one first

#: The patterns whose matches are tried only at their leads' offsets: each starts with no literal
#: the regex engine can skip to, and their keywords cover so much code that they read whole files.
_LED_PATTERNS = (_ANCHORED, _SHORT_ANCHORED, _PASSWORD_ASSIGNMENT, _ENV_DEFAULT, _NETRC_PASSWORD)

"""where the value of an ordinary `key: value` needs its own reading: a chain (`a=1/a=1/...`) is a value in a value, and
reading each link to the end took seconds."""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Generator

#: One text's scrub as a generator: it yields the scrub of a nested value and is sent the result.
ScrubSteps = Generator["ScrubSteps", str, str]


class ScrubLoop:
    """Runs a scrub and its nested values off a list: `a:b:c:...` is a value in a value, one per link,
    and as calls a 330-jar classpath ran out of stack.

    Each link reads the rest of the chain again, so past `free_levels` links it stops once `limit`
    characters are read, and the rest is hidden.
    """

    def __init__(
        self, *, free_levels: int = 500, limit: int = 24_000_000, unchanged: set[str] | None = None,
        is_sensitive: Callable[[str], bool] | None = None, can_skip: bool = False,
    ) -> None:
        self.free_levels = free_levels  # more than ever fitted as calls, so no text that did is cut
        self.limit = limit
        #: Leave out the links with nothing to hide (`find_nested_start`). Never in a text with `%XX`: each of its links
        #: is read decoded too, and what a skip leaves uncounted there puts off the limit.
        self.can_skip = can_skip
        self.read = 0
        self.is_cut = False
        #: Values already read and left unchanged: a text repeats them, and its other views hold most of them again.
        self.unchanged: set[str] = set() if unchanged is None else unchanged
        #: `redaction.is_sensitive_key`, remembered: a chat repeats a few thousand names.
        self.is_sensitive = is_sensitive
        #: What became of each address (`scrub_embedded_url`).
        self.addresses: dict[tuple[bool, str], str] = {}
        self._stack: list[ScrubSteps] = []

    def run(self, steps: ScrubSteps) -> str:
        self._stack.append(steps)
        result = None
        while self._stack:
            try:
                nested = self._stack[-1].send(result)
            except StopIteration as done:
                self._stack.pop()
                result = done.value
            else:
                self._stack.append(nested)
                result = None
        return result

    def can_read(self, nested: str) -> bool:
        self.read += len(nested)
        if len(self._stack) > self.free_levels and self.read > self.limit:
            self.is_cut = True
            return False
        return True

    def remember_unchanged(self, nested: str) -> None:
        if self.read <= self.limit:  # bounds the memory too
            self.unchanged.add(nested)


#: How far past a rule's first character what names it can sit (`//registry.host/path:_auth`).
_HINT_REACH = 320
#: `key:` or `key=`, as `redaction._KEYED_VALUE` opens.
_KEY = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z_][A-Za-z0-9_.-]*[:=]")
#: A value `_KEYED_VALUE` reads past a separator: quoted, or a lookup in the environment.
_WRAPPED = ("\"", "'", "${", "os.")


@functools.lru_cache(maxsize=1)
def _get_hint() -> re.Pattern[str]:
    """Anything a pass over a value acts on, a superset: a rule's keyword, a sensitive name's word, an escape (Markdown's
    are read in the whole text), a part of an address that can hold a credential, a run of base64, a letter outside
    ASCII. A text with none is unchanged."""
    literals = {keyword for rule in _RULES for keyword in rule.keywords} - {"://"}
    literals |= {*_LONG_ANCHOR_KEYWORDS, "passw", "pwd", "cookie", "authorization", "auth", "sig", "wandb", "key",
                 "bearer", "basic", "sk-", "pk-", "rk-", "ros_", "probe_", "xox", "gh", "os.", "env"}
    words = "|".join(re.escape(word) for word in sorted(literals, key=lambda word: (len(word), word))
                     if not any(other != word and other in word for other in literals))
    return re.compile(rf"(?i:{words})|[@?#%\x00\x1b]|\\(?![_.*~=+`/\[\]-])|[^\x00-\x7f]|[A-Za-z0-9+/_-]{{24}}")


def find_nested_start(text: str, start: int, end: int) -> int:
    """Where in the value `text[start:end]` a reading must begin; ``end`` when nothing in it can change.

    A link with no hint in or near it reads the same as the links after it, so the first link near one is enough.
    """
    hint = _get_hint().search(text, start, end)
    if hint is None:
        return end
    if text.startswith(_WRAPPED, start):
        return start
    limit = hint.start() - _HINT_REACH
    while start < limit:
        key = _KEY.search(text, start, end)
        if key is None or key.end() >= limit or text.startswith(_WRAPPED, key.end()):
            break
        start = key.end()
    return start


from .rules import _RULES  # noqa: E402 -- pieces need each other; the front door loads this one first
from .values import _LONG_ANCHOR_KEYWORDS  # noqa: E402 -- pieces need each other; the front door loads this one first

"""a plain number, true, false or null under a name whose only secret word is `token` (`c_token = 384`) is a count or a
setting, never a key: the one rule for it, in text, JSON values and addresses."""

from __future__ import annotations

import re

_NAME_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
#: Words that make a name a credential's whatever `token` means beside them (`secret_token`, `api_key_token`).
_OTHER_SECRET_WORDS = re.compile(
    r"passw|pwd|secret|credential|cookie|authorization|signature"
    r"|(?:^|_)(?:sig|pin|t?otp|sms|mfa|(?:2|two)_?fa|passcode|(?<!num_)(?<!\bn_)verification|(?:2|two|second|multi)_?factor)(?:_|$)"
    r"|(?:api|access|private|signing|encryption|wandb)_?key"
)
#: Most digits of a plain number: a longer one can be a key.
_MAX_COUNT_DIGITS = 15
_DIGITS = f"[0-9]{{1,{_MAX_COUNT_DIGITS}}}"
_COUNT_VALUE = rf"(?:[-+]?(?:{_DIGITS}(?:\.[0-9]{{0,{_MAX_COUNT_DIGITS}}})?|\.{_DIGITS})(?:[eE][-+]?[0-9]{{1,4}})?" \
               r"|true|false|null|True|False|None)"
#: What ends a plain value in text: a separator, the next parameter of an address, the closing marks of a sentence, a
#: table, code or emphasis (behind Markdown's backslash too), or an HTML tag. Not what a key can go on with
#: (`12|a8Kd`, `12/a8Kd`, `12\x41`, `12\*a8Kd`).
_COUNT_END = (r"(?=(?:\\{1,4}[`*_~\]]|[`*_~|:!?.>)}\]$%])*(?:[\s,;\"']|\Z)"
              r"|&(?:[\s&\"']|\Z|(?P<after>[A-Za-z_][A-Za-z0-9_.%\\-]{0,63})[=;])|</?[a-z]{1,10}[1-6]?[\s/>])")
_COUNT = re.compile(_COUNT_VALUE + _COUNT_END)
#: The same as one folder of a path (`/c_token=128/preds`), and the start of what follows: `704/L6aRIYo...` can be a key.
_PATH_COUNT = re.compile(rf"(?P<count>{_COUNT_VALUE})/(?P<next>[^\s\"'`<>]{{0,256}})")
#: Between the words of a file name (`preds_all_2026_12_19.parquet`), each too short for a key.
_FILE_NAME_BREAK = re.compile(r"[/_.~\\-]+")
#: A name's last word, its separator, and a value that can be one.
_COUNT_ASSIGNMENT = re.compile(
    r"(?i:token)(?![A-Za-z0-9])[\"'\]]{0,2}\s{0,8}[:=]\s{0,8}(?=[-+.0-9TtFfNn])"
)
#: Characters of a name, with the backslash of a Markdown escape (`c\_token`), and the most of them read.
_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-\\")
_NAME_REACH = 256


def is_count(name: str, value: object) -> bool:
    """Whether ``value``, a typed number or the text of a whole value, is a plain number (under 16 digits), true, false
    or null under a name whose only secret word is `token` (`c_token=384`, `use_token=true`): never a key."""
    return _is_token_name(name) and _is_plain(value if isinstance(value, str) else repr(value))


def read_count(text: str, start: int, name: str, *, is_in_path: bool = False) -> int:
    """How many characters at ``start`` of ``text`` are such a value of ``name``, 0 for none. ``is_in_path``: the
    name follows a `/`, so the value may end at one."""
    match = _COUNT.match(text, start)
    count = match[0] if match and not is_token_shaped(match["after"] or "") else ""
    if not count and is_in_path and (match := _PATH_COUNT.match(text, start)):
        has_key = any(map(is_token_shaped, _FILE_NAME_BREAK.split(match["next"])))
        count = "" if has_key else match["count"]
    return len(count) if count and _has_few_digits(count) and _is_token_name(name) else 0


def read_pair_count(pair: re.Match[str]) -> int:
    """`read_count` of a match with a `key` and a `value`; the key can be the part of its name past an escape."""
    text, start = pair.string, pair.start("key")
    floor = max(0, start - _NAME_REACH)
    while start > floor and text[start - 1] in _NAME_CHARS:
        start -= 1
    if start == floor and floor:
        return 0  # too long a name to read whole
    is_in_path = text[max(0, start - 1):start] == "/"
    return read_count(text, pair.start("value"), text[start:pair.end("key")], is_in_path=is_in_path)


def _find_counts(text: str, windows: Windows | None = None) -> list[tuple[int, int]]:
    """Every unquoted value of ``text`` that `read_count` passes."""
    found: list[tuple[int, int]] = []
    for match in _matches(_COUNT_ASSIGNMENT, text, windows):
        name_start, floor = match.start(), max(0, match.start() - _NAME_REACH)
        while name_start > floor and text[name_start - 1] in _NAME_CHARS:
            name_start -= 1
        name = text[name_start:match.start() + len("token")]
        is_whole = name_start > floor or not floor
        size = read_count(text, match.end(), name, is_in_path=text[name_start - 1:name_start] == "/")
        if size and is_whole:
            found.append((match.end(), match.end() + size))
    return found


def _is_plain(text: str) -> bool:
    match = _COUNT.match(text)
    return match is not None and match.end() == len(text) and _has_few_digits(text)


def _has_few_digits(text: str) -> bool:
    return sum(c.isdigit() for c in text) <= _MAX_COUNT_DIGITS


def _is_token_name(name: str) -> bool:
    words = [word.lower() for word in _NAME_WORDS.findall(name)]
    return "token" in words and _OTHER_SECRET_WORDS.search("_".join(words)) is None


def _is_env_count(name: str, text: str, start: int, value: str) -> bool:
    """An unquoted plain number in an env list or a Dockerfile (`- name: C_TOKEN`, `value: 384`)."""
    return text[start - 1:start] not in ("\"", "'") and is_count(name, value)


from .credential_scan import Windows  # noqa: E402 -- pieces need each other; the front door loads this one first
from . import shapes as shapes  # noqa: E402 -- `values` and `shapes` need each other, and `shapes` must start first
from .values import is_token_shaped  # noqa: E402 -- pieces need each other; the front door loads this one first
from .windows import _matches  # noqa: E402 -- pieces need each other; the front door loads this one first

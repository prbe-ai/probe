"""The one rule for which messages go out in a text of limited length. The Probe service fits them into its whole answer,
a hook with no service into its own. STDLIB ONLY, Python 3.9: the hooks copy it (`_message_room.py`)."""

from __future__ import annotations

import bisect
from collections.abc import Callable

#: How a hook joins its texts, and a merge its contexts.
JOIN = "\n\n"
#: What a shortened message keeps at least: its label, sender and first words, and of its last two lines.
HEAD_CHARS = 300
TAIL_CHARS = 600
TEXT_CUT = "[Probe] Cut here to fit; {where}."


def choose(said: "list[dict]", fits: "Callable[[list[str]], bool]", *, is_alone: bool) -> "list[str]":
    """The texts of `said` that go out, each marked `is_said`. First every one that waited before, cut where it has to
    be; then the others in order, while they fit whole. `is_alone`: nothing else is in the answer, so the first has all
    the room there will ever be, and waiting wins it nothing."""
    due = [one for one in said if one.get("has_waited")] or (
        said[:1] if is_alone and said and "where" in said[0] else [])
    others = [one for one in said if not any(one is other for other in due)]
    going, texts = list(due), []
    while going and not fits([make_short(one) for one in going]):
        going.pop()
    for number, one in enumerate(going):
        later = [make_short(other) for other in going[number + 1:]]
        texts.append(_find_longest(one, lambda text, later=later: fits([*texts, text, *later])))
    for one in others if len(going) == len(due) else ():
        if not fits([*texts, one["text"]]):
            break
        texts.append(one["text"])
        going.append(one)
    for one in going:
        one["is_said"] = True
    return texts


def get_notice(record: dict, is_going: "Callable[[dict], bool]") -> "str | None":
    """The person's lines in the output that carries `record` (`reads_hook._hand_over`'s): the chat's own, then those of
    the messages that go out with it. One left out for lack of room shows none."""
    lines = [record.get("notice"), *(one.get("person_line") for one in record["said"] if is_going(one))]
    return "\n".join(line for line in lines if line) or None


def make_short(one: dict, more: int = 0) -> str:
    """A message's start (HEAD_CHARS and `more`), where all of it is, and its last two lines; all of it when that is no
    longer."""
    text = one["text"]
    end = "\n".join(text.split("\n")[-2:])[-TAIL_CHARS:]
    start = len(text) - len(end)
    mark = "" if text[start - 1:start] == "\n" else "> \u2026"  # within a line: still quoted
    cut = "\n".join([text[:min(HEAD_CHARS + more, start)], TEXT_CUT.format(where=one["where"]), mark + end])
    return cut if len(cut) < len(text) else text


class _Overflows:
    """Whether each longer cut of a message no longer fits: what `bisect` looks through (its `key` is Python 3.10's)."""

    def __init__(self, one: dict, fits: "Callable[[str], bool]") -> None:
        self.one = one
        self.fits = fits

    def __len__(self) -> int:
        return len(self.one["text"])

    def __getitem__(self, more: int) -> bool:
        return not self.fits(make_short(self.one, more + 1))


def _find_longest(one: dict, fits: "Callable[[str], bool]") -> str:
    return one["text"] if fits(one["text"]) else make_short(one, bisect.bisect_left(_Overflows(one, fits), True))

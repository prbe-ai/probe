"""Claude Code writes a typed prompt twice: a `queue-operation` row as it is typed, then the turn it opens, or another
`queue-operation` row when it joins the turn that runs. The second is a copy of the first (`QueuedPrompts`)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from ..credential_scan import scan
from ..pinned import open_transcript
from ..render import strip_harness
from .hidden_values import HiddenValue
from .source_lines import get_line_digest

_QUEUE_TYPE = "queue-operation"


def is_waiting_prompt(raw: bytes) -> bool:
    """Is this the row of a prompt as it is put in the queue?"""
    return _is_waiting(_load_row(raw))


class QueuedPrompts:
    """The prompts of one stream that wait for their copy, in the order they were typed. What they hid is compared
    here, in memory, and never leaves it."""

    def __init__(self, path: Path, saved: Iterable[HiddenValue]) -> None:
        """`saved`: what the stream's earlier batches hid, in order."""
        self._path, self._saved = path, list(saved)
        self._waiting: list[tuple[_Prompt, str]] = []  # and the key of each

    def take_key(self, raw: bytes, rules: tuple[str, ...], count: int, key: str) -> str:
        """The key of the row `raw`, its own being `key`: that of the oldest waiting prompt it is a copy of, which then
        waits no more. To be called for the rows in order."""
        prompt = _load_prompt(raw, rules, count)
        if prompt is None:
            return key
        self._read_saved()
        return self._take(prompt, key)

    def _take(self, prompt: _Prompt, key: str) -> str:
        if prompt.is_waiting:
            self._waiting.append((prompt, key))
            return key
        for index, (waiting, first_key) in enumerate(self._waiting):
            if prompt.is_copy_of(waiting):
                del self._waiting[index]
                return first_key
        return key

    def _read_saved(self) -> None:
        """Once, and only for a chat with a prompt to compare. A row that has moved is passed over: two ids, not one."""
        saved, self._saved = self._saved, []
        if not saved:
            return
        with open_transcript(self._path) as handle:
            for value in saved:
                handle.seek(value.at)
                raw = handle.readline()
                prompt = _load_prompt(raw, value.rules, value.count)
                if prompt is not None and get_line_digest(raw) == value.digest:
                    self._take(prompt, value.key)


class _Prompt:
    """One row's text, and everything its event hid."""

    def __init__(self, text: str, content: str, rules: tuple[str, ...], count: int, *, is_waiting: bool,
                 is_wrapped: bool) -> None:
        self.text, self.is_waiting = text, is_waiting
        self._content, self._rules, self._count, self._is_wrapped = content, rules, count, is_wrapped
        self._values: list[str] | None = None

    def is_copy_of(self, waiting: _Prompt) -> bool:
        """Its text, with the very same values hidden in both rows and nothing else: one keep shows both. In doubt it
        is no copy, and the person is told twice."""
        is_same_text = self.text == waiting.text or (self._is_wrapped and waiting.text in self.text)
        return is_same_text and bool(self._get_values()) and self._get_values() == waiting._get_values()

    def _get_values(self) -> list[str]:
        """What the row hid, [] unless all of it is in the text a person reads."""
        if self._values is None:
            findings = scan(self.text)
            values = [self.text[found.start:found.end] for found in findings]
            is_all = (len(values) == self._count and tuple(sorted({found.rule for found in findings})) == self._rules
                      and values == [self._content[found.start:found.end] for found in scan(self._content)])
            self._values = values if is_all else []
        return self._values


def _load_prompt(raw: bytes, rules: tuple[str, ...], count: int) -> _Prompt | None:
    """None for a row that is no prompt, or has no text but Claude Code's own."""
    row = _load_row(raw)
    content = _get_content(row)
    text = strip_harness(content)
    if not text:
        return None
    # A row of Claude Code's own (another agent's message) puts words around the text.
    return _Prompt(text, content, rules, count, is_waiting=_is_waiting(row), is_wrapped=row.get("isMeta") is True)


def _is_waiting(row: dict) -> bool:
    return row.get("type") == _QUEUE_TYPE and row.get("operation") == "enqueue"


def _load_row(raw: bytes) -> dict:
    try:
        row = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return row if isinstance(row, dict) else {}


def _get_content(row: dict) -> str:
    """What a queue row or a person's turn holds; "" for any other row."""
    message = row.get("message")
    content = row.get("content") if row.get("type") == _QUEUE_TYPE else (
        message.get("content") if row.get("type") == "user" and isinstance(message, dict) else None)
    if isinstance(content, list):
        content = "\n".join(str(block.get("text") or "") for block in content if isinstance(block, dict))
    return content if isinstance(content, str) else ""

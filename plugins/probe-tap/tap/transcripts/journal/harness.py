"""route a capture source to its harness's sanitizer, title reader and pasted-image reader (the TranscriptSanitizer registry)."""

from __future__ import annotations
import json
from pathlib import Path

from ..sanitizers import antigravity as antigravity_sanitize, codex as codex_sanitize, kimi_code as kimi_sanitize, pi as pi_sanitize, claude_code as sanitize
from ..sanitizers.claude_code import CallModels, call_models
from ..pinned import open_transcript
#: The sanitizer modules a registry row can name (`capture.sanitizer`). A new
#: harness adds its module here and in the Makefile's sync-tap-core list.
_SANITIZER_MODULES = {
    "sanitize": sanitize,
    "codex_sanitize": codex_sanitize,
    "pi_sanitize": pi_sanitize,
    "kimi_sanitize": kimi_sanitize,
    "antigravity_sanitize": antigravity_sanitize,
}


def _harness(source: str):
    """The registry row for a capture source. KeyError for an unknown source:
    an upload never guesses a route or a sanitizer."""
    from .. import harness_registry  # the copy beside this module (tap_core and the tap both carry one)

    return harness_registry.get_registry().get(source)


def _sanitizer(source: str):
    return _SANITIZER_MODULES[_harness(source).capture.sanitizer].sanitize_event


def _title_reader(source: str):
    """The harness's reader of the session's own name (`session_title`), or
    None for a harness whose transcript carries none."""
    return getattr(_SANITIZER_MODULES[_harness(source).capture.sanitizer], "session_title", None)


def _pasted_extractor(source: str):
    """The harness's reader of researcher-pasted images (`pasted_images`), or
    None for a harness that has none (its images keep their placeholders)."""
    return getattr(_SANITIZER_MODULES[_harness(source).capture.sanitizer], "pasted_images", None)


def _get_inherited_end_reader(source: str):
    """The harness's reader of where a session's own records start, past history copied in from
    another chat (`get_inherited_end`: a Codex sub-agent's), or None for a harness that copies none."""
    return getattr(_SANITIZER_MODULES[_harness(source).capture.sanitizer], "get_inherited_end", None)


def _get_line_ordinal_reader(source: str):
    """The harness's reader of the number `get_inherited_end` counts a line by (`get_line_ordinal`), or
    None: a line's place in the file."""
    return getattr(_SANITIZER_MODULES[_harness(source).capture.sanitizer], "get_line_ordinal", None)


def _call_model_markers(source: str) -> tuple[bytes, ...]:
    """The lines that change a file's call models (`sanitize.CallModels`), for
    a harness whose usage lines do not name their model; () for any other."""
    return getattr(_SANITIZER_MODULES[_harness(source).capture.sanitizer], "CALL_MODEL_MARKERS", ())


#: Where a session's call models are saved in its state, with the cursor they
#: belong to: `{"at": source byte, "models": {key: model}}`.
CALL_MODELS_STATE = "call_models"
#: How far back the journal reads to rebuild call models it has not saved at
#: this cursor (a session from an older tap, a cursor the server moved).
CALL_MODELS_LOOKBACK_BYTES = 16 * 1024 * 1024
_SKIP_CHUNK_BYTES = 1024 * 1024


def _resume_call_models(state: dict, path: Path, sanitize_line, markers: tuple[bytes, ...],
                        at: int) -> CallModels:
    """The call models of `path` up to byte `at`: the saved ones when they
    belong to that cursor, else rebuilt from the lines before it (at most
    CALL_MODELS_LOOKBACK_BYTES, one line held at a time; only lines naming a
    marker are parsed)."""
    saved = state.get(CALL_MODELS_STATE)
    if isinstance(saved, dict) and saved.get("at") == at:
        return CallModels(saved.get("models"))
    models = CallModels()
    if at <= 0:
        return models
    start = max(0, at - CALL_MODELS_LOOKBACK_BYTES)
    try:
        with open_transcript(path) as handle, call_models(models):
            handle.seek(start)
            position = start
            if start > 0:
                position += _skip_line(handle, at - position)  # may be the tail of a line before the window
            while position < at:
                # The longest line `stage` reads is the longest read back: a model it took is never lost.
                raw = handle.readline(min(MAX_SOURCE_LINE + 1, at - position))
                if not raw:
                    break
                position += len(raw)
                if len(raw) > MAX_SOURCE_LINE:
                    if not raw.endswith(b"\n"):
                        position += _skip_line(handle, at - position)
                    continue
                if not any(marker in raw for marker in markers):
                    continue
                try:
                    sanitize_line(json.loads(raw))
                except Exception:  # noqa: BLE001 -- a line it cannot read costs that line's model
                    continue
    except OSError:
        return CallModels()
    return models


def _skip_line(handle, left: int) -> int:
    """Read past the rest of the current line, at most `left` bytes, a chunk at a time: the bytes read."""
    read = 0
    while read < left:
        chunk = handle.readline(min(_SKIP_CHUNK_BYTES, left - read))
        if not chunk:
            break
        read += len(chunk)
        if chunk.endswith(b"\n"):
            break
    return read


from .media.media import MAX_SOURCE_LINE  # noqa: E402 -- pieces need each other; the front door loads this one first

"""Kimi Code: which session a wire belongs to.

Real Kimi Code 2.1.1 wires (agent/tests/fixtures/kimi_code). A Kimi wire's
header names no session, so identity comes from the two facts Kimi itself
writes: the session folder's name and the `id` in its `state.json`.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest

from tap.transcripts.session_identity import IdentityMismatch, validate_identity
from tap.transcripts.journal import ReconciliationRequired

TUI_ID = "0d2f2223-e34e-4cd1-87e3-b8d8d39aa229"
RUN_ID = "9b40c4c4-d58a-4ed7-9372-cfecf8469b05"


def _session(fixtures: Path, sid: str) -> Path:
    return fixtures / "sessions" / "wd_proj_846899122802" / f"session_{sid}"


def _main_wire(fixtures: Path, sid: str) -> Path:
    return _session(fixtures, sid) / "agents" / "main" / "wire.jsonl"


def _copy_session(fixtures: Path, sid: str, tmp_path: Path) -> Path:
    target = tmp_path / "wd_proj_x" / f"session_{sid}"
    shutil.copytree(_session(fixtures, sid), target)
    return target


def test_identity_is_the_session_folder_and_its_state_file(kimi_fixtures) -> None:
    proof = validate_identity(_main_wire(kimi_fixtures, TUI_ID), "kimi_code", TUI_ID)
    assert proof["native_session_id"] == TUI_ID
    assert proof["source_cwd"] == "/home/researcher/kimi-fixture/proj"
    assert proof["identity_method"] == "producer-record-v1"
    assert proof["automated"] is False  # Kimi Code writes no headless marker


def test_another_session_s_id_is_refused(kimi_fixtures) -> None:
    with pytest.raises(ReconciliationRequired):
        validate_identity(_main_wire(kimi_fixtures, TUI_ID), "kimi_code", RUN_ID)
    with pytest.raises(ReconciliationRequired):
        validate_identity(_main_wire(kimi_fixtures, TUI_ID), "kimi_code", str(uuid.uuid4()))


def test_a_state_file_naming_another_session_is_refused(kimi_fixtures, tmp_path) -> None:
    session = _copy_session(kimi_fixtures, TUI_ID, tmp_path)
    state = json.loads((session / "state.json").read_text())
    state["id"] = f"session_{RUN_ID}"
    (session / "state.json").write_text(json.dumps(state))
    with pytest.raises(IdentityMismatch) as found:
        validate_identity(session / "agents" / "main" / "wire.jsonl", "kimi_code", TUI_ID)
    assert found.value.other == RUN_ID, "names the chat it is, without Kimi's prefix"
    state["id"] = "session_not-a-uuid"
    (session / "state.json").write_text(json.dumps(state))
    with pytest.raises(IdentityMismatch) as found:
        validate_identity(session / "agents" / "main" / "wire.jsonl", "kimi_code", TUI_ID)
    assert found.value.other is None


def test_a_missing_state_file_is_refused_not_guessed(kimi_fixtures, tmp_path) -> None:
    session = _copy_session(kimi_fixtures, TUI_ID, tmp_path)
    (session / "state.json").unlink()
    with pytest.raises(ReconciliationRequired):
        validate_identity(session / "agents" / "main" / "wire.jsonl", "kimi_code", TUI_ID)


def test_a_file_without_kimi_s_header_is_refused(kimi_fixtures, tmp_path) -> None:
    session = _copy_session(kimi_fixtures, TUI_ID, tmp_path)
    wire = session / "agents" / "main" / "wire.jsonl"
    lines = wire.read_text().splitlines(keepends=True)
    wire.write_text("".join(lines[1:]))  # no `metadata` first line
    with pytest.raises(ReconciliationRequired):
        validate_identity(wire, "kimi_code", TUI_ID)

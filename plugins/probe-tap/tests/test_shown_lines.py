"""The recorder's loop sends what a person asked to keep (`probe session keep-secrets`), within a second."""

from __future__ import annotations

import json

import pytest

from tap import main as tapmain
from tap.transcripts import capture_gate
from tap.transcripts.hidden_values import KeepRequest, load_hidden_record, save_keep_requests

from .test_durable_runtime import setup  # noqa: F401 (a fixture)

KEY = "ghp_" + "8a29Df63bC17eA94fE61dB82aC03eF75dA19"


@pytest.fixture
def chat(setup, monkeypatch, tmp_path):  # noqa: F811
    """A chat with a key in its last turn, and a loop whose sleeps run `steps`, then end it."""
    config, storage, wire = setup
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    config.active_interval_s = config.idle_interval_s = 60
    with config.transcript_path.open("a") as handle:
        handle.write(json.dumps({"type": "user", "sessionId": config.session_id,
                                 "message": {"role": "user", "content": f"id {KEY}"}}) + "\n")
    wire.shown = []

    def show_lines(session_id, stream_id, lines, reason):
        wire.shown.append((lines, reason))
        return 200, {"status": "accepted"}

    wire.show_lines = show_lines
    steps = []

    def sleep(_seconds):
        if steps:
            steps.pop(0)()
        else:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    return config, storage, wire, steps


def _ask(sid: str) -> None:
    save_keep_requests(sid, {v.key: KeepRequest("a fixture", 0.0) for v in load_hidden_record(sid).values})


def test_an_ask_is_answered_at_the_next_second_not_the_next_pass(chat):
    config, storage, wire, steps = chat
    seen = []
    steps += [lambda: _ask(config.session_id), lambda: None, lambda: seen.append(len(wire.shown))]
    assert tapmain._run_durable_loop(config, storage) == 0
    assert seen == [1] and len(wire.shown) == 1  # the pass came well before its 60 s
    (line,), reason = wire.shown[0]
    assert line["raw"]["message"]["content"] == f"id {KEY}" and reason == "a fixture"
    batches = "".join(body.decode() for body in wire.accepted.values())
    assert KEY not in batches and "id <redacted:github-token>" in batches


def test_a_chat_turned_off_sends_nothing(chat):
    config, storage, wire, steps = chat

    def turn_off():
        capture_gate.sessions_dir().mkdir(parents=True, exist_ok=True)
        (capture_gate.sessions_dir() / f"{config.session_id}.state").write_text("off\n")
        _ask(config.session_id)

    steps += [turn_off, lambda: None, lambda: None]
    assert tapmain._run_durable_loop(config, storage) == 0
    assert wire.shown == []


def test_an_ask_the_server_is_down_for_waits_like_a_batch(chat):
    """A pass at once for the ask, then one each 60 s, as without it: not one a second."""
    config, storage, wire, steps = chat
    tries = []

    def go_down():
        wire.post = lambda _body: tries.append(1) or (0, {})
        with config.transcript_path.open("a") as handle:
            handle.write(json.dumps({"type": "user", "sessionId": config.session_id,
                                     "message": {"role": "user", "content": "more"}}) + "\n")
        _ask(config.session_id)

    steps += [go_down] + [lambda: None] * 300
    assert tapmain._run_durable_loop(config, storage) == 0
    assert 2 <= len(tries) <= 300 // 60 + 2 and wire.shown == []

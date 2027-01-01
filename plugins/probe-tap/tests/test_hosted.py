"""The tap's recorder hosted by the Probe service (plan A2, D2, D3, D39).

The loop itself runs every `test_durable_runtime` test under both hosts; these
pin what only the hosted one has: its environment per thread, `stop` (finish)
against `pause` (leave for the next service), the live claim (one recorder
per session), the environment the service is given, and the fallback to
`tap watch` whenever the service cannot record.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest

from tap import config as cfg
from tap import handback, hosted, record_client, threadenv
from tap import main as tapmain
from tap import start as tap_start
from tap.transcripts.journal import DeliveryPending, Journal, ReconciliationRequired, SessionDeleted
from tap.transcripts.journal import journal as journal_module
from tests.test_durable_runtime import _hosted, setup  # noqa: F401 -- the fixture

# -- one environment per thread ---------------------------------------------------


def test_a_session_thread_sees_only_its_own_environment(monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ)
    monkeypatch.setenv("PROBE_TEST_PROCESS_ONLY", "process")
    environ = threadenv.install()
    seen = {}

    def session(name):
        with environ.session({"PROBE_TEST_NAME": name, "HOME": f"/h/{name}"}):
            os.environ["PROBE_TEST_WRITTEN"] = name
            time.sleep(0.05)  # both threads inside their sessions at once
            seen[name] = (
                os.environ.get("PROBE_TEST_NAME"),
                os.getenv("HOME"),
                os.environ.get("PROBE_TEST_WRITTEN"),
                "PROBE_TEST_PROCESS_ONLY" in os.environ,
                dict(os.environ.copy()),
            )

    threads = [threading.Thread(target=session, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen["a"][:4] == ("a", "/h/a", "a", False)
    assert seen["b"][:4] == ("b", "/h/b", "b", False)
    assert seen["a"][4] == {"PROBE_TEST_NAME": "a", "HOME": "/h/a", "PROBE_TEST_WRITTEN": "a"}
    # The process's own environment is untouched, and other threads still see it.
    assert os.environ.get("PROBE_TEST_PROCESS_ONLY") == "process"
    assert "PROBE_TEST_WRITTEN" not in os.environ
    assert threadenv.install() is environ  # once per process


# -- stop finishes, pause leaves ----------------------------------------------------


def _ticks(monkeypatch, n, then):
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        if count >= n:
            then()

    monkeypatch.setattr(tapmain.time, "sleep", sleep)


def test_a_beat_stamps_the_recorder_s_progress():
    """The Probe service reads it: a hosted recorder whose beat is old while its
    agent runs is stalled (crash-report plan, review #12)."""
    controls = hosted.Controls()
    assert controls.beaten is None
    before = time.monotonic()
    controls.beat()
    assert before <= controls.beaten <= time.monotonic()


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_the_hosted_loop_beats_on_every_pass_and_each_second_it_waits(setup, monkeypatch):
    config, storage, _wire = setup
    beats: list = []
    config.beat = lambda: beats.append(time.monotonic())
    _ticks(monkeypatch, 4, lambda: config.stop.set())
    assert tapmain._run_durable_loop(config, storage) == 0
    assert len(beats) >= 4, "at the passes, and while it sleeps between them"


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_the_hosted_loop_beats_before_each_session_and_batch_it_sends(setup, monkeypatch):
    """Delta review #3: one pass may send 64 sessions' batches, each behind HTTP
    timeouts; a beat per pass alone made a slow server read as every recorder
    stalled. Each batch's delivery comes after a beat of its own."""
    from tap.transcripts.journal import Journal

    config, storage, _wire = setup
    beats: list = []
    config.beat = lambda: beats.append(time.monotonic())
    seen: list = []
    deliver = Journal.deliver

    def counted(self, *args, **kwargs):
        seen.append(len(beats))
        return deliver(self, *args, **kwargs)

    monkeypatch.setattr(Journal, "deliver", counted)
    _ticks(monkeypatch, 2, lambda: config.stop.set())
    assert tapmain._run_durable_loop(config, storage) == 0
    assert seen, "something was delivered"
    first_pass_beat = 1
    assert all(n > first_pass_beat for n in seen), "a beat for the session and its batch, not only the pass's"
    assert len(beats) >= len(seen) + 2


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_stop_finishes_the_session_with_its_finalize(setup, monkeypatch):
    config, storage, wire = setup
    _ticks(monkeypatch, 3, lambda: config.stop.set())
    assert tapmain._run_durable_loop(config, storage) == 0
    batches = [json.loads(body) for body in wire.accepted.values()]
    assert batches and batches[-1]["finalize"] is True


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_pause_leaves_without_finishing_and_lets_go_of_the_session(setup, monkeypatch):
    """A service restart: no FINALIZE (the session goes on), the daemon worker
    is left running (its next supervisor asks it to hand over), and the live
    claim is released so the next service's recorder can take the session."""
    config, storage, wire = setup
    stopped = []
    monkeypatch.setattr(tapmain.Supervisor, "stop", lambda self: stopped.append(True))
    _ticks(monkeypatch, 3, lambda: config.pause.set())
    assert tapmain._run_durable_loop(config, storage) == 0
    batches = [json.loads(body) for body in wire.accepted.values()]
    assert batches, "what was there was delivered"
    assert not any(b.get("finalize") for b in batches)
    assert stopped == []
    journal = Journal(wire.base_url, "synthetic", "claude_code")
    try:
        assert journal.get(config.session_id)["finalized"] is not True
        assert journal.claim_live(config.session_id), "the paused recorder still holds the session"
    finally:
        journal.close()


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_a_session_another_recorder_holds_is_left_to_it(setup, monkeypatch):
    """D39: the session's own `tap watch` (any other live recorder) still holds
    the journal's claim: the hosted loop returns at once and records nothing,
    and never says it holds the claim (the service's `recording` reads it)."""
    config, storage, wire = setup
    published = []
    config.claimed = published.append
    holder = Journal(wire.base_url, "synthetic", "claude_code")
    try:
        assert holder.claim_live(config.session_id)
        _ticks(monkeypatch, 50, lambda: config.stop.set())
        assert tapmain._run_durable_loop(config, storage) == 0
        assert wire.accepted == {}
        assert not any(published), "never published a folder"
    finally:
        holder.close()


@pytest.mark.parametrize("setup", ["hosted"], indirect=True)
def test_the_hosted_loop_says_while_it_holds_the_sessions_claim(setup, monkeypatch):
    """`claimed` carries the journal folder from the moment the loop holds its live
    claim until it lets go of it (None): the service's recorder row reports it as `recording`
    (a thread alive in its retry wait records nothing)."""
    config, storage, wire = setup
    seen = []
    published = []
    config.claimed = published.append

    def sleep(_seconds):
        seen.append(bool(published) and published[-1] is not None)
        if len(seen) >= 2:
            config.stop.set()

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    assert seen and all(seen), "held while it recorded"
    assert published[-1] is None, "let go of when the loop returned"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_just_started_sessions_claim_is_held_before_its_first_upload_tick(setup, monkeypatch):
    """Live run 39936954062: a session's transcript has no line yet when its
    recorder starts, so it cannot prove its identity; the claim used to wait
    for that, a sync interval later (~60 s of `recording: false`). The
    journal's account comes from the server's receipts alone: the claim (and,
    hosted, its publication) comes on the first pass."""
    config, storage, wire = setup
    config.transcript_path.write_text("")  # nothing written yet
    published = []
    config.claimed = published.append
    at_first_tick = {}

    def sleep(_seconds):
        if not at_first_tick:
            at_first_tick["published"] = list(published)
            other = Journal(wire.base_url, "synthetic", "claude_code")
            try:
                at_first_tick["free"] = other.claim_live(config.session_id)
            finally:
                other.close()
            # The session's first line, then its end: the same recorder records it.
            config.transcript_path.write_text(json.dumps(
                dict(type="user", sessionId=config.session_id, message=dict(role="user", content="first"))) + "\n")
        if getattr(config, "stop", None) is not None:
            config.stop.set()
        else:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    assert at_first_tick["free"] is False, "the claim is held from the first pass"
    if getattr(config, "stop", None) is not None:
        assert at_first_tick["published"] and at_first_tick["published"][-1], "and says so, hosted"
    batches = [json.loads(body) for body in wire.accepted.values()]
    assert [e["line_no"] for b in batches for e in b.get("events", [])] == [0]
    assert batches[-1]["finalize"] is True


@pytest.mark.parametrize("reserved", [True, False], ids=["reserved", "fresh"])
@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_transcript_that_is_another_sessions_is_never_uploaded_and_its_claim_goes(setup, monkeypatch, reserved):
    """Codex on 59ac0c431: the claim came before the identity check, and a
    journal that already held the session's reservation (an empty acknowledged
    prefix) skipped the check on later passes, so SessionEnd uploaded another
    session's transcript, FINALIZE included, under this session's id. Nothing
    is staged before the transcript proves it is this session's, and a proven
    mismatch lets go of the claim, so the right recorder can take it."""
    config, storage, wire = setup
    config.transcript_path.write_text("")
    if reserved:
        journal = Journal(wire.base_url, "synthetic", "claude_code")
        try:
            journal.ensure(config.session_id, config.transcript_path, wire.receipts(config.session_id),
                           historical=False)
        finally:
            journal.close()
    other = str(uuid4())
    config.transcript_path.write_text("".join(json.dumps(
        dict(type="user", sessionId=other, message=dict(role="user", content=f"not yours {i}"))) + "\n"
        for i in range(2)))
    published = []
    config.claimed = published.append
    waited = []
    config.waiting = waited.append
    free = []

    def sleep(_seconds):
        if not free:
            probe = Journal(wire.base_url, "synthetic", "claude_code")
            try:
                free.append(probe.claim_live(config.session_id))
            finally:
                probe.close()
        if len(free) == 1:
            free.append("ended")
            if getattr(config, "stop", None) is not None:
                config.stop.set()
            else:
                tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    assert wire.accepted == {}, "nothing of another session's transcript left the machine"
    assert free[0] is True, "the claim was let go once the mismatch was proven"
    assert not published or published[-1] is None
    assert {"text": hosted.WAITING_OTHER_CHAT, "other": other} in waited, "and names the chat its transcript is"
    assert waited[-1] is None, "said no more once the loop returned"


# -- why a recorder holds no claim (`Controls.waiting`) ---------------------------------


def _line(sid: object, text: str) -> str:
    return json.dumps(dict(type="user", sessionId=sid, message=dict(role="user", content=text))) + "\n"


def _stop_loop(config) -> None:
    if getattr(config, "stop", None) is not None:
        config.stop.set()
    else:
        tapmain._shutdown_requested = True


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_reason_goes_once_the_transcript_proves_ours_and_the_claim_is_taken(setup, monkeypatch):
    """Another chat's transcript, then this chat's turn written on it: the reason is cleared as the
    claim is taken, and its words were recorded under this session."""
    config, storage, wire = setup
    other = str(uuid4())
    config.transcript_path.write_text(_line(other, "not yours"))
    events = []
    config.claimed = lambda folder: events.append(("claim", folder))
    config.waiting = lambda reason: events.append(("waiting", reason))
    sleeps = []

    def sleep(_seconds):
        sleeps.append(1)
        if len(sleeps) == 1:
            with config.transcript_path.open("a") as handle:
                handle.write(_line(config.session_id, "mine"))
        elif any(kind == "claim" and value for kind, value in events) or len(sleeps) > 8:
            _stop_loop(config)

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    reason = {"text": hosted.WAITING_OTHER_CHAT, "other": other}
    waits = [value for kind, value in events if kind == "waiting"]
    assert reason in waits
    claimed_at = next(i for i, (kind, value) in enumerate(events) if kind == "claim" and value
                      and i > events.index(("waiting", reason)))
    assert events[claimed_at + 1] == ("waiting", None), "cleared as the claim was taken"
    assert waits[-1] is None
    assert wire.accepted, "recorded once the transcript proved ours"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_server_failure_once_the_transcript_proves_ours_replaces_the_other_chat_reason(setup, monkeypatch):
    """Let go for another chat's transcript, then the transcript proves ours while the server fails:
    the row names the server, not the other chat (the claim was let go, the journal kept)."""
    config, storage, wire = setup
    other = str(uuid4())
    config.transcript_path.write_text(_line(other, "not yours"))
    waited = []
    config.waiting = waited.append
    receipts, calls = wire.receipts, []

    def failing_later(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise DeliveryPending("stream receipts unavailable (http 503)",
                                  safe_message="HTTP 503: transcript request was not accepted")
        return receipts(*args, **kwargs)

    monkeypatch.setattr(wire, "receipts", failing_later)
    sleeps = []

    def sleep(_seconds):
        sleeps.append(1)
        if len(sleeps) == 1:
            with config.transcript_path.open("a") as handle:
                handle.write(_line(config.session_id, "mine"))
        elif len(sleeps) > 2:
            _stop_loop(config)

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    tapmain._run_durable_loop(config, storage)
    said = [reason for reason in waited if reason is not None]
    assert said[0] == {"text": hosted.WAITING_OTHER_CHAT, "other": other}
    assert said[-1] == {"text": f"{hosted.WAITING_SERVER} (HTTP 503: transcript request was not accepted)",
                        "other": None}


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_transcript_that_names_no_chat_any_more_leaves_no_stale_reason(setup, monkeypatch):
    config, storage, _wire = setup
    other = str(uuid4())
    config.transcript_path.write_text(_line(other, "not yours"))
    waited, seen = [], []
    config.waiting = waited.append

    def sleep(_seconds):
        seen.append(waited[-1] if waited else None)
        if len(seen) == 1:
            config.transcript_path.write_text(json.dumps({"type": "summary", "summary": "x"}) + "\n")
        else:
            _stop_loop(config)

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    tapmain._run_durable_loop(config, storage)
    assert seen[0] == {"text": hosted.WAITING_OTHER_CHAT, "other": other}
    assert seen[1] is None, "the transcript names no chat now: nothing stale is said"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_transcript_naming_a_malformed_id_says_another_chat_with_no_id(setup, monkeypatch):
    config, storage, wire = setup
    config.transcript_path.write_text(_line("not-a-uuid", "whose?"))
    waited = []
    config.waiting = waited.append
    monkeypatch.setattr(tapmain.time, "sleep", lambda _seconds: _stop_loop(config))
    assert tapmain._run_durable_loop(config, storage) == 0
    assert {"text": hosted.WAITING_OTHER_CHAT, "other": None} in waited
    assert waited[-1] is None and wire.accepted == {}


def test_the_named_chat_is_a_normalized_uuid_or_none(tmp_path):
    """Never a raw object from the file: an id in any UUID spelling reads lowercase and hyphenated;
    headers that disagree name no one."""
    from tap.transcripts.session_identity import IdentityMismatch, validate_identity

    sid, other, third = (str(uuid4()) for _ in range(3))
    claude = tmp_path / "claude.jsonl"
    claude.write_text(_line(other.upper().replace("-", ""), "x"))
    with pytest.raises(IdentityMismatch) as found:
        validate_identity(claude, "claude_code", sid)
    assert found.value.other == other
    for bad in (["a", "list"], 42, "not-a-uuid"):
        claude.write_text(_line(bad, "x"))
        with pytest.raises(IdentityMismatch) as found:
            validate_identity(claude, "claude_code", sid)
        assert found.value.other is None
    codex = tmp_path / "codex.jsonl"
    codex.write_text("".join(json.dumps({"type": "session_meta", "payload": {"id": i, "cwd": "/w"}}) + "\n"
                             for i in (sid, third)))
    with pytest.raises(IdentityMismatch, match="conflicting") as found:
        validate_identity(codex, "codex", sid)
    assert found.value.other is None


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (lambda: DeliveryPending("stream receipts unavailable (http 503)",
                                 safe_message="HTTP 503: transcript request was not accepted"),
         "HTTP 503: transcript request was not accepted"),
        (lambda: DeliveryPending("stream receipts unavailable at /private/path"), "DeliveryPending"),
    ],
    ids=["safe-message", "no-safe-message-says-only-its-class"],
)
@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_receipts_failing_before_the_first_claim_says_the_server(setup, monkeypatch, error, said):
    config, storage, wire = setup
    waited = []
    config.waiting = waited.append

    def receipts(*_args, **_kwargs):
        raise error()

    monkeypatch.setattr(wire, "receipts", receipts)
    seen = []

    def sleep(_seconds):
        seen.append(waited[-1] if waited else None)
        _stop_loop(config)

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    tapmain._run_durable_loop(config, storage)
    assert seen[0] == {"text": f"{hosted.WAITING_SERVER} ({said})", "other": None}
    assert waited[-1] is None, "cleared at the loop's exit"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
@pytest.mark.parametrize(
    ("where", "error"),
    [
        pytest.param("open", sqlite3.OperationalError("unable to open database file"), id="journal-will-not-open"),
        pytest.param("open", ReconciliationRequired("unsupported transcript journal version; state preserved"),
                     id="journal-version-unsupported"),
        pytest.param("claim", OSError("[Errno 24] Too many open files"), id="claim-lock-fails"),
    ],
)
def test_a_local_failure_at_the_claim_says_local_storage_not_the_server(setup, monkeypatch, where, error):
    """The server's receipts came; this machine's journal failed at the claim, whatever the error's
    class (a version it cannot read raises the server's class): not the server's fault (PR 5408)."""
    config, storage, _wire = setup
    waited = []
    config.waiting = waited.append

    def fail(*_args, **_kwargs):
        raise error

    if where == "open":
        monkeypatch.setattr(tapmain, "Journal", fail)
    else:
        monkeypatch.setattr(Journal, "claim_live", fail)
    monkeypatch.setattr(tapmain.time, "sleep", lambda _seconds: _stop_loop(config))
    tapmain._run_durable_loop(config, storage)
    assert waited[0] == {"text": f"{hosted.WAITING_LOCAL} ({type(error).__name__})", "other": None}
    assert waited[-1] is None


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_locked_journal_names_the_database_error_and_is_tried_again_soon(setup, monkeypatch):
    """Another process holds the lock past the wait: the reason is SQLite's own name for it, no path or
    message, and the claim comes SOON_S later, not at the next minute."""
    config, storage, wire = setup
    config.active_interval_s, config.idle_interval_s = 60, 300
    waited, slept = [], []
    config.waiting = waited.append
    monkeypatch.setattr(journal_module, "LOCK_WAIT_S", 0.05)
    made = Journal(wire.base_url, "synthetic", wire.source)
    made.close()
    made.db_path.unlink()
    holder = sqlite3.connect(made.db_path, isolation_level=None, check_same_thread=False)
    holder.execute("PRAGMA journal_mode=WAL")
    holder.execute("BEGIN IMMEDIATE")

    def sleep(seconds):
        slept.append(seconds)
        if holder.in_transaction:
            holder.execute("ROLLBACK")
        if waited[-1] is None:
            _stop_loop(config)

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    try:
        assert tapmain._run_durable_loop(config, storage) == 0
    finally:
        holder.close()
    assert waited[0] == {"text": f"{hosted.WAITING_LOCAL} (SQLITE_BUSY)", "other": None}
    assert waited[1] is None and wire.accepted, "the next pass claimed it and recorded"
    assert sum(slept) <= handback.SOON_S + 1


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
@pytest.mark.parametrize("is_resumed", [False, True], ids=["new-chat", "resumed-chat"])
def test_a_journal_that_opens_but_takes_no_write_is_a_failed_claim_too(setup, monkeypatch, is_resumed):
    """An up-to-date journal opens under another process's lock, and its first write fails: the claim is let
    go of, the reason said, and the next try SOON_S later takes the claim again before it sends anything."""
    config, storage, wire = setup
    config.active_interval_s, config.idle_interval_s = 60, 300
    said, slept, held = [], [], []
    config.waiting = lambda reason: said.append(reason and reason["text"])
    config.claimed = lambda folder: said.append("claimed" if folder else "let go")
    monkeypatch.setattr(journal_module, "LOCK_WAIT_S", 0.05)
    made = Journal(wire.base_url, "synthetic", wire.source)
    if is_resumed:
        made.ensure(config.session_id, config.transcript_path, wire.receipts(config.session_id), historical=False,
                    cwd=str(config.cwd))
    made.close()
    holder = sqlite3.connect(made.db_path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    post = wire.post

    def post_while_held(body):
        other = Journal(wire.base_url, "synthetic", wire.source)
        held.append(not other.claim_live(config.session_id))
        other.close()
        return post(body)

    def sleep(seconds):
        slept.append(seconds)
        if holder.in_transaction:
            holder.execute("ROLLBACK")
        if wire.accepted or sum(slept) > 1000:
            _stop_loop(config)

    monkeypatch.setattr(wire, "post", post_while_held)
    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    try:
        assert tapmain._run_durable_loop(config, storage) == 0
    finally:
        holder.close()
    assert said[:5] == ["claimed", None, "let go", f"{hosted.WAITING_LOCAL} (SQLITE_BUSY)", "claimed"]
    assert held and all(held), "nothing is sent without the claim"
    assert sum(slept) <= handback.SOON_S + 1


@pytest.mark.parametrize("setup", ["watch"], indirect=True)
def test_a_chat_that_ends_off_after_its_write_was_refused_is_still_finished(setup, monkeypatch):
    """The claim was let go of, but the ending pass still sends what was recorded while on, and finalizes it."""
    config, storage, wire = setup
    ended, ensure = [], Journal.ensure

    def refused_at_first(self, *args, **kwargs):
        if not ended:
            raise sqlite3.OperationalError("database is locked")
        return ensure(self, *args, **kwargs)

    def sleep(_seconds):
        ended.append(True)  # Probe goes off and the chat ends before the next try
        _stop_loop(config)

    monkeypatch.setattr(Journal, "ensure", refused_at_first)
    monkeypatch.setenv("XDG_STATE_HOME", str(config.cwd / "state"))  # where its off stretch is written
    monkeypatch.setattr(tapmain.capture_gate, "is_off", lambda _sid: bool(ended))
    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    sent = [json.loads(body) for body in wire.accepted.values()]
    assert "turn 2" in json.dumps(sent) and sent[-1]["finalize"] is True


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_chat_deleted_after_its_write_was_refused_is_dropped_and_the_others_go_on(setup, monkeypatch):
    config, storage, wire = setup
    other = config.transcript_path.with_name(f"{uuid4()}.jsonl")
    other.write_text(config.transcript_path.read_text().replace(config.session_id, other.stem))
    made = Journal(wire.base_url, "synthetic", wire.source)
    for path in (config.transcript_path, other):
        made.ensure(path.stem, path, wire.receipts(path.stem), historical=False, cwd=str(config.cwd))
    made.stage(config.session_id, cwd=config.cwd)
    made.close()
    refused, passes, receipts = [], [], wire.receipts

    def refuse(self, *_args, **_kwargs):
        refused.append(1)
        raise sqlite3.OperationalError("database is locked")

    def deleted_later(session_id, **page):
        if session_id == config.session_id and refused:
            raise SessionDeleted(session_id)
        return receipts(session_id, **page)

    def sleep(_seconds):
        passes.append(1)
        if wire.accepted or len(passes) > 1000:
            _stop_loop(config)

    monkeypatch.setattr(Journal, "ensure", refuse)
    monkeypatch.setattr(wire, "receipts", deleted_later)
    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    after = Journal(wire.base_url, "synthetic", wire.source)
    assert after.is_deleted(config.session_id) and after.pending(config.session_id) is None
    after.close()
    assert {session_id for session_id, _seq in wire.accepted} == {other.stem}


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_storage_that_stays_broken_is_tried_soon_only_for_a_while(setup, monkeypatch):
    config, storage, _wire = setup
    config.active_interval_s, config.idle_interval_s = 60, 300
    now, tries = [0.0], []

    def fail(*_args, **_kwargs):
        tries.append(now[0])
        raise sqlite3.OperationalError("unable to open database file")

    def sleep(seconds):
        now[0] += seconds
        if now[0] > handback.SOON_FOR_S + 1000:
            _stop_loop(config)

    monkeypatch.setattr(tapmain, "Journal", fail)
    # Its `lsof` is waited for with the same `time.sleep`, which would move this clock.
    monkeypatch.setattr(tapmain, "_transcript_has_active_reader", lambda _path: None)
    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    tapmain._run_durable_loop(config, storage)
    gaps = [later - earlier for earlier, later in itertools.pairwise(tries)]
    soon = int(handback.SOON_FOR_S / handback.SOON_S)
    assert gaps[:soon] == [handback.SOON_S] * soon
    assert gaps[soon:soon + 3] == [60, 300, 300], "then the cadence it always had"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_later_failure_outside_the_claim_names_no_reason(setup, monkeypatch):
    """A pass failing before any claim step says nothing, not the last claim's reason nor local storage."""
    config, storage, wire = setup
    waited, passes = [], []
    config.waiting = waited.append

    def no_receipts(*_args, **_kwargs):
        raise DeliveryPending("stream receipts unavailable (http 503)",
                              safe_message="HTTP 503: transcript request was not accepted")

    verdict = tapmain.capture_gate.verdict

    def failing_later(*args, **kwargs):
        if passes:
            raise OSError("[Errno 5] Input/output error")
        return verdict(*args, **kwargs)

    def sleep(_seconds):
        passes.append(1)
        if len(passes) > 1:
            _stop_loop(config)

    monkeypatch.setattr(wire, "receipts", no_receipts)
    monkeypatch.setattr(tapmain.capture_gate, "verdict", failing_later)
    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    tapmain._run_durable_loop(config, storage)
    assert waited[0] == {"text": f"{hosted.WAITING_SERVER} (HTTP 503: transcript request was not accepted)",
                         "other": None}
    assert waited[1] is None, "the second pass failed outside the claim: no reason"


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_ingestion_switched_off_before_any_claim_says_so(setup, monkeypatch):
    config, storage, _wire = setup
    waited = []
    config.waiting = waited.append
    monkeypatch.setattr(tapmain.killswitch, "is_ingestion_enabled", lambda **kw: (False, "maintenance"))
    monkeypatch.setattr(tapmain.time, "sleep", lambda _seconds: _stop_loop(config))
    assert tapmain._run_durable_loop(config, storage) == 0
    assert waited[0] == {"text": hosted.WAITING_INGESTION_OFF, "other": None} and waited[-1] is None


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_a_session_deleted_before_any_claim_says_so(setup, monkeypatch):
    config, storage, wire = setup
    waited = []
    config.waiting = waited.append

    def receipts(session_id, **_page):
        raise SessionDeleted(session_id)

    monkeypatch.setattr(wire, "receipts", receipts)
    monkeypatch.setattr(tapmain.time, "sleep", lambda _seconds: _stop_loop(config))
    assert tapmain._run_durable_loop(config, storage) == 0
    assert {"text": hosted.WAITING_DELETED, "other": None} in waited and waited[-1] is None


@pytest.mark.parametrize("setup", ["hosted", "watch"], indirect=True)
def test_off_by_its_own_check_before_any_claim_says_so(setup, monkeypatch):
    """The loop's own gate says off before anything of it was staged: no claim, and it says why
    (the service's row may not say `off`), never a silent idle recorder."""
    config, storage, wire = setup
    waited = []
    config.waiting = waited.append

    def no_receipts(*_args, **_kwargs):
        raise AssertionError("off before any claim: nothing is asked of the server")

    monkeypatch.setattr(wire, "receipts", no_receipts)
    monkeypatch.setattr(tapmain.capture_gate, "verdict", lambda _sid: tapmain.capture_gate.Verdict(True, []))
    monkeypatch.setattr(tapmain.time, "sleep", lambda _seconds: _stop_loop(config))
    assert tapmain._run_durable_loop(config, storage) == 0
    assert waited[0] == {"text": hosted.WAITING_OFF_HERE, "other": None}


def test_the_waiting_lines_are_the_ones_the_service_and_the_server_read():
    """Pinned: the service builds `last` from these, and the server's bug report
    (`app/ops/diagnostics/manual_report.py`) knows their beginnings."""
    assert hosted.WAITING_OTHER_CHAT == "its transcript names another chat"
    assert hosted.WAITING_SERVER == "cannot get the session from Probe's server"
    assert hosted.WAITING_LOCAL == "cannot use its local storage"
    assert hosted.WAITING_INGESTION_OFF == "Probe ingestion is off"
    assert hosted.WAITING_DELETED == "deleted at the customer's request"
    assert hosted.WAITING_OFF_HERE == "Probe is off for it by its own check"
    assert hosted.WAITING_REWRITTEN == "its transcript changed after Probe read it"
    assert hosted.WAITING_NO_ROLLOUT == "its Codex rollout has not appeared yet"
    controls = hosted.Controls()
    assert controls.waiting is None
    controls.set_waiting({"text": hosted.WAITING_INGESTION_OFF, "other": None})
    assert controls.waiting == {"text": "Probe ingestion is off", "other": None}


# -- hosted.record ---------------------------------------------------------------------


def _session(tmp_path, sid="s-1", **env):
    return {
        "sid": sid, "cwd": str(tmp_path), "transcript": str(tmp_path / f"{sid}.jsonl"), "transcript_dir": None,
        "env": {"PROBE_RESEARCH_TAP_PLUGIN_DIR": str(tmp_path / "plugin"), **env},
    }


@pytest.mark.parametrize(
    ("behaviour", "outcome"),
    [("stop", hosted.ENDED), ("pause", hosted.PAUSED), ("return", hosted.STOPPED), ("raise", hosted.FAILED),
     ("exit", hosted.FAILED)],
)
def test_record_says_how_the_loop_ended(tmp_path, monkeypatch, behaviour, outcome):
    monkeypatch.setattr(os, "environ", os.environ)
    controls = hosted.Controls()
    seen = {}

    def fake_main(argv, *, hosted=None):
        assert hosted is controls
        seen["argv"] = argv
        seen["plugin_dir"] = os.environ.get("PROBE_RESEARCH_TAP_PLUGIN_DIR")
        tapmain.log.info("a line from the loop")
        if behaviour == "stop":
            controls.stop.set()
        elif behaviour == "pause":
            controls.pause.set()
        elif behaviour == "raise":
            raise RuntimeError("boom")
        elif behaviour == "exit":
            raise SystemExit(2)
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    result = []
    thread = threading.Thread(target=lambda: result.append(hosted.record(_session(tmp_path), controls)))
    thread.start()
    thread.join(10)
    assert result[0][0] == outcome
    assert seen["argv"][:4] == ["--session-id", "s-1", "--cwd", str(tmp_path)]
    assert seen["plugin_dir"] == str(tmp_path / "plugin")
    # Its records went to the session's own log, as `tap watch` writes them.
    assert "a line from the loop" in (tmp_path / "plugin" / "logs" / "s-1.log").read_text()


def test_two_sessions_log_to_their_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ)
    barrier = threading.Barrier(2)

    def fake_main(argv, *, hosted=None):
        sid = argv[1]
        barrier.wait(5)
        for _ in range(20):
            tapmain.log.info("line of %s", sid)
        hosted.stop.set()
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    threads = [
        threading.Thread(target=hosted.record, args=(_session(tmp_path, sid), hosted.Controls())) for sid in ("a", "b")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    for sid, other in (("a", "b"), ("b", "a")):
        text = (tmp_path / "plugin" / "logs" / f"{sid}.log").read_text()
        assert text.count(f"line of {sid}") == 20 and f"line of {other}" not in text


# -- what the service is given -------------------------------------------------------------


def test_the_service_is_given_only_what_a_recorder_reads():
    env = record_client.tap_env({
        "HOME": "/h", "PATH": "/bin", "PROBE_INGEST_TOKEN": "t", "CLAUDE_CONFIG_DIR": "/c", "PLUGIN_ROOT": "/r",
        "HTTPS_PROXY": "http://p", "XDG_STATE_HOME": "/s", "CODEX_HOME": "/x",
        "ANTHROPIC_API_KEY": "secret", "OPENAI_API_KEY": "secret", "AWS_SECRET_ACCESS_KEY": "secret",
        "GITHUB_TOKEN": "secret", "SSH_AUTH_SOCK": "/agent",
        # An agent's own credentials share the prefixes, and never go (they would be kept on disk).
        "CLAUDE_CODE_OAUTH_TOKEN": "secret", "CODEX_API_KEY": "secret", "KIMI_API_KEY": "secret",
        "PI_API_KEY": "secret", "CLAUDE_CODE_SESSION_ID": "s",
        # Probe's own do: the tap's token overrides, the daemon's key.
        "PRBE_CODEX_TAP_TOKEN": "t", "PROBE_DAEMON_KEY": "k",
    })
    assert set(env) == {
        "HOME", "PATH", "PROBE_INGEST_TOKEN", "CLAUDE_CONFIG_DIR", "PLUGIN_ROOT", "HTTPS_PROXY", "XDG_STATE_HOME",
        "CODEX_HOME", "CLAUDE_CODE_SESSION_ID", "PRBE_CODEX_TAP_TOKEN", "PROBE_DAEMON_KEY",
    }


def _args(tmp_path, sid="s-1"):
    return argparse.Namespace(session_id=sid, cwd=str(tmp_path), transcript=str(tmp_path / "t.jsonl"),
                              transcript_dir=None, plugin_root=str(tmp_path))


def test_record_asks_again_after_a_restart_onto_this_tap_and_names_the_service(tmp_path, monkeypatch):
    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    monkeypatch.setattr(record_client.time, "sleep", lambda _s: None)
    answers = [{"recording": False, "restart": True}, {"recording": True, "started": True, "pid": os.getpid()}]
    calls = []

    def call(method, params, *, deadline, start=False):
        calls.append((method, params, start))
        return answers.pop(0)

    monkeypatch.setattr(record_client, "_call", call)
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: tmp_path / f"{sid}.hosted")
    assert record_client.record(_args(tmp_path)) == 0
    assert [c[0] for c in calls] == ["session.record", "session.record"]
    params = calls[0][1]
    assert params["sid"] == "s-1" and params["tap_version"] and params["tap_root"] == str(tmp_path)
    assert params["transcript"] == str(tmp_path / "t.jsonl") and isinstance(params["env"], dict)
    marker = tmp_path / "s-1.hosted"
    assert marker.read_text() == str(os.getpid())
    if os.name != "nt":  # POSIX modes (Windows: the temp folder is the user's own)
        assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    assert record_client.hosted_pid("s-1") is None, "a pytest process is no Probe service"


@pytest.mark.parametrize("answer", [None, {"recording": False, "reason": "no_owner"}, {"recording": False, "restart": True}])
def test_anything_but_recording_means_tap_watch(tmp_path, monkeypatch, answer):
    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    monkeypatch.setattr(record_client, "TOTAL_S", 0.2)
    monkeypatch.setattr(record_client, "_call", lambda *a, **k: answer)
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: tmp_path / f"{sid}.hosted")
    assert record_client.record(_args(tmp_path)) == 1
    assert not (tmp_path / "s-1.hosted").exists()


@pytest.mark.parametrize(("answer", "said"), [
    ({"recording": False, "reason": "no_owner"},
     "did not record session s-1: no_owner (no agent process was found above this hook)"),
    ({"recording": False, "reason": "something_new"},
     "did not record session s-1: something_new (the service gave no more detail)"),
    ({"recording": False}, ""),
])
def test_a_refused_record_logs_its_reason(tmp_path, monkeypatch, capsys, answer, said):
    """The hook appends `tap record`'s stderr to the tap log: a refusal says why (11-09);
    an answer with no reason says nothing."""
    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    monkeypatch.setattr(record_client, "_call", lambda *a, **k: answer)
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: tmp_path / f"{sid}.hosted")
    assert record_client.try_record(_args(tmp_path)) is False
    err = capsys.readouterr().err
    assert said in err if said else err == ""


@pytest.mark.parametrize("ensured", ["unavailable", "confined", "uninstalling", "backoff"])
def test_no_service_coming_is_never_waited_for(monkeypatch, ensured):
    """`ensure`'s answer decides (M7): with none coming, `record` asks no more and returns at once."""
    from tap.service import client

    connects = []
    monkeypatch.setattr(client, "connect", lambda timeout: connects.append(timeout))
    monkeypatch.setattr(client, "ensure", lambda: ensured)
    started = time.monotonic()
    assert record_client._connection(True, time.monotonic() + 5) is None
    assert time.monotonic() - started < 0.5 and len(connects) == 1


def test_record_never_waits_past_its_callers_budget(tmp_path, monkeypatch):
    """The prompt's heal (a 5s hook) asks `--within 3`: a service that is coming and never answers
    holds it no longer than that."""
    from tap.service import client

    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    monkeypatch.setattr(client, "connect", lambda timeout: None)
    monkeypatch.setattr(client, "ensure", lambda: "spawned")
    started = time.monotonic()
    args = _args(tmp_path)
    args.within = 0.6
    assert record_client.record(args) == 1
    assert time.monotonic() - started < 1.5
    assert record_client._within(args) == 0.6 and record_client._within(_args(tmp_path)) == record_client.TOTAL_S


def test_switched_off_never_asks(tmp_path, monkeypatch):
    monkeypatch.setenv(record_client.HOSTED_ENV, "0")
    monkeypatch.setattr(record_client, "_call", lambda *a, **k: pytest.fail("asked the service"))
    assert record_client.record(_args(tmp_path)) == 1


def test_tap_start_asks_the_service_and_never_records_itself(tmp_path, monkeypatch):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("")
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(tmp_path / "plugin"))
    monkeypatch.setenv("PROBE_INGEST_TOKEN", "t")
    monkeypatch.setattr(cfg, "pid_file", lambda sid: tmp_path / f"{sid}.pid")
    monkeypatch.setattr(cfg, "shutdown_sentinel", lambda sid: tmp_path / f"{sid}.shutdown")
    monkeypatch.setattr(tap_start, "_hosted", lambda sid: None)
    asked = []
    argv = ["--session-id", "s-1", "--cwd", str(tmp_path), "--transcript", str(transcript)]
    assert tap_start.main(argv, record=lambda a: asked.append(a) or True) == 0
    assert asked and asked[0].session_id == "s-1"
    # The service could not: not recorded, and no `tap watch` of its own (service-only task 15).
    assert tap_start.main(argv, record=lambda a: False) == tap_start.EXIT_NOT_RECORDED
    assert not (tmp_path / "s-1.pid").exists()


def test_a_hosted_session_reads_as_running(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "pid_file", lambda sid: tmp_path / f"{sid}.pid")
    monkeypatch.setattr(tap_start, "_hosted", lambda sid: 4242 if sid == "s-1" else None)
    assert tap_start.daemon_state("s-1") == ("running", 4242)
    assert tap_start.daemon_state("s-2") == ("none", None)
    assert isinstance(Path, type)



def test_each_session_thread_gets_its_own_tls_trust(tmp_path, monkeypatch):
    """OpenSSL reads SSL_CERT_FILE from the process's C environment, which a
    hosted session's thread does not change: the tap builds its context from
    the thread's own (critic R2: uploads behind a TLS-intercepting proxy)."""
    import ssl

    from tap import httpclient
    from tap.transcripts import journal as session_journal

    paths = ssl.get_default_verify_paths()
    found = [c for c in (paths.cafile, paths.openssl_cafile, "/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem",
                         "/etc/pki/tls/certs/ca-bundle.crt") if c and Path(c).is_file()]
    if not found:
        pytest.skip("no CA bundle to cut one certificate from")
    text = Path(found[0]).read_text(encoding="utf-8", errors="replace")
    first = text.split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n"
    one = tmp_path / "one.pem"
    one.write_text(first[first.index("-----BEGIN CERTIFICATE-----"):], encoding="utf-8")
    monkeypatch.setattr(os, "environ", os.environ)
    environ = threadenv.install()
    seen = {}

    def session(name, env):
        with environ.session(env):
            seen[name] = (len(httpclient.tls_context().get_ca_certs()),
                          len(session_journal._env_context().get_ca_certs()))

    home = {"HOME": str(tmp_path)}  # with none, a thread's home is the account's own
    threads = [threading.Thread(target=session, args=("custom", {**home, "SSL_CERT_FILE": str(one)})),
               threading.Thread(target=session, args=("plain", home))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen["custom"] == (1, 1)
    assert seen["plain"] != (1, 1)


def test_an_ended_session_leaves_no_marker_naming_this_recorder(tmp_path, monkeypatch):
    """A resume of it records again (pi's `tap start` read a stale marker as
    "running", Codex R2)."""
    monkeypatch.setattr(os, "environ", os.environ)
    marker = tmp_path / "s-1.hosted"
    marker.write_text(str(os.getpid()))
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: marker)

    def fake_main(argv, *, hosted=None):
        hosted.stop.set()
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    out = []
    t = threading.Thread(target=lambda: out.append(hosted.record(_session(tmp_path), hosted.Controls())))
    t.start()
    t.join(10)
    assert out[0][0] == hosted.ENDED and not marker.exists()


def test_each_session_thread_reaches_the_network_through_its_own_proxy(monkeypatch):
    """urllib's default opener caches the first caller's proxies for the process;
    the tap passes a context, so each request builds its opener (and proxy
    handler) from its own thread's environment."""
    import urllib.request

    monkeypatch.setattr(os, "environ", os.environ)
    environ = threadenv.install()
    seen = {}

    def session(name, proxy):
        with environ.session({"HTTPS_PROXY": proxy}):
            handler = next(h for h in urllib.request.build_opener().handlers
                           if isinstance(h, urllib.request.ProxyHandler))
            seen[name] = handler.proxies.get("https")

    threads = [threading.Thread(target=session, args=(n, f"http://{n}.proxy:3128")) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen == {"a": "http://a.proxy:3128", "b": "http://b.proxy:3128"}


def test_a_resumed_recorder_names_its_own_service_in_the_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ)
    marker = tmp_path / "s-1.hosted"
    marker.write_text("12345")  # the last service
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: marker)
    seen = []

    def fake_main(argv, *, hosted=None):
        seen.append(marker.read_text())
        hosted.pause.set()
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    t = threading.Thread(target=hosted.record, args=(_session(tmp_path), hosted.Controls()))
    t.start()
    t.join(10)
    assert seen == [str(os.getpid())]


def test_a_hosted_loop_that_sees_the_sessions_end_says_so_on_its_stop(tmp_path, monkeypatch):
    """The service keeps a recorder for a resumed session unless it is
    finishing (`RecorderHost.record`): one that saw the shutdown sentinel is,
    whatever happens to the sentinel after (a resume clears it)."""
    import types

    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(tmp_path / "plugin"))
    sentinel = tmp_path / "s.shutdown"
    config = types.SimpleNamespace(stop=threading.Event(), shutdown_sentinel=sentinel)
    assert tapmain._shutdown_observed(config) is False
    assert not config.stop.is_set()
    sentinel.touch()
    assert tapmain._shutdown_observed(config) is True
    sentinel.unlink()
    assert config.stop.is_set() and tapmain._shutdown_observed(config) is True
    # `tap watch` has no `stop`: the sentinel alone, as before.
    watch = types.SimpleNamespace(shutdown_sentinel=sentinel)
    assert tapmain._shutdown_observed(watch) is False


@pytest.mark.parametrize("last_pass", ["first-call", "retried"])
def test_a_finishing_recorder_leaves_the_marker_a_resumed_one_wrote(tmp_path, monkeypatch, last_pass):
    """One service, two recordings of one session (D39): the finishing one and
    the fresh one a resume started, which wrote this process's pid into the
    marker. The finishing one's end must not drop it: the resumed session
    would read as recorded by nobody. Also when the finishing one's last pass
    is a RETRY (its guard calls `record` again after a failed last pass, with
    the same controls): that call is the same recording, not a newer one."""
    monkeypatch.setattr(os, "environ", os.environ)
    marker = tmp_path / "s-1.hosted"
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: marker)
    old_controls, new_controls = hosted.Controls(), hosted.Controls()
    old_running, new_started, old_may_end = threading.Event(), threading.Event(), threading.Event()

    def fake_main(argv, *, hosted=None):
        if hosted is new_controls:
            new_started.set()
            hosted.pause.set()  # the resumed one runs on; paused here to end the test
            return 0
        old_running.set()
        old_may_end.wait(10)  # the finishing one, on its last pass
        hosted.stop.set()
        if last_pass == "retried" and not getattr(fake_main, "failed_once", False):
            fake_main.failed_once = True
            raise RuntimeError("the last pass failed")  # the guard calls `record` again
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    old_out, new_out = [], []

    def finishing():
        old_out.append(hosted.record(_session(tmp_path), old_controls))
        if last_pass == "retried":
            old_out.append(hosted.record(_session(tmp_path), old_controls))  # the guard's retry

    old = threading.Thread(target=finishing)
    old.start()
    assert old_running.wait(10)
    new = threading.Thread(target=lambda: new_out.append(hosted.record(_session(tmp_path), new_controls)))
    new.start()
    assert new_started.wait(10)
    new.join(10)
    assert marker.read_text() == str(os.getpid())
    old_may_end.set()
    old.join(10)
    assert old_out[-1][0] == hosted.ENDED and new_out[0][0] == hosted.PAUSED
    if last_pass == "retried":
        assert old_out[0][0] == hosted.FAILED
    assert old_controls.generation < new_controls.generation
    assert marker.exists(), "the finishing recorder dropped the resumed one's marker"


def test_the_newest_recorder_still_drops_the_marker_when_it_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ)
    marker = tmp_path / "s-9.hosted"
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: marker)

    def fake_main(argv, *, hosted=None):
        hosted.stop.set()
        return 0

    monkeypatch.setattr(tapmain, "main", fake_main)
    for _ in range(2):  # a session recorded, ended, resumed, ended again
        out = []
        t = threading.Thread(target=lambda out=out: out.append(hosted.record(_session(tmp_path, sid="s-9"),
                                                                             hosted.Controls())))
        t.start()
        t.join(10)
        assert out[0][0] == hosted.ENDED and not marker.exists()


def test_dropping_the_marker_holds_the_numbering_lock():
    """The newest-recording check, the marker's read and its unlink are one
    step: a recording numbered in between (`_numbered`, same lock) could
    otherwise write its marker just before this one deletes it."""
    held = []

    class Marker:
        def read_text(self, encoding=None):
            held.append(hosted._STARTS_LOCK.locked())
            return str(os.getpid())

        def unlink(self):
            held.append(hosted._STARTS_LOCK.locked())

    mine = hosted._numbered("s-lock", hosted.Controls())
    hosted._drop_marker(Marker(), "s-lock", mine)
    assert held == [True, True]


def test_a_hosted_recording_refuses_a_session_id_with_a_control_character(tmp_path):
    """Service-only ROOT 2: a sid names a log file and a marker; a control character or a slash is never one."""
    from tap import hosted

    for sid in ("s\n1", "s\x1b1", "../s1"):
        outcome, detail = hosted.record({"sid": sid, "cwd": str(tmp_path), "env": {}}, None)
        assert outcome == hosted.FAILED and "session id" in detail


def test_a_hosted_recordings_log_is_never_opened_through_a_link():
    """Service-only ROOT 2: its log file is opened with O_NOFOLLOW."""
    import inspect

    from tap import hosted

    source = inspect.getsource(hosted.record)
    assert "O_NOFOLLOW" in source and "logging.FileHandler" not in source


def test_the_old_codex_wait_says_why_and_clears_when_its_rollout_appears(tmp_path):
    """A Codex that sends no `transcript_path` (an older one): the folder wait says why for as long as it
    lasts (f90d's row read `Waiting · <no reason>` for 30 min), and clears once its rollout is found."""
    said = []
    sid = "019af1c2-0000-7000-8000-00000000f90d"
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    assert tapmain._wait_for_codex_transcript(sessions, sid, poll_interval_s=0.05, max_wait_s=0.2,
                                              waiting=said.append) is None
    assert said == [{"text": hosted.WAITING_NO_ROLLOUT, "other": None}]
    rollout = sessions / "2026" / "12" / "07" / f"rollout-2026-12-07T08-06-52-{sid}_019af1c4-0000-7000-8000-000000000002.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text("{}\n")
    said.clear()
    assert tapmain._wait_for_codex_transcript(sessions, sid, poll_interval_s=0.05, max_wait_s=2,
                                              waiting=said.append) == rollout
    assert said == [{"text": hosted.WAITING_NO_ROLLOUT, "other": None}, None]


def test_a_hosted_codex_wait_that_times_out_never_ends_its_session(tmp_path, monkeypatch):
    """`tap watch` (no host) ends the session on a timeout (its shutdown sentinel); a hosted one keeps it:
    its reason stays and the service's guard looks again while its agent runs."""
    sid = "019af1c2-0000-7000-8000-00000000f91d"
    monkeypatch.setenv("PROBE_TAP_SOURCE", "codex")
    # A machine with no Probe config (CI): else `main` stops at "no ingest token" or "no backend base URL".
    monkeypatch.setattr(cfg, "load_token", lambda: "t")
    monkeypatch.setattr(cfg, "api_base_url", lambda: "https://api.test")
    monkeypatch.setattr(tapmain, "_wait_for_codex_transcript", lambda *a, **k: None)
    sentinel = cfg.shutdown_sentinel(sid)
    sentinel.unlink(missing_ok=True)
    argv = ["--session-id", sid, "--transcript-dir", str(tmp_path), "--cwd", str(tmp_path)]
    try:
        assert tapmain.main(argv, hosted=hosted.Controls()) == 0
        assert not sentinel.exists()
        assert tapmain.main(argv) == 0
        assert sentinel.exists()
    finally:
        sentinel.unlink(missing_ok=True)


# -- E3/E5: `tap finish` lets go of one agent process's share; the service owns the marker ----------------------------


@pytest.mark.parametrize(("answer", "writes"), [
    # This service wrote it before it answered (E5): a write after the answer could outlive a recorder that
    # ended at once (report 1, the late marker).
    pytest.param({"started": True, "marker": True, "hosted_marker": True}, False, id="this-service"),
    pytest.param({"started": True, "off": True, "marker": True, "hosted_marker": True}, False,
                 id="this-service-held-off"),
    # 0.911.0 said `hosted_marker` and wrote it, through the started recording's loop or before it answered.
    pytest.param({"started": True, "hosted_marker": True}, False, id="0.911.0-start"),
    pytest.param({"started": False, "hosted_marker": True}, False, id="0.911.0-already-recorded"),
    pytest.param({"started": False, "off": True, "hosted_marker": True}, False, id="0.911.0-already-held-off"),
    # ... but not for a recording it started held off (no loop to write it): written here.
    pytest.param({"started": True, "off": True, "hosted_marker": True}, True, id="0.911.0-held-off-start"),
    # A service older than both writes none; nor does this one for a chat it parks for a tap update.
    pytest.param({"started": True}, True, id="older"),
    pytest.param({"started": False}, True, id="parked-for-a-tap-update"),
])
def test_record_writes_the_marker_only_for_a_service_that_did_not(tmp_path, monkeypatch, answer, writes):
    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    monkeypatch.setattr(record_client, "_call", lambda *a, **k: {"recording": True, "pid": 4321, **answer})
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: tmp_path / f"{sid}.hosted")
    assert record_client.try_record(_args(tmp_path)) is True
    marker = tmp_path / "s-1.hosted"
    assert marker.exists() is writes
    if writes:
        assert marker.read_text() == "4321"


def test_a_recording_0_911_0_ended_before_its_answer_leaves_no_marker(tmp_path, monkeypatch):
    """The late marker (O19): 0.911.0 starts the recording, its loop writes `.hosted`, the recording ends at once
    (server refused, transcript swapped, owner gone) and `_ended` removes it, all before the tap reads the answer.
    A write here would name the live service for a chat nobody records, and every prompt's heal would trust it."""
    monkeypatch.setenv(record_client.HOSTED_ENV, "1")
    marker = tmp_path / "s-1.hosted"
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: marker)

    def call(method, params, *, deadline, start=False):
        marker.write_text("4321")  # the recording's loop, as it starts
        marker.unlink()  # its end (`_ended`), on the service's loop after the answer went
        return {"recording": True, "started": True, "pid": 4321, "hosted_marker": True}

    monkeypatch.setattr(record_client, "_call", call)
    assert record_client.try_record(_args(tmp_path)) is True
    assert not marker.exists()


class _Conn:
    def __init__(self, answer):
        self.answer, self.calls = answer, []
        self.sock = argparse.Namespace(settimeout=lambda _s: None)

    def call(self, method, params):
        self.calls.append((method, params))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    def close(self):
        pass


def _finish_args(sid="s-1", **kw):
    return argparse.Namespace(session_id=sid, wait=0.0, reason=kw.get("reason", "exit"),
                              from_pid=kw.get("from_pid", os.getpid()),
                              own_window_only=kw.get("own_window_only", False))


def _finish(tmp_path, monkeypatch, answer, **kw):
    conn = _Conn(answer) if answer is not None else None
    monkeypatch.setattr(record_client, "_connection", lambda start, deadline: conn)
    monkeypatch.setattr(cfg, "shutdown_sentinel", lambda sid: tmp_path / f"{sid}.shutdown")
    monkeypatch.setattr(cfg, "hosted_file", lambda sid: tmp_path / f"{sid}.hosted")
    owner = record_client.session_owner.Owner(pid=4242, start="77", name="claude")
    monkeypatch.setattr(record_client.session_owner, "find_owner", lambda start: owner)
    monkeypatch.delenv(record_client.session_owner.VERIFIED_PID_ENV, raising=False)
    code = record_client.finish(_finish_args(**kw))
    return code, conn


def test_finish_names_this_agent_process_and_the_reason(tmp_path, monkeypatch):
    code, conn = _finish(tmp_path, monkeypatch, {"recording": True, "finished": False, "over": False}, reason="clear")
    assert code == 3
    (_method, params), = conn.calls
    assert params["owner"] == {"pid": 4242, "start_time": "77"} and params["reason"] == "clear"
    assert not (tmp_path / "s-1.shutdown").exists(), "another window carries the chat: no sentinel"


def test_finish_of_the_last_owner_leaves_the_sentinel_to_the_service(tmp_path, monkeypatch):
    code, _ = _finish(tmp_path, monkeypatch, {"recording": True, "finished": True, "over": True})
    assert code == 0
    assert not (tmp_path / "s-1.shutdown").exists(), "the service writes it once the chat is over"


@pytest.mark.parametrize("answer", [None, RuntimeError("unknown method")], ids=["no-service", "older-service"])
def test_finish_with_no_service_answering_touches_the_sentinel_itself(tmp_path, monkeypatch, answer):
    marker = tmp_path / "s-1.hosted"
    marker.write_text("1")  # names no service
    code, _ = _finish(tmp_path, monkeypatch, answer)
    assert code == 1
    assert (tmp_path / "s-1.shutdown").exists(), "an older wrapper of this chat never hears it ended"
    assert not marker.exists()


def test_finish_cut_short_after_it_went_out_writes_nothing(tmp_path, monkeypatch):
    """The service has the call (its own finish goes on): the client's timeout is no reason to end the chat."""
    code, _ = _finish(tmp_path, monkeypatch, TimeoutError("timed out"))
    assert code == 1
    assert not (tmp_path / "s-1.shutdown").exists()


def test_finish_of_a_chat_the_service_does_not_record_touches_the_sentinel(tmp_path, monkeypatch):
    code, _ = _finish(tmp_path, monkeypatch, {"recording": False, "finished": False})
    assert code == 1
    assert (tmp_path / "s-1.shutdown").exists()


def test_finish_a_live_service_did_not_answer_in_time_ends_nothing(tmp_path, monkeypatch):
    """A connect that timed out while the service records the chat for another window: no sentinel (every
    recorder of the chat reads it), its owners' exits end it."""
    monkeypatch.setattr(record_client, "hosted_pid", lambda sid: 4321)
    marker = tmp_path / "s-1.hosted"
    marker.write_text("4321")
    code, _ = _finish(tmp_path, monkeypatch, None)
    assert code == 1
    assert not (tmp_path / "s-1.shutdown").exists() and marker.exists()


def test_finish_whose_hook_left_before_the_walk_releases_nothing(tmp_path, monkeypatch):
    """`.owner` names the latest window, maybe another one: a walk that cannot start asks nothing."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    monkeypatch.setattr(record_client.session_owner, "find_owner", lambda start: None)
    monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
    monkeypatch.delenv(record_client.session_owner.VERIFIED_PID_ENV, raising=False)
    monkeypatch.setattr(record_client, "_ask_finish", lambda *a: pytest.fail("asked the service"))
    monkeypatch.setattr(cfg, "shutdown_sentinel", lambda sid: tmp_path / f"{sid}.shutdown")
    assert record_client.finish(_finish_args(from_pid=gone.pid)) == 1
    assert not (tmp_path / "s-1.shutdown").exists()


def test_finish_whose_walk_finds_no_agent_never_names_the_chats_latest_window(tmp_path, monkeypatch):
    """The hook still runs but its agent already exited (reparented: the walk finds none). `.owner`, the latest
    SessionStart's, may be another window, alive or gone since: a release in its name could hide its crash, so
    nothing is asked; this window's own exit lets go of the chat (F5b)."""
    monkeypatch.setattr(record_client.session_owner, "find_owner", lambda start: None)
    monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
    monkeypatch.delenv(record_client.session_owner.VERIFIED_PID_ENV, raising=False)
    monkeypatch.setattr(record_client, "_ask_finish", lambda *a: pytest.fail("asked the service"))
    assert record_client.finish(_finish_args(own_window_only=True)) == 1


def test_finish_of_a_dropped_chat_whose_verified_process_is_gone_never_names_the_chats_latest_window(monkeypatch):
    """A proxied SessionEnd (the service verified its agent) of a chat nothing records: the verified agent is
    gone (or not above the hook) while the hook still runs. `.owner` may be another window: nothing is asked."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    monkeypatch.setattr(record_client.session_owner, "find_verified_owner", lambda start, verified: None)
    monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
    monkeypatch.setenv(record_client.session_owner.VERIFIED_PID_ENV, str(gone.pid))
    monkeypatch.setattr(record_client, "_ask_finish", lambda *a: pytest.fail("asked the service"))
    assert record_client.finish(_finish_args(own_window_only=True)) == 1


def test_finish_of_a_dropped_chat_with_no_hook_pid_never_names_the_chats_latest_window(monkeypatch):
    """No `--from-pid` to walk from: with `--own-window-only` the `.owner` fallback is never taken either."""
    monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
    monkeypatch.delenv(record_client.session_owner.VERIFIED_PID_ENV, raising=False)
    assert record_client._finishing_owner(_finish_args(from_pid=None, own_window_only=True)) is record_client._UNKNOWN


def test_finish_of_a_dropped_chat_whose_verified_pid_runs_off_the_walk_names_nothing(monkeypatch):
    """The verified pid runs but is not above the hook: it may since be another process (a reused pid, even
    another window of the chat). A dropped chat names nothing then, never it nor `.owner`."""
    window = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setattr(record_client.session_owner, "find_verified_owner", lambda start, verified: None)
        monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
        monkeypatch.setenv(record_client.session_owner.VERIFIED_PID_ENV, str(window.pid))
        assert record_client._finishing_owner(_finish_args(own_window_only=True)) is record_client._UNKNOWN
    finally:
        window.kill()
        window.wait()


def test_finish_of_a_dropped_chat_whose_hook_left_before_the_walk_names_nothing(monkeypatch):
    """The hook left before the walk while the verified pid runs: for a dropped chat that pid alone may since be
    another window's (reused), so nothing is asked, unlike a recorded chat's `/clear`."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    window = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
        monkeypatch.setenv(record_client.session_owner.VERIFIED_PID_ENV, str(window.pid))
        args = _finish_args(from_pid=gone.pid, reason="clear", own_window_only=True)
        assert record_client._finishing_owner(args) is record_client._UNKNOWN
    finally:
        window.kill()
        window.wait()


def test_finish_of_a_recorded_chat_whose_walk_finds_no_agent_releases_the_chats_owner(tmp_path, monkeypatch):
    """A recorded chat (the hook passes no `--own-window-only`): with no agent above the hook, the chat's `.owner`
    lets go, as before F5b, so the service finalizes the recording on this SessionEnd."""
    monkeypatch.setattr(record_client.session_owner, "find_owner", lambda start: None)
    monkeypatch.setattr(record_client.session_owner, "_read",
                        lambda sid: record_client.session_owner.Owner(4242, "7.0", "claude"))
    monkeypatch.delenv(record_client.session_owner.VERIFIED_PID_ENV, raising=False)
    assert record_client._finishing_owner(_finish_args()) == {"pid": 4242, "start_time": "7.0"}


def test_finish_whose_verified_caller_is_gone_releases_nothing(tmp_path, monkeypatch):
    gone = subprocess.Popen(["true"])
    gone.wait()
    monkeypatch.setattr(record_client.session_owner, "find_verified_owner", lambda start, verified: None)
    monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
    monkeypatch.setenv(record_client.session_owner.VERIFIED_PID_ENV, str(gone.pid))
    monkeypatch.setattr(record_client, "_ask_finish", lambda *a: pytest.fail("asked the service"))
    assert record_client.finish(_finish_args(from_pid=gone.pid)) == 1


def test_finish_whose_hook_left_before_the_walk_releases_the_verified_process(tmp_path, monkeypatch):
    """`/clear`: the hook's ~0.3 s ran out before the client walked up from it; the process the service verified
    for this event still runs (the window that cleared): that one is released, at its own start time."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    window = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        conn = _Conn({"recording": True, "over": False})
        monkeypatch.setattr(record_client, "_connection", lambda start, deadline: conn)
        monkeypatch.setattr(cfg, "shutdown_sentinel", lambda sid: tmp_path / f"{sid}.shutdown")
        monkeypatch.setattr(record_client.session_owner, "_read", lambda sid: pytest.fail("read `.owner`"))
        monkeypatch.setenv(record_client.session_owner.VERIFIED_PID_ENV, str(window.pid))
        record_client.finish(_finish_args(from_pid=gone.pid, reason="clear"))
        (_method, params), = conn.calls
        started = record_client.session_owner._proc(window.pid).start
        assert params["owner"] == {"pid": window.pid, "start_time": started}
        assert params["reason"] == "clear"
    finally:
        window.kill()
        window.wait()


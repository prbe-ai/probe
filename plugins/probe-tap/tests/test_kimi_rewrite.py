"""A Kimi Code wire rewritten in place under the daemon's cursor.

Kimi rewrites `wire.jsonl` on resume when the file's `protocol_version` is
older than its own. Bytes the server already accepted change, at the same
size or not, so neither the journal's cursor nor the file size can be trusted
for that session again. Until the server can take a replacement stream, the
tap must stop that session, never re-upload it, and say so ONCE, naming the
session and the cause. Real Kimi Code 2.1.1 wire, a real local HTTP server.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tap import main as tapmain
from tap.transcripts.journal import Journal, ReconciliationRequired, SourceRewritten
from tap.storage import Storage
from tests.test_session_deleted import CUSTOMER, Server

FIXTURE_SESSION = "9b40c4c4-d58a-4ed7-9372-cfecf8469b05"


@pytest.fixture
def server():
    s = Server()
    yield s
    s.close()


@pytest.fixture
def daemon(tmp_path, monkeypatch, server, kimi_fixtures):
    monkeypatch.setenv("PROBE_TAP_SOURCE", "kimi_code")
    monkeypatch.setenv("PROBE_TRANSCRIPT_STATE_DIR", str(tmp_path / "v2"))
    monkeypatch.setenv("PROBE_KIMI_TAP_PLUGIN_DIR", str(tmp_path / "plugin"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    monkeypatch.setenv("PROBE_BASE_URL", server.url)
    monkeypatch.setattr(tapmain, "_shutdown_requested", False)
    monkeypatch.setattr(tapmain.killswitch, "is_ingestion_enabled", lambda **kw: (True, None))
    monkeypatch.setattr(tapmain.reconcile, "find_gaps", lambda *args, **kw: [])
    sid = str(uuid4())
    src = kimi_fixtures / "sessions" / "wd_proj_846899122802" / f"session_{FIXTURE_SESSION}"
    session_dir = tmp_path / "sessions" / "wd_proj_x" / f"session_{sid}"
    shutil.copytree(src, session_dir, copy_function=shutil.copyfile)  # written now: one quiet for a day is over
    state = json.loads((session_dir / "state.json").read_text())
    state["id"] = f"session_{sid}"
    (session_dir / "state.json").write_text(json.dumps(state))
    config = SimpleNamespace(
        session_id=sid,
        transcript_path=session_dir / "agents" / "main" / "wire.jsonl",
        cwd=tmp_path,
        token="synthetic-token",
        active_interval_s=1,
        idle_interval_s=1,
        shutdown_sentinel=tmp_path / "shutdown",
    )
    storage = Storage(tmp_path / "legacy.db")
    yield config, storage
    storage.close()


def _rewrite_protocol_version(wire: Path) -> None:
    """What Kimi's migration does to a resumed older file, at EQUAL size: the
    case a size check cannot see."""
    raw = wire.read_bytes()
    rewritten = raw.replace(b'"protocol_version":"1.5"', b'"protocol_version":"1.6"', 1)
    assert rewritten != raw and len(rewritten) == len(raw)
    wire.write_bytes(rewritten)


def _run(monkeypatch, config, storage, *, ticks: int, on_first_sleep) -> None:
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        if count == 1:
            on_first_sleep()
        if count >= ticks:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0


def _rewrite_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "rewritten in place" in r.getMessage()]


def test_a_rewritten_wire_stops_its_session_says_so_once_and_never_resends(
    daemon, server, monkeypatch, caplog
):
    config, storage = daemon
    caplog.set_level(logging.INFO, logger="probe-research-tap")
    _run(monkeypatch, config, storage, ticks=6,
         on_first_sleep=lambda: _rewrite_protocol_version(config.transcript_path))

    posts = server.posts(config.session_id)
    assert len(posts) == 1 and posts[0]["batch_seq"] == 0, "only the upload before the rewrite"
    lines = _rewrite_lines(caplog)
    assert len(lines) == 1, lines
    assert config.session_id in lines[0] and str(config.transcript_path) in lines[0]
    assert not [r for r in caplog.records if "retained for retry" in r.getMessage()]

    # A restarted daemon refuses it again, and stays quiet about it.
    caplog.clear()
    monkeypatch.setattr(tapmain, "_shutdown_requested", False)
    _run(monkeypatch, config, storage, ticks=3, on_first_sleep=lambda: None)
    assert len(server.posts(config.session_id)) == 1
    assert _rewrite_lines(caplog) == []


def test_the_journal_names_a_rewrite_as_its_own_refusal(daemon, server, tmp_path) -> None:
    """Equal size or shorter, the journal refuses with SourceRewritten, which
    every older caller still catches as ReconciliationRequired."""
    config, _storage = daemon
    from tap.transcripts.journal import Wire

    wire = Wire(server.url, "synthetic-token", "kimi_code", timeout=5)
    journal = Journal(server.url, CUSTOMER, "kimi_code")
    try:
        sid = config.session_id
        journal.ensure(sid, config.transcript_path, wire.receipts(sid), historical=False, cwd=str(tmp_path))
        journal.stage(sid, cwd=str(tmp_path))
        journal.deliver(sid, wire)
        _rewrite_protocol_version(config.transcript_path)
        with pytest.raises(SourceRewritten):
            journal.stage(sid, cwd=str(tmp_path))
        config.transcript_path.write_bytes(config.transcript_path.read_bytes()[:100])
        with pytest.raises(SourceRewritten) as shorter:
            journal.stage(sid, cwd=str(tmp_path))
        assert isinstance(shorter.value, ReconciliationRequired)
        assert len(server.posts(sid)) == 1
    finally:
        journal.close()


def test_its_own_rewritten_chat_tells_the_service_and_the_loop_keeps_running(
    daemon, server, monkeypatch
) -> None:
    """12-02 plan T2: hosted, its own chat rewritten used to go silent (one line in the tap log,
    which no report carries). It now says so to the service, with how, and keeps running, so the
    chat keeps its registration and `probe ask`; still nothing is re-uploaded."""
    from tap import hosted

    config, storage = daemon
    published: list = []
    config.waiting = published.append
    sleeps = []

    def sleep(_seconds):
        sleeps.append(_seconds)
        if len(sleeps) == 1:
            _rewrite_protocol_version(config.transcript_path)
        if len(sleeps) >= 6:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    assert len(sleeps) >= 6, "the loop ran on after the rewrite"
    said = [reason for reason in published if reason and reason["text"] == hosted.WAITING_REWRITTEN]
    assert len(said) == 1
    size = config.transcript_path.stat().st_size
    assert said[0]["facts"] == {"failure": "changed", "acked_end": size, "checked_end": size,
                                "size": size, "same_path": True,
                                "restart": "not_offered"}  # a server before restarts (T5) parks it
    assert len(server.posts(config.session_id)) == 1


def test_the_rewrite_facts_name_the_staged_end_and_a_shorter_file(daemon, server, tmp_path) -> None:
    """With a batch staged and not sent, the bytes checked run to its end, not the server's
    cursor; a file cut shorter says so. A copy of the original still holds what was staged
    (`is_same_source`: the service tries such a file before it stops the chat)."""
    config, _storage = daemon
    from tap.transcripts.journal import Wire

    wire = Wire(server.url, "synthetic-token", "kimi_code", timeout=5)
    journal = Journal(server.url, CUSTOMER, "kimi_code")
    try:
        sid, path = config.session_id, config.transcript_path
        journal.ensure(sid, path, wire.receipts(sid), historical=False, cwd=str(tmp_path))
        journal.stage(sid, cwd=str(tmp_path))
        staged = json.loads(journal.pending(sid))["source_byte_end"]
        original = tmp_path / "copy.jsonl"
        shutil.copyfile(path, original)
        assert journal.is_same_source(sid, path) and journal.is_same_source(sid, original)
        _rewrite_protocol_version(path)
        assert not journal.is_same_source(sid, path) and journal.is_same_source(sid, original)
        assert journal.get_rewrite_facts(sid, path) == {
            "failure": "changed", "acked_end": 0, "checked_end": staged, "size": staged, "same_path": True}
        path.write_bytes(path.read_bytes()[:100])
        facts = journal.get_rewrite_facts(sid, path)
        assert facts["failure"] == "shorter" and facts["size"] == 100 and facts["checked_end"] == staged
        assert journal.get_rewrite_facts(sid, original)["same_path"] is False
        assert not journal.is_same_source("no-such-chat", original)
    finally:
        journal.close()


def test_its_own_rewritten_chat_is_sent_again_as_a_new_stream(daemon, server, monkeypatch, tmp_path) -> None:
    """12-02 plan T5: on a server that takes restarts, the loop's own chat whose wire was rewritten is
    sent again whole as a new stream naming the old one (first batch only), and nothing is parked."""
    from tap import hosted

    config, storage = daemon
    server.restarts = True
    # This machine timed its off stretches from before the fixture's lines (none were off).
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True, exist_ok=True)
    (tmp_path / "xdg-state" / "probe" / "off-times-since").write_text("0")
    published = []
    config.waiting = published.append
    _run(monkeypatch, config, storage, ticks=6,
         on_first_sleep=lambda: _rewrite_protocol_version(config.transcript_path))
    posts = server.posts(config.session_id)
    assert [p["batch_seq"] for p in posts] == [0, 1, 2]
    first, restart, final = posts
    # Its finalize at the loop's end goes on the new stream and names nothing (the engine's 409 if it did).
    assert final["finalize"] is True and final["stream_id"] == restart["stream_id"] and "replaces_stream_id" not in final
    assert restart["replaces_stream_id"] == first["stream_id"] != restart["stream_id"]
    assert restart["source_byte_start"] == 0 and restart["source_byte_end"] == config.transcript_path.stat().st_size
    assert published and not [r for r in published if r and r["text"] == hosted.WAITING_REWRITTEN]
    # Sent again on a loop that never parked it (a halt an earlier loop saw): the service ends its age too.
    assert {"text": None, "other": None, "facts": {hosted.RECORDED_AGAIN: True}} in published


def _append_last_line(wire: Path) -> None:
    """The agent writes on: its last line again (the stream carries bytes)."""
    lines = wire.read_bytes().splitlines(keepends=True)
    with wire.open("ab") as handle:
        handle.write(lines[-1])


def test_a_live_restart_drops_a_past_loops_finalize_and_finalizes_only_at_its_own_end(
    daemon, server, monkeypatch, tmp_path
) -> None:
    """Prod smoke on CLI 0.754.0: a past loop asked for the chat's finalize when its agent exited; the chat was
    rewritten, and the live loop that restarted it carried that request on, so every catch-up after the
    restart finalized the stream while the agent still ran. The live loop's restart drops it (as `ensure`
    does for a live loop); the loop's own end still finalizes on the new stream."""
    config, storage = daemon
    server.restarts = True
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True, exist_ok=True)
    (tmp_path / "xdg-state" / "probe" / "off-times-since").write_text("0")
    journal = Journal(server.url, CUSTOMER, "kimi_code")
    flags: list = []
    live: list = []
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        if count == 1:
            journal.update(config.session_id, finalize_requested=True)  # the past loop's exit
            _rewrite_protocol_version(config.transcript_path)
        elif count == 2:
            flags.append(journal.get(config.session_id).get("finalize_requested"))
            _append_last_line(config.transcript_path)
        elif count == 5:
            live.extend(server.posts(config.session_id))  # its agent still runs
        if count >= 6:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    try:
        assert tapmain._run_durable_loop(config, storage) == 0
    finally:
        journal.close()
    assert flags == [False]
    assert [p["batch_seq"] for p in live] == [0, 1, 2] and not [p for p in live if p.get("finalize")], live
    first, restart, later = live
    assert restart["replaces_stream_id"] == first["stream_id"]
    assert later["stream_id"] == restart["stream_id"] and later["source_byte_start"] == restart["source_byte_end"]
    posts = server.posts(config.session_id)
    assert [p["batch_seq"] for p in posts] == [0, 1, 2, 3], posts
    assert posts[-1]["finalize"] is True and posts[-1]["stream_id"] == restart["stream_id"]


def test_a_restart_on_the_loops_last_pass_finalizes_the_new_stream(daemon, server, monkeypatch, tmp_path) -> None:
    """Its agent ended as the chat was rewritten: the restart on the stopping pass still ends in a finalize
    on the new stream."""
    config, storage = daemon
    server.restarts = True
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True, exist_ok=True)
    (tmp_path / "xdg-state" / "probe" / "off-times-since").write_text("0")
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        if count == 2:
            _rewrite_protocol_version(config.transcript_path)
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    posts = server.posts(config.session_id)
    assert posts[1]["replaces_stream_id"] == posts[0]["stream_id"], posts
    assert posts[-1]["finalize"] is True and posts[-1]["stream_id"] == posts[1]["stream_id"]


def test_a_resumed_chat_rewritten_after_its_agent_exited_is_not_finalized_while_it_runs(
    daemon, server, monkeypatch, tmp_path
) -> None:
    """The prod route: the agent exited (its loop finalized the chat and left `finalize_requested` in the
    journal), was resumed, and its file was rewritten meanwhile. The new loop's first-pass `ensure` meets the
    rewrite before it clears the request; the restart and every catch-up after it go without a finalize until
    this loop's own end."""
    config, storage = daemon
    server.restarts = True
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True, exist_ok=True)
    (tmp_path / "xdg-state" / "probe" / "off-times-since").write_text("0")
    _run(monkeypatch, config, storage, ticks=1, on_first_sleep=lambda: None)  # its first loop, to its end
    ended = server.posts(config.session_id)
    assert ended[-1]["finalize"] is True, ended
    _rewrite_protocol_version(config.transcript_path)
    tapmain._shutdown_requested = False
    live: list = []
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        if count == 1:
            _append_last_line(config.transcript_path)
        elif count == 4:
            live.extend(server.posts(config.session_id)[len(ended):])  # its agent still runs
        if count >= 5:
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0
    assert live and live[0]["replaces_stream_id"] == ended[0]["stream_id"], live
    assert not [p for p in live if p.get("finalize")], live
    assert live[-1]["source_byte_end"] == config.transcript_path.stat().st_size
    final = server.posts(config.session_id)[-1]
    assert final["finalize"] is True and final["stream_id"] == live[0]["stream_id"]


def test_the_sweeps_rewritten_chat_of_another_session_is_noted_never_published_as_its_own() -> None:
    """The loop's sweep stages every chat of its journal and calls `_note_rewritten` with its own config
    for each: only its own chat tells the Probe service it waits (WAITING_REWRITTEN); another's is
    noted once on its journal row and never named as this loop's."""
    from tap import hosted

    own, other = "own-chat", "other-chat"
    rows: dict[str, dict] = {own: {"path": "/own.jsonl"}, other: {"path": "/other.jsonl"}}
    journal = SimpleNamespace(
        get=lambda sid: rows.get(sid),
        update=lambda sid, **fields: rows[sid].update(fields),
        get_rewrite_facts=lambda sid, path: {"failure": "changed", "sid_asked": sid},
    )
    published: list = []
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), waiting=published.append)
    noted: set[str] = set()
    for _tick in range(2):
        tapmain._note_rewritten(journal, other, noted, config, "")
    assert published == [], "another chat's rewrite is never published as this loop's"
    assert rows[other]["error"] == tapmain.REWRITTEN_ERROR and noted == {other}
    tapmain._note_rewritten(journal, own, noted, config, "not_offered")
    assert published == [{"text": hosted.WAITING_REWRITTEN, "other": None,
                          "facts": {"failure": "changed", "sid_asked": own, "restart": "not_offered"}}]
    assert noted == {other, own}


def test_the_rewritten_line_never_says_another_chat_will_not_be_sent_again(caplog) -> None:
    """Prod smoke 12-03: chat 1's tap logged that chat 2 would never be re-uploaded; chat 2's own tap sent
    it again 46 s later. Another chat's line names its own recorder; this loop's names why not."""
    own, other = "own-chat", "other-chat"
    rows: dict[str, dict] = {own: {"path": "/own.jsonl"}, other: {"path": "/other.jsonl"}}
    journal = SimpleNamespace(get=lambda sid: rows.get(sid), update=lambda sid, **fields: rows[sid].update(fields),
                              get_rewrite_facts=lambda sid, path: {})
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), waiting=lambda reason: None)
    with caplog.at_level(logging.WARNING, logger=tapmain.log.name):
        tapmain._note_rewritten(journal, other, set(), config, "")
        tapmain._note_rewritten(journal, own, set(), config, "keeps_history")
    other_line, own_line = [r.getMessage() for r in caplog.records]
    assert "nothing will be re-uploaded" not in other_line + own_line
    assert other_line.startswith("session other-chat:") and "its own recorder sends it again whole" in other_line
    assert own_line.startswith("session own-chat:") and own_line.endswith("not sent again: keeps_history")
    assert "nothing re-uploaded" not in tapmain.REWRITTEN_ERROR


def test_the_own_chat_says_why_after_another_loop_noted_its_rewrite(caplog) -> None:
    """Another loop (that does not own the chat) noted the rewrite first: the owner still says why not."""
    own = "own-chat"
    rows: dict[str, dict] = {own: {"path": "/own.jsonl", "error": tapmain.REWRITTEN_ERROR}}
    journal = SimpleNamespace(get=lambda sid: rows.get(sid), update=lambda sid, **fields: rows[sid].update(fields),
                              get_rewrite_facts=lambda sid, path: {})
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), waiting=lambda reason: None)
    with caplog.at_level(logging.WARNING, logger=tapmain.log.name):
        tapmain._note_rewritten(journal, own, set(), config, "refused")
        tapmain._note_rewritten(journal, own, set(), config, "refused")  # a later process: said once
        tapmain._note_rewritten(journal, own, set(), config, "")
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 2 and lines[0].endswith("not sent again: refused"), lines
    assert lines[1].endswith("capture of this session stopped") and "unknown" not in lines[1], lines


@pytest.mark.parametrize("kept", [True, False], ids=["keeps-previous", "whole"])
def test_the_own_chats_restart_line_says_whether_the_servers_copy_was_kept(kept, monkeypatch, caplog) -> None:
    """12-02 plan D2 = C: a chat older than this machine's off times is sent again with the server's earlier
    copy kept and only the lines since `since` added; the tap's line says that, not "sent again whole"."""
    own = "own-chat"
    restart = {"keeps_previous": True, "vouch": {"since": 1764669600.0}} if kept else {"vouch": {"since": None}}
    rows: dict[str, dict] = {own: {"path": "/own.jsonl"}}
    journal = SimpleNamespace(get=lambda sid: rows.get(sid),
                              restart_stream=lambda *a, **kw: rows[own].update(restart=restart))
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), cwd=Path("/"))
    wire = SimpleNamespace(source="kimi_code", receipts=lambda sid: {})
    monkeypatch.setattr(tapmain.capture_gate, "verdict", lambda sid: SimpleNamespace(blocked=False, gaps=[]))
    monkeypatch.setattr(tapmain, "validate_identity", lambda *a: {})
    with caplog.at_level(logging.WARNING, logger=tapmain.log.name):
        assert tapmain._restart_own_chat(
            journal, config, wire, own, SourceRewritten("changed"), is_stopping=False) is None
    line = caplog.records[-1].getMessage()
    if kept:
        assert line.endswith("sent again with the server's earlier copy kept; only the lines written since "
                             "2025-12-02 10:00 UTC are added, its off times read past"), line
    else:
        assert line.endswith("sent again whole as a new stream, its off times read past"), line


def test_the_own_chats_restart_line_never_raises_after_the_restart_was_sent(monkeypatch, caplog) -> None:
    """The restart is sent; a journal that then cannot be read only costs the line its detail."""
    own = "own-chat"
    reads = iter([{"path": "/own.jsonl"}, {"path": "/own.jsonl"}])

    def get(sid):
        try:
            return next(reads)
        except StopIteration:
            raise RuntimeError("journal gone") from None

    journal = SimpleNamespace(get=get, restart_stream=lambda *a, **kw: None)
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), cwd=Path("/"))
    wire = SimpleNamespace(source="kimi_code", receipts=lambda sid: {})
    monkeypatch.setattr(tapmain.capture_gate, "verdict", lambda sid: SimpleNamespace(blocked=False, gaps=[]))
    monkeypatch.setattr(tapmain, "validate_identity", lambda *a: {})
    with caplog.at_level(logging.WARNING, logger=tapmain.log.name):
        assert tapmain._restart_own_chat(
            journal, config, wire, own, SourceRewritten("changed"), is_stopping=False) is None
    assert caplog.records[-1].getMessage().endswith(tapmain.RESTART_WHOLE_TEXT)


@pytest.mark.parametrize("error", ["moved", "rewritten"])
def test_the_own_chat_is_parked_only_when_its_restart_cannot_be_tried_again(error, monkeypatch) -> None:
    """Another process restarted it while this one judged it (`ReconciliationRequired`): judged again on the
    next pass, not parked. A rewrite under the restart itself still parks it."""
    own = "own-chat"

    def restart_stream(*a, **kw):
        raise ReconciliationRequired("the session moved while its restart was judged") if error == "moved" else SourceRewritten("again")

    journal = SimpleNamespace(get=lambda sid: {"path": "/own.jsonl"}, restart_stream=restart_stream)
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), cwd=Path("/"))
    wire = SimpleNamespace(source="kimi_code", receipts=lambda sid: {})
    monkeypatch.setattr(tapmain.capture_gate, "verdict", lambda sid: SimpleNamespace(blocked=False, gaps=[]))
    monkeypatch.setattr(tapmain, "validate_identity", lambda *a: {})
    said = tapmain._restart_own_chat(journal, config, wire, own, SourceRewritten("changed"), is_stopping=False)
    assert said == (tapmain.RESTART_DEFERRED if error == "moved" else "SourceRewritten")


def _own_restart(monkeypatch, *, saved="/own.jsonl", pending=None, restart_stream=lambda *a, **kw: None):
    """The loop's own chat (`/own.jsonl`) for `_restart_own_chat`, its stream sent from `saved`, `pending`
    staged; what the loop tells the Probe service is collected in its `published`."""
    own = "own-chat"
    journal = SimpleNamespace(get=lambda sid: {"path": saved}, restart_stream=restart_stream,
                              pending=lambda sid: pending, update=lambda sid, **kw: None)
    published: list = []
    config = SimpleNamespace(session_id=own, transcript_path=Path("/own.jsonl"), cwd=Path("/"),
                             waiting=published.append)
    wire = SimpleNamespace(source="codex", receipts=lambda sid: {})
    monkeypatch.setattr(tapmain.capture_gate, "verdict", lambda sid: SimpleNamespace(blocked=False, gaps=[]))
    monkeypatch.setattr(tapmain, "validate_identity", lambda *a: {})
    monkeypatch.setattr(tapmain, "_is_live_file", lambda *a: True)
    return own, journal, config, wire, published


@pytest.mark.parametrize("why", ["put-off", "moved-while-judged"])
def test_a_restart_put_off_or_judged_again_never_tells_the_service_it_records_again(why, monkeypatch) -> None:
    """Review of #6585: a restart put off (its stream on another file, a batch from it staged) or judged again
    (`ReconciliationRequired`) sends nothing, yet the loop told the service RECORDED_AGAIN, which ended the
    halt's age an earlier loop's halt began: aged from scratch though nothing was sent. Neither says so now, and
    neither parks the chat: it is judged again on the next pass, as before."""
    from tap import hosted

    def moved_while_judged(*a, **kw):
        raise ReconciliationRequired("the file changed while it was read")

    own, journal, config, wire, published = _own_restart(
        monkeypatch, **({"saved": "/other.jsonl", "pending": {"batch": 1}} if why == "put-off"
                        else {"restart_stream": moved_while_judged}))
    rewritten = {own}
    said = tapmain._restart_own_chat(journal, config, wire, own, SourceRewritten("changed"), is_stopping=False)
    assert tapmain._update_parked(config, own, said, None, rewritten, ("nothing_vouched", None)) is None
    assert rewritten == set(), "drained again, so its restart is judged again"
    assert not [r for r in published if r and (r.get("facts") or {}).get(hosted.RECORDED_AGAIN)], published


def test_a_restart_that_sends_tells_the_service_it_records_again(monkeypatch) -> None:
    """The restart sent it: the service's row waits no more and its halt's age ends (RECORDED_AGAIN)."""
    from tap import hosted

    own, journal, config, wire, published = _own_restart(monkeypatch)
    rewritten = {own}
    said = tapmain._restart_own_chat(journal, config, wire, own, SourceRewritten("changed"), is_stopping=False)
    assert said is None
    assert tapmain._update_parked(config, own, said, None, rewritten, ("nothing_vouched", None)) is None
    assert rewritten == set() and published == [{"text": None, "other": None, "facts": {hosted.RECORDED_AGAIN: True}}]


def test_a_restart_another_process_sent_meanwhile_tells_the_service_it_records_again(monkeypatch) -> None:
    """Review: judged again (`ReconciliationRequired`) because another process restarted it while this one judged
    it: its stream is another now, so it is sent again and the service hears so (nothing later would say it)."""
    from tap import hosted

    rows = {"own-chat": {"path": "/own.jsonl", "stream_id": "old"}}

    def restarted_meanwhile(*a, **kw):
        rows["own-chat"] = {"path": "/own.jsonl", "stream_id": "new"}
        raise ReconciliationRequired("the session moved while its restart was judged")

    own, journal, config, wire, published = _own_restart(monkeypatch, restart_stream=restarted_meanwhile)
    journal.get = lambda sid: rows.get(sid)
    rewritten = {own}
    said = tapmain._restart_own_chat(journal, config, wire, own, SourceRewritten("changed"), is_stopping=False)
    assert said is None
    tapmain._update_parked(config, own, said, None, rewritten, ("nothing_vouched", None))
    assert published == [{"text": None, "other": None, "facts": {hosted.RECORDED_AGAIN: True}}]


# -- a live chat parked with a reason a later write can change (prod 12-03, anthrogen 01a1465b) --------------


def _since_now(tmp_path) -> float:
    """This machine began timing off stretches now: every fixture line (10-05) is older than that."""
    import time

    since = time.time()
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True, exist_ok=True)
    (tmp_path / "xdg-state" / "probe" / "off-times-since").write_text(repr(since))
    return since


def _append_turn(wire: Path, text: str, at: float) -> None:
    """The agent writes a new turn (`at`: its own time, epoch seconds)."""
    line = json.loads(wire.read_bytes().splitlines()[5])  # a user message
    line["message"]["content"][0]["text"] = text
    line["time"] = int(at * 1000)
    with wire.open("ab") as handle:
        handle.write(json.dumps(line, separators=(",", ":")).encode() + b"\n")


def _counted_restarts(monkeypatch, refuse=lambda: None) -> list:
    """Every restart try of the loop's own chat, with what it answered; `refuse()` answers for it instead
    when it returns a reason."""
    real, said = tapmain._restart_own_chat, []

    def restart(*args, **kwargs):
        reason = refuse()
        said.append(reason if reason is not None else real(*args, **kwargs))
        return said[-1]

    monkeypatch.setattr(tapmain, "_restart_own_chat", restart)
    return said


def _parked_run(monkeypatch, config, storage, steps: dict) -> None:
    """The loop with each sleep's step (by count) run, to the last one."""
    count = 0

    def sleep(_seconds):
        nonlocal count
        count += 1
        steps.get(count, lambda: None)()
        if count >= max(steps):
            tapmain._shutdown_requested = True

    monkeypatch.setattr(tapmain.time, "sleep", sleep)
    assert tapmain._run_durable_loop(config, storage) == 0


def test_a_live_chat_parked_with_nothing_vouched_restarts_keeping_the_copy_once_a_new_turn_is_written(
    daemon, server, monkeypatch, tmp_path
) -> None:
    """Every line of the rewritten file is older than `since`: parked (`nothing_vouched`), the server keeps its
    copy. Before, it stayed parked until its loop restarted, so the researcher's next turn was never recorded.
    Its next turn after `since` is a write: one more try, which keeps the server's copy and sends that turn only."""
    import time

    from tap import hosted

    config, storage = daemon
    server.restarts = True
    server.accepts = {"restart_keeps_previous": True}
    since = _since_now(tmp_path)
    said = _counted_restarts(monkeypatch)
    published: list = []
    config.waiting = published.append
    live: list = []  # what the service was told while its agent still ran
    _parked_run(monkeypatch, config, storage, {
        1: lambda: _rewrite_protocol_version(config.transcript_path),
        3: lambda: _append_turn(config.transcript_path, "NEWTURN-ON", max(time.time(), since + 1)),
        5: lambda: live.extend(published),
        7: lambda: None,
    })
    assert said == ["nothing_vouched", None], said
    assert [r for r in live if r and r["text"] == hosted.WAITING_REWRITTEN]
    assert live[-1] == {"text": None, "other": None, "facts": {hosted.RECORDED_AGAIN: True}}, \
        "the service's row waits no more, and the halt's age ends"
    posts = server.posts(config.session_id)
    first, restart = posts[0], posts[1]
    assert restart["replaces_stream_id"] == first["stream_id"] and restart["keeps_previous"] is True
    body = json.dumps(restart)
    assert "NEWTURN-ON" in body and "hello-from-kimi" not in body, "only the turn after `since`"
    assert posts[-1]["finalize"] is True and posts[-1]["stream_id"] == restart["stream_id"]


def test_a_live_chat_parked_while_probe_was_off_restarts_once_on_and_written_again(
    daemon, server, monkeypatch, tmp_path
) -> None:
    """Parked `gap_open` (Probe off at its try): the switch back on and a new turn is one more try."""
    import time

    config, storage = daemon
    server.restarts = True
    server.accepts = {"restart_keeps_previous": True}
    since = _since_now(tmp_path)
    off = [True]
    said = _counted_restarts(monkeypatch, refuse=lambda: "gap_open" if off[0] else None)

    def back_on() -> None:
        off[0] = False
        _append_turn(config.transcript_path, "NEWTURN-ON", max(time.time(), since + 1))

    _parked_run(monkeypatch, config, storage, {
        1: lambda: _rewrite_protocol_version(config.transcript_path), 4: back_on, 8: lambda: None})
    assert said == ["gap_open", None], said
    restart = server.posts(config.session_id)[1]
    assert restart["keeps_previous"] is True and "NEWTURN-ON" in json.dumps(restart)


@pytest.mark.parametrize("reason", ["nothing_vouched", "account_switch", "off_times_unreadable", "refused"])
def test_a_parked_chat_is_tried_again_only_when_written_and_only_for_a_reason_a_write_can_change(
    reason, daemon, server, monkeypatch, tmp_path
) -> None:
    """No write: no other try, however many passes (no timer, no loop). A write: one more try, for a reason a
    write can change only; `account_switch`, `off_times_unreadable` and `refused` stay parked."""
    config, storage = daemon
    server.restarts = True
    since = _since_now(tmp_path)
    said = _counted_restarts(monkeypatch, refuse=lambda: reason)
    _parked_run(monkeypatch, config, storage, {
        1: lambda: _rewrite_protocol_version(config.transcript_path),
        4: lambda: _append_turn(config.transcript_path, "NEWTURN-ON", since + 1),
        8: lambda: None,
    })
    assert said == ([reason, reason] if reason == "nothing_vouched" else [reason]), said
    assert len(server.posts(config.session_id)) == 1


def test_a_line_older_than_since_written_to_a_parked_chat_is_tried_and_still_never_sent(
    daemon, server, monkeypatch, tmp_path
) -> None:
    """A line Probe cannot vouch for (older than `since`) is a write, so one more try, which parks it again
    (`nothing_vouched`): nothing is sent, and no try follows without another write."""
    config, storage = daemon
    server.restarts = True
    server.accepts = {"restart_keeps_previous": True}
    since = _since_now(tmp_path)
    said = _counted_restarts(monkeypatch)
    _parked_run(monkeypatch, config, storage, {
        1: lambda: _rewrite_protocol_version(config.transcript_path),
        3: lambda: _append_turn(config.transcript_path, "OLDTURN-OFF", since - 3600),
        7: lambda: None,
    })
    assert said == ["nothing_vouched", "nothing_vouched"], said
    posts = server.posts(config.session_id)
    assert len(posts) == 1 and "OLDTURN-OFF" not in json.dumps(posts)

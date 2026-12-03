"""A rewritten Codex chat with two rollouts for its id is recorded from the file its agent writes.

Prod 12-03 (anthrogen, tap 0.10.94): a live, ON chat parked as `wrong_file` for good. Its journal's file
(the one its stream was sent from) was not the loop's (the resolver's first rollout by name), and the loop
left the restart to the Probe service, which never settles a chat its live loop holds. A Codex loop now
starts on the file its agent writes (held open for writing, as Codex holds its rollout while it runs, else
the one written last) and, when that is not the journal's, sends it again from byte 0 with the server's
copy kept.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tap import config as cfg
from tap import hosted
from tap import main as tapmain
from tap.transcripts import capture_gate as tg
from tap.transcripts import journal as journal_module
from tap.transcripts import off_times
from tap.transcripts.journal import RESTART_WRONG_FILE, Journal, Wire
from tests.test_session_deleted import CUSTOMER, _run_ticks
from tests.test_session_deleted import server as server  # the fixture

SID = "01a23439-ecb2-7031-bc57-7add3ce89efa"
BASE = time.time() - 3600


def _line(text: str, at: float) -> bytes:
    stamp = datetime.fromtimestamp(at, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return json.dumps({"type": "user", "sessionId": SID, "uuid": f"u-{text}", "timestamp": stamp,
                       "message": {"role": "user", "content": text}}).encode() + b"\n"


def _write(path: Path, *texts: tuple[str, float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(_line(text, at) for text, at in texts))


def _texts(post: dict) -> list[str]:
    raw = json.dumps(post)
    return [text for text in ("on-1 edited", "on-2", "on-3", "SECRET", "stale copy") if text in raw]


@pytest.fixture
def chat(tmp_path, monkeypatch, server):
    """Two rollouts for one id: `first` (the resolver's, first by name) and `second` (its stream was sent from
    it: on-1, on-2). Its fields: server, config, storage, first, second, old (stream id), published."""
    monkeypatch.setenv("PROBE_TRANSCRIPT_STATE_DIR", str(tmp_path / "v2"))
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(tmp_path / "plugin"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    monkeypatch.setenv("PROBE_BASE_URL", server.url)
    monkeypatch.setattr(tapmain, "_shutdown_requested", False)
    monkeypatch.setattr(tapmain.killswitch, "is_ingestion_enabled", lambda **kw: (True, None))
    monkeypatch.setattr(tapmain.reconcile, "find_gaps", lambda *args, **kw: [])
    (tmp_path / "xdg-state" / "probe").mkdir(parents=True)
    (tmp_path / "xdg-state" / "probe" / off_times.OFF_TIMES_START_NAME).write_text(repr(BASE - 60))
    server.restarts = True
    server.accepts = {"restart_keeps_previous": True}
    folder = tmp_path / "codex"
    first = folder / "2026" / "12" / "01" / f"rollout-2026-12-01T16-49-01-{SID}.jsonl"
    second = folder / "2026" / "12" / "02" / f"rollout-2026-12-02T09-00-00-{SID}.jsonl"
    _write(second, ("on-1", BASE), ("on-2", BASE + 100))
    wire = Wire(server.url, "synthetic-token", "claude_code", timeout=5)
    journal = Journal(server.url, CUSTOMER, "claude_code")
    journal.ensure(SID, second, wire.receipts(SID), historical=False, cwd=str(tmp_path))
    assert journal.stage(SID, cwd=str(tmp_path)) is not None and journal.deliver(SID, wire)
    journal.close()
    old = server.stream_rows[SID]["stream_id"]
    published: list = []
    config = cfg.WatchConfig(session_id=SID, transcript_path=first, transcript_dir=folder, cwd=tmp_path,
                             plugin_root=None, token="synthetic-token", active_interval_s=1, idle_interval_s=1,
                             waiting=published.append)
    storage = tapmain.Storage(tmp_path / "legacy.db")
    yield SimpleNamespace(server=server, config=config, storage=storage, first=first, second=second, old=old,
                          published=published)
    storage.close()
    tg.host(None)


def _held(monkeypatch, path: Path | None) -> None:
    """`path` is held open for writing by its agent (lsof); None: no file is held."""
    monkeypatch.setattr(tapmain, "_list_other_writers", lambda p: {4242} if p == path else set())


def _started(chat) -> cfg.WatchConfig:
    """The loop as `tap watch --transcript-dir` starts it: on the rollout `_wait_for_codex_transcript` picks."""
    path = tapmain._wait_for_codex_transcript(chat.config.transcript_dir, SID, max_wait_s=1)
    return dataclasses.replace(chat.config, transcript_path=path)


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def _parked(published: list) -> list:
    return [r for r in published if r and r.get("text") == hosted.WAITING_REWRITTEN]


def test_a_live_chat_writing_the_other_rollout_is_sent_again_from_it_with_the_servers_copy_kept(
    chat, monkeypatch
):
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100), ("on-3", BASE + 200))  # its agent writes this
    _held(monkeypatch, chat.first)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    restart = next(p for p in posts if p.get("replaces_stream_id"))
    assert restart["replaces_stream_id"] == chat.old and restart["keeps_previous"] is True
    assert restart["source_byte_start"] == 0 and restart["source_byte_end"] == chat.first.stat().st_size
    assert "on-3" in _texts(restart) and not _parked(chat.published)


def test_the_journals_rollout_that_is_live_goes_on_without_a_restart(chat, monkeypatch):
    _write(chat.first, ("stale copy", BASE))
    with chat.second.open("ab") as handle:  # its agent goes on writing the file its stream was sent from
        handle.write(_line("on-3", BASE + 200))
    _held(monkeypatch, chat.second)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    assert not [p for p in posts if p.get("replaces_stream_id")] and {p["stream_id"] for p in posts} == {chat.old}
    assert any("on-3" in _texts(p) for p in posts[1:]) and not _parked(chat.published)


def test_a_gone_saved_rollout_is_sent_again_from_the_only_one_left(chat, monkeypatch):
    chat.second.unlink()
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100), ("on-3", BASE + 200))
    _held(monkeypatch, None)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    restart = next(p for p in chat.server.posts(SID) if p.get("replaces_stream_id"))
    assert restart["replaces_stream_id"] == chat.old and restart["keeps_previous"] is True and "on-3" in _texts(restart)


def test_a_line_written_while_off_in_the_live_rollout_is_never_sent(chat, monkeypatch):
    _write(chat.first, ("on-1 edited", BASE), ("SECRET", BASE + 150), ("on-3", BASE + 200))
    with tg.locked(SID):
        off_times.save_off_time(SID, off_at=BASE + 120, mark=0)
        off_times.save_off_time(SID, on_at=BASE + 180)
    _held(monkeypatch, None)
    _age(chat.second, 600)  # no file held: the one written last is the live one
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    restart = next(p for p in posts if p.get("replaces_stream_id"))
    assert "on-3" in _texts(restart) and not any("SECRET" in _texts(p) for p in posts)


def test_a_chat_whose_live_rollout_cannot_be_told_still_parks_as_wrong_file(chat, monkeypatch):
    _write(chat.first, ("on-1 edited", BASE), ("on-3", BASE + 200))
    _held(monkeypatch, None)
    now = time.time()
    for path in (chat.first, chat.second):
        os.utime(path, (now, now))  # written at the same moment, held by none
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    assert [p["batch_seq"] for p in chat.server.posts(SID)] == [0]
    assert _parked(chat.published)[-1]["facts"]["restart"] == RESTART_WRONG_FILE


def _named(chat, path: Path) -> cfg.WatchConfig:
    """The loop as `tap watch --transcript <path>` starts it (Codex's hook names the rollout it writes): no folder."""
    return dataclasses.replace(chat.config, transcript_path=path, transcript_dir=None)


def test_a_named_live_file_is_sent_again_from_itself_with_the_servers_copy_kept(chat, monkeypatch):
    """Smoke rw6 (real Codex 0.169.0): its hook passed `--transcript` with the rollout it writes, the journal's
    file was another, and the loop parked as `wrong_file` though it already read the right file."""
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100), ("on-3", BASE + 200))
    _held(monkeypatch, chat.first)
    _run_ticks(monkeypatch, _named(chat, chat.first), chat.storage, ticks=3)
    restart = next(p for p in chat.server.posts(SID) if p.get("replaces_stream_id"))
    assert restart["replaces_stream_id"] == chat.old and restart["keeps_previous"] is True
    assert restart["source_byte_start"] == 0 and restart["source_byte_end"] == chat.first.stat().st_size
    assert "on-3" in _texts(restart) and not _parked(chat.published)


def test_a_named_file_its_agent_does_not_write_still_parks_as_wrong_file(chat, monkeypatch):
    """Never swapped: the journal's file is the one held for writing, so the loop's own is not sent again."""
    _write(chat.first, ("on-1 edited", BASE), ("on-3", BASE + 200))
    _held(monkeypatch, chat.second)
    _run_ticks(monkeypatch, _named(chat, chat.first), chat.storage, ticks=3)
    assert [p["batch_seq"] for p in chat.server.posts(SID)] == [0]
    assert _parked(chat.published)[-1]["facts"]["restart"] == RESTART_WRONG_FILE


def test_a_named_loop_on_the_journals_own_file_goes_on_without_a_restart(chat, monkeypatch):
    _write(chat.first, ("stale copy", BASE))
    with chat.second.open("ab") as handle:
        handle.write(_line("on-3", BASE + 200))
    _held(monkeypatch, chat.first)  # even another file held changes nothing: its own is the journal's
    _run_ticks(monkeypatch, _named(chat, chat.second), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    assert not [p for p in posts if p.get("replaces_stream_id")] and {p["stream_id"] for p in posts} == {chat.old}
    assert any("on-3" in _texts(p) for p in posts[1:]) and not _parked(chat.published)


@pytest.mark.parametrize("written_later", [True, False])
def test_without_lsof_a_named_file_is_live_only_when_written_after_the_journals(chat, monkeypatch, written_later):
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100), ("on-3", BASE + 200))
    _age(chat.second if written_later else chat.first, 600)
    real_run = tapmain.subprocess.run

    def run(args, *rest, **kwargs):
        if args[0] == "lsof":
            raise FileNotFoundError("lsof")
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(tapmain.subprocess, "run", run)
    _run_ticks(monkeypatch, _named(chat, chat.first), chat.storage, ticks=3)
    restarts = [p for p in chat.server.posts(SID) if p.get("replaces_stream_id")]
    if written_later:
        assert restarts[0]["keeps_previous"] is True and "on-3" in _texts(restarts[0]) and not _parked(chat.published)
    else:
        assert not restarts and _parked(chat.published)[-1]["facts"]["restart"] == RESTART_WRONG_FILE


def test_a_fenced_callers_pinned_live_file_is_sent_again_from_itself(chat, monkeypatch):
    """One rule for every named file: a fenced caller's, pinned to the file the service accepted, restarts from
    that file (read through its pin) when it is the live one."""
    from tap.transcripts import pinned

    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100), ("on-3", BASE + 200))
    _held(monkeypatch, chat.first)
    info = os.stat(chat.first)
    token = pinned.hold_pin(chat.first, (info.st_dev, info.st_ino))
    try:
        _run_ticks(monkeypatch, _named(chat, chat.first), chat.storage, ticks=3)
    finally:
        pinned.release_pin(chat.first, token)
    restart = next(p for p in chat.server.posts(SID) if p.get("replaces_stream_id"))
    assert restart["keeps_previous"] is True and "on-3" in _texts(restart) and not _parked(chat.published)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_candidate_swapped_for_a_fifo_after_its_check_is_never_read(tmp_path, monkeypatch):
    """The journal's other file is judged too, and a sandboxed caller can write it: one swapped for a FIFO
    between `lstat` and the read is no candidate, and never blocks the loop."""
    import threading

    one, fifo = tmp_path / f"a-{SID}.jsonl", tmp_path / f"b-{SID}.jsonl"
    _write(one, ("on-1", BASE))
    os.mkfifo(fifo)
    real_lstat = os.lstat
    monkeypatch.setattr(tapmain.os, "lstat", lambda p, *a, **k: real_lstat(one if Path(p) == fifo else p, *a, **k))
    _held(monkeypatch, None)
    found: list = []
    worker = threading.Thread(target=lambda: found.append(tapmain._find_live_transcript([fifo, one], "claude_code",
                                                                                         SID)), daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive() and found == [one]


def test_the_journals_file_going_live_mid_run_parks_the_loop_reading_another(chat, monkeypatch):
    """The loop started on `first`; its agent now writes the journal's file: not swapped under a running loop
    (its off-stretch marks and its worker read `first`); its next start picks the journal's file."""
    _write(chat.first, ("on-1 edited", BASE), ("on-3", BASE + 200))
    _held(monkeypatch, chat.second)
    assert _started(chat).transcript_path == chat.second  # what its next start reads
    _run_ticks(monkeypatch, chat.config, chat.storage, ticks=3)
    assert [p["batch_seq"] for p in chat.server.posts(SID)] == [0]
    assert _parked(chat.published)[-1]["facts"]["restart"] == RESTART_WRONG_FILE


def test_a_batch_staged_from_the_other_file_is_delivered_before_the_restart(chat, monkeypatch):
    with chat.second.open("ab") as handle:
        handle.write(_line("on-3", BASE + 200))
    wire = Wire(chat.server.url, "synthetic-token", "claude_code", timeout=5)
    journal = Journal(chat.server.url, CUSTOMER, "claude_code")
    journal.ensure(SID, chat.second, wire.receipts(SID), historical=False, cwd=str(chat.config.cwd))
    assert journal.stage(SID, cwd=str(chat.config.cwd)) is not None  # staged, not delivered
    journal.close()
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100))
    _held(monkeypatch, chat.first)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    staged = next(p for p in posts if p["batch_seq"] == 1 and p["stream_id"] == chat.old)
    restart = next(p for p in posts if p.get("replaces_stream_id"))
    assert "on-3" in _texts(staged) and posts.index(staged) < posts.index(restart)
    assert restart["keeps_previous"] is True


def test_a_restart_put_off_never_finalizes_the_old_stream_on_a_past_loops_request(chat, monkeypatch):
    """A past loop asked for the chat's finalize when its agent exited, a batch still staged from the other
    file; the chat resumed and was rewritten. Its restart is put off until that batch goes, and nothing in
    between finalizes the old stream while its agent runs."""
    with chat.second.open("ab") as handle:
        handle.write(_line("on-3", BASE + 200))
    wire = Wire(chat.server.url, "synthetic-token", "claude_code", timeout=5)
    journal = Journal(chat.server.url, CUSTOMER, "claude_code")
    journal.ensure(SID, chat.second, wire.receipts(SID), historical=False, cwd=str(chat.config.cwd))
    assert journal.stage(SID, cwd=str(chat.config.cwd)) is not None
    journal.update(SID, finalize_requested=True)  # the past loop's exit
    journal.close()
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100))
    _held(monkeypatch, chat.first)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=3)
    posts = chat.server.posts(SID)
    restart = next(p for p in posts if p.get("replaces_stream_id"))
    assert not [p for p in posts[: posts.index(restart)] if p.get("finalize")], posts


@pytest.mark.parametrize("error", ["DeliveryPending", "ReconciliationRequired"])
def test_a_staged_batch_that_cannot_go_now_puts_the_restart_off_to_the_next_pass_never_parked(
    chat, monkeypatch, error
):
    with chat.second.open("ab") as handle:
        handle.write(_line("on-3", BASE + 200))
    wire = Wire(chat.server.url, "synthetic-token", "claude_code", timeout=5)
    journal = Journal(chat.server.url, CUSTOMER, "claude_code")
    journal.ensure(SID, chat.second, wire.receipts(SID), historical=False, cwd=str(chat.config.cwd))
    assert journal.stage(SID, cwd=str(chat.config.cwd)) is not None
    journal.close()
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100))
    _held(monkeypatch, chat.first)
    real_deliver, real_restart, calls = Journal.deliver, Journal.restart_stream, []

    def deliver_once_failing(self, *args, **kwargs):
        if not calls:
            calls.append("refused")
            raise getattr(journal_module, error)("synthetic: try again")
        return real_deliver(self, *args, **kwargs)

    def restart(self, *args, **kwargs):
        calls.append("stopping" if tapmain._shutdown_requested else "running")
        return real_restart(self, *args, **kwargs)

    monkeypatch.setattr(Journal, "deliver", deliver_once_failing)
    monkeypatch.setattr(Journal, "restart_stream", restart)
    _run_ticks(monkeypatch, _started(chat), chat.storage, ticks=6)
    assert calls[:2] == ["refused", "running"] and not _parked(chat.published)
    restart_post = next(p for p in chat.server.posts(SID) if p.get("replaces_stream_id"))
    assert restart_post["keeps_previous"] is True


def test_a_staged_batch_refused_for_good_waits_out_its_conflict_and_never_rejudges_every_pass(chat, monkeypatch):
    """A lasting 409 on the batch staged from the other file is the drain's to settle or wait out: the restart
    is not judged again (nor lsof run, nor the batch posted) on every pass meanwhile."""
    with chat.second.open("ab") as handle:
        handle.write(_line("on-3", BASE + 200))
    wire = Wire(chat.server.url, "synthetic-token", "claude_code", timeout=5)
    journal = Journal(chat.server.url, CUSTOMER, "claude_code")
    journal.ensure(SID, chat.second, wire.receipts(SID), historical=False, cwd=str(chat.config.cwd))
    assert journal.stage(SID, cwd=str(chat.config.cwd)) is not None
    journal.close()
    _write(chat.first, ("on-1 edited", BASE), ("on-2", BASE + 100))
    looks: list = []
    monkeypatch.setattr(tapmain, "_list_other_writers",
                        lambda p: looks.append(tapmain._shutdown_requested) or ({4242} if p == chat.first else set()))
    chat.server.upload_status, chat.server.upload_body = 409, {"detail": "synthetic conflict"}
    config = _started(chat)
    looks.clear()
    _run_ticks(monkeypatch, config, chat.storage, ticks=10)
    running = [stopping for stopping in looks if not stopping]  # its stopping pass judges it once more, as before
    assert len(running) == 2 and len(chat.server.posts(SID)) == 2 and not _parked(chat.published)


def test_find_live_transcript_counts_only_this_chats_plain_files_each_once(tmp_path, monkeypatch):
    one, two = tmp_path / f"a-{SID}.jsonl", tmp_path / f"b-{SID}.jsonl"
    _write(one, ("on-1", BASE))
    _write(two, ("on-1", BASE))
    _age(one, 600)
    other = tmp_path / "c-other.jsonl"
    other.write_bytes(json.dumps({"type": "user", "sessionId": "another-chat", "uuid": "u", "timestamp":
                                  "2026-12-01T00:00:00.000Z", "message": {"role": "user", "content": "x"}}).encode()
                      + b"\n")
    link, alias = tmp_path / f"d-{SID}.jsonl", tmp_path / f"e-{SID}.jsonl"
    link.symlink_to(two)
    os.link(one, alias)
    find = tapmain._find_live_transcript
    _held(monkeypatch, None)
    assert find([one], "claude_code", SID) == one  # the only one
    assert find([one, other], "claude_code", SID) == one  # another chat's file is no candidate
    assert find([one, link], "claude_code", SID) == one  # a link is never opened
    assert find([one, alias], "claude_code", SID) == one  # two names of one file are one file
    assert find([one, two], "claude_code", SID) == two  # none held: written last
    _held(monkeypatch, one)
    assert find([one, two], "claude_code", SID) == one  # held for writing beats written last
    monkeypatch.setattr(tapmain, "_list_other_writers", lambda p: {4242})
    assert find([one, two], "claude_code", SID) == two  # both held: written last
    now = time.time()
    for path in (one, two):
        os.utime(path, (now, now))
    assert find([one, two], "claude_code", SID) is None  # a tie
    assert find([tmp_path / "gone.jsonl"], "claude_code", SID) is None


@pytest.mark.skipif(sys.platform == "win32" or not any(
    (Path(d) / "lsof").exists() for d in os.environ.get("PATH", "").split(os.pathsep)), reason="needs lsof")
def test_the_file_another_process_writes_is_the_live_one_though_another_was_written_later(tmp_path):
    held, newer = tmp_path / f"a-{SID}.jsonl", tmp_path / f"b-{SID}.jsonl"
    _write(held, ("on-1", BASE))
    _write(newer, ("on-1", BASE))
    _age(held, 600)

    def hold(mode: str) -> subprocess.Popen:
        holder = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1], sys.argv[2]); "
                                   "print(1, flush=True); time.sleep(30)", str(held), mode],
                                  stdout=subprocess.PIPE, text=True)
        assert holder.stdout.readline().strip() == "1"
        return holder

    for mode, picked in (("a", held), ("r", newer)):  # a viewer that only reads it does not count
        holder = hold(mode)
        try:
            assert tapmain._find_live_transcript([held, newer], "claude_code", SID) == picked, mode
        finally:
            holder.kill()
            holder.wait()
    assert tapmain._find_live_transcript([held, newer], "claude_code", SID) == newer  # none held: written last


def test_a_scoped_pin_holds_for_its_own_thread_only(tmp_path):
    """The check of a candidate never refuses another recorder reading the same file (one resumed beside it)."""
    import threading

    from tap.transcripts import pinned

    path = tmp_path / f"a-{SID}.jsonl"
    _write(path, ("on-1", BASE))
    seen: list = []
    with pinned.hold_scoped_pin(path, (0, 0)):
        assert pinned.get_pin(path) == (0, 0)
        worker = threading.Thread(target=lambda: seen.append(pinned.get_pin(path)))
        worker.start()
        worker.join(5)
        with pytest.raises(pinned.TranscriptSwapped):
            pinned.open_transcript(path)
    assert seen == [None] and pinned.get_pin(path) is None

"""A captured Claude chat's sub-agents are sent as they run, only while Probe is on for it, over real HTTP."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from tap import subagents
from tap.subagents import parent_chat
from tap.subagents import subagents as uploads_module
from tap.subagents import sweep as sweep_module
from tap.subagents.sweep import ServerTrouble, Sweep, get_journal_root
from tap.transcripts import capture_gate, capture_off_times, off_times
from tap.transcripts.journal import Journal, SubagentsNotTaken, Wire
from tap.transcripts.session_identity import get_subagent_session_id

_STUB = Path(__file__).resolve().parents[3] / "tests" / "capture_stub.py"
_spec = importlib.util.spec_from_file_location("capture_stub", _STUB)
capture_stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capture_stub)

NOW = time.time()


def _line(sid: str, text: str, at: float, *, agent: str | None = None, cwd: str) -> str:
    record = {"type": "user", "sessionId": sid, "uuid": str(uuid4()), "cwd": cwd, "isSidechain": agent is not None,
              "timestamp": datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z"),
              "message": {"role": "user", "content": text}}
    return json.dumps(record | ({"agentId": agent} if agent else {})) + "\n"


class Machine:
    """One computer: a stub server, the chats' journal and the files of the chats in it."""

    def __init__(self, root: Path) -> None:
        self.project, self.cwd = root / "projects" / "p", str(root / "work")
        self.project.mkdir(parents=True)
        self.server = capture_stub.IngestStub(protocol=3).start()
        self.sweep = self.make_sweep()

    def make_wire(self) -> Wire:
        return Wire(self.server.base_url, "token", "claude_code")

    def make_journal(self, *, team: str = capture_stub.CUSTOMER, **kw) -> Journal:
        return Journal(self.server.base_url, team, "claude_code", **kw)

    def make_sweep(self, should_stop=lambda: False) -> Sweep:
        journal = self.make_journal()
        journal.close()
        return Sweep(journal.directory, self.make_wire, should_stop, rest=lambda _seconds: None)

    def add_chat(self, *, is_live: bool = True) -> str:
        sid = str(uuid4())
        path = self.project / f"{sid}.jsonl"
        path.write_text(_line(sid, "the chat's own line", NOW - 9000, cwd=self.cwd))
        journal = self.make_journal()
        journal.ensure(sid, path, self.make_wire().receipts(sid), historical=not is_live, cwd=self.cwd)
        journal.close()
        return sid

    def write(self, sid: str, agent: str, *lines: tuple[str, float], folder: str = "", quiet_for: float = 3600,
              mode: str = "a") -> str:
        """Write a sub-agent's lines `(text, time)`; its chat's id."""
        path = self.project / sid / "subagents" / folder / f"agent-{agent}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode) as handle:
            handle.writelines(_line(sid, text, at, agent=agent, cwd=self.cwd) for text, at in lines)
        os.utime(path, (time.time() - quiet_for,) * 2)
        return get_subagent_session_id(sid, agent)

    def get_state(self, subagent: str) -> dict | None:
        journal = self.make_journal(directory=get_journal_root(self.sweep.journal_folder))
        try:
            return journal.get(subagent)
        finally:
            journal.close()

    def get_sent(self, subagent: str) -> list[dict]:
        return [payload for sid, payload in self.server.subagent_batches if sid == subagent]

    def set_switch(self, sid: str, value: str) -> None:
        folder = capture_gate.sessions_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sid}.state").write_text(value + "\n")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("PROBE_TRANSCRIPT_STATE_DIR", str(tmp_path / "v2"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(tmp_path / "plugin"))
    since = capture_gate.sessions_dir().parent / off_times.OFF_TIMES_START_NAME
    since.parent.mkdir(parents=True)
    since.write_text(repr(NOW - 30 * 86400))
    capture_off_times._write(capture_off_times._get_file(), {"v": 1, "since": NOW - 30 * 86400, "sources": {}})
    monkeypatch.setattr(uploads_module, "_uploads", {})
    monkeypatch.setattr(uploads_module, "_handle_idle", None)
    machine = Machine(tmp_path)
    yield machine
    machine.server.stop()


def _text(batches: list[dict]) -> str:
    return json.dumps(batches)


# -- what goes ---------------------------------------------------------------------


@pytest.mark.parametrize("folder", ["", "nested/deeper", "workflows/wf_1"])
def test_a_captured_chats_subagent_is_sent_whole_and_names_its_parent(machine, folder):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("first words", NOW - 8000), ("last words", NOW - 7000), folder=folder)
    result = machine.sweep.run()
    sent = machine.get_sent(chat)
    assert "first words" in _text(sent) and "last words" in _text(sent)
    assert {batch["parent_session_id"] for batch in sent} == {sid}
    assert sent[-1]["finalize"] is True and not result.has_more
    assert machine.server.stream(chat)["source_byte_end"] == next(machine.project.rglob("agent-a1.jsonl")).stat().st_size
    # Nothing of it, and no title, through the doors that list a chat.
    assert machine.server.batches == []
    assert not [path for _method, path in machine.server.requests if path.endswith("/title")]


def test_a_running_subagent_is_sent_as_it_writes_and_ended_once_quiet(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("one", NOW), quiet_for=0)
    assert machine.sweep.run().has_more
    assert not any(batch.get("finalize") for batch in machine.get_sent(chat))
    machine.write(sid, "a1", ("two", NOW), quiet_for=0)
    machine.sweep.run()
    assert "two" in _text(machine.get_sent(chat))
    machine.write(sid, "a1", quiet_for=3600)
    assert not machine.sweep.run().has_more
    assert machine.get_sent(chat)[-1]["finalize"] is True
    # It goes on after its end, in the same stream.
    machine.write(sid, "a1", ("resumed", NOW))
    with (machine.project / f"{sid}.jsonl").open("a") as handle:
        handle.write(_line(sid, "the chat goes on", NOW, cwd=machine.cwd))
    machine.sweep.run()
    assert "resumed" in _text(machine.get_sent(chat))
    assert len({batch["stream_id"] for batch in machine.get_sent(chat)}) == 1
    assert [batch["batch_seq"] for batch in machine.get_sent(chat)] == list(range(len(machine.get_sent(chat))))


def test_a_secret_in_it_is_hidden_as_in_a_chat(machine):
    sid, key = machine.add_chat(), "sk-ant-api03-" + "Ab3dEf6hIj9k" * 7 + "-AAAAAA"
    chat = machine.write(sid, "a1", (f"export ANTHROPIC_API_KEY={key}", NOW - 8000))
    machine.sweep.run()
    assert machine.get_sent(chat) and key not in _text(machine.get_sent(chat))


# -- only while the chat that started it is captured -----------------------------------


def test_nothing_goes_for_a_chat_that_is_not_captured_live(machine):
    imported = machine.add_chat(is_live=False)
    machine.write(imported, "a1", ("of an imported chat", NOW - 8000))
    machine.write(str(uuid4()), "a2", ("of a chat never captured", NOW - 8000))
    machine.sweep.run()
    assert machine.server.subagent_batches == []
    assert not get_journal_root(machine.sweep.journal_folder).exists()


def test_nothing_goes_while_probe_is_off_for_its_chat_and_the_off_lines_never_do(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("before", NOW - 8000), ("while off", NOW - 6000))
    machine.set_switch(sid, "off")
    off_times.save_off_time(sid, off_at=NOW - 7000, mark=10)
    machine.sweep.run()
    assert machine.server.subagent_batches == []
    machine.set_switch(sid, "full")
    off_times.save_off_time(sid, on_at=NOW - 5000)
    machine.write(sid, "a1", ("after", NOW - 4000))
    machine.sweep.run()
    sent = _text(machine.get_sent(chat))
    assert "before" in sent and "after" in sent and "while off" not in sent
    assert "while off" not in _text(machine.server.subagent_batches)


def test_probe_turned_off_between_two_batches_stops_the_next(machine, monkeypatch):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", *[(f"{i} " + os.urandom(300_000).hex(), NOW - 8000 + i) for i in range(8)])
    post = Wire.post_subagent

    def post_and_turn_off(wire, body):
        answer = post(wire, body)
        machine.set_switch(sid, "off")
        return answer

    monkeypatch.setattr(Wire, "post_subagent", post_and_turn_off)
    machine.sweep.run()
    assert len(machine.get_sent(chat)) == 1


def test_a_subagent_that_ran_wholly_while_off_is_not_begun(machine):
    sid = machine.add_chat()
    machine.write(sid, "a1", ("while off", NOW - 6000))
    off_times.save_off_time(sid, off_at=NOW - 7000, mark=10)
    off_times.save_off_time(sid, on_at=NOW - 5000)
    machine.sweep.run()
    assert machine.server.subagent_batches == [] and not machine.server.streams


def test_lines_from_before_this_computer_timed_off_are_left_out(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("not vouched for", NOW - 40 * 86400), ("vouched for", NOW - 8000))
    machine.sweep.run()
    assert "vouched for" in _text(machine.get_sent(chat)) and "not vouched for" not in _text(machine.get_sent(chat))


def test_lines_from_a_capture_off_never_go(machine):
    """`probe capture off`, then on: the chat's bytes are sealed, its sub-agents' lines are held back by time."""
    sid = machine.add_chat()
    # Off from its first line and timed, so the seal's gap, which starts at 0 too, says nothing new.
    off_times.save_off_time(sid, off_at=NOW - 9500, mark=0)
    off_times.save_off_time(sid, on_at=NOW - 9000)
    capture_gate.write_gaps(sid, [[0, 10]])
    chat = machine.write(sid, "a1", ("before", NOW - 8000), ("capture off", NOW - 6000), ("after", NOW - 4000))
    assert capture_off_times.save_capture_off_time("claude_code", NOW - 7000, NOW - 5000)
    machine.sweep.run()
    sent = _text(machine.get_sent(chat))
    assert "before" in sent and "after" in sent and "capture off" not in sent


def test_lines_from_before_capture_offs_were_timed_are_left_out(machine):
    """An earlier `probe capture off` left no time: the chats sealed then may show no trace of it any more."""
    capture_off_times._get_file().unlink()
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("maybe while capture was off", NOW - 6000), quiet_for=0)
    machine.sweep.run()
    assert machine.server.subagent_batches == []
    machine.write(sid, "a1", ("since then", time.time() + 5), quiet_for=0)
    machine.sweep.run()
    assert "since then" in _text(machine.get_sent(chat)) and "maybe" not in _text(machine.get_sent(chat))


def test_what_both_teams_have_of_a_chat_holds_nothing_back():
    ranges = parent_chat._get_uncovered({(0, 100), (120, 200)}, ((0, 40), (60, 130)))
    assert ranges == ((40, 60), (130, 200))


def test_lines_from_while_another_team_had_the_chat_never_go_to_this_one(machine):
    sid = machine.add_chat()
    path = machine.project / f"{sid}.jsonl"
    journal = machine.make_journal()
    journal.stage(sid, cwd=machine.cwd)
    journal.deliver(sid, machine.make_wire())
    journal.close()
    chat = machine.write(sid, "a1", ("this team's", NOW - 8500), ("the other team's", NOW - 6000))
    with path.open("a") as handle:
        handle.write(_line(sid, "written for the other team", NOW - 7000, cwd=machine.cwd))
    other = machine.make_journal(team="another-team")
    receipts = {**machine.make_wire().receipts("absent"), "customer_id": "another-team", "session_id": sid}
    other.ensure(sid, path, receipts, historical=False, cwd=machine.cwd)
    state = other.get(sid)
    other.update(sid, source_byte_end=path.stat().st_size)
    assert state["carried_gaps"]
    other.close()
    machine.sweep.run()  # not known yet when the other team's time ended: all since it began is left out
    assert "this team's" in _text(machine.get_sent(chat)) and "the other team's" not in _text(machine.get_sent(chat))
    with path.open("a") as handle:
        handle.write(_line(sid, "back in this team", NOW - 5000, cwd=machine.cwd))
    machine.write(sid, "a1", ("back again", NOW - 4000))
    machine.sweep.run()
    sent = _text(machine.get_sent(chat))
    assert "this team's" in sent and "back again" in sent and "the other team's" not in sent


@pytest.mark.parametrize("what", ["off", "off and on", "folder"])
def test_a_switch_moved_while_a_batch_is_built_holds_it_back(machine, monkeypatch, what):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("before", NOW - 8000))
    stage, moved = Journal.stage, []

    def write_while_off(journal, *args, **kw):
        if not moved:
            moved.append(1)
            machine.write(sid, "a1", ("while off", time.time()))
            if what == "folder":
                monkeypatch.setattr(sweep_module.cfg, "cwd_disabled", lambda _cwd: True)
            else:
                off_times.save_off_time(sid, off_at=time.time() - 1, mark=10)
                if what == "off":
                    machine.set_switch(sid, "off")
                else:
                    off_times.save_off_time(sid, on_at=time.time() + 1)
        return stage(journal, *args, **kw)

    monkeypatch.setattr(Journal, "stage", write_while_off)
    machine.sweep.run()
    assert "while off" not in _text(machine.server.subagent_batches)
    if what == "off and on":
        assert "before" in _text(machine.get_sent(chat))
    else:
        assert machine.server.subagent_batches == []


def test_a_passing_local_failure_is_tried_again_though_the_file_never_changes(machine, monkeypatch):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("words", NOW - 8000))
    monkeypatch.setattr(sweep_module, "TROUBLE_WAIT_SECONDS", 0)
    with monkeypatch.context() as patch:
        patch.setattr(Journal, "stage", lambda *_, **__: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
        assert machine.sweep.run().has_more
    machine.sweep.run()
    assert "words" in _text(machine.get_sent(chat))


def test_chats_that_cannot_be_judged_yet_take_no_place_in_a_pass(machine, monkeypatch):
    monkeypatch.setattr(sweep_module, "MAX_FILES_PER_SWEEP", 2)
    held, free = machine.add_chat(), machine.add_chat()
    for i in range(3):
        machine.write(held, f"a{i}", ("words", NOW - 8000), quiet_for=700)
    chat = machine.write(free, "a1", ("words", NOW - 8000), quiet_for=3000)
    load = sweep_module.load_vouch
    monkeypatch.setattr(sweep_module, "load_vouch", lambda parent: None if parent.session_id == held else load(parent))
    machine.sweep.run()
    assert {sent for sent, _ in machine.server.subagent_batches} == {chat}


def test_a_subagent_found_before_its_first_line_is_sent_once_it_writes(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", quiet_for=0)
    assert machine.sweep.run().has_more
    machine.write(sid, "a1", ("words", NOW), quiet_for=0)
    machine.sweep.run()
    assert "words" in _text(machine.get_sent(chat))


def test_a_folder_switched_off_sends_nothing(machine, monkeypatch):
    sid = machine.add_chat()
    machine.write(sid, "a1", ("words", NOW - 8000))
    monkeypatch.setattr(sweep_module.cfg, "cwd_disabled", lambda cwd: str(cwd) == machine.cwd)
    machine.sweep.run()
    assert machine.server.subagent_batches == []


def test_off_times_are_kept_from_the_first_pass_on_before_any_subagent_runs(machine):
    capture_off_times._get_file().unlink()
    sid = machine.add_chat()
    machine.sweep.run()
    chat = machine.write(sid, "a1", ("the first sub-agent's first line", time.time()), quiet_for=0)
    machine.sweep.run()
    assert "first line" in _text(machine.get_sent(chat))


@pytest.mark.skipif(os.name == "nt", reason="links and FIFOs")
def test_a_link_and_a_fifo_are_never_read(machine, tmp_path):
    sid = machine.add_chat()
    folder = machine.project / sid / "subagents"
    folder.mkdir(parents=True)
    other = tmp_path / "other.jsonl"
    other.write_text(_line(sid, "elsewhere", NOW - 8000, agent="a1", cwd=machine.cwd))
    (folder / "agent-a1.jsonl").symlink_to(other)
    os.mkfifo(folder / "agent-a2.jsonl")
    machine.sweep.run()
    assert machine.server.subagent_batches == []


def test_a_file_that_names_another_chat_is_not_sent_as_this_ones(machine):
    sid = machine.add_chat()
    path = machine.project / sid / "subagents" / "agent-a1.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(_line(str(uuid4()), "of another chat", NOW - 8000, agent="a1", cwd=machine.cwd))
    os.utime(path, (NOW - 3600, NOW - 3600))
    assert not machine.sweep.run().has_more
    assert machine.server.subagent_batches == []


# -- the server's answers ------------------------------------------------------------


def test_an_older_server_takes_nothing_and_lists_nothing(machine):
    machine.server.has_subagents_door = False
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("words", NOW - 8000))
    with pytest.raises(SubagentsNotTaken):
        machine.sweep.run()
    assert machine.server.batches == [] and machine.server.streams == {}
    machine.server.has_subagents_door = True  # the server is updated: the batch kept goes
    machine.sweep.run()
    assert "words" in _text(machine.get_sent(chat))


@pytest.mark.parametrize("is_begun", [False, True])
def test_a_deleted_parent_ends_its_subagent_for_good(machine, is_begun):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("words", NOW - 8000), quiet_for=0 if is_begun else 3600)
    if is_begun:
        machine.sweep.run()
        machine.write(sid, "a1", ("more", NOW - 7000))
    before = len(machine.server.subagent_batches)
    machine.server.deleted.add(sid)
    machine.sweep.run()
    assert machine.get_state(chat)["deleted"]
    asked = len(machine.server.requests)
    machine.write(sid, "a1", ("still more", NOW - 6000))
    machine.make_sweep().run()
    assert len(machine.server.requests) == asked and len(machine.server.subagent_batches) == before


def test_a_chat_known_to_be_deleted_drops_what_waits_of_its_subagents(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("words", NOW - 8000))
    machine.server.refusing = True
    machine.sweep.run()
    journal = machine.make_journal()
    journal.mark_deleted(sid)
    journal.close()
    machine.server.refusing = False
    machine.sweep.run()
    assert machine.get_state(chat)["deleted"] and machine.server.subagent_batches == []


def test_a_failing_server_ends_the_pass_and_one_failing_file_does_not(machine, monkeypatch):
    sid = machine.add_chat()
    for i in range(5):
        machine.write(sid, f"a{i}", ("words", NOW - 8000 + i), quiet_for=3600 + i)
    machine.server.refusing = True
    with pytest.raises(ServerTrouble):
        machine.sweep.run()
    machine.server.refusing = False
    machine.sweep = machine.make_sweep()
    post, stuck = Wire.post_subagent, get_subagent_session_id(sid, "a0")
    monkeypatch.setattr(Wire, "post_subagent", lambda wire, body: (
        (503, {}) if json.loads(body)["session_id"] == stuck else post(wire, body)))
    machine.sweep.run()
    assert len({chat for chat, _ in machine.server.subagent_batches}) == 4


def test_a_subagent_an_import_sent_before_goes_on_where_the_import_ended(machine):
    sid = machine.add_chat()
    chat = machine.write(sid, "a1", ("imported", NOW - 8000))
    path = machine.project / sid / "subagents" / "agent-a1.jsonl"
    journal = machine.make_journal()
    journal.ensure(chat, path, machine.make_wire().receipts(chat), historical=True, cwd=machine.cwd)
    while journal.stage(chat, cwd=machine.cwd, finalize=True) is not None:
        journal.deliver(chat, machine.make_wire())
    journal.close()
    imported = machine.server.stream(chat)
    machine.write(sid, "a1", ("written since", NOW - 7000))
    machine.sweep.run()
    sent = machine.get_sent(chat)
    assert "written since" in _text(sent) and '"imported"' not in _text(sent)
    assert sent[0]["batch_seq"] == imported["last_seq"] + 1 and sent[0]["stream_id"] == imported["stream_id"]


# -- its own budget ------------------------------------------------------------------


def test_a_pass_takes_the_newest_files_first_within_its_budget(machine, monkeypatch):
    monkeypatch.setattr(sweep_module, "MAX_FILES_PER_SWEEP", 3)
    sid = machine.add_chat()
    chats = [machine.write(sid, f"a{i}", ("words", NOW - 8000), quiet_for=4000 + i) for i in range(5)]
    result = machine.sweep.run()
    assert {chat for chat, _ in machine.server.subagent_batches} == set(chats[:3])
    assert result.has_more and result.is_sending
    result = machine.sweep.run()
    assert {chat for chat, _ in machine.server.subagent_batches} == set(chats)
    assert not result.has_more and not result.is_sending


def test_finished_subagents_are_not_looked_at_again(machine, monkeypatch):
    sid = machine.add_chat()
    for i in range(3):
        machine.write(sid, f"a{i}", ("words", NOW - 8000))
    machine.sweep.run()
    monkeypatch.setattr(sweep_module, "_open_journal", lambda *_: pytest.fail("nothing is left to do"))
    asked = len(machine.server.requests)
    assert not machine.sweep.run().has_more
    monkeypatch.undo()
    assert len(machine.server.requests) == asked


def test_a_new_subagent_of_a_finished_chat_is_found(machine):
    sid = machine.add_chat()
    machine.write(sid, "a1", ("words", NOW - 8000))
    machine.sweep.run()
    chat = machine.write(sid, "a2", ("new", NOW - 100))
    machine.sweep.run()
    assert "new" in _text(machine.get_sent(chat))


# -- the thread ----------------------------------------------------------------------


def _wait_for(check, seconds: float = 20) -> None:
    until = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < until, "did not happen in time"
        time.sleep(0.02)


def test_the_uploads_end_by_themselves_after_the_recorder_did_and_say_so(machine, monkeypatch):
    monkeypatch.setattr(uploads_module, "SWEEP_EVERY_SECONDS", 0.05)
    monkeypatch.setattr(sweep_module, "MAX_FILES_PER_SWEEP", 2)
    told = []
    subagents.watch_sending(lambda: told.append(subagents.is_sending()))
    sid = machine.add_chat()
    for i in range(6):
        machine.write(sid, f"a{i}", ("words", NOW - 8000))
    subagents.poke(machine.sweep.journal_folder, "claude_code", sid, machine.make_wire, lambda: False, is_last=True)
    assert subagents.is_sending()
    _wait_for(lambda: told)
    assert told[0] is False and len({chat for chat, _ in machine.server.subagent_batches}) == 6


def test_a_recorder_that_ends_gets_one_more_pass_at_once(machine):
    sid, folder = machine.add_chat(), machine.sweep.journal_folder
    chat = machine.write(sid, "a1", ("first", NOW), quiet_for=0)
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: False)
    uploads = uploads_module._uploads[str(folder)]
    _wait_for(lambda: machine.get_sent(chat) and not uploads.is_sending)  # it waits a minute for the next one
    machine.write(sid, "a1", ("last words", NOW), quiet_for=0)
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: False, is_last=True)
    assert uploads.is_sending
    _wait_for(lambda: not uploads.is_sending)
    assert "last words" in _text(machine.get_sent(chat))


def test_a_batch_waits_for_a_chats_own_pass(machine, monkeypatch):
    monkeypatch.setattr(uploads_module, "_chat_passes", {})
    sid, folder = machine.add_chat(), machine.sweep.journal_folder
    chats = [machine.write(sid, f"a{i}", ("words", NOW - 8000)) for i in range(3)]
    subagents.note_chat_pass("another chat")
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: False)
    _wait_for(lambda: machine.server.subagent_batches)
    time.sleep(0.5)
    assert len(machine.server.subagent_batches) == 1
    subagents.poke(folder, "codex", "another chat", machine.make_wire, lambda: False)  # its pass is over
    _wait_for(lambda: {chat for chat, _ in machine.server.subagent_batches} == set(chats))


def test_only_claude_chats_start_the_uploads_and_a_stop_ends_them(machine):
    folder = machine.sweep.journal_folder
    sid = machine.add_chat()
    machine.write(sid, "a1", ("words", NOW - 8000))
    subagents.poke(folder, "codex", sid, machine.make_wire, lambda: False)
    assert str(folder) not in uploads_module._uploads
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: True)
    _wait_for(lambda: not subagents.is_sending())
    assert machine.server.subagent_batches == []


def test_an_older_server_is_left_alone_for_an_hour(machine):
    machine.server.has_subagents_door = False
    sid, folder = machine.add_chat(), machine.sweep.journal_folder
    machine.write(sid, "a1", ("words", NOW - 8000))
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: False)
    _wait_for(lambda: not subagents.is_sending())
    asked = len(machine.server.requests)
    subagents.poke(folder, "claude_code", sid, machine.make_wire, lambda: False, is_last=True)
    assert not subagents.is_sending() and len(machine.server.requests) == asked

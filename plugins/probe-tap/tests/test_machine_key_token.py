"""The tap's token order with a machine key (one-machine-key PR5): env > machine key > `.token` > CLI capture
key, the machine key only for an agent switched on here (D16), to its own server (D26), and over a `.token`
only once the server said the agent is on here and that `.token` is this team's, asked with the `.token` itself
(D17: a `tap pair` key is tied to no machine, so the setting door's `none` vouches for nothing)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tap import config as cfg
from tap import device_identity, httpclient, machine_key

SERVER = "https://api.prbe.ai"
MACHINE = "probe_pat_" + "m" * 32
PAIRED = "ros_ing_paired"
DEVICE = "d" * 32


def _mark(token: str) -> dict:
    return {"token_kind": "machine", "token_sha256": hashlib.sha256(token.encode()).hexdigest()[:16]}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(plugin))
    monkeypatch.setenv("PROBE_CONFIG_PATH", str(tmp_path / "probe" / "config.json"))
    monkeypatch.setenv("PROBE_DEVICE_ID_PATH", str(tmp_path / "device.json"))
    for name in ("PROBE_BASE_URL", "PROBE_INGEST_TOKEN", "PROBE_TAP_SOURCE", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "device.json").write_text(json.dumps({"device_instance_id": DEVICE}))
    monkeypatch.setattr(machine_key, "_machine_fingerprints", set())
    monkeypatch.setattr(machine_key, "_kept_records", {})
    return tmp_path


def _write_cli_config(isolated: Path, context: dict) -> None:
    path = isolated / "probe" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 2, "current_context": "default", "contexts": {"default": context}}))


def _machine_context(**extra) -> dict:
    return {"base_url": SERVER, "token": MACHINE, **_mark(MACHINE), **extra}


@pytest.fixture
def asked(monkeypatch):
    """The server's answers, recorded: the setting door (`owner`, `state`), the receipts door asked with the
    `.token` (`token_team`) and `/v1/me` asked with the machine key (`machine_team`). `status`: every answer's."""
    calls: list[dict] = []
    state = {"owner": "same", "state": "on", "token_team": "team-a", "machine_team": "team-a", "status": 200}

    def get_json(url, *, bearer=None, timeout=None, headers=None):
        calls.append({"url": url, "bearer": bearer, "headers": dict(headers or {})})
        if state["status"] != 200:
            return httpclient.Response(state["status"], b"{}", httpclient.classify(state["status"], False))
        if "/receipts" in url:
            body = {"customer_id": state["token_team"]}
        elif url.endswith("/v1/me"):
            body = {"customer_id": state["machine_team"]}
        else:
            body = {"legacy_key_owner": state["owner"], "state": state["state"]}
        return httpclient.Response(200, json.dumps(body).encode(), httpclient.Classification.SUCCESS)

    monkeypatch.setattr(httpclient, "get_json", get_json)
    return calls, state


def test_the_machine_key_wins_over_the_cli_capture_key(isolated, asked):
    _write_cli_config(isolated, _machine_context(ingest_token="ros_ing_cli"))
    assert cfg.load_token() == MACHINE
    assert asked[0] == []  # no `.token`: nothing to ask


def test_an_unmarked_or_stale_mark_is_not_a_machine_key(isolated, asked):
    _write_cli_config(isolated, {"base_url": SERVER, "token": MACHINE, "ingest_token": "ros_ing_cli"})
    assert cfg.load_token() == "ros_ing_cli"
    _write_cli_config(isolated, {**_machine_context(ingest_token="ros_ing_cli"), "token": "probe_pat_other"})
    assert cfg.load_token() == "ros_ing_cli"  # an older CLI wrote another `token` and left the mark


def test_an_agent_switched_off_here_never_gets_the_machine_key(isolated, asked):
    _write_cli_config(isolated, _machine_context(ingest_token="ros_ing_cli"))
    cfg.disabled_file().write_text("")
    assert cfg.load_token() == "ros_ing_cli"


def test_an_agent_never_installed_here_never_gets_the_machine_key(isolated, asked, monkeypatch):
    _write_cli_config(isolated, _machine_context())
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PLUGIN_DIR", str(isolated / "missing"))
    assert cfg.load_token() is None


def test_the_machine_key_goes_only_to_its_own_server(isolated, asked, monkeypatch):
    _write_cli_config(isolated, _machine_context(ingest_token="ros_ing_cli"))
    monkeypatch.setenv("PROBE_BASE_URL", "https://elsewhere.example")
    assert cfg.load_token() is None  # neither stored key goes to another server (D26)


def test_the_environment_overrides_the_machine_key(isolated, asked, monkeypatch):
    _write_cli_config(isolated, _machine_context())
    monkeypatch.setenv("PROBE_INGEST_TOKEN", "ros_ing_env")
    assert cfg.load_token() == "ros_ing_env"


@pytest.mark.parametrize("owner", ["none", "same"])
def test_a_token_of_the_same_team_gives_way(isolated, asked, owner):
    calls, state = asked
    state["owner"] = owner
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == MACHINE
    setting, receipts, me = calls
    assert setting["url"] == f"{SERVER}/v1/client-installations/current/capture/claude_code"
    assert setting["bearer"] == MACHINE
    assert setting["headers"] == {"X-Probe-Key-Limit": "read", "X-Probe-Device": DEVICE}
    assert receipts["url"] == f"{SERVER}/ingest/v1/sessions/claude_code/{machine_key.TEAM_CHECK_SESSION_ID}/receipts"
    assert receipts["bearer"] == PAIRED and receipts["headers"] == {}  # asked with the .token itself
    assert (me["url"], me["bearer"]) == (f"{SERVER}/v1/me", MACHINE)
    assert me["headers"]["X-Probe-Key-Limit"] == "read"
    assert cfg.load_token() == MACHINE and len(calls) == 3  # the answer is kept


@pytest.mark.parametrize("owner", ["none", "same"])
def test_a_standalone_token_of_another_team_is_kept(isolated, asked, owner):
    """`tap pair` keys are tied to no machine: the setting door says `none` (or `same`, for the CLI's own key)
    while the `.token` is another team's. Only the `.token` itself can say so."""
    _calls, state = asked
    state["owner"], state["token_team"] = owner, "team-b"
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED


@pytest.mark.parametrize(("owner", "switch"), [("other", "on"), ("same", "off"), ("none", None)])
def test_another_teams_keys_or_a_switch_not_on_keeps_the_token(isolated, asked, owner, switch, monkeypatch):
    calls, state = asked
    state["owner"], state["state"] = owner, switch
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED
    assert cfg.load_token() == PAIRED and len(calls) == 1  # kept for a while, never asking the .token
    state["owner"], state["state"] = "same", "on"  # turned on later (`probe capture on`)
    later = machine_key.time.time() + machine_key.OWNER_RETRY_SECONDS + 1
    monkeypatch.setattr(machine_key.time, "time", lambda: later)
    assert cfg.load_token() == MACHINE


def test_no_answer_keeps_the_token_and_asks_again_later(isolated, asked, monkeypatch):
    calls, state = asked
    state["status"] = 403
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED
    assert cfg.load_token() == PAIRED and len(calls) == 1  # inside the wait: not asked again
    state["status"] = 200
    later = machine_key.time.time() + machine_key.OWNER_RETRY_SECONDS + 1
    monkeypatch.setattr(machine_key.time, "time", lambda: later)
    assert cfg.load_token() == MACHINE and len(calls) == 4


def test_a_new_pairing_is_asked_about_afresh(isolated, asked):
    calls, state = asked
    state["owner"] = "other"
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED
    state["owner"] = "same"
    cfg.write_token("ros_ing_repaired")
    assert cfg.load_token() == MACHINE and len(calls) == 4


def test_the_hooks_fast_path_never_asks(isolated, asked):
    calls, _state = asked
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token(should_ask_server=False) == PAIRED
    assert calls == []


def test_no_machine_id_keeps_the_token_without_asking(isolated, asked):
    calls, _state = asked
    (isolated / "device.json").unlink()
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED
    assert calls == []


def test_only_the_machine_key_goes_with_the_limit_and_the_machine_id(isolated):
    """PR3: an `api` key under a limit is not the daemon; the machine id lets an upload retire old keys (D19)."""
    _write_cli_config(isolated, _machine_context())
    assert httpclient.get_auth_headers(MACHINE) == {
        "Authorization": f"Bearer {MACHINE}", "X-Probe-Key-Limit": "daemon", "X-Probe-Device": DEVICE}
    assert httpclient.get_auth_headers(PAIRED) == {"Authorization": f"Bearer {PAIRED}"}
    assert httpclient.get_auth_headers("probe_pat_api") == {"Authorization": "Bearer probe_pat_api"}
    assert httpclient.get_auth_headers(None) == {}
    (isolated / "device.json").unlink()
    assert machine_key.get_upload_headers(MACHINE) == {"X-Probe-Key-Limit": "daemon"}


def test_the_team_check_names_a_session_id_both_receipts_doors_take():
    """The API takes `[A-Za-z0-9._:-]{8,200}` (`app.runs.agent_session`), the engine only a UUID
    (`engine/sessions/receipts.py`, else 422 and the API's 503): an id one of them refuses never answers, and
    the `.token` would never give way."""
    import re
    import uuid

    session_id = machine_key.TEAM_CHECK_SESSION_ID
    assert re.fullmatch(r"[A-Za-z0-9._:-]{8,200}", session_id)
    assert str(uuid.UUID(session_id)) == session_id


def test_the_transcript_wire_sends_the_machine_keys_headers(isolated):
    import tap.main  # noqa: F401 -- the recorder hands the rule to the wire
    from tap.transcripts.journal import wire

    _write_cli_config(isolated, _machine_context())
    assert wire.get_auth_headers(MACHINE) == {
        "Authorization": f"Bearer {MACHINE}", "X-Probe-Key-Limit": "daemon", "X-Probe-Device": DEVICE}
    assert wire.get_auth_headers(PAIRED) == {"Authorization": f"Bearer {PAIRED}"}


def test_the_device_file_follows_the_cli_rule(monkeypatch, tmp_path):
    monkeypatch.delenv("PROBE_DEVICE_ID_PATH")
    monkeypatch.delenv("PROBE_CONFIG_PATH")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert device_identity.get_device_file(tmp_path) == tmp_path / "state" / "probe" / "device.json"
    beside = tmp_path / "config" / "probe" / "device.json"
    beside.parent.mkdir(parents=True)
    beside.write_text("{}")
    assert device_identity.get_device_file(tmp_path) == beside  # a machine that always ran with the config beside it
    monkeypatch.setenv("PROBE_CONFIG_PATH", str(tmp_path / "other" / "config.json"))
    assert device_identity.get_device_file(tmp_path) == tmp_path / "other" / "device.json"


def test_the_hooks_token_check_runs_before_python_3_11_and_never_loads_the_journal(isolated):
    """`hook_env` runs on every hook, on whatever `python3` is first on PATH (Apple's is 3.9: no `datetime.UTC`,
    no `enum.StrEnum`): the machine key lookup must work there and must not pull in the transcript journal."""
    import subprocess
    import sys

    _write_cli_config(isolated, _machine_context())
    code = ("import datetime, enum, sys; del datetime.UTC; del enum.StrEnum; "
            "from tap import hook_env; import io; out = io.StringIO(); "
            "assert hook_env.main(['--source', 'claude_code'], out=out) == 0, out.getvalue(); "
            "assert 'TAP_HAS_TOKEN=1' in out.getvalue(), out.getvalue(); "
            "print(any(name.startswith(('tap.transcripts', 'tap.device_identity')) for name in sys.modules)); "
            "from tap import device_identity; print(device_identity.load_device_instance_id())")
    plugin_root = Path(machine_key.__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, "-c", code], cwd=plugin_root, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", DEVICE]  # the device twin loads only when an upload or a check needs it


def test_tap_revoke_leaves_the_machine_key_to_the_cli(isolated, capsys):
    """No `.token`: `tap revoke` cancels nothing and wipes nothing, and says who stops the machine key."""
    from tap import revoke

    _write_cli_config(isolated, _machine_context())
    assert revoke.run() == 1
    assert "probe capture off" in capsys.readouterr().err


def test_an_unkept_or_garbled_verdict_neither_crashes_nor_asks_every_time(isolated, asked, monkeypatch):
    """A read-only plugin folder keeps the verdict in memory; a garbled time asks again instead of raising."""
    calls, state = asked
    state["owner"], state["token_team"] = "same", "team-b"  # the `.token` is another team's: keep it
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    with monkeypatch.context() as read_only:
        read_only.setattr(machine_key.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("read-only")))
        assert cfg.load_token() == PAIRED and cfg.load_token() == PAIRED
    assert len(calls) == 3  # asked once, then the verdict kept in memory
    owner_file = isolated / "plugin" / machine_key.OWNER_FILENAME
    assert machine_key._owner_file() == owner_file
    owner_file.write_text(json.dumps({**machine_key._load_owner_record(), "at": "garbled"}))
    assert machine_key.get_verdict(MACHINE, PAIRED, should_ask_server=False) is None


def test_an_unreadable_pairing_is_no_proof_there_is_none(isolated, asked):
    """D17: a `.token` that cannot be read now never lets the machine key in unchecked."""
    _write_cli_config(isolated, _machine_context())
    cfg.token_file().mkdir()  # in place of the file: reading it fails, as a permission refusal does
    assert cfg.load_token() is None and asked[0] == []


def test_a_machine_key_held_in_memory_keeps_its_limit_after_a_new_sign_in(isolated):
    _write_cli_config(isolated, _machine_context())
    assert machine_key.get_upload_headers(MACHINE)[machine_key.KEY_LIMIT_HEADER] == "daemon"
    other = "probe_pat_" + "n" * 32
    _write_cli_config(isolated, {"base_url": SERVER, "token": other, **_mark(other)})
    assert machine_key.get_upload_headers(MACHINE)[machine_key.KEY_LIMIT_HEADER] == "daemon"


def test_a_broken_reply_keeps_the_token(isolated, monkeypatch):
    import http.client

    def get_json(*_args, **_kwargs):
        raise http.client.IncompleteRead(b"{")

    monkeypatch.setattr(httpclient, "get_json", get_json)
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)
    assert cfg.load_token() == PAIRED


def test_a_slower_failed_answer_never_undoes_a_kept_machine_verdict(isolated, monkeypatch):
    _write_cli_config(isolated, _machine_context())
    cfg.write_token(PAIRED)

    def fetch_verdict(machine, paired):
        # Another recorder kept "machine" while this one asked.
        pair = {"machine_key": machine_key._get_fingerprint(machine),
                "paired_key": machine_key._get_fingerprint(paired), "source": cfg.capture_source()}
        machine_key._save_owner_record({**pair, "verdict": machine_key.VERDICT_MACHINE, "at": 0})
        return None

    monkeypatch.setattr(machine_key, "fetch_verdict", fetch_verdict)
    assert machine_key.get_verdict(MACHINE, PAIRED, should_ask_server=True) == machine_key.VERDICT_MACHINE
    assert machine_key._load_owner_record()["verdict"] == machine_key.VERDICT_MACHINE


def test_the_device_file_is_read_bounded(isolated):
    (isolated / "device.json").write_text(json.dumps({"device_instance_id": DEVICE, "pad": "x" * 70000}))
    assert device_identity.load_device_instance_id() is None
    (isolated / "device.json").unlink()
    (isolated / "device.json").mkdir()
    assert device_identity.load_device_instance_id() is None


def _run_session_start_gate(source: str) -> str:
    """session-start.sh's own token check for Claude Code and Codex (they skip `hook_env`), run as the hook runs it."""
    import os
    import subprocess
    import sys

    script = (Path(machine_key.__file__).resolve().parents[1] / "hooks" / "session-start.sh").read_text()
    snippet = script.split("<<'PYEOF' 2>/dev/null || echo \"\"\n", 1)[1].split("\nPYEOF\n", 1)[0]
    env = {**os.environ, "TAP_GATE_SOURCE": source}
    return subprocess.run([sys.executable, "-c", snippet], env=env, capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("source", ["claude_code", "codex"])
def test_the_session_start_gate_sees_the_machine_key(isolated, source):
    _write_cli_config(isolated, _machine_context())
    assert _run_session_start_gate(source) == "yes"
    _write_cli_config(isolated, {"base_url": SERVER, "token": MACHINE})  # a plain `api` key is no capture key
    assert _run_session_start_gate(source) == ""


def test_the_session_start_gate_keeps_the_cli_capture_key_claude_code_s(isolated):
    _write_cli_config(isolated, {"base_url": SERVER, "ingest_token": "ros_ing_cli"})
    assert _run_session_start_gate("claude_code") == "yes"
    assert _run_session_start_gate("codex") == ""


def _set_machine(monkeypatch, machine_id: str) -> str:
    """Pins this machine's OS id; returns its witness, as the CLI would write it in `machine`."""
    monkeypatch.setattr(device_identity, "_machine_id_cache", "")
    monkeypatch.setattr(device_identity, "_load_machine_id", lambda: machine_id)
    return device_identity._get_machine_witness(Path.home())


def test_a_home_copied_to_another_machine_never_names_the_first_machine(isolated, asked, monkeypatch):
    first = _set_machine(monkeypatch, "a" * 32)
    (isolated / "device.json").write_text(json.dumps({"device_instance_id": DEVICE, "machine": first}))
    assert device_identity.load_device_instance_id() == DEVICE
    _set_machine(monkeypatch, "b" * 32)  # the same home, read on another machine
    assert device_identity.load_device_instance_id() is None
    _write_cli_config(isolated, _machine_context())
    assert machine_key.get_upload_headers(MACHINE) == {"X-Probe-Key-Limit": "daemon"}  # no device: retires nothing
    assert machine_key.fetch_verdict(MACHINE, PAIRED) is None
    assert asked[0] == []


def test_a_state_folder_it_cannot_search_keeps_the_daemon_limit(isolated, monkeypatch):
    """`Path.exists()` raises PermissionError under a folder with no search permission: no device id, and the
    machine key still goes out under its `daemon` limit (the wire drops every extra header when the provider raises)."""
    def refuse(_home):
        raise PermissionError("no search permission")

    monkeypatch.setattr(device_identity, "get_device_file", refuse)
    assert device_identity.load_device_instance_id() is None
    _write_cli_config(isolated, _machine_context())
    assert machine_key.get_upload_headers(MACHINE) == {"X-Probe-Key-Limit": "daemon"}


def test_a_shared_home_names_this_machines_own_file(isolated, monkeypatch):
    first = _set_machine(monkeypatch, "a" * 32)
    (isolated / "device.json").write_text(json.dumps({"device_instance_id": DEVICE, "machine": first}))
    second = _set_machine(monkeypatch, "b" * 32)
    own = device_identity._get_namespaced(isolated / "device.json", second)
    own.write_text(json.dumps({"device_instance_id": "e" * 32, "machine": second}))
    assert device_identity.load_device_instance_id() == "e" * 32


# F1 test 31: a home shared by several computers keeps one key slot per computer (`tap.machine_slot`, D22).
OTHER_DEVICE = "o" * 32
OTHER_KEY = "probe_pat_" + "o" * 32


def _shared_context(**extra) -> dict:
    """Another computer's machine key at the top level (it signed in first), plus `extra`."""
    return {"base_url": SERVER, "token": OTHER_KEY, **_mark(OTHER_KEY), "token_device": OTHER_DEVICE, **extra}


def test_the_tap_uploads_with_this_computers_slot_and_its_id(isolated, asked):
    _write_cli_config(isolated, _shared_context(machines={DEVICE: {"token": MACHINE, **_mark(MACHINE)}}))

    assert cfg.load_token() == MACHINE
    assert machine_key.get_upload_headers(MACHINE) == {"X-Probe-Key-Limit": "daemon", "X-Probe-Device": DEVICE}
    assert machine_key.get_upload_headers(OTHER_KEY) == {}  # the other computer's key is no machine key here


def test_no_slot_for_this_computer_uploads_nothing(isolated, asked, monkeypatch):
    """Only another computer's key is saved: no key at all here, so the recorder stops before its loop, as when a
    key is refused (a 401 halt); signing in on this computer gives it a slot."""
    from unittest import mock

    from tap import main as tapmain

    _write_cli_config(isolated, _shared_context())
    assert cfg.load_token() is None
    assert machine_key.load_machine_key() is None and not machine_key.has_machine_key()

    transcript = isolated / "source.jsonl"
    transcript.write_text("{}\n")
    with mock.patch.object(tapmain, "_run_durable_loop", return_value=0) as run:
        assert tapmain.main(["--session-id", "synthetic", "--transcript", str(transcript),
                             "--cwd", str(isolated)]) == 0
    run.assert_not_called()

    # Signed in here: this computer's slot, beside the first computer's key.
    _write_cli_config(isolated, _shared_context(machines={DEVICE: {"token": MACHINE, **_mark(MACHINE)}}))
    assert cfg.load_token() == MACHINE


def test_a_top_level_key_with_no_known_owner_is_still_tried(isolated, asked):
    """D23: a key saved before slots names no computer; it is sent (with this id) and refused if it is not ours."""
    _write_cli_config(isolated, {"base_url": SERVER, "token": MACHINE, **_mark(MACHINE),
                                 "machines": {OTHER_DEVICE: {"token": OTHER_KEY, **_mark(OTHER_KEY)}}})
    assert cfg.load_token() == MACHINE

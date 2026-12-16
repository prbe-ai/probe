"""The UserPromptSubmit respawn hook: cheap when healthy, bounded when not."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from tap import config as cfg

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "ensure-daemon.sh"

#: Distinct from test_start.py's id on purpose: both files reach the same
#: shared `/tmp` filenames, and a leftover pid file from one is a silent
#: "daemon is alive" in the other. Per worker process too (`-n`): one worker's
#: `.hosted` marker read as a live service in another's test.
SID = f"01a06383-6f4e-751a-b94c-{os.getpid():012d}"

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the hook is POSIX shell")


def _run(payload: dict, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/bin/bash", str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        timeout=10,
    )


@pytest.fixture
def hook_env(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    spawn_log = tmp_path / "spawned.txt"
    fake_root = tmp_path / "plugin"
    (fake_root / "hooks").mkdir(parents=True)
    (fake_root / "hooks" / "session-start.sh").write_text(
        f"#!/bin/sh\necho ran >> {spawn_log}\n", encoding="utf-8"
    )
    (fake_root / "hooks" / "session-start.sh").chmod(0o755)
    pid_path = Path("/tmp") / f"probe-research-tap-watcher-{SID}.pid"
    pid_path.unlink(missing_ok=True)
    yield {
        "env": {
            "PLUGIN_ROOT": str(fake_root),
            # The claude_code state dir env — see tap/sources.py. NOT
            # PROBE_CLAUDE_TAP_PLUGIN_DIR, which is not a name anything reads.
            "PROBE_RESEARCH_TAP_PLUGIN_DIR": str(state),
            "PROBE_TAP_SOURCE": "claude_code",
        },
        "state": state,
        "spawn_log": spawn_log,
        "pid_path": pid_path,
    }
    pid_path.unlink(missing_ok=True)


def test_a_watcher_pid_file_naming_a_live_process_no_longer_counts_as_recorded(hook_env):
    """E6 (daemon-resume-false-outage): nothing current writes a watcher's `.pid`, and an old one naming any
    live pid kept every heal away for good. Only the service's `.hosted` marker says recorded."""
    hook_env["pid_path"].write_text(str(os.getpid()), encoding="utf-8")
    result = _run({"session_id": SID}, hook_env["env"])
    assert result.returncode == 0
    assert hook_env["spawn_log"].read_text(encoding="utf-8").strip() == "ran"


def test_spawns_when_no_daemon_is_alive(hook_env):
    result = _run({"session_id": SID}, hook_env["env"])
    assert result.returncode == 0
    assert hook_env["spawn_log"].read_text(encoding="utf-8").strip() == "ran"


def test_a_fresh_marker_blocks_a_second_spawn(hook_env):
    first = _run({"session_id": SID}, hook_env["env"])
    second = _run({"session_id": SID}, hook_env["env"])
    # Both return codes, or this is vacuous: a hook that CRASHES on the marker
    # read also fails to spawn, and the count alone cannot tell the two apart.
    # `stat -f %m` did exactly that on GNU coreutils for every prompt after the
    # first, so the self-heal was dead on Linux under a green test.
    assert (first.returncode, second.returncode) == (0, 0), second.stderr
    assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 1


def test_an_expired_marker_allows_another_spawn(hook_env):
    """The other direction: the bound is a real clock, not a crash.

    Paired with the test above this pins that the marker's mtime is genuinely
    parsed as a number. A hook that reads garbage and falls back to 0 re-spawns
    every time and fails the fresh-marker test; one that cannot read the mtime
    at all never re-spawns and fails this one.
    """
    _run({"session_id": SID}, hook_env["env"])
    marker = hook_env["state"] / "heal" / SID
    old_mtime = time.time() - 700  # past the ten-minute bound
    os.utime(marker, (old_mtime, old_mtime))
    result = _run({"session_id": SID}, hook_env["env"])
    assert result.returncode == 0, result.stderr
    assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 2


@pytest.mark.parametrize("written_by", ["", "0.10.1"])
def test_a_marker_from_an_older_tap_does_not_hold_back_the_new_one(hook_env, written_by):
    """11-09: an open chat must heal at its first prompt after a tap update, not ten minutes on.
    A minute-old marker an older tap wrote (empty before 0.10.74, or naming its version) lets
    this tap heal at once; this tap's own marker then holds, as before."""
    tap = Path(hook_env["env"]["PLUGIN_ROOT"]) / "tap"
    tap.mkdir()
    (tap / "__init__.py").write_text('"""The tap."""\n\n__version__ = "0.10.2"\n', encoding="utf-8")
    marker = hook_env["state"] / "heal" / SID
    marker.parent.mkdir(parents=True)
    marker.write_text(written_by, encoding="utf-8")
    a_minute_ago = time.time() - 60
    os.utime(marker, (a_minute_ago, a_minute_ago))
    first = _run({"session_id": SID}, hook_env["env"])
    assert first.returncode == 0, first.stderr
    assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 1
    assert marker.read_text(encoding="utf-8") == "0.10.2 retry 30", "the service did not take it: a retry hold"
    second = _run({"session_id": SID}, hook_env["env"])
    assert second.returncode == 0, second.stderr
    assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 1, "this tap's own marker holds"


def test_no_session_id_exits_quietly(hook_env):
    result = _run({}, hook_env["env"])
    assert result.returncode == 0
    assert not hook_env["spawn_log"].exists()


def test_a_dead_pid_does_not_count_as_a_live_daemon(hook_env):
    hook_env["pid_path"].write_text("999999999", encoding="utf-8")
    result = _run({"session_id": SID}, hook_env["env"])
    assert result.returncode == 0
    assert hook_env["spawn_log"].read_text(encoding="utf-8").strip() == "ran"


def test_the_marker_path_is_the_one_config_py_computes(hook_env, monkeypatch):
    """The ten-minute bound is ONE rule, so it must be one path.

    The hook resolves the marker in bash; `probe`'s `ensure_capture` resolves
    it through `tap.config.heal_marker`. Two spellings of the same path means
    two independent ten-minute windows, each blind to the other — and neither
    side would ever report an error.
    """
    _run({"session_id": SID}, hook_env["env"])
    for key, value in hook_env["env"].items():
        monkeypatch.setenv(key, value)
    assert cfg.heal_marker(SID).is_file()


def _hosted_marker(pid: int) -> Path:
    path = Path("/tmp") / f"probe-research-tap-watcher-{SID}.hosted"
    path.write_text(str(pid), encoding="utf-8")
    return path


def test_a_live_service_recording_the_session_spawns_nothing(hook_env):
    """Plan A2: the `.hosted` marker names the Probe service that records it."""
    marker = _hosted_marker(os.getpid())
    try:
        result = _run({"session_id": SID}, hook_env["env"])
        assert result.returncode == 0
        assert not hook_env["spawn_log"].exists()
    finally:
        marker.unlink(missing_ok=True)


def test_a_gone_service_is_started_again_without_the_ten_minute_wait(hook_env):
    """Its recorder's service crashed: the next prompt starts it again (it
    resumes every session it recorded), though a heal ten minutes back took it.
    A heal that did not take it is tried again after its retry hold (E6)."""
    (hook_env["state"] / "heal").mkdir()
    (hook_env["state"] / "heal" / SID).write_text("", encoding="utf-8")  # a heal the service took, a minute ago
    a_minute_ago = time.time() - 60
    os.utime(hook_env["state"] / "heal" / SID, (a_minute_ago, a_minute_ago))
    marker = _hosted_marker(999999999)
    try:
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 1
        assert (hook_env["state"] / "heal" / SID).read_text(encoding="utf-8") == " retry 30"
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        assert hook_env["spawn_log"].read_text(encoding="utf-8").count("ran") == 1, "held by its retry hold"
    finally:
        marker.unlink(missing_ok=True)


#: An agent process that has exited: above any kernel's pid_max, so `kill -0` always fails.
GONE_PID = 999999998
#: The fake plugin has no `tap/__init__.py`: its tap version, the first word of each marker, is empty.
NO_VERSION = ""


@pytest.fixture
def resume_env(hook_env, tmp_path):
    """A watcher folder of the test's own (PROBE_TAP_WATCHER_DIR) holding the session's `.owner` record,
    and the Probe service's verified agent (PROBE_SERVICE_OWNER_PID) for the new process: 4343."""
    watcher = tmp_path / "watcher"
    watcher.mkdir()
    env = {**hook_env["env"], "PROBE_TAP_WATCHER_DIR": str(watcher), "PROBE_SERVICE_OWNER_PID": "4343"}
    base = f"probe-research-tap-watcher-{SID}"
    return {**hook_env, "env": env, "owner": watcher / f"{base}.owner", "hosted": watcher / f"{base}.hosted"}


def _write_owner(path: Path, pid: int) -> None:
    """The session's `.owner` record as `tap owner` writes it."""
    path.write_text(json.dumps({"pid": pid, "start": "123", "name": "agy"}), encoding="utf-8")


def _heal_does(env: dict, script: str) -> None:
    """The heal's session-start.sh: logs `ran`, then `script` (what `tap owner` / `tap record` leave)."""
    start = Path(env["env"]["PLUGIN_ROOT"]) / "hooks" / "session-start.sh"
    start.write_text(f"#!/bin/sh\necho ran >> {env['spawn_log']}\n{script}\n", encoding="utf-8")


def _ran(env: dict) -> int:
    return env["spawn_log"].read_text(encoding="utf-8").count("ran") if env["spawn_log"].exists() else 0


def _marker(env: dict) -> str:
    return (env["state"] / "heal" / SID).read_text(encoding="utf-8")


def test_a_resume_in_a_new_agent_process_heals_at_once(resume_env):
    """An Antigravity resume (`agy --conversation <id>`) fires no session start: its first prompt's heal
    is all that records the chat again. Its last recording ended with the agent process before, and a
    heal within ten minutes held this one back: the resumed chat ran with no daemon (T14, 12-08). A new
    verified agent process heals at once, a fresh marker or not; recorded, the bound holds again."""
    _write_owner(resume_env["owner"], GONE_PID)
    (resume_env["state"] / "heal").mkdir()
    (resume_env["state"] / "heal" / SID).write_text(f"{NO_VERSION} {GONE_PID}", encoding="utf-8")
    _heal_does(resume_env, f"printf '{{\"pid\": 4343}}' > {resume_env['owner']}; echo {os.getpid()} > {resume_env['hosted']}")
    for _ in range(2):
        result = _run({"session_id": SID}, resume_env["env"])
        assert result.returncode == 0, result.stderr
    assert _ran(resume_env) == 1, "a fresh marker held a resume, or the same agent healed twice"
    assert _marker(resume_env) == f"{NO_VERSION} 4343"


def test_a_resume_heals_while_the_service_still_finishes_the_last_recording(resume_env):
    """The `.hosted` marker goes only once the last process's recording ended (its worker's queue first):
    a resume right after it names a live service, and the new agent process heals anyway."""
    resume_env["hosted"].write_text(str(os.getpid()), encoding="utf-8")
    _write_owner(resume_env["owner"], os.getpid())
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0 and _ran(resume_env) == 0
    _write_owner(resume_env["owner"], GONE_PID)
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _ran(resume_env) == 1


def test_a_failed_registration_is_tried_again_in_thirty_seconds(resume_env):
    """`tap owner` named the new agent, but the service did not take the session: the ten-minute marker
    would hold every later prompt back, the owner now matching. A retry marker holds 30 s instead."""
    _write_owner(resume_env["owner"], GONE_PID)
    _heal_does(resume_env, f"printf '{{\"pid\": 4343}}' > {resume_env['owner']}")
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert (_ran(resume_env), _marker(resume_env)) == (1, f"{NO_VERSION} retry 30")
    stale = time.time() - 31
    os.utime(resume_env["state"] / "heal" / SID, (stale, stale))
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _ran(resume_env) == 2


def test_a_heal_marker_that_is_a_link_is_replaced_not_followed(resume_env, tmp_path):
    """A linked marker holds nothing back, though its target reads as a fresh one, and the heal writes
    its own in its place: the target keeps its content, and the next prompt is held by the new one."""
    target = tmp_path / "elsewhere"
    target.write_text(f"{NO_VERSION} retry", encoding="utf-8")
    (resume_env["state"] / "heal").mkdir()
    (resume_env["state"] / "heal" / SID).symlink_to(target)
    _write_owner(resume_env["owner"], GONE_PID)
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _ran(resume_env) == 1, "a linked marker held the heal back"
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _ran(resume_env) == 1
    assert target.read_text(encoding="utf-8") == f"{NO_VERSION} retry"
    assert not (resume_env["state"] / "heal" / SID).is_symlink()


def test_a_heal_marker_that_is_a_fifo_never_blocks_the_prompt(resume_env):
    (resume_env["state"] / "heal").mkdir()
    os.mkfifo(resume_env["state"] / "heal" / SID)
    _write_owner(resume_env["owner"], GONE_PID)
    assert _run({"session_id": SID}, resume_env["env"]).returncode == 0
    assert _ran(resume_env) == 1 and (resume_env["state"] / "heal" / SID).is_file()


@pytest.mark.parametrize("sid", ["../../escape", "a/b", "..", "."])
def test_a_session_id_that_is_not_one_file_name_is_left_alone(hook_env, sid):
    """A registry harness's or the parsed payload's id builds every path the hook writes and removes."""
    assert _run({"session_id": sid}, {**hook_env["env"], "PROBE_SERVICE_OWNER_PID": "4343"}).returncode == 0
    assert not hook_env["spawn_log"].exists()


def test_a_tap_that_cannot_record_heals_once_per_new_agent(resume_env):
    """Off or signed out, session-start.sh stops before `tap owner`: the record keeps naming the old
    process, and the marker naming this one holds its later prompts back."""
    _write_owner(resume_env["owner"], GONE_PID)
    assert [_run({"session_id": SID}, resume_env["env"]).returncode for _ in range(3)] == [0, 0, 0]
    assert _ran(resume_env) == 1


def test_a_second_live_agent_on_the_session_is_not_a_resume(resume_env):
    """Two terminals on one chat: the recorded owner still runs, so neither takes the session."""
    _write_owner(resume_env["owner"], os.getpid())
    assert [_run({"session_id": SID}, resume_env["env"]).returncode for _ in range(2)] == [0, 0]
    assert _ran(resume_env) == 1


@pytest.mark.parametrize("owner_env", ["", "not-a-pid"])
def test_no_verified_agent_keeps_the_ten_minute_bound(resume_env, owner_env):
    """No agent the service verified (an older service, a hook run elsewhere): unknown, never a new one."""
    _write_owner(resume_env["owner"], GONE_PID)
    env = {**resume_env["env"], "PROBE_SERVICE_OWNER_PID": owner_env}
    assert [_run({"session_id": SID}, env).returncode for _ in range(2)] == [0, 0]
    assert _ran(resume_env) == 1


@pytest.mark.parametrize("content", ["", "{}", '{"pid": "x"}', "garbage"])
def test_an_unreadable_owner_record_keeps_the_ten_minute_bound(resume_env, content):
    resume_env["owner"].write_text(content, encoding="utf-8")
    assert [_run({"session_id": SID}, resume_env["env"]).returncode for _ in range(2)] == [0, 0]
    assert _ran(resume_env) == 1


def test_the_turn_end_hook_starts_a_gone_service_in_the_background(hook_env, tmp_path):
    """A long autonomous turn has no prompt: its Stop hook starts the service
    again (`tap service ensure`: it resumes every session it recorded), and
    never SessionStart in the background (a detached owner lookup finds no
    agent and drops the record, Codex R2)."""
    turn_end = tmp_path / "plugin" / "hooks" / "turn-end.sh"
    turn_end.write_text((HOOK.parent / "turn-end.sh").read_text(encoding="utf-8"), encoding="utf-8")
    turn_end.chmod(0o755)
    (turn_end.parent / "session-folder.sh").write_bytes((HOOK.parent / "session-folder.sh").read_bytes())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "python3-calls.txt"
    (bin_dir / "python3").write_text(f'#!/bin/sh\necho "$*" >> {calls}\ncat >/dev/null\nexit 0\n')
    (bin_dir / "python3").chmod(0o755)
    env = {**hook_env["env"], "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    payload = json.dumps({"session_id": SID, "transcript_path": str(tmp_path / "t.jsonl"), "cwd": str(tmp_path)})

    def run():
        return subprocess.run(["/bin/bash", str(turn_end)], input=payload, capture_output=True, text=True,
                              env={**os.environ, **env}, timeout=10)

    marker = _hosted_marker(os.getpid())
    try:
        assert run().returncode == 0
        time.sleep(0.5)
        assert "service ensure" not in (calls.read_text() if calls.exists() else ""), "a live service: nothing to do"
        _hosted_marker(999999999)
        started = time.monotonic()
        assert run().returncode == 0
        assert time.monotonic() - started < 2, "never waits for the start"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "service ensure" not in (calls.read_text() if calls.exists() else ""):
            time.sleep(0.05)
        assert "-m tap service ensure" in calls.read_text()
        assert not hook_env["spawn_log"].exists(), "never SessionStart in the background"
    finally:
        marker.unlink(missing_ok=True)


@pytest.mark.parametrize("via, heals", [("", True), ("service", False)])
def test_a_direct_installs_turn_end_heals_first(hook_env, tmp_path, via, heals):
    """daemon-resume-false-outage B1: a chat whose recording ended mid-turn is recorded again at the turn's end,
    as the shim's Stop does (`is_heal_first`), its record's ask capped at 1 s (Stop's 3 s, pinned); under the
    service (`PROBE_HOOK_VIA`) the shim already did."""
    hooks = tmp_path / "plugin" / "hooks"
    for name in ("turn-end.sh", "session-folder.sh"):
        (hooks / name).write_bytes((HOOK.parent / name).read_bytes())
        (hooks / name).chmod(0o755)
    healed = tmp_path / "healed.txt"
    (hooks / "ensure-daemon.sh").write_text(f"#!/bin/sh\ncat > {healed}\necho \"$TAP_RECORD_WITHIN_S\" > {healed}.within\n")
    (hooks / "ensure-daemon.sh").chmod(0o755)
    payload = json.dumps({"session_id": SID, "transcript_path": str(tmp_path / "t.jsonl")})
    result = subprocess.run(["/bin/bash", str(hooks / "turn-end.sh")], input=payload, capture_output=True, text=True,
                            env={**os.environ, **hook_env["env"], "PROBE_HOOK_VIA": via}, timeout=10)
    assert result.returncode == 0 and result.stdout == ""
    assert (healed.read_text() == payload) if heals else not healed.exists()
    if heals:
        assert (tmp_path / "healed.txt.within").read_text().strip() == "1", "its ask fits Stop's 3 s"


# -- the hot paths start no python (plan Q1: the tap's cheapest warm path) ------------
#
# A bash hook reaches a warm host only through a second interpreter (bash
# cannot hand a socket the harness's stdout and stderr), and that start alone
# costs more than these hooks' whole common path once their one python start
# is gone: measured on the devbox, ensure-daemon.sh 24.6 -> 5.1 ms per prompt
# and turn-end.sh 32.3 -> 3.5 ms per Stop, against 28.6 ms for one bash route
# behind the probe-research plugin's warm host.

#: Ids of their own, one per test: the shared `/tmp` marker names must not
#: meet another test's (xdist runs them side by side).
HOT_SID = "01a06383-6f4e-751a-b94c-ee5ea70d0002"
NESTED_SID = "01a06383-6f4e-751a-b94c-ee5ea70d0004"
STOP_SID = "01a06383-6f4e-751a-b94c-ee5ea70d0005"


def _python_spy(tmp_path):
    """A `python3` first on PATH that records each start, then runs the real one."""
    real = subprocess.run(["/bin/sh", "-c", "command -v python3"], capture_output=True, text=True).stdout.strip()
    bin_dir = tmp_path / "spy-bin"
    bin_dir.mkdir()
    calls = tmp_path / "python3-starts.txt"
    (bin_dir / "python3").write_text(f'#!/bin/sh\necho "$*" >> {calls}\nexec {real} "$@"\n')
    (bin_dir / "python3").chmod(0o755)
    return f"{bin_dir}:{os.environ['PATH']}", calls


def test_a_prompt_with_a_live_daemon_starts_no_python(hook_env, tmp_path):
    path, calls = _python_spy(tmp_path)
    pid_path = Path("/tmp") / f"probe-research-tap-watcher-{HOT_SID}.hosted"
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    try:
        result = _run({"session_id": HOT_SID, "prompt": 'say "session_id": "x"'}, {**hook_env["env"], "PATH": path})
        assert result.returncode == 0
        assert not calls.exists(), "the common path started python"
        assert not hook_env["spawn_log"].exists()
    finally:
        pid_path.unlink(missing_ok=True)


def test_a_payload_naming_two_session_ids_is_parsed_as_before(hook_env, tmp_path):
    path, calls = _python_spy(tmp_path)
    nested = {"session_id": NESTED_SID, "extra": {"session_id": "01a06383-6f4e-751a-b94c-ee5ea70d0003"}}
    result = _run(nested, {**hook_env["env"], "PATH": path})
    assert result.returncode == 0
    assert calls.exists(), "an ambiguous payload must be parsed, never guessed"
    # The top-level id, as the parse reads it: its heal marker, not the nested one's.
    assert (hook_env["state"] / "heal" / NESTED_SID).is_file()
    assert not (hook_env["state"] / "heal" / "01a06383-6f4e-751a-b94c-ee5ea70d0003").exists()


def test_a_stop_outside_the_daemon_starts_no_python_and_marks_nothing(tmp_path):
    path, calls = _python_spy(tmp_path)
    xdg = tmp_path / "xdg"
    sessions = xdg / "probe" / "sessions"
    sessions.mkdir(parents=True)
    transcript = tmp_path / "t.jsonl"
    transcript.write_bytes(b"x" * 7)
    hook = HOOK.parent / "turn-end.sh"
    env = {**os.environ, "PATH": path, "XDG_STATE_HOME": str(xdg), "PROBE_TAP_SOURCE": "claude_code"}
    payload = json.dumps({"session_id": STOP_SID, "transcript_path": str(transcript)})

    def stop():
        return subprocess.run(["/bin/bash", str(hook)], input=payload, capture_output=True, text=True, env=env,
                              timeout=10)

    for state in (None, "full", "off"):
        if state is not None:
            (sessions / f"{STOP_SID}.state").write_text(state, encoding="utf-8")
        assert stop().returncode == 0
        assert not calls.exists(), f"a Stop in state {state!r} started python"
        assert not (sessions / f"{STOP_SID}.turn").exists()
    (sessions / f"{STOP_SID}.state").write_text(" Daemon\n", encoding="utf-8")  # read as the python reads it
    assert stop().returncode == 0
    assert json.loads((sessions / f"{STOP_SID}.turn").read_text())["offset"] == 7


BIG_SID = "01a06383-6f4e-751a-b94c-ee5ea70d0006"


@pytest.mark.parametrize("size", [200_000, 300_000], ids=["read-in-bash", "parsed"])
def test_a_huge_prompt_stays_cheap_wherever_its_id_is(hook_env, tmp_path, size):
    """A pasted log before the id: the bash read is linear (a `${x#*pat}`
    here took 12 s at 120 KB), and past 256 KB the payload is parsed instead."""
    path, calls = _python_spy(tmp_path)
    pid_path = Path("/tmp") / f"probe-research-tap-watcher-{BIG_SID}.hosted"
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    try:
        payload = {"prompt": 'a "quoted" line\n' * (size // 16), "session_id": BIG_SID}
        started = time.monotonic()
        result = _run(payload, {**hook_env["env"], "PATH": path})
        assert result.returncode == 0
        assert time.monotonic() - started < 3
        assert calls.exists() is (size > 262144)
        assert not hook_env["spawn_log"].exists(), "the live daemon was found either way"
    finally:
        pid_path.unlink(missing_ok=True)


# -- E6: the heal's holds tell the truth (daemon-resume-false-outage, R35) -------------------------


def _age_marker(env: dict, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(env["state"] / "heal" / SID, (then, then))


def test_a_refused_heal_backs_off_from_thirty_seconds_to_ten_minutes(hook_env):
    """A heal stamps its retry hold before it runs; each one in a row the service did not take doubles it,
    up to 600 s: a chat the service keeps refusing costs one ask every ten minutes, never one per prompt."""
    holds = []
    for _ in range(7):
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        holds.append(_marker(hook_env))
        hold = int(holds[-1].rsplit(" ", 1)[1])
        _age_marker(hook_env, hold - 2)
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0  # still held
        _age_marker(hook_env, hold + 1)
    assert holds == [f"{NO_VERSION} retry {s}" for s in (30, 60, 120, 240, 480, 600, 600)]
    assert _ran(hook_env) == 7


def test_a_heal_cut_short_is_tried_again_after_thirty_seconds(hook_env):
    """The prompt hook's 5 s budget can end the heal mid-way: its retry hold was stamped first."""
    _heal_does(hook_env, "kill -9 $$")
    assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
    assert _marker(hook_env) == f"{NO_VERSION} retry 30"
    _age_marker(hook_env, 31)
    assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
    assert _ran(hook_env) == 2


def test_a_recording_dropped_right_after_a_heal_is_healed_at_the_next_prompt(hook_env):
    """R35: the heal took (the service's marker names it), so ten minutes hold, but only while that marker
    names a live pid. The service removes it when the recording ends: the next prompt heals at once."""
    hosted = Path("/tmp") / f"probe-research-tap-watcher-{SID}.hosted"
    _heal_does(hook_env, f"echo {os.getpid()} > {hosted}")
    try:
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        assert _marker(hook_env) == NO_VERSION, "taken: the ten-minute marker"
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        assert _ran(hook_env) == 1, "recorded: the free check"
        hosted.unlink()  # the recording ended (`RecorderHost._ended`)
        _heal_does(hook_env, "")
        assert _run({"session_id": SID}, hook_env["env"]).returncode == 0
        assert _ran(hook_env) == 2, "a missing marker voids the ten-minute hold"
    finally:
        hosted.unlink(missing_ok=True)

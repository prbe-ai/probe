"""session-end.sh lets go of this agent process's share of the chat (daemon-resume-false-outage E3).

Report 1: one chat ran in two `claude` processes; the second one's `/exit` or `/clear` touched the shutdown
sentinel every recorder of the chat reads, so the chat ended for both. With the Probe service recording it (its
`.hosted` names a live process) the hook only asks `tap finish` with this process and the reason, and the service
writes the sentinel once no process carries the chat. With no live service it touches the sentinel itself, as before.

The real script, a stand-in `tap` package that writes the arguments it was given, and a stand-in service process.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent / "hooks"
PREFIX = "probe-research-tap"

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the hooks are POSIX shell")


def _watcher(sid: str, suffix: str) -> Path:
    return Path(f"/tmp/{PREFIX}-watcher-{sid}{suffix}")


@pytest.fixture
def sid():
    own = f"pytest-session-end-{uuid.uuid4()}"
    yield own
    for suffix in (".pid", ".hosted", ".shutdown", ".owner", ".stopping"):
        _watcher(own, suffix).unlink(missing_ok=True)


@pytest.fixture
def service():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "probe.service"])
    try:
        yield proc.pid
    finally:
        proc.kill()
        proc.wait()


@pytest.fixture
def plugin(tmp_path):
    root = tmp_path / "plugin"
    shutil.copytree(HOOKS, root / "hooks")
    (root / "tap").mkdir()
    (root / "tap" / "__init__.py").write_text("")
    (root / "tap" / "__main__.py").write_text(
        "import json, os, sys\n"
        "with open(os.environ['FAKE_TAP_CALLS'], 'a') as out:\n"
        "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "sys.exit(int(os.environ.get('FAKE_TAP_EXIT', '0')))\n"
    )
    state = tmp_path / "state"
    (state / "logs").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
        "CLAUDE_PLUGIN_ROOT": str(root),
        "PROBE_RESEARCH_TAP_PLUGIN_DIR": str(state),
        "FAKE_TAP_CALLS": str(tmp_path / "calls.jsonl"),
    }
    for name in ("PROBE_TAP_SOURCE", "PROBE_HOOK_PARENT_PID", "PROBE_HOOK_VIA"):
        env.pop(name, None)
    return root, env, tmp_path


def _session_end(plugin, sid: str, reason: str, **extra: str) -> list[list[str]]:
    root, env, tmp = plugin
    subprocess.run(
        ["bash", str(root / "hooks" / "session-end.sh"), "--wait"],
        input=json.dumps({"session_id": sid, "reason": reason}),
        capture_output=True, text=True, env={**env, **extra}, timeout=30, check=True,
    )
    calls = tmp / "calls.jsonl"
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


def _arg(call: list[str], name: str) -> str:
    return call[call.index(name) + 1]


@pytest.mark.parametrize("reason", ["prompt_input_exit", "clear", "resume", "other"])
def test_with_the_service_recording_it_the_hook_sends_this_process_and_touches_no_sentinel(plugin, sid, service,
                                                                                           reason):
    _watcher(sid, ".hosted").write_text(str(service))
    calls = _session_end(plugin, sid, reason)
    assert [c[0] for c in calls] == ["finish"]
    call = calls[0]
    assert _arg(call, "--session-id") == sid
    assert _arg(call, "--reason") == reason
    assert int(_arg(call, "--from-pid")) > 1, "the service cannot tell which agent process let go"
    # The exit waits for the finish; /clear and /resume keep the agent running and wait for the answer only.
    assert (_arg(call, "--wait") == "0") is (reason in ("clear", "resume"))
    assert "--own-window-only" not in call, "a recorded chat's end must finalize even when the walk finds no agent"
    assert not _watcher(sid, ".shutdown").exists(), "one process's SessionEnd ended the chat for every other"
    assert _watcher(sid, ".hosted").read_text() == str(service), "the service's marker is the service's (E5)"


def test_a_frozen_hook_shim_names_its_caller(plugin, sid, service):
    """Through the service's hook proxy the hook runs below the service: the agent process is the caller it names."""
    _watcher(sid, ".hosted").write_text(str(service))
    calls = _session_end(plugin, sid, "other", PROBE_HOOK_PARENT_PID="4242")
    assert _arg(calls[0], "--from-pid") == "4242"


@pytest.mark.parametrize("marker", [None, "dead", "0", "garbage"])
@pytest.mark.parametrize("reason", ["prompt_input_exit", "clear"])
def test_with_no_live_service_the_hook_touches_the_sentinel_and_still_lets_go(plugin, sid, marker, reason):
    """No `.hosted` names a live recorder (a chat whose recording ended: the service removed it): the sentinel, as
    before, and this window still lets go of the chat, so the service can tell its clean close from a crash (F5b).
    Nothing to wait for: the service has no last pass to make."""
    if marker == "dead":
        proc = subprocess.Popen(["true"])
        proc.wait()
        marker = str(proc.pid)
    if marker is not None:
        _watcher(sid, ".hosted").write_text(marker)
    calls = _session_end(plugin, sid, reason)
    assert [c[0] for c in calls] == ["finish"]
    assert _arg(calls[0], "--reason") == reason and _arg(calls[0], "--wait") == "0"
    assert int(_arg(calls[0], "--from-pid")) > 1, "the service cannot tell which agent process let go"
    assert "--own-window-only" in calls[0], "a dropped chat's `.owner` may be another window: never release it"
    assert _watcher(sid, ".shutdown").exists(), "an older wrapper of this chat never hears it ended"
    assert not _watcher(sid, ".hosted").exists()


def test_with_no_service_running_the_hook_starts_none_and_ends_inside_the_exit_budget(plugin, sid):
    """The real tap's `finish`, no service on this machine: it asks none into being, and the hook ends inside
    Claude Code's default 1.5 s SessionEnd budget."""
    root, env, tmp = plugin
    shutil.rmtree(root / "tap")
    shutil.copytree(HOOKS.parent / "tap", root / "tap", ignore=shutil.ignore_patterns("__pycache__"))
    started = time.monotonic()
    _session_end(plugin, sid, "prompt_input_exit")
    assert time.monotonic() - started < 1.5
    assert _watcher(sid, ".shutdown").exists()
    time.sleep(1.0)  # the client, had it gone on alone, would have asked for a service by now
    started_files = [p for p in Path(env["HOME"]).rglob("*") if p.name in ("service.lock", "start.lock", "service.sock")]
    assert started_files == [], "a SessionEnd started a Probe service"


def test_with_no_live_service_and_no_budget_the_hook_asks_nothing(plugin, sid):
    """Claude Code's exit budget at 400 ms or less leaves no time to wait: no client is left running alone."""
    assert _session_end(plugin, sid, "prompt_input_exit", CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS="400") == []
    assert _watcher(sid, ".shutdown").exists()


def test_a_marker_that_is_a_link_is_never_read(plugin, sid, service, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text(str(service))
    _watcher(sid, ".hosted").symlink_to(target)
    calls = _session_end(plugin, sid, "other")
    assert [_arg(c, "--wait") for c in calls] == ["0"], "read as no live recorder: nothing to wait for"
    assert _watcher(sid, ".shutdown").exists()


def test_the_finish_is_bounded_by_the_exit_budget(plugin, sid, service):
    """A client that hangs never holds the agent's exit past its budget."""
    root, _, _ = plugin
    (root / "tap" / "__main__.py").write_text("import time; time.sleep(60)\n")
    _watcher(sid, ".hosted").write_text(str(service))
    started = time.monotonic()
    _session_end(plugin, sid, "other", CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS="3000")
    assert time.monotonic() - started < 10

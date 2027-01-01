"""Test-wide isolation backstop for the tap plugin.

The reconciler sweeps a transcript TREE, not just the file it was handed, so any
test that drives the daemon loop can reach outside its tmpdir. Left alone it
would scan the developer's real ~/.claude/projects (877 files, 672MB of history
on the machine this was written against) and — if a future change ever relaxed
the adoption gate — enqueue it. Tests must not depend on that gate holding to
stay off real user data.

Every test therefore gets a private, empty transcript root by default. A test
that wants transcripts creates them under its own root (see test_reconcile).

Mirrors the philosophy of agent/tests/conftest.py, which shims `claude`/`codex`
onto PATH so an accidental real-agent spawn fails loudly instead of wedging the
macOS keychain.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

#: The monorepo's throwaway home for the whole run (agent/test_home). Loaded from here, not from pyproject.toml: the
#: public mirror carries these tests without it.
_TEST_HOME = Path(__file__).resolve().parents[3] / "test_home"
if (_TEST_HOME / "probe_test_home.py").is_file():
    sys.path.append(str(_TEST_HOME))
    import probe_test_home  # noqa: F401 -- HOME moves here, before `tap` reads it

    pytest_plugins = ("probe_test_home",)
else:
    @pytest.fixture
    def children_without_home() -> None:
        """The plugin's fixture; without it no child's HOME is filled in."""

from tap.transcripts.capture_gate import sessions_dir  # noqa: E402

#: The run's own chat switches, read before any test moves HOME.
RUN_SESSIONS = sessions_dir()

#: Real Kimi Code 2.1.1 sessions, recorded once for the whole monorepo
#: (agent/tests/fixtures/kimi_code/README.md). Not copied here: two copies of
#: one recording drift.
KIMI_FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "kimi_code"


@pytest.fixture(autouse=True)
def _no_real_probe_service(monkeypatch):
    """No `tap watch` under test may start a Probe service: these tests share one home, so
    a service would outlive its test into the next. Service link tests build
    `ServiceLink` themselves."""
    from tap import service_link

    monkeypatch.setattr(service_link, "start", lambda session_id, **_: None)
    # Nor may `tap start` (or a hook under test) ask it to record a session (plan A2).
    monkeypatch.setenv("PROBE_TAP_HOSTED", "0")
    # Nor may a service started under test send an automatic diagnostic report.
    monkeypatch.setenv("PROBE_SERVICE_REPORTS", "0")


@pytest.fixture(autouse=True)
def _probe_on_unless_a_test_says_otherwise(monkeypatch):
    """A chat nobody decided about is off by default, so every session would be held
    off by the tap's own gate (`tap/capture_gate.py`). The environment
    override sits above that default and below a session's own `.state`, so
    a test of Probe off still writes its session's `.state` (or sets this)."""
    monkeypatch.setenv("PROBE_SESSION_STATE", "full")
    monkeypatch.delenv("PROBE_SESSION_TRACKING", raising=False)


@pytest.fixture(autouse=True)
def _keep_hidden_records_out_of_real_state(monkeypatch, tmp_path_factory):
    """A batch that hides a value writes `<sid>.hidden` beside the chat's switch: one folder a test, where the test
    keeps the run's home."""
    from tap.transcripts.hidden_values import hidden_values

    get_sessions, own = hidden_values._get_sessions, tmp_path_factory.mktemp("sessions")
    monkeypatch.setattr(
        hidden_values, "_get_sessions",
        lambda given: own if get_sessions(given) == RUN_SESSIONS else get_sessions(given),
    )


@pytest.fixture(autouse=True)
def _isolate_transcript_roots(monkeypatch, tmp_path_factory):
    """Point every flavour's transcript discovery at an empty per-test directory."""
    root = tmp_path_factory.mktemp("transcripts")
    monkeypatch.setenv("PROBE_RESEARCH_TAP_PROJECTS_DIR", str(root))
    monkeypatch.setenv("PRBE_CODEX_SESSIONS_DIR", str(root / "codex"))
    monkeypatch.setenv("PROBE_KIMI_SESSIONS_DIR", str(root / "kimi"))
    yield


@pytest.fixture
def kimi_fixtures() -> Path:
    if not KIMI_FIXTURES.is_dir():  # an installed tap, no monorepo alongside
        pytest.skip("Kimi Code fixtures live in the research-os monorepo")
    return KIMI_FIXTURES

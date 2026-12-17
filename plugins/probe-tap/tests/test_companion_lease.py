"""The write lease's file: renewed and released in its versioned format."""

from __future__ import annotations

import json

import pytest

from tap import companion_lease as lease

SID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def test_lease_renew_and_release_write_the_versioned_format():
    assert lease.renew(SID, now=100.0, ttl=60)
    data = json.loads(lease.lease_path(SID).read_text())
    assert data == {"v": 1, "writer": "daemon", "pid": data["pid"], "expires_at": 160.0, "renewed_at": 100.0, "reason": None}
    lease.release(SID, lease.REASON_BUDGET, now=200.0)
    data = json.loads(lease.lease_path(SID).read_text())
    assert data["reason"] == "budget" and data["expires_at"] == 200.0

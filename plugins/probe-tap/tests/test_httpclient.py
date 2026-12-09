"""Retry-disposition classification for HTTP responses.

The invariant that matters for data safety: a batch that can NEVER succeed on
retry of the SAME body must be POISON (dropped + logged), not RETRY. The tap has
no client-side batch-splitting, so a 413 (body over the gateway's 2MB cap) or a
422 (schema rejection) classified as RETRY would re-POST the same doomed body
forever until the outbox byte cap reaps it — silent data loss + wasted bandwidth.
401 stays HALT (dead ingest token), checked ahead of the 4xx bucket.
"""

from __future__ import annotations

import pytest

from tap import httpclient
from tap.httpclient import Classification, classify


def test_2xx_is_success() -> None:
    for status in (200, 201, 202, 204, 299):
        assert classify(status, err=False) is Classification.SUCCESS


def test_401_is_halt() -> None:
    assert classify(401, err=False) is Classification.HALT


@pytest.mark.parametrize("status", [400, 402, 403, 404, 405, 409, 410, 413, 422, 499])
def test_all_other_4xx_is_poison(status: int) -> None:
    """Every other 4xx drops the batch — the daemon keeps running."""
    assert classify(status, err=False) is Classification.POISON


@pytest.mark.parametrize("status", [408, 429])
def test_a_timeout_or_rate_limit_is_retry(status: int) -> None:
    """A 408 or 429 says "later": the same batch lands once the limit passes, so it is kept."""
    assert classify(status, err=False) is Classification.RETRY


@pytest.mark.parametrize("status", [408, 429])
def test_the_outbox_keeps_a_rate_limited_batch(tmp_path, status: int) -> None:
    """Batch B #1: a 429 (or 408) dropped the transcript batch for good; it waits for its backoff instead."""
    from unittest import mock

    from tap import outbox
    from tap.storage import Storage

    storage = Storage(tmp_path / "outbox.db")
    body = b'{"session_id": "s1", "batch_seq": 0, "events": []}'
    outbox.enqueue(storage=storage, session_id="s1", batch_seq=0, cwd="/tmp", body=body, now=0)
    limited = httpclient.Response(status, b"", classify(status, False), f"HTTP Error {status}")
    with mock.patch("tap.outbox.httpclient.post_json", return_value=limited):
        assert outbox.drain_once(storage=storage, token="tap_key", base_url="http://127.0.0.1:9", session_id="s1")
    assert storage.outbox_row_count() == 1, "the rate-limited batch was dropped"


@pytest.mark.parametrize(("header", "wait"), [("120", 120), ("3600", 300), (None, 1)])
def test_a_rate_limited_batch_waits_for_retry_after_up_to_the_backoff_cap(tmp_path, header, wait) -> None:
    """Tap 429 follow-up: the outbox retried a 429 on its own backoff (1 s first), never the server's `Retry-After`;
    it waits that long now, at most the backoff's cap (5 min). With none named, the backoff stands."""
    import email.message
    import io
    import urllib.error
    from unittest import mock

    from tap import outbox
    from tap.storage import Storage

    storage = Storage(tmp_path / "outbox.db")
    body = b'{"session_id": "s1", "batch_seq": 0, "events": []}'
    outbox.enqueue(storage=storage, session_id="s1", batch_seq=0, cwd="/tmp", body=body, now=0)
    headers = email.message.Message()
    if header is not None:
        headers["Retry-After"] = header

    def rate_limited(req, **_):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", headers, io.BytesIO(b""))

    with mock.patch("tap.httpclient.open_request", rate_limited), mock.patch("tap.outbox.time.time", return_value=1000):
        assert outbox.drain_once(storage=storage, token="tap_key", base_url="http://127.0.0.1:9", session_id="s1")
    assert storage.next_due_batch(1000 + wait - 1, "s1") is None, "sent again before Retry-After"
    assert storage.next_due_batch(1000 + wait, "s1") is not None, "waited past Retry-After or the cap"


def test_retry_after_reads_seconds_and_an_http_date() -> None:
    assert httpclient.get_retry_after("30") == 30.0
    assert httpclient.get_retry_after("Thu, 01 Jan 1970 00:01:40 GMT", now=40.0) == 60.0
    assert httpclient.get_retry_after("Thu, 01 Jan 1970 00:00:10 GMT", now=40.0) == 0.0, "a date past is now"
    for unreadable in (None, "", "soon", "-5", "\u00b2"):
        assert httpclient.get_retry_after(unreadable) is None


def test_413_and_422_are_poison_not_retry() -> None:
    """The wedge this fix closes: an oversized (413) or malformed (422) batch can
    never succeed on retry, so it must be dropped, not retried into an infinite
    re-POST loop."""
    assert classify(413, err=False) is Classification.POISON
    assert classify(422, err=False) is Classification.POISON
    assert classify(413, err=False) is not Classification.RETRY
    assert classify(422, err=False) is not Classification.RETRY


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_is_retry(status: int) -> None:
    """Server-side transient failures are worth retrying."""
    assert classify(status, err=False) is Classification.RETRY


def test_transport_error_is_retry() -> None:
    """A network error (err=True) is always retryable regardless of status."""
    assert classify(0, err=True) is Classification.RETRY
    assert classify(413, err=True) is Classification.RETRY


def test_module_exposes_classification_members() -> None:
    # Guard the vocabulary the outbox drain branches on.
    assert {c.value for c in httpclient.Classification} == {
        "success",
        "poison",
        "halt",
        "retry",
    }


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))

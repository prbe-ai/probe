"""The tap's keyed requests never follow a redirect: the 302's target never hears from them."""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tap import companion_api, httpclient, outbox
from tap.storage import Storage

KEY = "tap_key_never_leaves"
#: What the 302 answers with: a client that reads it would hand it back.
REDIRECT_BODY = b'{"not": "ours"}'


class Server:
    """A local HTTP server: `redirect_to` set, every request gets a 302 there; else a 200 `{"ok": true}`."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.redirect_to: str | None = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                owner.requests.append((self.command, self.path))
                if owner.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", owner.redirect_to + self.path)
                    self.send_header("Content-Length", str(len(REDIRECT_BODY)))
                    self.end_headers()
                    self.wfile.write(REDIRECT_BODY)
                    return
                data = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

            def log_message(self, *_args) -> None:
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def servers(monkeypatch):
    """`(first, second)`: `first` redirects to `second`. No proxy in the way of 127.0.0.1."""
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    first, second = Server(), Server()
    first.redirect_to = second.url
    yield first, second
    first.close()
    second.close()


def _assert_refused(first: Server, second: Server, sent: int = 1) -> None:
    assert len(first.requests) == sent
    assert second.requests == [], "the redirect was followed: the key went to the second host"


def test_post_json_retries_a_redirect(servers) -> None:
    first, second = servers
    resp = httpclient.post_json(first.url + "/ingest/v1/batches", b"{}", bearer=KEY, timeout=5)
    assert resp.status == 302 and resp.classification is httpclient.Classification.RETRY
    assert resp.body == b""  # a refused redirect's body is never read
    _assert_refused(first, second)
    first.redirect_to = None
    resp = httpclient.post_json(first.url + "/ingest/v1/batches", b"{}", bearer=KEY, timeout=5)
    assert resp.classification is httpclient.Classification.SUCCESS


def test_get_json_retries_a_redirect(servers) -> None:
    first, second = servers
    resp = httpclient.get_json(first.url + "/v1/killswitch", bearer=KEY, timeout=5)
    assert resp.status == 302 and resp.classification is httpclient.Classification.RETRY
    assert resp.body == b""
    _assert_refused(first, second)
    first.redirect_to = None
    assert httpclient.parse_json(httpclient.get_json(first.url + "/v1/killswitch", bearer=KEY, timeout=5)) == {"ok": True}


def test_companion_request_retries_a_redirect(servers) -> None:
    """Retryable, never Rejected: a write behind a passing redirect is tried again, not failed for good."""
    first, second = servers
    api = companion_api.Api(first.url, KEY)
    with pytest.raises(companion_api.Retryable) as caught:
        api.request("POST", companion_api.GATEWAY_PATH, {"messages": []})
    assert caught.value.status == 302 and caught.value.detail is None
    with pytest.raises(companion_api.Retryable):
        api.get("/v1/runs/r1")
    _assert_refused(first, second, sent=2)
    first.redirect_to = None
    assert api.get("/v1/runs/r1") == {"ok": True}


def test_the_outbox_keeps_a_redirected_batch_and_says_so_once(servers, tmp_path, monkeypatch, caplog) -> None:
    first, second = servers
    monkeypatch.setattr(outbox, "_has_logged_redirect", False)
    storage = Storage(tmp_path / "outbox.db")
    for seq in range(2):
        body = json.dumps({"session_id": "s1", "batch_seq": seq, "events": []}).encode()
        outbox.enqueue(storage=storage, session_id="s1", batch_seq=seq, cwd="/tmp", body=body, now=0)
    with caplog.at_level(logging.DEBUG, logger="probe-research-tap.outbox"):
        for _ in range(2):
            assert outbox.drain_once(storage=storage, token=KEY, base_url=first.url, session_id="s1")
    assert storage.outbox_row_count() == 2, "both batches kept for a later try"
    _assert_refused(first, second, sent=2)
    said = [r for r in caplog.records if "a redirect" in r.getMessage()]
    assert [r.levelno for r in said] == [logging.WARNING, logging.DEBUG]
    assert all(KEY not in r.getMessage() and first.url not in r.getMessage() for r in said)


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_every_redirect_code_is_refused_without_reading_location(code) -> None:
    handler = httpclient._RefuseRedirect()
    assert getattr(handler, f"http_error_{code}")(None, None, code, "Found", {"location": "http://[::1"}) is None

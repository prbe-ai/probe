"""the ingest routes and the receipts read, with the paired credential and this environment's TLS trust."""

from __future__ import annotations
import json
import logging
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable


#: TLS contexts by (SSL_CERT_FILE, SSL_CERT_DIR); a few hundred KB each, so the oldest goes past the cap.
_ENV_CONTEXTS: dict = {}
_ENV_CONTEXTS_MAX = 16
_ENV_CONTEXTS_LOCK = threading.Lock()
#: The largest answer read from an ingest route (a receipts page is ~100 KB): past it, a bad answer.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
#: The most read of an error's body or a storage PUT's answer: only its first bytes are ever used.
_SHORT_ANSWER_BYTES = 8192
_RESPONSE_CHUNK_BYTES = 64 * 1024
#: Why this request's text is kept as sent (contracts `keep_secrets.KEEP_SECRETS_HEADER`; a test pins it).
KEEP_SECRETS_HEADER = "X-Probe-Keep-Secrets"
#: An answer's body is read within this many `timeout`s of its headers: `timeout` alone is per socket
#: read, so a server sending a byte at a time could hold the recorder's thread for hours.
RESPONSE_DEADLINE_TIMEOUTS = 2


#: What a bearer adds beside `Authorization`, from whoever handed out the key: the tap's recorder sets it
#: (its machine key goes with `X-Probe-Key-Limit: daemon` and `X-Probe-Device`); unset, a key goes alone.
_auth_headers_provider: Callable[[str], dict[str, str]] | None = None


def set_auth_headers_provider(provider: Callable[[str], dict[str, str]] | None) -> None:
    """Install what `get_auth_headers` adds for a bearer (one per process; the tap's recorder, `tap.main`)."""
    global _auth_headers_provider
    _auth_headers_provider = provider


def get_auth_headers(token: str) -> dict[str, str]:
    """`Authorization`, plus the provider's headers for this key; a failing provider adds nothing."""
    extra: dict[str, str] = {}
    if _auth_headers_provider is not None:
        try:
            extra = dict(_auth_headers_provider(token) or {})
        except Exception:  # noqa: BLE001 -- a header lookup never stops an upload
            log.debug("auth headers provider failed", exc_info=True)
    return {"Authorization": f"Bearer {token}", **extra}


#: How this process trusts the server and the storage it names, from whoever knows its CA (`set_server_trust`):
#: unset, `_env_context`'s own.
_context_provider: Callable[[], ssl.SSLContext] | None = None
_named_host_listener: Callable[[str, str], None] | None = None


def set_server_trust(
    make_context: Callable[[], ssl.SSLContext] | None, note_named_host: Callable[[str, str], None] | None,
) -> None:
    """Install the TLS trust of every request here that brings no context of its own, and who is told each storage
    URL the server hands out (`note_named_host(url, server)`): `foundation/tls/server_ca.py`, which the tap cannot
    import from here."""
    global _context_provider, _named_host_listener
    _context_provider, _named_host_listener = make_context, note_named_host


def _env_context() -> ssl.SSLContext:
    """`set_server_trust`'s, else TLS trust from THIS environment's SSL_CERT_FILE / SSL_CERT_DIR (cached by
    them). OpenSSL reads those from the process's C environment, which a
    recorder hosted by the Probe service does not have (its session's lives in
    `os.environ`, per thread); passing a context also builds the request's
    proxy handler from the same environment, never a process-wide cache."""
    if _context_provider is not None:
        return _context_provider()
    key = (os.environ.get("SSL_CERT_FILE") or None, os.environ.get("SSL_CERT_DIR") or None)
    context = _ENV_CONTEXTS.get(key)
    if context is None:
        try:
            context = ssl.create_default_context(cafile=key[0], capath=key[1])
        except (OSError, ssl.SSLError, ValueError):
            context = ssl.create_default_context()
        with _ENV_CONTEXTS_LOCK:
            _ENV_CONTEXTS[key] = context
            while len(_ENV_CONTEXTS) > _ENV_CONTEXTS_MAX:
                del _ENV_CONTEXTS[next(iter(_ENV_CONTEXTS))]
    return context


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """The ingest and storage routes never redirect: a 3xx is a failed delivery (its HTTPError), never
    followed, so the bearer token never goes on and the redirect's body is never read. Its `Location` is
    never parsed either (one that does not read would fail the delivery for good, not for later)."""

    def _refuse(self, *_hook_args) -> None:  # urllib's hook: None passes the 3xx on as an HTTPError
        return None

    http_error_301 = http_error_302 = http_error_303 = http_error_307 = http_error_308 = _refuse


def _open(request: urllib.request.Request, timeout: float, context: ssl.SSLContext):
    """`urlopen` with this TLS trust, refusing redirects. A new opener per call, as `urlopen` with a
    context builds one: its proxy handler reads this thread's environment (`_env_context`)."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _RefuseRedirect())
    return opener.open(request, timeout=timeout)


_has_logged_redirect = False


def _log_redirect(code: int, what: str) -> None:
    """A warning the first time in this process, then debug: a route that keeps redirecting is retried."""
    global _has_logged_redirect
    if 300 <= code < 400:
        level = logging.DEBUG if _has_logged_redirect else logging.WARNING
        _has_logged_redirect = True
        log.log(level, "transcript %s answered HTTP %d (a redirect): not followed, tried again later", what, code)


def _read_answer(
    response, deadline: float, limit: int = MAX_RESPONSE_BYTES, *, can_truncate: bool = False,
) -> bytes:
    """The response body, read by `deadline` (else TimeoutError: retried, as a timed-out read is). Past
    `limit` bytes: its first `limit` bytes when `can_truncate`, else ValueError. One socket read per step
    (`read1`): `read(n)` waits for all n bytes, so a server sending a byte at a time slips past the
    deadline. A body ending before its Content-Length is a dropped connection (ConnectionError)."""
    read = getattr(response, "read1", None) or response.read
    chunks, size = [], 0
    while True:
        chunk = read(min(_RESPONSE_CHUNK_BYTES, limit + 1 - size))
        if not chunk:
            left = getattr(response, "length", None)
            if type(left) is int and left > 0:
                raise ConnectionError("transcript endpoint response ended early")
            return b"".join(chunks)
        size += len(chunk)
        chunks.append(chunk)
        if size > limit:
            if not can_truncate:
                raise ValueError("transcript endpoint response is too large")
            return b"".join(chunks)[:limit]
        if time.monotonic() > deadline:
            raise TimeoutError("transcript endpoint response took too long")


def _get_deadline(timeout: float) -> float:
    """When an answer's body must be read by, from its headers: sending a large batch on a slow link
    takes what it takes."""
    return time.monotonic() + RESPONSE_DEADLINE_TIMEOUTS * timeout


class Wire:
    """The existing ingest routes and receipt read, using the paired credential."""

    def __init__(
        self, base_url: str, token: str, source: str, timeout: float = 30,
        context: ssl.SSLContext | None = None,
        on_refusal: Callable[[str, int, dict], None] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.source = source
        self.timeout = timeout
        # TLS trust. The CLI passes probe.foundation.tls.tls.ssl_context() (REQUESTS_CA_BUNDLE
        # and friends); the tap's vendored copy cannot import it and passes None,
        # which is urllib's default.
        self.context = context
        # Told every refusal of a session's request (session id, status, error body): the tap
        # and the Probe service tell the session's agent one the server's registry wrote (R12).
        self.on_refusal = on_refusal
        self.last_request_retryable = False
        #: The last request (ingest or storage PUT) never reached its server (`_is_unreached`): no answer.
        self.is_last_request_unreached = False
        self.last_request_error = None

    def _forward_refusal(self, code: int, body: dict, path: str, sent: bytes | None) -> None:
        """`on_refusal`, never raising. The session is the route's (`/sessions/<source>/<sid>/...`)
        or, for a batch, its body's, read only for a message from the server's registry."""
        on_refusal = getattr(self, "on_refusal", None)  # a subclass from before it never set it
        detail = body.get("detail")
        if on_refusal is None or code < 400 or not (
                "message_id" in body or (isinstance(detail, dict) and "message_id" in detail)):
            return
        try:
            route = path.split("?", 1)[0].split("/")
            session_id = route[5] if len(route) > 6 and route[3] == "sessions" else None
            if session_id is None and sent:
                session_id = json.loads(sent).get("session_id")
            if isinstance(session_id, str) and session_id:
                on_refusal(session_id, code, body)
        except Exception:  # noqa: BLE001 -- telling the agent is best effort; delivery goes on
            log.debug("refusal not forwarded", exc_info=True)

    def _request(self, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict]:
        sent = body
        self.last_request_retryable = self.is_last_request_unreached = False
        self.last_request_error = None
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers={
                **get_auth_headers(self.token),
                "Content-Type": "application/json",
                "User-Agent": "probe-transcript/2",
                **(headers or {}),
            },
        )
        try:
            with _open(request, self.timeout, self.context or _env_context()) as response:
                body = json.loads(_read_answer(response, _get_deadline(self.timeout)))
                if not isinstance(body, dict):
                    raise ValueError("transcript endpoint returned a non-object response")
                return response.status, body
        except urllib.error.HTTPError as exc:
            self.last_request_retryable = _retryable_status(exc.code)
            if 300 <= exc.code < 400:
                _log_redirect(exc.code, f"endpoint {path.split('?', 1)[0]}")
                exc.close()
                return exc.code, {"detail": f"redirect (http {exc.code}) not followed"}
            try:
                body = json.loads(_read_answer(
                    exc, _get_deadline(self.timeout), _SHORT_ANSWER_BYTES, can_truncate=True))
            except (OSError, ValueError):
                return exc.code, {"detail": "invalid error response"}
            if not isinstance(body, dict):
                return exc.code, {"detail": "invalid error response"}
            self._forward_refusal(exc.code, body, path, sent)
            return exc.code, body
        except (OSError, ValueError) as exc:
            self.last_request_retryable = _network_interruption(exc)
            self.is_last_request_unreached = _is_unreached(exc)
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            self.last_request_error = type(cause).__name__
            return 0, {"detail": str(exc)}

    def receipts(self, session_id: str, *, after: int = -1, limit: int | None = None) -> dict:
        query = f"?after={after}&limit={limit}" if limit is not None else ""
        code, body = self._request(
            f"/ingest/v1/sessions/{self.source}/{session_id}/receipts{query}"
        )
        if deleted_response(code, body, session_id):
            raise SessionDeleted(session_id)
        # `protocol_version` is the stream's own (2 or 3), and 2 for a session
        # the server holds no stream for; `accepts` says what a new one may use.
        if code != 200 or body.get("protocol_version") not in RECEIPTED_PROTOCOLS:
            raise DeliveryPending(
                f"stream receipts unavailable (http {code}); nothing newly staged",
                retryable=_retryable_status(code) or (code == 0 and self.last_request_retryable),
                safe_message=(
                    "server returned an unsupported receipt protocol"
                    if code == 200 else _request_failure(self, code)
                ),
            )
        if (
            body.get("session_id") != session_id
            or body.get("source") != self.source
            or not body.get("customer_id")
        ):
            raise ReconciliationRequired("receipt identity does not match the requested transcript")
        return body

    def post(self, body: bytes) -> tuple[int, dict]:
        return self._request(f"/ingest/v1/sessions/{_route(self.source)}", body)

    def post_subagent(self, body: bytes) -> tuple[int, dict]:
        """A sub-agent's batch, at its own door: a server older than the door answers 404, where the main
        one would drop `parent_session_id` and list the chat as the researcher's."""
        return self._request(f"/ingest/v1/sessions/{_route(self.source)}/subagents", body)

    def title(self, session_id: str, title: str) -> tuple[int, dict]:
        """Tell the gateway the name the agent gave this session (research-os
        `capture_session_title`): `{"status": "ok"}`."""
        body = json.dumps({"title": title}, separators=(",", ":"), ensure_ascii=False).encode()
        return self._request(f"/ingest/v1/sessions/{self.source}/{session_id}/title", body)

    def show_lines(self, session_id: str, stream_id: str, lines: list[dict], reason: str) -> tuple[int, dict]:
        """Save lines of this session again as typed (research-os `show_session_lines`): what was hidden in them
        is no key, for `reason` (`X-Probe-Keep-Secrets`, already as the wire has it)."""
        body = json.dumps({"stream_id": stream_id, "lines": lines}, separators=(",", ":"), ensure_ascii=False).encode()
        return self._request(f"/ingest/v1/sessions/{self.source}/{session_id}/shown-lines", body,
                             {KEEP_SECRETS_HEADER: reason})

    def media(self, session_id: str, sha256: str, size_bytes: int, media_type: str) -> tuple[int, dict]:
        """Ask the gateway's media door where one pasted image goes
        (research-os `capture_session_media`): `{"status": "have"}`, or
        `{"status": "upload", "method": "PUT", "url", "headers", ...}`."""
        body = json.dumps(
            {"sha256": sha256, "size_bytes": size_bytes, "media_type": media_type},
            separators=(",", ":"),
        ).encode()
        return self._request(f"/ingest/v1/sessions/{self.source}/{session_id}/media", body)

    def put(self, url: str, data: bytes, headers: dict[str, str]) -> int:
        """PUT an image's bytes to the presigned storage URL the media door
        gave, with exactly its headers (the store refuses a body, length, type
        or checksum other than the signed ones). Never the bearer token: the
        URL is the credential. The HTTP status, or 0 without a response."""
        self.last_request_retryable = self.is_last_request_unreached = False
        self.last_request_error = None
        if _named_host_listener is not None:
            _named_host_listener(url, self.base_url)
        request = urllib.request.Request(url, data=data, headers=headers, method="PUT")
        try:
            with _open(request, self.timeout, self.context or _env_context()) as response:
                _read_answer(response, _get_deadline(self.timeout), _SHORT_ANSWER_BYTES, can_truncate=True)
                return response.status
        except urllib.error.HTTPError as exc:
            self.last_request_retryable = _retryable_status(exc.code)
            _log_redirect(exc.code, "image storage PUT")  # never its URL: the URL is the credential
            exc.close()
            return exc.code
        except (OSError, ValueError) as exc:
            self.last_request_retryable = _network_interruption(exc)
            self.is_last_request_unreached = _is_unreached(exc)
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            self.last_request_error = type(cause).__name__
            return 0
from .errors import (  # noqa: E402 -- pieces need each other; the front door loads this one first
    DeliveryPending,
    ReconciliationRequired,
    SessionDeleted,
    _network_interruption,
    _is_unreached,
    _request_failure,
    _retryable_status,
    deleted_response,
)
from .media.target import log  # noqa: E402 -- pieces need each other; the front door loads this one first
from .stream_protocol import RECEIPTED_PROTOCOLS, _route  # noqa: E402 -- pieces need each other; the front door loads this one first

"""HTTP client + classification.

Stdlib-only (urllib) so the plugin ships zero runtime deps. Classification:
Success / Poison / Halt / Retry. Backoff is exponential with jitter.
"""

from __future__ import annotations

import json
import os
import platform
import random
import secrets
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from enum import StrEnum
from pathlib import Path

from tap import __version__, server_ca

DEFAULT_TIMEOUT_SECONDS = 30.0
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 5 * 60.0


#: The 4xx answers that say "later", not "never": a request timeout and a rate limit.
RETRY_LATER_STATUSES = frozenset({408, 429})


class Classification(StrEnum):
    SUCCESS = "success"
    POISON = "poison"
    HALT = "halt"
    RETRY = "retry"


@dataclass
class Response:
    status: int
    body: bytes
    classification: Classification
    error: str = ""
    #: The server's ``Retry-After`` on a 408 or 429, in seconds from now; None when it named none.
    retry_after: float | None = None


def classify(status: int, err: bool) -> Classification:
    """Map an HTTP status (or a transport error) to a retry disposition.

    - 2xx                -> SUCCESS
    - 401                -> HALT (dead ingest token; fixed via PROBE_INGEST_TOKEN
                            / the wizard's sign-in, checked ahead of the 4xx bucket)
    - 408, 429           -> RETRY (a timeout or a rate limit: the same batch lands later)
    - any other 4xx      -> POISON (drop + log). A 4xx is a client-side defect the
                            SAME batch can never fix on retry: 400/404 malformed or
                            unroutable, 403 a QUARANTINED session, 413 a body over
                            the gateway's 2MB cap, 422 a schema rejection. The tap
                            has no client-side batch-splitting, so retrying a 413/422
                            forever just re-POSTs a doomed body until the outbox byte
                            cap reaps it — silent data loss + wasted bandwidth. Drop
                            it and keep the daemon running instead.
    - transport error / 5xx / anything else -> RETRY
    """
    if err:
        return Classification.RETRY
    if 200 <= status < 300:
        return Classification.SUCCESS
    if status == 401:
        return Classification.HALT
    if status in RETRY_LATER_STATUSES:
        return Classification.RETRY
    if 400 <= status < 500:
        return Classification.POISON
    return Classification.RETRY


def user_agent() -> str:
    return f"probe-research-tap/{__version__} ({platform.system().lower()}/{platform.machine()})"


def trace_id() -> str:
    return secrets.token_hex(16)



_CONTEXTS: dict = {}


def tls_context() -> ssl.SSLContext:
    """TLS trust from this environment's SSL_CERT_FILE / SSL_CERT_DIR, else the public CAs and
    the one saved for the person's own server (`tap.server_ca`), cached by them: a recorder hosted by the Probe service has its session's environment
    in `os.environ` only (per thread), never in the C environment OpenSSL reads.
    A context per call also builds the proxy handler from that environment."""
    from tap.machine_slot import is_our_address

    cas = server_ca.choose_server_cas(server_ca.load_saved_servers(os.environ, Path.home), os.environ, is_our_address)
    key = (os.environ.get("SSL_CERT_FILE") or None, os.environ.get("SSL_CERT_DIR") or None, cas)
    context = _CONTEXTS.get(key)
    if context is None:
        context = _make_context(*key)
        _CONTEXTS[key] = context
    return context


def _make_context(cafile: str | None, capath: str | None, cas: server_ca.ServerCas) -> ssl.SSLContext:
    if cafile or capath:  # they name every CA, as in `probe.foundation.tls`
        try:
            return ssl.create_default_context(cafile=cafile, capath=capath)
        except (OSError, ssl.SSLError, ValueError):
            pass
    return server_ca.make_trust(ssl.create_default_context, cas)


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is the caller's HTTPError (RETRY), never followed: urllib's own handler copies the request's
    headers, the bearer included, to whatever host `Location` names. `Location` is never read either."""

    def _refuse(self, *_hook_args):  # urllib's hook: None hands the 3xx on as an HTTPError
        return None

    http_error_301 = http_error_302 = http_error_303 = http_error_307 = http_error_308 = _refuse


def open_request(req: urllib.request.Request, *, timeout: float, context: ssl.SSLContext | None = None):
    """`urlopen(req, timeout=, context=)` that never follows a redirect: every tap request with a key goes
    through here, and none leaves with a self-hosted server's key for one of our addresses. A new opener per call, as `urlopen(context=...)` builds (its proxies from this environment)."""
    from tap.machine_slot import can_send_key

    if not can_send_key((req.get_header("Authorization") or "").removeprefix("Bearer "), req.full_url):
        raise urllib.error.URLError("this key is a self-hosted Probe server's: not sent to Probe's own server")
    handlers: list = [_RefuseRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _read_error_body(exc: urllib.error.HTTPError) -> bytes:
    """An error answer's body, then its connection closed. A refused redirect's body is never read:
    it is not ours, and nothing bounds its size."""
    try:
        return b"" if 300 <= exc.code < 400 else exc.read()
    except Exception:
        return b""
    finally:
        exc.close()


def get_auth_headers(bearer: str | None) -> dict[str, str]:
    """`Authorization`, and for the machine key its `daemon` limit and this machine's id
    (`machine_key.get_upload_headers`)."""
    if not bearer:
        return {}
    from tap.machine_key import get_upload_headers

    return {"Authorization": f"Bearer {bearer}", **get_upload_headers(bearer)}


def post_json(
    url: str,
    body: bytes,
    *,
    bearer: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Response:
    """POST a JSON body. Returns Response with classification + raw body.

    Network errors return Classification.RETRY with status=0 and the
    exception text in `error`. HTTP errors classify by status code.
    """
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", user_agent())
    req.add_header("X-Trace-Id", trace_id())
    for name, value in get_auth_headers(bearer).items():
        req.add_header(name, value)

    try:
        with open_request(req, timeout=timeout, context=tls_context()) as resp:
            data = resp.read()
            status = resp.status
            return Response(status=status, body=data, classification=classify(status, False))
    except urllib.error.HTTPError as e:
        # Non-2xx with a response body still goes through here.
        data = _read_error_body(e)
        return Response(
            status=e.code,
            body=data,
            classification=classify(e.code, False),
            error=str(e),
            retry_after=get_retry_after((e.headers or {}).get("Retry-After")) if e.code in RETRY_LATER_STATUSES else None,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return Response(
            status=0,
            body=b"",
            classification=Classification.RETRY,
            error=str(e),
        )


def get_json(
    url: str,
    *,
    bearer: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    headers: dict[str, str] | None = None,
) -> Response:
    """GET a URL expecting JSON back. Same Response + Classification shape
    as post_json so callers can use the same retry/halt logic if needed.
    `headers` go last, so they replace a default (the key limit included)."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", user_agent())
    req.add_header("X-Trace-Id", trace_id())
    for name, value in get_auth_headers(bearer).items():
        req.add_header(name, value)

    for name, value in (headers or {}).items():
        req.add_header(name, value)

    try:
        with open_request(req, timeout=timeout, context=tls_context()) as resp:
            data = resp.read()
            status = resp.status
            return Response(status=status, body=data, classification=classify(status, False))
    except urllib.error.HTTPError as e:
        data = _read_error_body(e)
        return Response(
            status=e.code,
            body=data,
            classification=classify(e.code, False),
            error=str(e),
        )
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return Response(
            status=0,
            body=b"",
            classification=Classification.RETRY,
            error=str(e),
        )


def parse_json(resp: Response) -> dict:
    if not resp.body:
        return {}
    try:
        return json.loads(resp.body)
    except (ValueError, UnicodeDecodeError):
        return {}


def get_retry_after(value: str | None, now: float | None = None) -> float | None:
    """A ``Retry-After`` header in seconds from now: delay-seconds or an HTTP-date (RFC 9110 10.2.3). None when
    it is missing or unreadable; a date already past is 0."""
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        when = (date if date.tzinfo else date.replace(tzinfo=UTC)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    return max(when - (time.time() if now is None else now), 0.0)


def retry_seconds(resp: Response, attempt: int) -> float:
    """How long a failed send waits: its backoff, or the server's ``Retry-After`` when that is longer, never past
    the backoff's cap."""
    wait = backoff_seconds(attempt)
    if resp.retry_after is not None:
        wait = max(wait, min(resp.retry_after, BACKOFF_CAP_SECONDS))
    return wait


def backoff_seconds(attempt: int) -> float:
    """min(2^attempt * 1s, 5min) + jitter ∈ [0, 1s)."""
    if attempt < 0:
        attempt = 0
    # Avoid overflow on huge attempts.
    if attempt > 30:
        exp = BACKOFF_CAP_SECONDS
    else:
        exp = BACKOFF_BASE_SECONDS * (1 << attempt)
        if exp > BACKOFF_CAP_SECONDS:
            exp = BACKOFF_CAP_SECONDS
    return exp + random.random()

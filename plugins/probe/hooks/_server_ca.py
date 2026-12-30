"""A self-hosted server's own certificate authority: added to the public ones, for that server's hosts alone.

STDLIB ONLY and no `probe` imports: the tap and the hooks carry a copy (`plugins/VENDORED.json`), so what differs
between them (the home folder, which addresses are ours, how a public context is made) is passed in. Why: DESIGN.md.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import ssl
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

#: Context key: `{"certificates": <PEM text>, "base_url": <the server they were saved for>}`, beside that address and
#: its key. Saved for another address than the context's now: not used.
CA_BUNDLE_KEY = "ca_bundle"
CERTIFICATES_KEY = "certificates"
SERVER_KEY = "base_url"
#: The same for one process or a job elsewhere: a PEM file's path, or the certificates themselves (INLINE_PREFIX).
CA_BUNDLE_ENV = "PROBE_CA_BUNDLE"
#: Hosts beside the server's own that CA_BUNDLE_ENV is good for (a relayed call's, `get_ca_env`), comma-separated.
CA_HOSTS_ENV = "PROBE_CA_HOSTS"
INLINE_PREFIX = "base64:"
#: The most certificate text kept: a company's own roots are a few KB, and a job carries them in one variable.
MAX_CA_BYTES = 64 * 1024
#: CA_BUNDLE_ENV's longest value: MAX_CA_BYTES in base64.
MAX_CA_VALUE = 96 * 1024
#: The most read of a file someone named: more than a list of every public root (250 KB).
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_NAMED_HOSTS = 64
_CERTIFICATE = re.compile(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----")


class CaBundleError(ValueError):
    """A CA file that cannot be used, in words for the person who named it."""


@dataclass(frozen=True)
class ServerCas:
    """The certificates each host is trusted with besides the public ones; false when there are none."""

    by_host: tuple[tuple[str, str], ...] = ()
    #: Every other saved server's host: its trust is its own, whatever another server names.
    closed_hosts: frozenset[str] = frozenset()
    #: (variable, value, what is wrong with it) of a CA_BUNDLE_ENV that cannot be used.
    problem: tuple[str, str, str] | None = None
    #: Which addresses are Probe's own: trusted with the public CAs alone, whoever names them.
    is_ours: Callable[[object], bool] = field(default=lambda _url: False, compare=False, repr=False)
    #: False while a file that says more has not answered (a home folder that hangs): worth asking again.
    is_whole: bool = field(default=True, compare=False)

    def __bool__(self) -> bool:
        return bool(self.by_host)

    def get_certificates(self, host: str) -> str | None:
        """What `host` is trusted with: its own, else that of the server that named it (`note_named_host`)."""
        own = dict(self.by_host)
        if host in own or host in self.closed_hosts:
            return own.get(host)
        named_by = own.get(_named_hosts.get(host, ""))
        return named_by if named_by and not self.is_ours(f"https://{host}") else None


#: host -> the server that named it: its storage links and its MCP (`note_named_host`), the newest last.
_named_hosts: dict[str, str] = {}
#: Hosts this process was told to use by hand (`--base-url`): CA_BUNDLE_ENV is good for them too.
_asked_hosts: dict[str, None] = {}
#: config path -> (what `stat` said, what it held).
_saved: dict[str, tuple[tuple, SavedServers]] = {}


def read_ca_file(path: str) -> str:
    """The certificates in the file at `path` and nothing else of it (a private key beside them is left out)."""
    named = os.path.expanduser(path)
    try:
        fd = os.open(named, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise CaBundleError(f"{path} is not a file: name the PEM file with your company's CA certificate")
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(_MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        raise CaBundleError(f"there is no file at {path}: check the path") from None
    except CaBundleError:
        raise
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or exc
        raise CaBundleError(f"{path} cannot be read ({reason}): name a file this account can read") from None
    if data[:1] == b"\x30":  # the binary form (DER) Windows exports as .cer
        return check_certificates(ssl.DER_cert_to_PEM_cert(data), path)
    return check_certificates(data.decode("utf-8", "replace"), path)


def check_certificates(text: str, name: str) -> str:
    """The certificates in `text`, each once, checked to load; CaBundleError naming `name` otherwise."""
    found = list(dict.fromkeys(" ".join(each.split()) for each in _CERTIFICATE.findall(text)))
    pem = "\n".join(_wrap(each) for each in found) + "\n" if found else ""
    if not pem:
        raise CaBundleError(f"{name} holds no certificate: it must be a PEM file with at least one "
                            "-----BEGIN CERTIFICATE----- block (ask whoever runs your Probe server for the CA)")
    if len(pem) > MAX_CA_BYTES:
        raise CaBundleError(f"{name} holds {len(found)} certificates, too many to keep: name a file with only your "
                            "company's own CA (the public ones are trusted already)")
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=pem)
        is_loaded = context.cert_store_stats()["x509"] > 0
    except (OSError, ValueError):
        is_loaded = False
    if not is_loaded:
        raise CaBundleError(f"{name} holds a certificate that cannot be read (cut short, or damaged): "
                            "copy the file again")
    return pem


def _wrap(certificate: str) -> str:
    """One certificate as PEM lays it out, from its text on one line."""
    begin, end = "-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"
    body = certificate[len(begin):-len(end)].replace(" ", "")
    return "\n".join([begin, *(body[at:at + 64] for at in range(0, len(body), 64)), end])


def read_ca_value(value: str) -> str:
    """CA_BUNDLE_ENV's certificates: the file it names, or the ones it carries."""
    if not value.startswith(INLINE_PREFIX):
        return read_ca_file(value)
    try:
        text = base64.b64decode(value[len(INLINE_PREFIX):], validate=True).decode("ascii")
    except (binascii.Error, ValueError):
        raise CaBundleError("its certificates were cut short or changed on the way: send the whole value") from None
    return check_certificates(text, CA_BUNDLE_ENV)


def to_ca_value(certificates: str) -> str:
    """`certificates` as one variable carries them to another machine: one line, no spaces, quotes or commas."""
    return INLINE_PREFIX + base64.b64encode(certificates.encode("ascii")).decode("ascii")


def make_ca_record(certificates: str, server: str) -> dict[str, str]:
    """CA_BUNDLE_KEY's value for a context whose address is `server`."""
    return {CERTIFICATES_KEY: certificates, SERVER_KEY: server}


def get_host(url: object) -> str:
    """The host a TLS connection to `url` names ("" for none): lower case, no trailing dot, IDNA."""
    if not isinstance(url, str) or not url.strip():
        return ""
    text = url.strip()
    try:
        host = (urlsplit(text if "://" in text else f"https://{text}").hostname or "").rstrip(".").lower()
        return host if host.isascii() else host.encode("idna").decode("ascii")
    except ValueError:  # UnicodeError too
        return ""


def note_named_host(url: str, server: str) -> None:
    """`server` said to use `url` (a storage link, its MCP): its host is trusted as `server` is, in this process."""
    host, home = get_host(url), get_host(server)
    if not host or not home or host == home or _named_hosts.get(host) == home:
        return
    _named_hosts.pop(host, None)
    _named_hosts[host] = home
    while len(_named_hosts) > _MAX_NAMED_HOSTS:
        _named_hosts.pop(next(iter(_named_hosts)), None)


def note_asked_server(server: str) -> None:
    """This process was told to use `server`, whatever its environment and config name."""
    host = get_host(server)
    if host and len(_asked_hosts) < _MAX_NAMED_HOSTS:
        _asked_hosts[host] = None


@dataclass(frozen=True)
class SavedServers:
    """What the config says of each server: (its address, its CA_BUNDLE_KEY's certificates for it, "" for none)."""

    rows: tuple[tuple[str, str], ...] = ()
    #: The active context's address.
    active: str = ""


def load_saved_servers(environ: Mapping[str, str], home: Callable[[], Path]) -> SavedServers:
    """The config `environ` names, read again when it changed. One that cannot be read keeps what it last said (a home
    folder that is away for a moment). Never raises."""
    try:
        return _load_saved(get_config_path(environ, home))
    except Exception:  # noqa: BLE001 -- trust setup never crashes a caller: the public CAs still verify
        return SavedServers()


def choose_server_cas(saved: SavedServers | None, environ: Mapping[str, str], is_ours: Callable[[object], bool],
                      read_value: Callable[[str], str] = read_ca_value) -> ServerCas:
    """What each server is trusted with: the config's, and CA_BUNDLE_ENV's over it for the server `environ` aims at.
    Never one of our addresses (`is_ours`). `saved` None: the config has not answered, so an address given by hand may be
    a server with a CA of its own there, and gets none. `read_value`: `read_ca_value`, or what it said before, for a caller that
    may not wait for the file. Never raises."""
    asked = () if saved is None else _asked_hosts
    saved = saved or SavedServers()
    by_host: dict[str, str] = {}
    for server, pem in saved.rows:
        host = get_host(server)
        if pem and host and not is_ours(server):
            by_host[host] = pem if by_host.get(host, pem) == pem else by_host[host] + pem
    value, problem = (environ.get(CA_BUNDLE_ENV) or "").strip(), None
    if value:
        try:
            pem = read_value(value)
        except (CaBundleError, OSError) as exc:
            shown = value if len(value) <= 200 else value[:40] + "..."
            problem = (CA_BUNDLE_ENV, shown, f"cannot be used: {exc}")
        else:
            hosts = [each for each in (environ.get(CA_HOSTS_ENV) or "").split(",") if each.strip()]
            named = [environ.get("PROBE_BASE_URL") or ("" if hosts else saved.active), *hosts,
                     *(each for each in asked if each not in {get_host(server) for server, _ in saved.rows})]
            by_host.update({get_host(each): pem for each in named if get_host(each) and not is_ours(each)})
    closed = {get_host(server) for server, _ in saved.rows} - by_host.keys() - {""}
    return ServerCas(tuple(sorted(by_host.items())), frozenset(closed), problem, is_ours=is_ours)


def get_config_path(environ: Mapping[str, str], home: Callable[[], Path]) -> Path:
    """`settings.config_path`, restated."""
    named, folder = environ.get("PROBE_CONFIG_PATH"), environ.get("XDG_CONFIG_HOME")
    if named:
        return Path(named).expanduser()
    return (Path(folder) if folder else home() / ".config") / "probe" / "config.json"


def _load_saved(path: Path) -> SavedServers:
    known = _saved.get(str(path))
    try:
        found = os.stat(path)
        stamp = (found.st_mtime_ns, found.st_size, found.st_ino)
        if known is not None and known[0] == stamp:
            return known[1]
        data = json.loads(path.read_text(encoding="utf-8"))
        contexts = data.get("contexts")
        if not isinstance(contexts, dict):
            contexts = {"default": data}  # v1: the file is one context
        active = contexts.get(data.get("current_context") or "default")
        saved = SavedServers(tuple(_read_context(each) for each in contexts.values() if isinstance(each, dict)),
                             _read_context(active)[0] if isinstance(active, dict) else "")
    except (OSError, ValueError, AttributeError, RecursionError):
        return known[1] if known is not None else SavedServers()
    _saved[str(path)] = (stamp, saved)
    return saved


def _read_context(context: Mapping) -> tuple[str, str]:
    """A context's address and the certificates saved for that very address."""
    server, record = str(context.get(SERVER_KEY) or ""), context.get(CA_BUNDLE_KEY)
    pem = record.get(CERTIFICATES_KEY) if isinstance(record, dict) else None
    is_for_it = isinstance(pem, str) and get_host(server) and get_host(record.get(SERVER_KEY)) == get_host(server)
    return server, pem if is_for_it else ""


def get_ca_env(url: str, cas: ServerCas) -> dict[str, str]:
    """The variables that give another process this one's extra trust in `url`'s host; none when it has none."""
    host = get_host(url)
    certificates = cas.get_certificates(host) if host else None
    return {CA_BUNDLE_ENV: to_ca_value(certificates), CA_HOSTS_ENV: host} if certificates else {}


class ServerTrust(ssl.SSLContext):
    """The public trust for every host, and for a server in `cas` its own CA added to it, chosen by the host each
    connection names. Its own store is empty, so a caller that goes round `wrap_socket` and `wrap_bio` trusts nothing."""

    def __new__(cls, *_args) -> ServerTrust:
        return super().__new__(cls, ssl.PROTOCOL_TLS_CLIENT)

    def __init__(self, make_context: Callable[[], ssl.SSLContext], cas: ServerCas) -> None:
        self._cas = cas
        self._public = make_context()
        self._by_certificates: dict[str, ssl.SSLContext] = {}
        for certificates in dict(cas.by_host).values():
            if certificates not in self._by_certificates:
                self._by_certificates[certificates] = _add_certificates(make_context(), certificates)

    def _pick(self, host: str | bytes | None) -> ssl.SSLContext:
        text = host.decode("ascii", "replace") if isinstance(host, bytes) else host
        certificates = self._cas.get_certificates(get_host(f"https://[{text}]" if ":" in (text or "") else text))
        return self._by_certificates.get(certificates or "", self._public)

    # `ssl`'s own signatures: a caller may name the host by position (anyio does).
    def wrap_socket(self, sock, server_side=False, do_handshake_on_connect=True, suppress_ragged_eofs=True,
                    server_hostname=None, session=None) -> ssl.SSLSocket:
        return self._pick(server_hostname).wrap_socket(sock, server_side, do_handshake_on_connect, suppress_ragged_eofs,
                                                       server_hostname, session)

    def wrap_bio(self, incoming, outgoing, server_side=False, server_hostname=None, session=None) -> ssl.SSLObject:
        return self._pick(server_hostname).wrap_bio(incoming, outgoing, server_side, server_hostname, session)

    def set_alpn_protocols(self, alpn_protocols: Iterable[str]) -> None:
        for context in (self._public, *self._by_certificates.values()):
            context.set_alpn_protocols(alpn_protocols)


def _add_certificates(context: ssl.SSLContext, certificates: str) -> ssl.SSLContext:
    try:
        context.load_verify_locations(cadata=certificates)
    except (OSError, ValueError):
        pass  # a hand-edited config: the public CAs still verify, and `probe doctor` says the server's is not trusted
    return context


def make_trust(make_context: Callable[[], ssl.SSLContext], cas: ServerCas) -> ssl.SSLContext:
    """`make_context()` itself where no server has a CA of its own (every hosted machine), else a `ServerTrust`."""
    return ServerTrust(make_context, cas) if cas else make_context()

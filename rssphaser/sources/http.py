"""The one way RSSPhaser fetches remote content: an HTTP client that refuses private addresses.

Members type the addresses the server fetches, so this module is the Server-Side Request
Forgery boundary. A request:

- accepts only ``http`` and ``https`` URLs with a valid host;
- looks the host up once per attempt and refuses it unless every address is globally routable,
  IPv4 addresses carried inside IPv6 transition forms included; then connects to an address it
  checked, never looking the name up again, while TLS (SNI and certificate) uses the name;
- follows at most ``max_redirects`` redirects itself, checking every hop the same way, and drops
  credentials when a redirect leaves the origin;
- reads at most ``max_bytes`` decoded bytes, and gives every blocking socket call the smaller of
  its own timeout and the time left before the whole-request deadline;
- ignores proxy settings from the environment: urllib3 connection pools never read them.
"""

import ipaddress
import logging
import socket
import ssl
import string
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import certifi
import urllib3
from urllib3 import HTTPHeaderDict
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.exceptions import (
    ConnectTimeoutError,
    DecodeError,
    HTTPError,
    NewConnectionError,
    ReadTimeoutError,
    SSLError,
)
from urllib3.util.ssl_ import create_urllib3_context
from urllib3.util.ssl_match_hostname import CertificateError

logger = logging.getLogger(__name__)

USER_AGENT = "RSSPhaser/2.0 (+https://github.com/GirishMahabir/RSSPhaser)"
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
TOTAL_TIMEOUT = 60
RETRY_DELAYS = (1, 2)  # seconds of back-off before the second and the third attempt
READ_SIZE = 65536

_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CREDENTIAL_HEADERS = ("Authorization", "Cookie", "Proxy-Authorization")
# getaddrinfo answers meaning the name does not exist, which another attempt cannot change.
_NAME_DOES_NOT_EXIST = {socket.EAI_NONAME}
if hasattr(socket, "EAI_NODATA"):  # glibc's answer for a name without addresses
    _NAME_DOES_NOT_EXIST.add(socket.EAI_NODATA)
_HOST_LABEL_CHARACTERS = frozenset(string.ascii_lowercase + string.digits + "-_")
# IPv6 prefixes whose last 32 bits are an IPv4 address: NAT64 (RFC 6052 and RFC 8215), the
# IPv4-translated form (RFC 6145) and the deprecated IPv4-compatible form (RFC 4291).
_IPV4_IN_LAST_32_BITS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
    ipaddress.IPv6Network("::ffff:0:0:0/96"),
    ipaddress.IPv6Network("::/96"),
)


@dataclass(frozen=True)
class HttpResult:
    """A response. Header names are lower-cased; ``final_url`` is the URL of the last hop."""

    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str


class FetchError(Exception):
    """Any failure to fetch. Messages name the host and the reason, never a body or a password."""


class BlockedUrlError(FetchError):
    """The URL is not an http or https URL with a valid host and port."""


class InvalidRequestError(FetchError):
    """A request header value cannot be sent: it holds a line break or is not Latin-1 text."""


class BlockedAddressError(FetchError):
    """The host resolves to an address that is not globally routable."""


class TooManyRedirectsError(FetchError):
    """The server redirected more often than the client follows."""


class ResponseTooLargeError(FetchError):
    """The body is larger than the client accepts."""


class FetchTimeoutError(FetchError):
    """A connection or a read timed out, or the whole request ran out of time."""


class FetchConnectionError(FetchError):
    """The name did not resolve, or the connection or TLS failed or broke."""


# --- Address policy -----------------------------------------------------------------------------


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for a globally routable unicast address whose embedded IPv4 address, if any, is too."""
    if not address.is_global or address.is_multicast:
        return False
    if address.version == 4:
        return True
    if address.is_site_local:  # deprecated by RFC 3879, yet Python counts it as global
        return False
    return all(_is_public(embedded) for embedded in _embedded_ipv4(address))


def _embedded_ipv4(address: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses an IPv6 transition form carries: mapped, 6to4, Teredo, NAT64..."""
    embedded = [address.ipv4_mapped, address.sixtofour, *(address.teredo or ())]
    if any(address in prefix for prefix in _IPV4_IN_LAST_32_BITS):
        embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return [ipv4 for ipv4 in embedded if ipv4 is not None]


def _parse_address(raw: object) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address in a resolver answer, without an IPv6 zone; None when it is not one."""
    if not isinstance(raw, str):
        return None
    try:
        return ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return None


# --- URLs ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    """What the client sends for one hop, taken from a checked URL."""

    scheme: str
    host: str  # lower-case ASCII (IDNA) name, or a bare IPv6 literal; no trailing dot
    port: int
    path: str  # the request target: path and query, starting with "/"

    @property
    def authority(self) -> str:
        """The Host header: the name, bracketed for IPv6, with the port unless it is the default."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == _DEFAULT_PORTS[self.scheme] else f"{host}:{self.port}"

    @property
    def url(self) -> str:
        """The URL without credentials or fragment."""
        return f"{self.scheme}://{self.authority}{self.path}"

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port


def _parse_url(url: str) -> _Target:
    """Checks a URL. Credentials and the fragment are dropped: they are never sent."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise BlockedUrlError("the URL cannot be parsed") from None
    if parts.scheme not in _DEFAULT_PORTS:
        raise BlockedUrlError("only http and https URLs are fetched")
    host = _check_host(parts.hostname)
    try:
        port = parts.port
    except ValueError:
        port = 0
    if port == 0:
        raise BlockedUrlError(f"{host}: the URL has no valid port")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return _Target(parts.scheme, host, port or _DEFAULT_PORTS[parts.scheme], path)


def _check_host(hostname: str | None) -> str:
    """The host as resolved and sent: an IDNA ASCII name, or a bare IPv6 literal."""
    if hostname and ":" in hostname:  # an IPv6 literal; urlsplit removed the brackets
        try:
            return str(ipaddress.IPv6Address(hostname.split("%", 1)[0]))
        except ValueError:
            raise BlockedUrlError("the URL has no valid host") from None
    try:
        name = (hostname or "").rstrip(".").encode("idna").decode("ascii")
    except UnicodeError:
        raise BlockedUrlError("the URL has no valid host") from None
    labels = name.split(".")
    if len(name) > 253 or not all(
        0 < len(label) <= 63 and set(label) <= _HOST_LABEL_CHARACTERS for label in labels
    ):
        raise BlockedUrlError("the URL has no valid host")
    return name


def _follow(target: _Target, location: str) -> _Target:
    """The target of a redirect, resolved against the current URL and checked like the first."""
    try:
        return _parse_url(urljoin(target.url, location))
    except (BlockedUrlError, ValueError) as error:
        raise BlockedUrlError(f"{target.host} redirected to a refused URL: {error}") from None


# --- Connections pinned to checked addresses, bounded by the deadline ---------------------------


class _Deadline:
    """The end of the whole request, on the client's clock."""

    def __init__(self, clock: Callable[[], float], seconds: float):
        self._clock = clock
        self._end = clock() + seconds

    def remaining(self) -> float:
        return self._end - self._clock()


class _DeadlineSocketMixin:
    """Gives each blocking call the smaller of its own timeout and the time the request has left.

    A socket timeout bounds one call, so without this a server sending one byte every few
    seconds could hold a request open for as long as it liked.
    """

    deadline: _Deadline | None = None
    _call_timeout: float | None = None

    def settimeout(self, value):
        self._call_timeout = value
        super().settimeout(value)

    def _arm(self):
        if self.deadline is None:
            return
        remaining = self.deadline.remaining()
        if remaining <= 0:
            raise TimeoutError("the request deadline has passed")
        timeout = self._call_timeout
        super().settimeout(remaining if timeout is None else min(timeout, remaining))

    def connect(self, address):
        self._arm()
        return super().connect(address)

    def recv(self, *args, **kwargs):
        self._arm()
        return super().recv(*args, **kwargs)

    def recv_into(self, *args, **kwargs):
        self._arm()
        return super().recv_into(*args, **kwargs)

    def send(self, *args, **kwargs):
        self._arm()
        return super().send(*args, **kwargs)

    def sendall(self, *args, **kwargs):
        self._arm()
        return super().sendall(*args, **kwargs)


class _DeadlineSocket(_DeadlineSocketMixin, socket.socket):
    pass


class _DeadlineSSLSocket(_DeadlineSocketMixin, ssl.SSLSocket):
    pass


def _connect(address: str, port: int, timeout: float | None, deadline: _Deadline) -> socket.socket:
    """Opens a TCP connection to an address the client checked. No name is looked up here."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = _DeadlineSocket(family, socket.SOCK_STREAM)
    try:
        sock.deadline = deadline
        sock.settimeout(timeout)
        sock.connect((address, port))
        sock._arm()  # a TLS handshake that follows gets what is left of both limits
    except BaseException:
        sock.close()
        raise
    return sock


class _PinnedConnectionMixin:
    """Connects to the pool's host, which is always an address the client checked."""

    def __init__(self, *args, deadline: _Deadline, **kwargs):
        super().__init__(*args, **kwargs)
        self._deadline = deadline

    def _new_conn(self) -> socket.socket:
        try:
            return _connect(self.host, self.port, self.timeout, self._deadline)
        except TimeoutError as error:
            raise ConnectTimeoutError(self, f"connecting to {self.host} timed out") from error
        except OSError as error:
            raise NewConnectionError(self, f"could not connect to {self.host}: {error}") from error


class _PinnedHTTPConnection(_PinnedConnectionMixin, HTTPConnection):
    pass


class _PinnedHTTPSConnection(_PinnedConnectionMixin, HTTPSConnection):
    def connect(self) -> None:
        super().connect()
        self.sock.deadline = self._deadline  # the TLS socket has replaced the TCP one


class _PinnedHTTPConnectionPool(urllib3.HTTPConnectionPool):
    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSConnectionPool(urllib3.HTTPSConnectionPool):
    ConnectionCls = _PinnedHTTPSConnection


def _check_header(name: str, value: str) -> None:
    """Refuses a header http.client would reject; the message never repeats the value."""
    if "\r" in name + value or "\n" in name + value:
        raise InvalidRequestError(f"the request header {name} contains a line break")
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        raise InvalidRequestError(f"the request header {name} is not Latin-1 text") from None


def _is_permanent(error: FetchError) -> bool:
    """True when another attempt cannot help: the name does not exist or the certificate is bad."""
    cause = error.__cause__
    if isinstance(cause, socket.gaierror):
        return cause.errno in _NAME_DOES_NOT_EXIST
    if isinstance(cause, SSLError) and cause.args:
        return isinstance(cause.args[0], ssl.CertificateError | CertificateError)
    return False


def _fetch_error(error: HTTPError, host: str, deadline: _Deadline) -> FetchError:
    """The FetchError for a urllib3 error; once the deadline has passed it is a timeout."""
    if deadline.remaining() <= 0:
        return FetchTimeoutError(f"{host}: no complete response within {TOTAL_TIMEOUT} seconds")
    if isinstance(error, NewConnectionError):
        return FetchConnectionError(f"{host}: could not connect")
    if isinstance(error, ConnectTimeoutError | ReadTimeoutError):
        return FetchTimeoutError(f"{host}: timed out")
    if isinstance(error, DecodeError):
        return FetchError(f"{host}: the response body could not be decoded")
    if isinstance(error, SSLError):
        return FetchConnectionError(f"{host}: the TLS connection or certificate check failed")
    return FetchConnectionError(f"{host}: the connection broke")


# --- The client ----------------------------------------------------------------------------------


class SafeHttpClient:
    """Fetches http and https URLs without ever reaching a private, loopback or metadata address.

    ``allow_private_networks`` turns the address check off (for tests and development only).
    ``resolver``, ``sleep`` and ``clock`` stand in for ``socket.getaddrinfo``, the retry back-off
    and the deadline clock.
    """

    def __init__(
        self,
        *,
        max_bytes: int = 10 * 1024 * 1024,
        max_redirects: int = 5,
        allow_private_networks: bool = False,
        resolver: Callable = socket.getaddrinfo,
        sleep: Callable = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._allow_private_networks = allow_private_networks
        self._resolver = resolver
        self._sleep = sleep
        self._clock = clock

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict | None = None,
    ) -> HttpResult:
        """GETs ``url``. HTTP error statuses are returned; everything else raises a FetchError."""
        deadline = _Deadline(self._clock, TOTAL_TIMEOUT)
        target = _parse_url(url)
        request_headers = HTTPHeaderDict(headers or {})
        request_headers["User-Agent"] = USER_AGENT
        request_headers["Accept-Encoding"] = "gzip, deflate"
        if etag:
            request_headers["If-None-Match"] = etag
        if last_modified:
            request_headers["If-Modified-Since"] = last_modified
        for name, value in request_headers.items():
            _check_header(name, value)
        followed = 0
        while True:
            result = self._send(target, request_headers, deadline)
            location = result.headers.get("location")
            if result.status not in _REDIRECT_STATUSES or not location:
                return result
            if followed == self._max_redirects:
                raise TooManyRedirectsError(
                    f"{target.host}: more than {self._max_redirects} redirects"
                )
            followed += 1
            next_target = _follow(target, location)
            if next_target.origin != target.origin:
                for name in _CREDENTIAL_HEADERS:
                    request_headers.discard(name)
            target = next_target

    def _send(self, target: _Target, headers: HTTPHeaderDict, deadline: _Deadline) -> HttpResult:
        """One hop: up to three attempts while the connection fails or times out."""
        for delay in (*RETRY_DELAYS, None):
            if deadline.remaining() <= 0:
                raise FetchTimeoutError(
                    f"{target.host}: the request took more than {TOTAL_TIMEOUT} seconds"
                )
            try:
                return self._attempt(target, headers, deadline)
            except (FetchConnectionError, FetchTimeoutError) as error:
                can_retry = delay is not None and deadline.remaining() > delay
                if not can_retry or _is_permanent(error):
                    raise
                self._sleep(delay)

    def _attempt(self, target: _Target, headers: HTTPHeaderDict, deadline: _Deadline) -> HttpResult:
        """Resolves and checks the host, then asks the first checked address that connects."""
        addresses = self._resolve(target)
        try:
            for address in addresses[:-1]:
                try:
                    return self._exchange(target, address, headers, deadline)
                except ConnectTimeoutError:  # also NewConnectionError: try the next address
                    continue
            return self._exchange(target, addresses[-1], headers, deadline)
        except HTTPError as error:
            raise _fetch_error(error, target.host, deadline) from error

    def _resolve(self, target: _Target) -> list[str]:
        """Looks the host up once; returns its addresses, refusing any that is not public."""
        try:
            answers = self._resolver(target.host, target.port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise FetchConnectionError(f"{target.host}: the name could not be resolved") from error
        addresses = []
        for answer in answers:
            address = _parse_address(answer[4][0])
            if address is None:
                raise BlockedAddressError(f"{target.host} resolves to something not an IP address")
            if not (self._allow_private_networks or _is_public(address)):
                logger.warning("Refused %s: it resolves to non-public %s", target.host, address)
                raise BlockedAddressError(f"{target.host} resolves to a non-public address")
            if str(address) not in addresses:
                addresses.append(str(address))
        if not addresses:
            raise FetchConnectionError(f"{target.host}: the name has no addresses")
        return addresses

    def _exchange(
        self, target: _Target, address: str, headers: HTTPHeaderDict, deadline: _Deadline
    ) -> HttpResult:
        """Sends the request to one checked address and reads the response."""
        hop_headers = headers.copy()
        hop_headers["Host"] = target.authority
        with self._pool(target, address, deadline) as pool:
            response = pool.urlopen(
                "GET",
                target.path,
                headers=hop_headers,
                retries=False,
                redirect=False,
                assert_same_host=False,
                preload_content=False,
                decode_content=True,
            )
            try:
                result_headers = {name.lower(): response.headers[name] for name in response.headers}
                if response.status in _REDIRECT_STATUSES and result_headers.get("location"):
                    body = b""  # not read: the client follows the redirect instead
                else:
                    body = self._read_body(response, target.host)
                return HttpResult(response.status, result_headers, body, target.url)
            finally:
                response.close()

    def _pool(self, target: _Target, address: str, deadline: _Deadline):
        """A pool for one request whose connections only reach ``address``, already checked."""
        options = {
            "timeout": urllib3.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT),
            "retries": False,
            "deadline": deadline,
        }
        if target.scheme == "http":
            return _PinnedHTTPConnectionPool(address, target.port, **options)
        context = create_urllib3_context()
        context.sslsocket_class = _DeadlineSSLSocket
        return _PinnedHTTPSConnectionPool(
            address,
            target.port,
            server_hostname=target.host,
            assert_hostname=target.host,
            cert_reqs="CERT_REQUIRED",
            ca_certs=certifi.where(),
            ssl_context=context,
            **options,
        )

    def _read_body(self, response, host: str) -> bytes:
        """Reads the decoded body, refusing it as soon as it passes ``max_bytes``."""
        declared = response.length_remaining
        if declared is not None and declared > self._max_bytes:
            raise ResponseTooLargeError(
                f"{host}: the response is larger than {self._max_bytes} bytes"
            )
        chunks, size = [], 0
        for chunk in response.stream(READ_SIZE, decode_content=True):
            size += len(chunk)
            if size > self._max_bytes:
                raise ResponseTooLargeError(
                    f"{host}: the response is larger than {self._max_bytes} bytes"
                )
            chunks.append(chunk)
        return b"".join(chunks)

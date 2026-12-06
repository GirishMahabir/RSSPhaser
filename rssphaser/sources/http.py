"""The one way RSSPhaser fetches remote content: an HTTP client that refuses private addresses.

Members type the addresses the server fetches, so this module is the Server-Side Request
Forgery boundary. For every hop of a request the client accepts only http and https, looks the
host up once per attempt and refuses it unless every address is public (see ``addresses``),
connects to a checked address with TLS bound to the host name (see ``connections``), and checks
each redirect like the first URL. Bodies are capped after decoding, one deadline covers the whole
request, and proxy settings from the environment are ignored (urllib3 pools never read them).
"""

import logging
import socket
import ssl
import string
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from urllib3 import HTTPHeaderDict
from urllib3.exceptions import (
    ConnectTimeoutError,
    DecodeError,
    HTTPError,
    NewConnectionError,
    ReadTimeoutError,
    SSLError,
)
from urllib3.util.ssl_match_hostname import CertificateError

from rssphaser.sources.addresses import is_public_address, parse_address
from rssphaser.sources.connections import Deadline, open_pool

logger = logging.getLogger(__name__)

USER_AGENT = "RSSPhaser/2.0 (+https://github.com/GirishMahabir/RSSPhaser)"
TOTAL_TIMEOUT = 60
RETRY_DELAYS = (1, 2)  # seconds of back-off before the second and the third attempt
READ_SIZE = 65536

_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CREDENTIAL_HEADERS = ("Authorization", "Cookie", "Proxy-Authorization")
_HOST_LABEL_CHARACTERS = frozenset(string.ascii_lowercase + string.digits + "-_")
# getaddrinfo answers meaning the name does not exist, which another attempt cannot change.
_NAME_DOES_NOT_EXIST = {socket.EAI_NONAME}
if hasattr(socket, "EAI_NODATA"):  # glibc's answer for a name without addresses
    _NAME_DOES_NOT_EXIST.add(socket.EAI_NODATA)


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
        host = self.host
        if ":" in host:
            host = f"[{host}]"
        if self.port == _DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"

    @property
    def url(self) -> str:
        """The URL without credentials or fragment, which are never sent."""
        return f"{self.scheme}://{self.authority}{self.path}"

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port


def _parse_url(url: str) -> _Target:
    """Checks a URL and returns what the client sends for it."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise BlockedUrlError("the URL cannot be parsed") from None
    if parts.scheme not in _DEFAULT_PORTS:
        raise BlockedUrlError("only http and https URLs are fetched")
    host = _checked_host(parts.hostname)
    port = _checked_port(parts, host)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return _Target(parts.scheme, host, port, path)


def _checked_host(hostname: str | None) -> str:
    """The host as looked up and sent: an IDNA ASCII name, or a bare IPv6 literal."""
    if hostname and ":" in hostname:  # urlsplit has removed the brackets of an IPv6 literal
        address = parse_address(hostname)
        if address is None or address.version != 6:
            raise BlockedUrlError("the URL has no valid host")
        return str(address)
    try:
        name = (hostname or "").rstrip(".").encode("idna").decode("ascii")
    except UnicodeError:
        raise BlockedUrlError("the URL has no valid host") from None
    if len(name) > 253 or not all(_is_valid_label(label) for label in name.split(".")):
        raise BlockedUrlError("the URL has no valid host")
    return name


def _is_valid_label(label: str) -> bool:
    return 0 < len(label) <= 63 and set(label) <= _HOST_LABEL_CHARACTERS


def _checked_port(parts, host: str) -> int:
    """The URL's port, or the scheme's default when it names none."""
    try:
        port = parts.port
    except ValueError:  # not a number, or above 65535
        port = 0
    if port is None:
        return _DEFAULT_PORTS[parts.scheme]
    if port == 0:
        raise BlockedUrlError(f"{host}: the URL has no valid port")
    return port


def _redirect_location(status: int, headers: dict[str, str]) -> str | None:
    """Where a redirect points, or None when the response is not one to follow."""
    if status not in _REDIRECT_STATUSES:
        return None
    return headers.get("location") or None


def _redirect_target(target: _Target, location: str) -> _Target:
    """The redirect's URL, resolved against the current one and checked like the first."""
    try:
        return _parse_url(urljoin(target.url, location))
    except (BlockedUrlError, ValueError) as error:
        raise BlockedUrlError(f"{target.host} redirected to a refused URL: {error}") from None


# --- Request headers and errors -----------------------------------------------------------------


def _request_headers(
    etag: str | None, last_modified: str | None, extra: dict | None
) -> HTTPHeaderDict:
    """The headers every hop sends except Host, checked before anything is sent."""
    headers = HTTPHeaderDict(extra or {})
    headers["User-Agent"] = USER_AGENT
    headers["Accept-Encoding"] = "gzip, deflate"
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    for name, value in headers.items():
        _check_header(name, value)
    return headers


def _check_header(name: str, value: str) -> None:
    """Refuses a header http.client cannot send; the message never repeats the value."""
    if "\r" in name + value or "\n" in name + value:
        raise InvalidRequestError(f"the request header {name} contains a line break")
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        raise InvalidRequestError(f"the request header {name} is not Latin-1 text") from None


def _fetch_error(error: HTTPError, host: str, deadline: Deadline) -> FetchError:
    """The FetchError for a urllib3 error; once the deadline has passed it is a timeout."""
    if deadline.has_passed():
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


def _is_permanent(error: FetchError) -> bool:
    """True when another attempt cannot help: the name does not exist or the certificate is bad."""
    cause = error.__cause__
    if isinstance(cause, socket.gaierror):
        return cause.errno in _NAME_DOES_NOT_EXIST
    if isinstance(cause, SSLError) and cause.args:
        return isinstance(cause.args[0], ssl.CertificateError | CertificateError)
    return False


# --- The client ---------------------------------------------------------------------------------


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
        deadline = Deadline(self._clock, TOTAL_TIMEOUT)
        target = _parse_url(url)
        request_headers = _request_headers(etag, last_modified, headers)
        redirects = 0
        while True:
            result = self._send(target, request_headers, deadline)
            location = _redirect_location(result.status, result.headers)
            if location is None:
                return result
            if redirects == self._max_redirects:
                raise TooManyRedirectsError(f"{target.host}: more than {redirects} redirects")
            redirects += 1
            next_target = _redirect_target(target, location)
            if next_target.origin != target.origin:
                for name in _CREDENTIAL_HEADERS:
                    request_headers.discard(name)
            target = next_target

    def _send(self, target: _Target, headers: HTTPHeaderDict, deadline: Deadline) -> HttpResult:
        """One hop: up to three attempts while the connection fails or times out."""
        for delay in (*RETRY_DELAYS, None):
            if deadline.has_passed():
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

    def _attempt(self, target: _Target, headers: HTTPHeaderDict, deadline: Deadline) -> HttpResult:
        """Looks the host up, checks it, and asks the first checked address that connects."""
        addresses = self._resolve(target)
        try:
            for address in addresses:
                try:
                    return self._exchange(target, address, headers, deadline)
                except ConnectTimeoutError:  # also refused or unreachable: try the next address
                    if address == addresses[-1]:
                        raise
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
            address = parse_address(answer[4][0])
            if address is None:
                raise BlockedAddressError(f"{target.host} resolves to something not an IP address")
            if not self._allow_private_networks and not is_public_address(address):
                logger.warning("Refused %s: it resolves to non-public %s", target.host, address)
                raise BlockedAddressError(f"{target.host} resolves to a non-public address")
            if str(address) not in addresses:
                addresses.append(str(address))
        if not addresses:
            raise FetchConnectionError(f"{target.host}: the name has no addresses")
        return addresses

    def _exchange(
        self, target: _Target, address: str, headers: HTTPHeaderDict, deadline: Deadline
    ) -> HttpResult:
        """Sends the request to one checked address and reads the response."""
        hop_headers = headers.copy()
        hop_headers["Host"] = target.authority
        with open_pool(target.scheme, target.host, address, target.port, deadline) as pool:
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
                response_headers = {
                    name.lower(): response.headers[name] for name in response.headers
                }
                body = b""  # a redirect's body is not read: the client follows it instead
                if _redirect_location(response.status, response_headers) is None:
                    body = self._read_body(response, target.host)
                return HttpResult(response.status, response_headers, body, target.url)
            finally:
                response.close()

    def _read_body(self, response, host: str) -> bytes:
        """Reads the decoded body, refusing it as soon as it passes ``max_bytes``."""
        too_large = ResponseTooLargeError(
            f"{host}: the body is larger than {self._max_bytes} bytes"
        )
        declared = response.length_remaining
        if declared is not None and declared > self._max_bytes:
            raise too_large
        chunks = []
        size = 0
        for chunk in response.stream(READ_SIZE, decode_content=True):
            size += len(chunk)
            if size > self._max_bytes:
                raise too_large
            chunks.append(chunk)
        return b"".join(chunks)

"""The one way RSSPhaser fetches remote content: an HTTP client that refuses private addresses.

Members type the addresses the server fetches, so this module is the Server-Side Request
Forgery boundary. For every hop of a request the client accepts only http and https URLs (see
``url_safety``), looks the host up once per attempt and refuses it unless every address is public
(see ``addresses``), connects to a checked address with TLS bound to the host name (see
``connections``), and checks each redirect like the first URL. Bodies are capped after decoding,
and proxy settings from the environment are ignored (urllib3 pools never read them).
"""

import logging
import socket
import string
import time
from collections.abc import Callable
from dataclasses import dataclass

from urllib3 import HTTPHeaderDict
from urllib3.exceptions import ConnectTimeoutError, HTTPError

from rssphaser.sources.addresses import is_public_address, parse_address
from rssphaser.sources.connections import TOTAL_TIMEOUT, Deadline, open_pool
from rssphaser.sources.errors import (
    BlockedAddressError,
    BlockedUrlError,
    FetchConnectionError,
    FetchError,
    FetchTimeoutError,
    InvalidRequestError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    fetch_error,
    is_permanent,
)
from rssphaser.sources.url_safety import Target, parse_url, redirect_target

__all__ = [
    "BlockedAddressError",
    "BlockedUrlError",
    "FetchConnectionError",
    "FetchError",
    "FetchTimeoutError",
    "HttpResult",
    "InvalidRequestError",
    "ResponseTooLargeError",
    "SafeHttpClient",
    "TooManyRedirectsError",
]

logger = logging.getLogger(__name__)

USER_AGENT = "RSSPhaser/2.0 (+https://github.com/GirishMahabir/RSSPhaser)"
RETRY_DELAYS = (1, 2)  # seconds of back-off before the second and the third attempt
READ_SIZE = 65536

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CREDENTIAL_HEADERS = ("Authorization", "Cookie", "Proxy-Authorization", "apiKey")
_TOKEN_CHARACTERS = frozenset(string.ascii_letters + string.digits + "!#$%&'*+-.^_`|~")


@dataclass(frozen=True)
class HttpResult:
    """A response. Header names are lower-cased; ``final_url`` is the URL of the last hop."""

    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str


class SafeHttpClient:
    """Fetches http and https URLs without ever reaching a private, loopback or metadata address.

    One deadline covers every hop, attempt, read and back-off: ``total_timeout`` seconds, 60
    unless given. Name lookups are outside it (getaddrinfo cannot be interrupted), so the worst
    case is the deadline plus one resolver timeout. ``allow_private_networks`` turns the address
    check off (for tests and development only). ``resolver``, ``sleep`` and ``clock`` stand in
    for ``socket.getaddrinfo``, the retry back-off and the deadline clock.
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
        total_timeout: float = TOTAL_TIMEOUT,
    ):
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._allow_private_networks = allow_private_networks
        self._resolver = resolver
        self._sleep = sleep
        self._clock = clock
        self._total_timeout = total_timeout

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict | None = None,
    ) -> HttpResult:
        """GETs ``url``. HTTP error statuses are returned; everything else raises a FetchError."""
        deadline = Deadline(self._clock, self._total_timeout)
        target = parse_url(url)
        request_headers = _request_headers(etag, last_modified, headers)
        redirects = 0
        while True:
            result, location = self._send(target, request_headers, deadline)
            if location is None:
                return result
            if redirects == self._max_redirects:
                raise TooManyRedirectsError(f"{target.host}: more than {redirects} redirects")
            redirects += 1
            target = _follow_redirect(target, location, request_headers)

    def _send(self, target: Target, headers: HTTPHeaderDict, deadline: Deadline):
        """One hop, tried again after a transient failure; returns the result and redirect."""
        for attempt in range(len(RETRY_DELAYS) + 1):
            if deadline.has_passed():
                raise FetchTimeoutError(
                    f"{target.host}: the request took more than {self._total_timeout} seconds"
                )
            try:
                return self._attempt(target, headers, deadline)
            except (FetchConnectionError, FetchTimeoutError) as error:
                is_last_attempt = attempt == len(RETRY_DELAYS)
                if is_last_attempt or is_permanent(error):
                    raise
                delay = RETRY_DELAYS[attempt]
                if deadline.remaining() <= delay:  # the back-off alone would use up the deadline
                    raise
                self._sleep(delay)

    def _attempt(self, target: Target, headers: HTTPHeaderDict, deadline: Deadline):
        """Looks the host up, checks it, and asks the first checked address that connects."""
        last_error = None
        for address in self._resolve(target):
            try:
                return self._exchange(target, address, headers, deadline)
            except ConnectTimeoutError as error:
                # NewConnectionError subclasses ConnectTimeoutError, so refused and unreachable
                # addresses land here too: the next checked address may answer.
                last_error = error
            except HTTPError as error:
                raise fetch_error(error, target.host, deadline) from error
        raise fetch_error(last_error, target.host, deadline) from last_error

    def _resolve(self, target: Target) -> list[str]:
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

    def _exchange(self, target: Target, address: str, headers: HTTPHeaderDict, deadline: Deadline):
        """Sends the request to one checked address; returns the result and where it redirects."""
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
                response_headers = _lowercase_headers(response)
                location = _redirect_location(response.status, response_headers)
                body = b""  # a redirect's body is not read: the client follows it instead
                if location is None:
                    body = self._read_body(response, target.host)
                return HttpResult(response.status, response_headers, body, target.url), location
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


def _request_headers(etag: str | None, last_modified: str | None, extra: dict | None):
    """The headers every hop sends except Host, all checked before anything is sent."""
    pairs = list((extra or {}).items())
    pairs.append(("User-Agent", USER_AGENT))
    pairs.append(("Accept-Encoding", "gzip, deflate"))
    if etag:
        pairs.append(("If-None-Match", etag))
    if last_modified:
        pairs.append(("If-Modified-Since", last_modified))
    headers = HTTPHeaderDict()
    for name, value in pairs:  # later pairs replace earlier ones, so the client's own win
        _check_header(name, value)
        headers[name] = value
    return headers


def _check_header(name: object, value: object) -> None:
    """Refuses a header http.client cannot send; messages never repeat a bad name or a value."""
    is_token = isinstance(name, str) and name != "" and set(name) <= _TOKEN_CHARACTERS
    if not is_token:
        raise InvalidRequestError("a request header name is not a valid HTTP token")
    if not isinstance(value, str):
        raise InvalidRequestError(f"the request header {name} is not text")
    if "\r" in value or "\n" in value:
        raise InvalidRequestError(f"the request header {name} contains a line break")
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        raise InvalidRequestError(f"the request header {name} is not Latin-1 text") from None


def _lowercase_headers(response) -> dict[str, str]:
    """The response headers with lower-cased names; repeated headers are joined with commas."""
    return {name.lower(): response.headers[name] for name in response.headers}


def _redirect_location(status: int, headers: dict[str, str]) -> str | None:
    """Where a redirect points, or None when the response is not one to follow."""
    if status not in _REDIRECT_STATUSES:
        return None
    return headers.get("location") or None


def _follow_redirect(target: Target, location: str, headers: HTTPHeaderDict) -> Target:
    """The next hop; credentials stay behind when the redirect leaves the origin."""
    next_target = redirect_target(target, location)
    if next_target.origin != target.origin:
        for name in _CREDENTIAL_HEADERS:
            headers.discard(name)
    return next_target

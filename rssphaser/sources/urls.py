"""The URLs the safe HTTP client accepts, and what it sends for each hop of a request."""

import string
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from rssphaser.sources.addresses import parse_address
from rssphaser.sources.errors import BlockedUrlError

DEFAULT_PORTS = {"http": 80, "https": 443}
_HOST_LABEL_CHARACTERS = frozenset(string.ascii_lowercase + string.digits + "-_")


@dataclass(frozen=True)
class Target:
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
        if self.port == DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"

    @property
    def url(self) -> str:
        """The URL without credentials or fragment, which are never sent."""
        return f"{self.scheme}://{self.authority}{self.path}"

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port


def parse_url(url: str) -> Target:
    """Checks a URL and returns what the client sends for it."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise BlockedUrlError("the URL cannot be parsed") from None
    if parts.scheme not in DEFAULT_PORTS:
        raise BlockedUrlError("only http and https URLs are fetched")
    host = _checked_host(parts.hostname)
    port = _checked_port(parts, host)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return Target(parts.scheme, host, port, path)


def redirect_target(target: Target, location: str) -> Target:
    """A redirect's URL, resolved against the current one and checked like the first."""
    try:
        return parse_url(urljoin(target.url, location))
    except (BlockedUrlError, ValueError) as error:
        raise BlockedUrlError(f"{target.host} redirected to a refused URL: {error}") from None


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
        return DEFAULT_PORTS[parts.scheme]
    if port == 0:
        raise BlockedUrlError(f"{host}: the URL has no valid port")
    return port

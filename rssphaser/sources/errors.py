"""The errors the safe HTTP client raises, and how urllib3 and resolver failures map to them."""

import socket
import ssl

from urllib3.exceptions import (
    ConnectTimeoutError,
    DecodeError,
    HTTPError,
    NewConnectionError,
    ReadTimeoutError,
    SSLError,
)
from urllib3.util.ssl_match_hostname import CertificateError

from rssphaser.sources.connections import Deadline

# getaddrinfo answers meaning the name does not exist, which another attempt cannot change.
_NAME_DOES_NOT_EXIST = {socket.EAI_NONAME}
if hasattr(socket, "EAI_NODATA"):  # glibc's answer for a name without addresses
    _NAME_DOES_NOT_EXIST.add(socket.EAI_NODATA)


class FetchError(Exception):
    """Any failure to fetch. Messages name the host and the reason, never a body or a password."""

    # How long the poller should wait before trying again, when the server said so.
    retry_after_seconds: int | None = None


class BlockedUrlError(FetchError):
    """The URL is not an http or https URL with a valid host and port."""


class InvalidRequestError(FetchError):
    """A request header cannot be sent: a bad name, or a value that is not one line of Latin-1."""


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


def fetch_error(error: HTTPError, host: str, deadline: Deadline) -> FetchError:
    """The FetchError for a urllib3 error; once the deadline has passed it is a timeout."""
    if deadline.has_passed():
        return FetchTimeoutError(f"{host}: no complete response within {deadline.seconds} seconds")
    if isinstance(error, NewConnectionError):
        return FetchConnectionError(f"{host}: could not connect")
    if isinstance(error, ConnectTimeoutError | ReadTimeoutError):
        return FetchTimeoutError(f"{host}: timed out")
    if isinstance(error, DecodeError):
        return FetchError(f"{host}: the response body could not be decoded")
    if isinstance(error, SSLError):
        return FetchConnectionError(f"{host}: the TLS connection or certificate check failed")
    return FetchConnectionError(f"{host}: the connection broke")


def is_permanent(error: FetchError) -> bool:
    """True when another attempt cannot help: the name does not exist or the certificate is bad."""
    cause = error.__cause__
    if isinstance(cause, socket.gaierror):
        return cause.errno in _NAME_DOES_NOT_EXIST
    if isinstance(cause, SSLError) and cause.args:
        return isinstance(cause.args[0], ssl.CertificateError | CertificateError)
    return False

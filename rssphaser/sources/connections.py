"""urllib3 connections that reach only an address the client checked, within a deadline."""

import socket
import ssl
from collections.abc import Callable

import certifi
import urllib3
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError
from urllib3.util.ssl_ import create_urllib3_context

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
TOTAL_TIMEOUT = 60  # the whole request: every hop, attempt, read and back-off


class Deadline:
    """The end of a whole request, on the client's clock."""

    def __init__(self, clock: Callable[[], float], seconds: float):
        self._clock = clock
        self.seconds = seconds
        self._end = clock() + seconds

    def remaining(self) -> float:
        return self._end - self._clock()

    def has_passed(self) -> bool:
        return self.remaining() <= 0


class _DeadlineMixin:
    """Gives each read and write the smaller of its own timeout and the time the request has left.

    A socket timeout bounds a single receive, while one read of a header line or of a 64 KiB
    block loops over many receives. A server sending a byte every 19 seconds would hold a
    request for days if the deadline were only checked between reads.
    """

    deadline: Deadline | None = None
    _call_timeout: float | None = None

    def settimeout(self, value):
        self._call_timeout = value
        super().settimeout(value)

    def limit_to_deadline(self):
        if self.deadline is None:
            return
        remaining = self.deadline.remaining()
        if remaining <= 0:
            raise TimeoutError("the request deadline has passed")
        if self._call_timeout is not None:
            remaining = min(self._call_timeout, remaining)
        super().settimeout(remaining)

    def recv_into(self, *args, **kwargs):
        self.limit_to_deadline()
        return super().recv_into(*args, **kwargs)

    def sendall(self, *args, **kwargs):
        self.limit_to_deadline()
        return super().sendall(*args, **kwargs)


class _DeadlineSocket(_DeadlineMixin, socket.socket):
    pass


class _DeadlineSSLSocket(_DeadlineMixin, ssl.SSLSocket):
    pass


def open_socket(address: str, port: int, timeout: float | None, deadline: Deadline):
    """Opens a TCP connection to a checked numeric address; no name is looked up here."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = _DeadlineSocket(family, socket.SOCK_STREAM)
    try:
        sock.deadline = deadline
        sock.settimeout(timeout)
        sock.limit_to_deadline()
        sock.connect((address, port))
        sock.limit_to_deadline()  # bounds the TLS handshake that may follow
    except BaseException:
        sock.close()
        raise
    return sock


class _PinnedConnectionMixin:
    """Connects to the pool's host, which is always an address the client checked."""

    def __init__(self, *args, deadline: Deadline, **kwargs):
        super().__init__(*args, **kwargs)
        self._deadline = deadline

    def _new_conn(self):
        try:
            return open_socket(self.host, self.port, self.timeout, self._deadline)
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


def open_pool(scheme: str, host: str, address: str, port: int, deadline: Deadline):
    """A pool for one request to ``address``; TLS checks the certificate against ``host``."""
    timeout = urllib3.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT)
    if scheme == "http":
        return _PinnedHTTPConnectionPool(
            address, port, timeout=timeout, retries=False, deadline=deadline
        )
    tls_context = create_urllib3_context()
    tls_context.sslsocket_class = _DeadlineSSLSocket
    return _PinnedHTTPSConnectionPool(
        address,
        port,
        timeout=timeout,
        retries=False,
        deadline=deadline,
        server_hostname=host,
        assert_hostname=host,
        cert_reqs="CERT_REQUIRED",
        ca_certs=certifi.where(),
        ssl_context=tls_context,
    )

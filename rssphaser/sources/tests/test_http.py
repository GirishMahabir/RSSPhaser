"""The safe HTTP client: the only way RSSPhaser fetches the addresses members type.

Functional cases talk to a stdlib server on 127.0.0.1 with ``allow_private_networks=True``.
Address checks use fake resolvers; when a case needs a public address to reach that server, the
``dial`` fixture sends the client's TCP connection (``connections.open_socket``) there instead.
Nothing here uses the outside network. The address policy itself is tested in test_addresses.
"""

import gzip
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import certifi
import pytest

from rssphaser.sources import connections
from rssphaser.sources.http import (
    BlockedAddressError,
    BlockedUrlError,
    FetchConnectionError,
    FetchTimeoutError,
    InvalidRequestError,
    ResponseTooLargeError,
    SafeHttpClient,
    TooManyRedirectsError,
)

MIB = 1024 * 1024
USER_AGENT = "RSSPhaser/2.0 (+https://github.com/GirishMahabir/RSSPhaser)"
PUBLIC = "93.184.216.34"


class QuietServer(ThreadingHTTPServer):
    """Stays quiet when a client hangs up mid-response, as these tests make it do on purpose."""

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class LocalServer:
    """An HTTP(S) server on 127.0.0.1 that answers from a route table and records requests."""

    def __init__(self, ssl_context=None):
        self.routes = {}
        self.requests = []
        self.server_names = []  # the TLS server names (SNI) clients asked for
        self.release = threading.Event()  # set at teardown so that stalled handlers end
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                outer.requests.append(SimpleNamespace(path=self.path, headers=self.headers))
                outer.routes.get(self.path, reply(404))(self)

            def log_message(self, format, *args):
                pass

        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        if ssl_context is not None:
            ssl_context.sni_callback = lambda sock, name, context: outer.server_names.append(name)
            self.httpd.socket = ssl_context.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()

    def url(self, path="/", host="127.0.0.1", scheme="http"):
        return f"{scheme}://{host}:{self.port}{path}"

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def reply(status, body=b"", headers=()):
    def handle(handler):
        handler.send_response(status)
        for name, value in headers:
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return handle


def redirect(location, status=302):
    return reply(status, headers=[("Location", location)])


def stream(total, *, pause_after, release, progress):
    """Sends ``total`` bytes without a Content-Length, stalling after ``pause_after`` bytes."""

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.close_connection = True
        block = b"x" * 65536
        try:
            while progress.sent < total:
                if progress.sent == pause_after:
                    release.wait(30)
                handler.wfile.write(block)
                progress.sent += len(block)
        except OSError:
            pass

    return handle


def unframed(body):
    """Sends ``body`` without a Content-Length: the end of the connection ends it."""

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.close_connection = True
        handler.wfile.write(body)

    return handle


def declare_length(length, release):
    """Declares a body of ``length`` bytes, then sends nothing until released."""

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(length))
        handler.end_headers()
        release.wait(30)

    return handle


def drip(release):
    """Sends the headers, then one body byte every 5 ms: every read returns, the body never ends."""

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(MIB))
        handler.end_headers()
        try:
            for _ in range(2000):  # at most 10 seconds, so that a broken client cannot hang the run
                if release.wait(0.005):
                    break
                handler.wfile.write(b"x")
        except OSError:
            pass

    return handle


class FakeResolver:
    """Answers lookups from a table (an IP literal answers itself) and records each lookup."""

    def __init__(self, table=None):
        self.table = table or {}
        self.calls = []

    def __call__(self, host, port, *args, **kwargs):
        self.calls.append(host)
        addresses = self.table.get(host, [host])
        return [getaddrinfo_answer(address, port) for address in addresses]


def getaddrinfo_answer(address, port):
    """One entry of a getaddrinfo answer: (family, type, protocol, canonical name, sockaddr)."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))


def no_sleep(seconds):
    pass


def local_client(**options):
    """A client for the local test server: private networks allowed, back-off not slept."""
    options.setdefault("allow_private_networks", True)
    options.setdefault("sleep", no_sleep)
    return SafeHttpClient(**options)


@pytest.fixture
def server():
    server = LocalServer()
    yield server
    server.close()


@pytest.fixture
def dial(monkeypatch):
    """Records the client's TCP connections; with ``dial.to`` set they reach that local port."""
    real_open_socket = connections.open_socket
    spy = SimpleNamespace(calls=[], to=None, refuse=set())

    def open_socket(address, port, timeout, deadline):
        spy.calls.append((address, port))
        if address in spy.refuse:
            raise ConnectionRefusedError("refused by the test")
        assert spy.to is not None, f"the client tried to connect to {address}"
        return real_open_socket("127.0.0.1", spy.to, timeout, deadline)

    monkeypatch.setattr(connections, "open_socket", open_socket)
    return spy


@pytest.fixture
def closed_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# --- URLs and addresses -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url", ["ftp://example.org/feed", "file:///etc/passwd", "javascript:alert(1)"]
)
def test_rejects_non_http_schemes(url):
    resolver = FakeResolver()
    with pytest.raises(BlockedUrlError):
        SafeHttpClient(resolver=resolver).get(url)
    assert resolver.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "example.org/feed",
        "http:///feed",
        "http://exa mple.org/feed",
        "http://" + "a" * 64 + ".example/feed",
        "http://example.org:0/feed",
        "http://example.org:99999/feed",
        "http://[v1.fe80::a+en1]/feed",
    ],
)
def test_rejects_urls_without_a_valid_host_or_port(url):
    resolver = FakeResolver()
    with pytest.raises(BlockedUrlError):
        SafeHttpClient(resolver=resolver).get(url)
    assert resolver.calls == []


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104 (an address the client must refuse, not one it binds)
        "::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::a00:1",
    ],
)
def test_blocks_private_addresses(address, dial):
    sleeps = []
    client = SafeHttpClient(resolver=FakeResolver({"feed.example": [address]}), sleep=sleeps.append)
    with pytest.raises(BlockedAddressError) as caught:
        client.get("http://feed.example/feed")
    assert "feed.example" in str(caught.value)
    assert dial.calls == []
    assert sleeps == []


def test_blocks_when_any_address_is_private(dial):
    client = SafeHttpClient(resolver=FakeResolver({"feed.example": [PUBLIC, "10.0.0.1"]}))
    with pytest.raises(BlockedAddressError):
        client.get("http://feed.example/feed")
    assert dial.calls == []


@pytest.mark.parametrize("answer", ["not-an-address", ""])  # "" would mean every local address
def test_blocks_answers_that_are_not_addresses(answer, dial):
    client = SafeHttpClient(resolver=FakeResolver({"feed.example": [answer]}))
    with pytest.raises(BlockedAddressError):
        client.get("http://feed.example/feed")
    assert dial.calls == []


@pytest.mark.parametrize(
    "address",
    [PUBLIC, "2606:4700::1111"],
)
def test_connects_to_the_checked_address_and_sends_the_host_name(address, server, dial):
    server.routes["/feed"] = reply(200, b"<rss/>")
    dial.to = server.port
    resolver = FakeResolver({"feed.example": [address]})
    result = SafeHttpClient(resolver=resolver).get("http://feed.example/feed")
    assert (result.status, result.body) == (200, b"<rss/>")
    assert resolver.calls == ["feed.example"]  # one lookup: the connection uses the checked address
    assert dial.calls == [(address, 80)]
    assert server.requests[0].headers["Host"] == "feed.example"


def test_tries_the_next_address_when_one_refuses(server, dial):
    server.routes["/feed"] = reply(200, b"ok")
    dial.to = server.port
    dial.refuse = {"2606:4700::1111"}
    sleeps = []
    resolver = FakeResolver({"feed.example": ["2606:4700::1111", PUBLIC]})
    result = SafeHttpClient(resolver=resolver, sleep=sleeps.append).get("http://feed.example/feed")
    assert result.body == b"ok"
    assert dial.calls == [("2606:4700::1111", 80), (PUBLIC, 80)]
    assert sleeps == []


# --- Requests and responses ---------------------------------------------------------------------


def test_returns_body_and_sends_headers(server):
    server.routes["/feed?page=2"] = reply(
        200,
        b"<rss>items</rss>",
        [("Content-Type", "application/rss+xml"), ("ETag", '"v2"'), ("X-RateLimit-Remaining", "7")],
    )
    url = server.url("/feed?page=2")
    result = local_client().get(
        url,
        etag='"v1"',
        last_modified="Sat, 05 Dec 2026 10:00:00 GMT",
        headers={"Accept": "application/rss+xml"},
    )
    assert (result.status, result.body, result.final_url) == (200, b"<rss>items</rss>", url)
    assert result.headers["content-type"] == "application/rss+xml"
    assert result.headers["etag"] == '"v2"'
    assert result.headers["x-ratelimit-remaining"] == "7"
    assert all(name == name.lower() for name in result.headers)
    sent = server.requests[0].headers
    assert sent["User-Agent"] == USER_AGENT
    assert sent["If-None-Match"] == '"v1"'
    assert sent["If-Modified-Since"] == "Sat, 05 Dec 2026 10:00:00 GMT"
    assert sent["Accept"] == "application/rss+xml"
    assert sent["Accept-Encoding"] == "gzip, deflate"
    assert sent["Host"] == f"127.0.0.1:{server.port}"


def test_returns_304_without_body(server):
    server.routes["/feed"] = reply(304, headers=[("ETag", '"v1"')])
    result = local_client().get(server.url("/feed"), etag='"v1"')
    assert (result.status, result.body, result.headers["etag"]) == (304, b"", '"v1"')


def test_returns_http_error_statuses(server):
    server.routes["/feed"] = reply(503, b"busy", [("Retry-After", "120")])
    result = local_client().get(server.url("/feed"))
    assert (result.status, result.body, result.headers["retry-after"]) == (503, b"busy", "120")


def test_leaves_credentials_in_the_url_out(server):
    server.routes["/feed"] = reply(200)
    result = local_client().get(f"http://reader:hunter2@127.0.0.1:{server.port}/feed")
    assert result.final_url == server.url("/feed")
    assert "Authorization" not in server.requests[0].headers


def test_response_too_large_stops_reading(server):
    progress = SimpleNamespace(sent=0)
    server.routes["/big"] = stream(
        11 * MIB, pause_after=10 * MIB + MIB // 2, release=server.release, progress=progress
    )
    with pytest.raises(ResponseTooLargeError):
        local_client().get(server.url("/big"))
    assert progress.sent < 11 * MIB  # the client gave up while the rest was still unsent


def test_refuses_a_declared_length_over_the_limit(server):
    server.routes["/big"] = declare_length(11 * MIB, server.release)
    with pytest.raises(ResponseTooLargeError):
        local_client().get(server.url("/big"))


@pytest.mark.parametrize(
    "respond", [lambda body: reply(200, body), unframed], ids=["declared", "unframed"]
)
def test_max_bytes_is_the_largest_body_accepted(server, respond):
    server.routes["/fits"] = respond(b"x" * 10)
    server.routes["/over"] = respond(b"x" * 11)
    client = local_client(max_bytes=10)
    assert client.get(server.url("/fits")).body == b"x" * 10
    with pytest.raises(ResponseTooLargeError):
        client.get(server.url("/over"))


def test_body_limit_counts_decoded_bytes(server):
    bomb = gzip.compress(b"\0" * 11 * MIB)
    server.routes["/bomb"] = reply(200, bomb, [("Content-Encoding", "gzip")])
    with pytest.raises(ResponseTooLargeError):
        local_client().get(server.url("/bomb"))


def test_decodes_gzip_bodies(server):
    server.routes["/feed"] = reply(
        200, gzip.compress(b"<rss/>" * 1000), [("Content-Encoding", "gzip")]
    )
    assert local_client().get(server.url("/feed")).body == b"<rss/>" * 1000


def test_ignores_proxy_environment(server, monkeypatch):
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    server.routes["/feed"] = reply(200, b"direct")
    assert local_client().get(server.url("/feed")).body == b"direct"


def test_retries_connection_errors(closed_port):
    sleeps, resolver = [], FakeResolver()
    client = SafeHttpClient(allow_private_networks=True, resolver=resolver, sleep=sleeps.append)
    with pytest.raises(FetchConnectionError) as caught:
        client.get(f"http://reader:hunter2@127.0.0.1:{closed_port}/feed")
    assert resolver.calls == ["127.0.0.1"] * 3
    assert sleeps == [1, 2]
    assert "127.0.0.1" in str(caught.value)
    assert "hunter2" not in str(caught.value)


def failing_resolver(errno):
    """A resolver that fails every lookup with ``errno`` and records each lookup."""
    calls = []

    def resolve(host, port, *args, **kwargs):
        calls.append(host)
        raise socket.gaierror(errno, "lookup failed")

    resolve.calls = calls
    return resolve


NAME_DOES_NOT_EXIST = [socket.EAI_NONAME]
if hasattr(socket, "EAI_NODATA"):
    NAME_DOES_NOT_EXIST.append(socket.EAI_NODATA)


@pytest.mark.parametrize("errno", NAME_DOES_NOT_EXIST)
def test_does_not_retry_a_name_that_does_not_exist(errno):
    sleeps, resolver = [], failing_resolver(errno)
    with pytest.raises(FetchConnectionError):
        SafeHttpClient(resolver=resolver, sleep=sleeps.append).get("http://feed.example/feed")
    assert resolver.calls == ["feed.example"]
    assert sleeps == []


def test_retries_a_temporary_name_failure():
    sleeps, resolver = [], failing_resolver(socket.EAI_AGAIN)
    with pytest.raises(FetchConnectionError):
        SafeHttpClient(resolver=resolver, sleep=sleeps.append).get("http://feed.example/feed")
    assert resolver.calls == ["feed.example"] * 3
    assert sleeps == [1, 2]


@pytest.mark.parametrize(
    "request_headers",
    [
        {"etag": '"v1"\r\nX-Injected: yes'},
        {"last_modified": "Sat, 05 Dec 2026 10:00:00 GMT\n"},
        {"headers": {"Authorization": "Bearer secret-token\n"}},
        {"headers": {"X-Note": "line\rbreak"}},
        {"headers": {"X-Price": "10 \u20ac"}},  # not Latin-1: http.client cannot send it
    ],
)
def test_refuses_header_values_it_cannot_send(server, request_headers):
    server.routes["/feed"] = reply(200)
    with pytest.raises(InvalidRequestError) as caught:
        local_client().get(server.url("/feed"), **request_headers)
    assert "secret-token" not in str(caught.value)
    assert server.requests == []


@pytest.mark.parametrize(
    "name_or_value",
    [
        {"X Secret": "v"},  # a space
        {"X:Secret": "v"},  # a colon
        {"X-Secret\r\nInjected": "v"},  # a line break
        {"": "v"},
        {5: "v"},  # not text
        {"X-Count": 5},  # a value that is not text
    ],
)
def test_refuses_header_names_it_cannot_send(server, name_or_value):
    server.routes["/feed"] = reply(200)
    with pytest.raises(InvalidRequestError) as caught:
        local_client().get(server.url("/feed"), headers=name_or_value)
    assert "Secret" not in str(caught.value)  # an invalid name is not repeated
    assert server.requests == []


# --- Redirects ----------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_follows_redirects(server, status):
    server.routes["/old"] = redirect("/new#top", status)
    server.routes["/new"] = reply(200, b"moved")
    result = local_client().get(server.url("/old"))
    assert (result.status, result.body, result.final_url) == (200, b"moved", server.url("/new"))


def test_follows_five_redirects(server):
    for hop in range(5):
        server.routes[f"/hop/{hop}"] = redirect(f"/hop/{hop + 1}")
    server.routes["/hop/5"] = reply(200, b"done")
    assert local_client().get(server.url("/hop/0")).body == b"done"


def test_too_many_redirects(server):
    for hop in range(10):
        server.routes[f"/hop/{hop}"] = redirect(f"/hop/{hop + 1}")
    with pytest.raises(TooManyRedirectsError):
        local_client().get(server.url("/hop/0"))
    assert len(server.requests) == 6  # the first request and five followed redirects


def test_each_redirect_hop_is_validated(server, dial):
    server.routes["/a"] = redirect("http://b.example/b")
    server.routes["/b"] = redirect("http://c.example/c")
    server.routes["/c"] = reply(200, b"end")
    dial.to = server.port
    resolver = FakeResolver(
        {"a.example": [PUBLIC], "b.example": ["93.184.216.35"], "c.example": ["93.184.216.36"]}
    )
    result = SafeHttpClient(resolver=resolver).get("http://a.example/a")
    assert (result.body, result.final_url) == (b"end", "http://c.example/c")
    assert resolver.calls == ["a.example", "b.example", "c.example"]
    assert dial.calls == [(PUBLIC, 80), ("93.184.216.35", 80), ("93.184.216.36", 80)]
    assert [request.headers["Host"] for request in server.requests] == [
        "a.example",
        "b.example",
        "c.example",
    ]


@pytest.mark.parametrize(
    "location",
    [
        "http://internal.example/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://[::1]:8080/",
    ],
)
def test_redirect_to_private_address_is_blocked(server, dial, location):
    server.routes["/feed"] = redirect(location)
    dial.to = server.port
    resolver = FakeResolver({"feed.example": [PUBLIC], "internal.example": ["10.0.0.1"]})
    with pytest.raises(BlockedAddressError):
        SafeHttpClient(resolver=resolver).get("http://feed.example/feed")
    assert dial.calls == [(PUBLIC, 80)]


@pytest.mark.parametrize(
    "location", ["file:///etc/passwd", "ftp://feed.example/feed", "gopher://127.0.0.1:6379/_INFO"]
)
def test_redirect_to_another_scheme_is_refused(server, location):
    server.routes["/feed"] = redirect(location)
    with pytest.raises(BlockedUrlError):
        local_client().get(server.url("/feed"))
    assert len(server.requests) == 1


def test_redirect_without_location_is_returned(server):
    server.routes["/feed"] = reply(302, b"nowhere")
    result = local_client().get(server.url("/feed"))
    assert (result.status, result.body) == (302, b"nowhere")


@pytest.mark.parametrize(
    ("next_host", "keeps_credentials"), [("one.test", True), ("two.test", False)]
)
def test_credentials_stay_with_their_origin(server, next_host, keeps_credentials):
    server.routes["/start"] = redirect(f"http://{next_host}:{server.port}/next")
    server.routes["/next"] = reply(200)
    resolver = FakeResolver({"one.test": ["127.0.0.1"], "two.test": ["127.0.0.1"]})
    local_client(resolver=resolver).get(
        f"http://one.test:{server.port}/start", headers={"Authorization": "Bearer token"}
    )
    first, second = server.requests
    assert first.headers["Authorization"] == "Bearer token"
    assert ("Authorization" in second.headers) is keeps_credentials


# --- The whole-request deadline -----------------------------------------------------------------


def test_whole_request_deadline_stops_a_slow_server(server):
    server.routes["/slow"] = drip(server.release)
    started = time.monotonic()
    client = local_client(clock=lambda: time.monotonic() * 200)  # 60 seconds pass in 0.3
    with pytest.raises(FetchTimeoutError):
        client.get(server.url("/slow"))
    assert time.monotonic() - started < 5


def test_deadline_spans_retries(closed_port):
    now, sleeps, resolver = [0.0], [], FakeResolver()

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += 30

    client = SafeHttpClient(
        allow_private_networks=True, resolver=resolver, sleep=sleep, clock=lambda: now[0]
    )
    with pytest.raises(FetchTimeoutError):
        client.get(f"http://127.0.0.1:{closed_port}/feed")
    assert len(resolver.calls) == 2
    assert sleeps == [1, 2]


def test_deadline_spans_redirects(server):
    now = [0.0]

    def slow_redirect(location):
        def handle(handler):
            now[0] += 25
            redirect(location)(handler)

        return handle

    for hop in range(5):
        server.routes[f"/hop/{hop}"] = slow_redirect(f"/hop/{hop + 1}")
    server.routes["/hop/5"] = reply(200)
    with pytest.raises(FetchTimeoutError):
        local_client(clock=lambda: now[0]).get(server.url("/hop/0"))
    assert len(server.requests) == 3


def test_total_timeout_is_configurable(server):
    now = [0.0]

    def slow_redirect(location):
        def handle(handler):
            now[0] += 20
            redirect(location)(handler)

        return handle

    server.routes["/hop/0"] = slow_redirect("/hop/1")
    server.routes["/hop/1"] = slow_redirect("/hop/2")
    server.routes["/hop/2"] = reply(200)
    with pytest.raises(FetchTimeoutError):
        local_client(clock=lambda: now[0], total_timeout=30).get(server.url("/hop/0"))
    assert len(server.requests) == 2


# --- HTTPS --------------------------------------------------------------------------------------

CA_EXTENSIONS = """\
[req]
distinguished_name = name
[name]
[ca]
basicConstraints=critical,CA:TRUE
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
"""

LEAF_EXTENSIONS = """\
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=DNS:feed.test
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
"""


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    """A throwaway certificate authority and a certificate for feed.test, made with openssl."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("the openssl command is needed to make test certificates")
    folder = tmp_path_factory.mktemp("tls")
    (folder / "leaf.cnf").write_text(LEAF_EXTENSIONS)
    (folder / "ca.cnf").write_text(CA_EXTENSIONS)
    new_key = "-newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes"
    commands = [
        f"req -x509 {new_key} -days 2 -subj /CN=TestCA -keyout ca.key -out ca.pem"
        " -config ca.cnf -extensions ca",
        f"req {new_key} -subj /CN=feed.test -keyout leaf.key -out leaf.csr",
        "x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -set_serial 2 -days 2"
        " -extfile leaf.cnf -out leaf.pem",
    ]
    for command in commands:
        arguments = [openssl, *command.split()]
        subprocess.run(arguments, cwd=folder, check=True, capture_output=True)  # noqa: S603
    return SimpleNamespace(
        ca=str(folder / "ca.pem"), cert=str(folder / "leaf.pem"), key=str(folder / "leaf.key")
    )


@pytest.fixture
def tls_server(certificates):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificates.cert, certificates.key)
    server = LocalServer(context)
    yield server
    server.close()


@pytest.fixture
def trust_test_ca(certificates, monkeypatch):
    monkeypatch.setattr(certifi, "where", lambda: certificates.ca)


TLS_NAMES = {"feed.test": ["127.0.0.1"], "other.test": ["127.0.0.1"]}


def test_https_checks_the_certificate_against_the_host_name(tls_server, trust_test_ca):
    tls_server.routes["/feed"] = reply(200, b"secure")
    client = local_client(resolver=FakeResolver(TLS_NAMES))
    result = client.get(tls_server.url("/feed", host="feed.test", scheme="https"))
    assert result.body == b"secure"
    assert tls_server.server_names == ["feed.test"]
    assert tls_server.requests[0].headers["Host"] == f"feed.test:{tls_server.port}"


def test_https_refuses_a_certificate_for_another_name(tls_server, trust_test_ca):
    tls_server.routes["/feed"] = reply(200, b"secure")
    sleeps = []
    client = local_client(resolver=FakeResolver(TLS_NAMES), sleep=sleeps.append)
    with pytest.raises(FetchConnectionError):
        client.get(tls_server.url("/feed", host="other.test", scheme="https"))
    assert tls_server.requests == []
    assert len(tls_server.server_names) == 1  # one attempt: a bad certificate stays bad
    assert sleeps == []


def test_https_refuses_an_untrusted_certificate(tls_server):
    tls_server.routes["/feed"] = reply(200, b"secure")
    sleeps = []
    client = local_client(resolver=FakeResolver(TLS_NAMES), sleep=sleeps.append)
    with pytest.raises(FetchConnectionError):
        client.get(tls_server.url("/feed", host="feed.test", scheme="https"))
    assert tls_server.requests == []
    assert len(tls_server.server_names) == 1  # one attempt: a bad certificate stays bad
    assert sleeps == []


def test_https_deadline_stops_a_slow_server(tls_server, trust_test_ca):
    tls_server.routes["/slow"] = drip(tls_server.release)
    started = time.monotonic()
    client = local_client(resolver=FakeResolver(TLS_NAMES), clock=lambda: time.monotonic() * 200)
    with pytest.raises(FetchTimeoutError):
        client.get(tls_server.url("/slow", host="feed.test", scheme="https"))
    assert time.monotonic() - started < 5


def test_deadline_message_names_the_clients_own_seconds():
    from urllib3.exceptions import ReadTimeoutError

    from rssphaser.sources.connections import Deadline
    from rssphaser.sources.errors import fetch_error

    for seconds in (10, 60):
        deadline = Deadline(lambda: 0.0, seconds)
        deadline._end = -1  # the deadline has passed
        message = str(fetch_error(ReadTimeoutError(None, "/", "x"), "example.org", deadline))
        assert message == f"example.org: no complete response within {seconds} seconds"
    assert SafeHttpClient()._total_timeout == 60


def test_api_key_header_dropped_on_cross_origin_redirect(server):
    server.routes["/start"] = redirect(f"http://two.test:{server.port}/next")
    server.routes["/next"] = reply(200)
    resolver = FakeResolver({"one.test": ["127.0.0.1"], "two.test": ["127.0.0.1"]})
    local_client(resolver=resolver).get(
        f"http://one.test:{server.port}/start", headers={"apiKey": "key-value"}
    )
    first, second = server.requests
    assert first.headers["apiKey"] == "key-value"
    assert "apiKey" not in second.headers

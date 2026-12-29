"""WebSockets of the HTTP backends in networks that are not a plain local connection."""

from __future__ import annotations

import asyncio
import pathlib
import socket
import ssl
import subprocess
import sys
import threading
import typing
from concurrent import futures

import httpx2
import pytest
import trustme
from websockets.utils import accept_key

from clientele import api
from clientele.api import AsyncWebSocket, WebSocket
from clientele.http import aiohttp_backend, httpx_backend
from tests import tls, websocket_server

ASYNC_BACKENDS = [httpx_backend.HttpxHTTPBackend, aiohttp_backend.AiohttpHTTPBackend]


@pytest.fixture(scope="module")
def authority() -> trustme.CA:
    return trustme.CA()


@pytest.fixture(scope="module")
def ca_bundle(authority: trustme.CA, tmp_path_factory: pytest.TempPathFactory) -> str:
    path: pathlib.Path = tmp_path_factory.mktemp("tls") / "ca.pem"
    authority.cert_pem.write_to_path(path)
    return str(path)


@pytest.fixture(scope="module")
def tls_context(authority: trustme.CA) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # A server that prefers HTTP/2, as most public ones do
    context.set_alpn_protocols(["h2", "http/1.1"])
    authority.issue_cert("localhost").configure_cert(context)
    return context


@pytest.fixture(scope="module")
def tls_server(tls_context: ssl.SSLContext) -> typing.Iterator[websocket_server.Server]:
    with websocket_server.Server("https", "localhost", tls_context) as server:
        yield server


@pytest.fixture(autouse=True)
def no_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "VERIFY", "HTTP2"):
        monkeypatch.delenv(name, raising=False)


def make_client(backend: typing.Any, base_url: str, **options: typing.Any) -> api.APIClient:
    config = api.BaseConfig(base_url=base_url, **options)
    config.http_backend = backend.from_config(config)
    return api.APIClient(config=config)


async def echo_async(client: api.APIClient, *messages: str) -> list[str]:
    @client.websocket("/echo", max_message_size=None)
    async def connect(result: AsyncWebSocket[str, str]) -> AsyncWebSocket[str, str]:
        return result

    async with await connect() as socket, asyncio.TaskGroup() as group:
        for message in messages:
            group.create_task(socket.send(message))
        received = [await socket.receive() for _ in messages]
    await client.aclose()
    return received


def echo(client: api.APIClient, *messages: str) -> list[str]:
    @client.websocket("/echo", max_message_size=None)
    def connect(result: WebSocket[str, str]) -> WebSocket[str, str]:
        return result

    with connect() as socket:
        threads = [threading.Thread(target=socket.send, args=(message,)) for message in messages]
        for thread in threads:
            thread.start()
        received = [socket.receive() for _ in messages]
        for thread in threads:
            thread.join()
    client.close()
    return received


LARGE = "x" * 2_000_000


@pytest.mark.parametrize("backend", ASYNC_BACKENDS)
def test_async_tls_in_both_directions_at_the_same_time(backend, tls_server, ca_bundle):
    client = make_client(backend, tls_server.url, verify=ca_bundle)

    assert asyncio.run(echo_async(client, *[LARGE] * 5)) == [LARGE] * 5


def test_sync_tls_in_both_directions_at_the_same_time(tls_server, ca_bundle):
    client = make_client(httpx_backend.HttpxHTTPBackend, tls_server.url, verify=ca_bundle)

    assert echo(client, *[LARGE] * 5) == [LARGE] * 5


@pytest.mark.parametrize("backend", ASYNC_BACKENDS)
def test_tls_certificates_are_checked(backend, tls_server):
    with pytest.raises(Exception, check=tls.is_certificate_refusal):
        asyncio.run(echo_async(make_client(backend, tls_server.url), "a"))


def test_a_client_with_http2(tls_server, ca_bundle):
    def client() -> api.APIClient:
        return make_client(httpx_backend.HttpxHTTPBackend, tls_server.url, verify=ca_bundle, http2=True)

    assert echo(client(), "a") == ["a"]
    assert asyncio.run(echo_async(client(), "a")) == ["a"]


@pytest.mark.parametrize("backend", ASYNC_BACKENDS)
def test_a_base_url_with_a_websocket_scheme(backend):
    with websocket_server.Server("ws") as server:
        assert asyncio.run(echo_async(make_client(backend, server.url), "a")) == ["a"]


class Proxy:
    """A forward proxy that knows only CONNECT."""

    def __init__(self, ssl_context: ssl.SSLContext | None = None) -> None:
        self._ssl = ssl_context
        self.targets: list[str] = []

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = await reader.readuntil(b"\r\n\r\n")
        target = request.split()[1].decode()
        self.targets.append(target)
        host, _, port = target.rpartition(":")
        server_reader, server_writer = await asyncio.open_connection(host, int(port))
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")

        async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
            except ConnectionError:
                pass
            finally:
                sink.close()

        await asyncio.gather(copy(reader, server_writer), copy(server_reader, writer))

    async def __aenter__(self) -> str:
        self._server = await asyncio.start_server(self._handle, "localhost", 0, family=socket.AF_INET, ssl=self._ssl)
        return f"{'https' if self._ssl else 'http'}://localhost:{self._server.sockets[0].getsockname()[1]}"

    async def __aexit__(self, *exc_info: object) -> None:
        self._server.close()


def test_proxy(tls_server, ca_bundle):
    proxy = Proxy()

    async def main() -> tuple[list[str], list[str]]:
        async with proxy as url:

            def client() -> api.APIClient:
                backend = httpx_backend.HttpxHTTPBackend(
                    {"base_url": tls_server.url, "proxy": url, "verify": ssl.create_default_context(cafile=ca_bundle)}
                )
                return api.APIClient(config=api.BaseConfig(base_url=tls_server.url, http_backend=backend))

            return await echo_async(client(), "a"), await asyncio.to_thread(echo, client(), "b")

    assert asyncio.run(main()) == (["a"], ["b"])
    assert proxy.targets == [tls_server.url.removeprefix("https://")] * 2


def send_and_receive_many(client: api.APIClient, connections: int) -> None:
    """One thread sends small messages while another one receives them."""

    @client.websocket("/echo")
    def connect(result: WebSocket[str, str]) -> WebSocket[str, str]:
        return result

    messages = [str(number) for number in range(30)]
    for _ in range(connections):
        with connect() as opened, futures.ThreadPoolExecutor() as pool:
            sending = pool.submit(lambda opened=opened: [opened.send(message) for message in messages])
            assert [opened.receive(timeout=10) for _ in messages] == messages
            sending.result()
    client.close()


def test_sync_tls_with_a_thread_that_sends(tls_server, ca_bundle):
    # OpenSSL calls that overlapped ended about 5% of the connections, most often at the start
    send_and_receive_many(make_client(httpx_backend.HttpxHTTPBackend, tls_server.url, verify=ca_bundle), 100)


def test_sync_tls_through_a_tls_proxy(tls_server, ca_bundle, tls_context):
    def client() -> api.APIClient:
        trust = ssl.create_default_context(cafile=ca_bundle)
        backend = httpx_backend.HttpxHTTPBackend(
            {"base_url": tls_server.url, "proxy": httpx2.Proxy(url, ssl_context=trust), "verify": trust}
        )
        return api.APIClient(config=api.BaseConfig(base_url=tls_server.url, http_backend=backend))

    async def main() -> None:
        nonlocal url
        async with Proxy(tls_context) as url:
            await asyncio.to_thread(send_and_receive_many, client(), 30)
            assert await asyncio.to_thread(echo, client(), *[LARGE] * 3) == [LARGE] * 3

    url = ""
    asyncio.run(main())


def test_a_message_in_the_same_packet_as_the_response():
    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            request = connection.recv(65536).decode()
            key = next(
                line.split(": ")[1] for line in request.splitlines() if line.lower().startswith("sec-websocket-key")
            )
            connection.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                b"Sec-WebSocket-Accept: " + accept_key(key).encode() + b"\r\n\r\n\x81\x05first\x88\x02\x03\xe8"
            )
            connection.recv(65536)

    with socket.create_server(("127.0.0.1", 0)) as listener, futures.ThreadPoolExecutor() as pool:
        serving = pool.submit(serve)
        client = api.APIClient(base_url=f"http://127.0.0.1:{listener.getsockname()[1]}")

        @client.websocket("/")
        def connect(result: WebSocket[str, str]) -> WebSocket[str, str]:
            return result

        with connect() as opened:
            assert list(opened) == ["first"]
        serving.result()


def test_without_wsproto():
    """`import clientele` works, and opening a WebSocket says what to install."""
    script = """
import sys
sys.modules["wsproto"] = None
from clientele import api
client = api.APIClient(base_url="http://localhost:1")
@client.websocket("/")
def connect(result: api.WebSocket[str, str]):
    return result
try:
    connect()
except ImportError as error:
    print(error)
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)

    assert 'pip install "clientele[ws]"' in result.stdout, result.stderr

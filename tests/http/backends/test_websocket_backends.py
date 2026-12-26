"""WebSockets of the HTTP backends in networks that are not a plain local connection."""

from __future__ import annotations

import asyncio
import pathlib
import ssl
import subprocess
import sys
import threading
import typing

import pytest
import trustme

from clientele import api
from clientele.api import AsyncWebSocket, WebSocket
from clientele.http import aiohttp_backend, httpx_backend
from tests import websocket_server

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
def tls_server(authority: trustme.CA) -> typing.Iterator[websocket_server.Server]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # A server that prefers HTTP/2, as most public ones do
    context.set_alpn_protocols(["h2", "http/1.1"])
    authority.issue_cert("localhost").configure_cert(context)
    with websocket_server.Server("https", "localhost", context) as server:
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
    with pytest.raises(Exception, match="(?i)certificate verify failed"):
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

    def __init__(self) -> None:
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
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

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

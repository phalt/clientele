"""The HTTPBackend stream contract: open_sync_stream / open_async_stream are required."""

from __future__ import annotations

import asyncio
import threading
import time
import typing

import aiohttp
import httpx2
import niquests
import pytest
import requests
import werkzeug

from clientele.http import (
    aiohttp_backend,
    backends,
    fake_backend,
    httpx_backend,
    niquests_backend,
    requests_backend,
    response,
)


class _AllButStreams(backends.HTTPBackend):
    """Implements every abstract member except the two stream methods."""

    def build_client(self) -> None:
        return None

    def build_async_client(self) -> None:
        return None

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        return native_response

    def send_sync_request(self, method: str, url: str, **kwargs: typing.Any) -> response.Response:
        raise NotImplementedError

    async def send_async_request(self, method: str, url: str, **kwargs: typing.Any) -> response.Response:
        raise NotImplementedError

    def close(self) -> None:
        pass

    async def aclose(self) -> None:
        pass


class _OnlySyncStream(_AllButStreams):
    def open_sync_stream(self, method: str, url: str, **kwargs: typing.Any) -> typing.Any:
        raise NotImplementedError


class _OnlyAsyncStream(_AllButStreams):
    def open_async_stream(self, method: str, url: str, **kwargs: typing.Any) -> typing.Any:
        raise NotImplementedError


class _BothStreams(_OnlySyncStream, _OnlyAsyncStream):
    pass


@pytest.mark.parametrize(
    ("backend_class", "missing"),
    [
        (_AllButStreams, "open_async_stream, open_sync_stream"),
        (_OnlySyncStream, "open_async_stream"),
        (_OnlyAsyncStream, "open_sync_stream"),
    ],
)
def test_backend_without_stream_methods_cannot_be_instantiated(backend_class: type, missing: str) -> None:
    with pytest.raises(TypeError, match="abstract") as exc_info:
        backend_class()
    for name in missing.split(", "):
        assert name in str(exc_info.value)


def test_backend_with_both_stream_methods_can_be_instantiated() -> None:
    assert isinstance(_BothStreams(), backends.HTTPBackend)


def test_legacy_line_methods_are_gone() -> None:
    assert not hasattr(backends.HTTPBackend, "handle_sync_stream")
    assert not hasattr(backends.HTTPBackend, "handle_async_stream")


def test_every_builtin_backend_implements_the_contract() -> None:
    for backend in (
        httpx_backend.HttpxHTTPBackend(),
        fake_backend.FakeHTTPBackend(),
        requests_backend.RequestsHTTPBackend(),
        niquests_backend.NiquestsHTTPBackend(),
        aiohttp_backend.AiohttpHTTPBackend(),
    ):
        assert not getattr(type(backend), "__abstractmethods__", None), type(backend).__name__


def _httpx(base_url: str, timeout: float | None) -> backends.HTTPBackend:
    return httpx_backend.HttpxHTTPBackend(client_options={"base_url": base_url, "timeout": timeout})


STREAMING_BACKENDS: dict[str, typing.Callable[[str, float | None], backends.HTTPBackend]] = {
    "httpx-sync": _httpx,
    "httpx-async": _httpx,
    "requests-sync": lambda url, timeout: requests_backend.RequestsHTTPBackend(url, timeout=timeout),
    "niquests-sync": lambda url, timeout: niquests_backend.NiquestsHTTPBackend(url, timeout=timeout),
    "niquests-async": lambda url, timeout: niquests_backend.NiquestsHTTPBackend(url, timeout=timeout),
    "aiohttp-async": lambda url, timeout: aiohttp_backend.AiohttpHTTPBackend(url, timeout=timeout),
}

READ_TIMEOUTS = (
    httpx2.ReadTimeout,
    requests.exceptions.ConnectionError,
    niquests.exceptions.ConnectionError,
    aiohttp.SocketTimeoutError,
)


@pytest.fixture(params=STREAMING_BACKENDS)
def read_stream(request, httpserver):
    """Read the /stream path with one backend, and return its headers and body."""

    def read(timeout: float | None, **kwargs: typing.Any) -> tuple[typing.Mapping[str, str], bytes]:
        backend = STREAMING_BACKENDS[request.param](httpserver.url_for("").rstrip("/"), timeout)
        if request.param.endswith("-sync"):
            try:
                with backend.open_sync_stream("GET", "/stream", **kwargs) as stream:
                    return stream.headers, b"".join(stream.chunks)
            finally:
                backend.close()

        async def read_async() -> tuple[typing.Mapping[str, str], bytes]:
            try:
                async with backend.open_async_stream("GET", "/stream", **kwargs) as stream:
                    return stream.headers, b"".join([chunk async for chunk in stream.chunks])
            finally:
                await backend.aclose()

        return asyncio.run(read_async())

    return read


def test_header_lookup_ignores_case(read_stream, httpserver) -> None:
    httpserver.expect_request("/stream").respond_with_data(b"a", headers={"X-Request-Id": "7"})
    headers, _ = read_stream(5.0)
    assert [headers.get(name) for name in ("x-request-id", "X-Request-Id", "X-REQUEST-ID", "missing")] == [
        "7",
        "7",
        "7",
        None,
    ]


@pytest.fixture
def quiet_server(httpserver):
    """Sends one chunk, then nothing for 0.6 seconds, then the last chunk."""
    released = threading.Event()

    def body() -> typing.Iterator[bytes]:
        yield b"first "
        released.wait(timeout=0.6)
        yield b"last"

    httpserver.expect_request("/stream").respond_with_handler(lambda _: werkzeug.Response(body()))
    yield
    released.set()


def test_read_timeout_can_be_shorter_than_the_backend_timeout(read_stream, quiet_server) -> None:
    started = time.monotonic()
    with pytest.raises(READ_TIMEOUTS):
        read_stream(30.0, read_timeout=0.2)
    assert time.monotonic() - started < 0.6


@pytest.mark.parametrize("read_timeout", [5.0, None])
def test_read_timeout_can_be_longer_than_the_backend_timeout(read_stream, quiet_server, read_timeout) -> None:
    assert read_stream(0.2, read_timeout=read_timeout)[1] == b"first last"


def test_without_read_timeout_the_backend_timeout_applies(read_stream, quiet_server) -> None:
    with pytest.raises(READ_TIMEOUTS):
        read_stream(0.2)


@pytest.mark.parametrize("read_timeout", [30.0, None])
def test_fake_backend_records_the_read_timeout(read_timeout) -> None:
    backend = fake_backend.FakeHTTPBackend()
    with backend.open_sync_stream("GET", "/stream", read_timeout=read_timeout):
        pass
    with backend.open_sync_stream("GET", "/stream"):
        pass
    assert backend.requests[0]["read_timeout"] == read_timeout
    assert "read_timeout" not in backend.requests[1]


def test_headers_keep_the_names_that_were_received() -> None:
    headers = backends.Headers({"X-Request-Id": "7"})
    assert dict(headers) == {"X-Request-Id": "7"}
    assert headers == {"X-Request-Id": "7"}
    assert "x-request-id" in headers
    assert len(headers) == 1
    assert repr(headers) == "Headers({'X-Request-Id': '7'})"

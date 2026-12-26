"""The cookies of one response are not sent with the next request, unless `persist_cookies` is on."""

from __future__ import annotations

import http.cookiejar
import typing

import pytest
import pytest_httpserver
import werkzeug

from clientele import api
from clientele.http import aiohttp_backend, backends, httpx_backend, niquests_backend, requests_backend
from clientele.http import response as http_response

SYNC = [httpx_backend.HttpxHTTPBackend, requests_backend.RequestsHTTPBackend, niquests_backend.NiquestsHTTPBackend]
ASYNC = [httpx_backend.HttpxHTTPBackend, aiohttp_backend.AiohttpHTTPBackend, niquests_backend.NiquestsHTTPBackend]


@pytest.fixture
def base_url(httpserver: pytest_httpserver.HTTPServer) -> str:
    """A server that sets a session cookie on every response, and returns the cookies it got."""

    def handler(request: werkzeug.Request) -> werkzeug.Response:
        response = werkzeug.Response(request.headers.get("Cookie", "none"))
        response.set_cookie("session", "alice")
        return response

    httpserver.expect_request("/").respond_with_handler(handler)
    # Not 127.0.0.1: aiohttp never stores the cookies of an IP address.
    return f"http://localhost:{httpserver.port}"


def _send(backend: backends.HTTPBackend, stream: bool, **kwargs: typing.Any) -> str:
    if not stream:
        return backend.send_sync_request("GET", "/", **kwargs).text
    with backend.open_sync_stream("GET", "/", **kwargs) as response:
        return b"".join(response.chunks).decode()


async def _send_async(backend: backends.HTTPBackend, stream: bool) -> str:
    if not stream:
        return (await backend.send_async_request("GET", "/")).text
    async with backend.open_async_stream("GET", "/") as response:
        return b"".join([chunk async for chunk in response.chunks]).decode()


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("options", "second"), [({}, "none"), ({"persist_cookies": True}, "session=alice")])
@pytest.mark.parametrize("backend_class", SYNC)
def test_sync(backend_class: typing.Any, options: dict, second: str, stream: bool, base_url: str) -> None:
    backend = backend_class.from_config(api.BaseConfig(base_url=base_url, **options))
    assert [_send(backend, stream), _send(backend, stream)] == ["none", second]
    backend.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("options", "second"), [({}, "none"), ({"persist_cookies": True}, "session=alice")])
@pytest.mark.parametrize("backend_class", ASYNC)
async def test_async(backend_class: typing.Any, options: dict, second: str, stream: bool, base_url: str) -> None:
    backend = backend_class.from_config(api.BaseConfig(base_url=base_url, **options))
    assert [await _send_async(backend, stream), await _send_async(backend, stream)] == ["none", second]
    await backend.aclose()


@pytest.mark.parametrize("backend_class", SYNC)
def test_cookie_header_is_sent(backend_class: typing.Any, base_url: str) -> None:
    backend = backend_class.from_config(api.BaseConfig(base_url=base_url))
    _send(backend, False)
    assert _send(backend, False, headers={"Cookie": "session=bob"}) == "session=bob"
    backend.close()


def test_httpx_client_cookies_are_sent_and_not_replaced(base_url: str) -> None:
    backend = httpx_backend.HttpxHTTPBackend({"base_url": base_url, "cookies": {"session": "bob"}})
    assert [_send(backend, False), _send(backend, False)] == ["session=bob", "session=bob"]
    backend.close()


def test_httpx_uses_your_own_cookie_jar_as_it_is(base_url: str) -> None:
    jar = http.cookiejar.CookieJar()
    backend = httpx_backend.HttpxHTTPBackend({"base_url": base_url, "cookies": jar})
    assert [_send(backend, False), _send(backend, False)] == ["none", "session=alice"]
    assert [cookie.value for cookie in jar] == ["alice"]
    backend.close()


def test_decorated_function(base_url: str) -> None:
    client = api.APIClient(config=api.BaseConfig(base_url=base_url))

    def body(response: http_response.Response) -> str:
        return response.text

    @client.get("/", response_parser=body)
    def get(result: str) -> str:
        return result

    assert [get(), get()] == ["none", "none"]
    client.close()

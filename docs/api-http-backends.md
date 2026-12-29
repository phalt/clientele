# HTTP backends

Clientele sends requests with [httpx2](https://pypi.org/project/httpx2/) by default. To use another HTTP library, change the backend. The decorated functions stay the same.

| Backend | Library | Sync | Async | Install |
|---|---|---|---|---|
| `HttpxHTTPBackend` (default) | httpx2 | Yes | Yes | Included |
| [`NiquestsHTTPBackend`](#niquests) | [niquests](https://niquests.readthedocs.io/) | Yes | Yes | `pip install niquests` |
| [`RequestsHTTPBackend`](#requests) | [requests](https://requests.readthedocs.io/) | Yes | No | `pip install requests` |
| [`AiohttpHTTPBackend`](#aiohttp) | [aiohttp](https://docs.aiohttp.org/) | No | Yes | `pip install aiohttp` |
| [`FakeHTTPBackend`](#fake-backend) | None, for tests | Yes | Yes | Included |

You can also [write your own](#write-a-backend).

<div data-run-examples hidden></div>

## Change the backend

Make the backend from your config, then set it as the `http_backend`:

```python {.no-browser}
from clientele import api
from clientele.http.niquests_backend import NiquestsHTTPBackend

config = api.BaseConfig(base_url="https://api.clientele.dev", timeout=30.0)
config.http_backend = NiquestsHTTPBackend.from_config(config)

client = api.APIClient(config=config)


@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


print(get_user(user_id=1))
#> {'id': 1, 'name': 'Ada', 'email': 'ada1@example.com'}
```

All the backends for HTTP libraries have `from_config`.

!!! warning "A backend that you make yourself does not read the config"
    If you call the class, such as `NiquestsHTTPBackend(...)`, give it the `base_url`, `timeout` and other options. It does not use the ones in `BaseConfig`.

## Options

`NiquestsHTTPBackend`, `RequestsHTTPBackend` and `AiohttpHTTPBackend` have the same options:

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `base_url` | `str` | `""` | Base URL for all relative paths |
| `headers` | `dict` | `{}` | Headers to send with every request |
| `timeout` | `float` or `None` | `5.0` | Timeout in seconds. `None` means no timeout |
| `follow_redirects` | `bool` | `False` | Whether to follow HTTP redirects |
| `verify` | `bool` or `str` | `True` | TLS certificate verification. `False` turns it off. A path sets the CA bundle |
| `persist_cookies` | `bool` | `False` | Whether to store the cookies of responses. See [Cookies](#cookies) |

`HttpxHTTPBackend` takes `client_options`, a dict of options for the httpx2 client, and `persist_cookies`.

## httpx2

This is the default, so you only need to make it yourself to set an option that `BaseConfig` does not have, such as `auth`:

```python
from clientele import api
from clientele.http import httpx_backend

http_backend = httpx_backend.HttpxHTTPBackend(
    client_options={
        "base_url": "https://api.clientele.dev",
        "timeout": 30.0,
        "auth": ("username", "password"),
    }
)

client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", http_backend=http_backend))


@client.get("/me")
def who_am_i(result: dict) -> str:
    return f"{result['name']}, with {result['scheme']}"


print(who_am_i())
#> Ada, with basic
```

For HTTP/2, install `httpx2[http2]` and set `http2=True` in `BaseConfig`, or `"http2": True` in the `client_options`.

## niquests

niquests has the API of requests, with async support. Choose it if your project already uses it.

```python {.no-browser}
from clientele import api
from clientele.http.niquests_backend import NiquestsHTTPBackend

http_backend = NiquestsHTTPBackend(
    base_url="https://api.clientele.dev",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
)

client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", http_backend=http_backend))


@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


@client.get("/users/{user_id}")
async def get_user_async(result: dict, user_id: int) -> dict:
    return result


print(get_user(user_id=1))
#> {'id': 1, 'name': 'Ada', 'email': 'ada1@example.com'}
print(await get_user_async(user_id=1))
#> {'id': 1, 'name': 'Ada', 'email': 'ada1@example.com'}
```

Compressed streams can arrive late: niquests holds back small gzip or deflate chunks until more data arrives. If the server compresses streams, send `headers={"Accept-Encoding": "identity"}` with the request, or set it in `BaseConfig(headers=...)`.

## requests

This backend is sync only. An async function raises `NotImplementedError`. It has no HTTP/2.

```python {.no-browser}
from clientele import api
from clientele.http.requests_backend import RequestsHTTPBackend

http_backend = RequestsHTTPBackend(
    base_url="https://api.clientele.dev",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
)

client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", http_backend=http_backend))


@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


print(get_user(user_id=1))
#> {'id': 1, 'name': 'Ada', 'email': 'ada1@example.com'}
```

If `niquests` is also installed, compressed streams can arrive late, because it replaces `urllib3` with `urllib3-future`. The fix is the same as for [niquests](#niquests).

## aiohttp

This backend is async only. A sync function raises `NotImplementedError`. It has no HTTP/2.

```python {.no-browser}
from clientele import api
from clientele.http.aiohttp_backend import AiohttpHTTPBackend

http_backend = AiohttpHTTPBackend(
    base_url="https://api.clientele.dev",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
)

client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", http_backend=http_backend))


@client.get("/users/{user_id}")
async def get_user(result: dict, user_id: int) -> dict:
    return result


print(await get_user(user_id=1))
#> {'id': 1, 'name': 'Ada', 'email': 'ada1@example.com'}
```

## Fake backend

`FakeHTTPBackend` returns the responses that you queue, and records each request. In tests, [`configure_client_for_testing`](api-testing.md) sets it up for you.

```python
from clientele import api
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory

# The response for a path that has nothing in its queue
backend = FakeHTTPBackend(default_response=ResponseFactory.ok({"message": "success"}))

# Queue specific responses
backend.queue_response("/users", ResponseFactory.created({"id": 123, "created": True}))

client = api.APIClient(config=api.BaseConfig(http_backend=backend))

@client.post("/users")
def create_user(result: dict, data: dict) -> dict:
    return result

print(create_user(data={"name": "Ada"}))
#> {'id': 123, 'created': True}

# All requests are captured
print(backend.requests[0]["method"], backend.requests[0]["url"])
#> POST /users

# Reset for next test
backend.reset()
```

## Cookies

A client does not store the cookies of a response, so one user's session cookie is never sent with another user's request. This is the same for all built-in backends, and for streams.

If the API needs cookies between calls, for example after a login, set `persist_cookies` in the config, and use one client for each user:

```python
from clientele import api

client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", persist_cookies=True))
```

If you make the backend yourself, give `persist_cookies=True` to the backend, because it does not read the config:

```python
from clientele.http import httpx_backend

client_options = {"base_url": "https://api.clientele.dev"}
http_backend = httpx_backend.HttpxHTTPBackend(client_options, persist_cookies=True)
```

Cookies that you set yourself are always sent: a `Cookie` header, or the `cookies` in the `client_options` of `HttpxHTTPBackend`. If those `cookies` are a `http.cookiejar.CookieJar`, the client uses that jar as it is, and also stores cookies in it.

With `follow_redirects`, the httpx2 and aiohttp backends also don't send a cookie that a redirect sets to the page it redirects to. Set `persist_cookies` if the API needs it.

## Write a backend

Subclass `clientele.http.HTTPBackend` and implement its 9 abstract methods. `is_timeout` is optional.

```python {.no-run}
class HTTPBackend(abc.ABC):
    @abc.abstractmethod
    def build_client(self) -> Any:
        """Build synchronous HTTP client"""
        
    @abc.abstractmethod
    def build_async_client(self) -> Any:
        """Build asynchronous HTTP client"""
        
    @abc.abstractmethod
    def send_sync_request(self, method: str, url: str, **kwargs) -> Response:
        """Send sync request"""
        
    @abc.abstractmethod
    async def send_async_request(self, method: str, url: str, **kwargs) -> Response:
        """Send async request"""

    @abc.abstractmethod
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | Unset = UNSET,
        **kwargs: typing.Any,
    ) -> typing.ContextManager[StreamResponse]:
        """Send a streaming request; yield its status, headers and raw byte chunks"""

    @abc.abstractmethod
    def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | Unset = UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncContextManager[AsyncStreamResponse]:
        """Async version of open_sync_stream"""

    @staticmethod
    @abc.abstractmethod
    def convert_to_response(native_response: typing.Any) -> Response:
        """Convert a native HTTP response to a generic clientele Response."""
        
    @abc.abstractmethod
    def close(self) -> None:
        """Close sync resources"""
        
    @abc.abstractmethod
    async def aclose(self) -> None:
        """Close async resources"""

    def is_timeout(self, error: Exception) -> bool:
        """Optional. True if an error from reading a stream is a timeout. The default checks for TimeoutError."""
```

If your backend is only sync or only async, raise `NotImplementedError` in the methods that it does not support. `RequestsHTTPBackend` and `AiohttpHTTPBackend` do this.

### Responses

`send_sync_request`, `send_async_request` and `convert_to_response` return a `clientele.http.Response`:

```python {.no-run}
class Response:
    status_code: int
    headers: dict[str, str]
    content: bytes
    text: str

    def json(self) -> Any: ...
    def raise_for_status(self) -> None: ...
```

### Streams

The streaming methods return a context manager that sends the request on entry and yields a `StreamResponse` (or `AsyncStreamResponse`) with the status, headers and the body as raw byte chunks, read as they arrive. Do not raise on 4xx or 5xx statuses or split the body into lines: clientele raises `HTTPStatusError` and splits lines itself. Close the response on exit, even if the body was not fully read.

`read_timeout` is the number of seconds to wait for the response headers and for each read of the body. `None` means no limit, so the call can then wait forever for the headers. If the caller does not set it, its value is `backends.UNSET`: use your backend's own timeout.

You can give `StreamResponse` any mapping of headers. It stores them so that lookup ignores case: `stream.headers["content-type"]` finds `Content-Type`.

If the HTTP library raises an exception while the body is read, let it through. Clientele raises `StreamConnectionError` with it as the cause. Clientele raises `StreamTimeout` instead if `is_timeout(error)` is true. Override that method if the timeout of the library is not a `TimeoutError`.

### Migrate a custom backend to 4.0.0

Clientele 4.0.0 replaces `handle_sync_stream` and `handle_async_stream`, which returned lines, with `open_sync_stream` and `open_async_stream`:

1. Return a context manager that yields a `StreamResponse`, not an iterator of lines.
2. Give the bytes of the body in `chunks`, as they arrive. Do not split lines or skip empty ones.
3. Remove the code that parses items, and the check of the status.
4. Use `read_timeout` for this request if it is not `UNSET`.
5. Close the response when the context manager exits.

For a library with the API of httpx2, a sync stream is:

```python
import contextlib
import typing

import httpx2
from clientele import api
from clientele.http import backends, httpx_backend


class MyBackend(httpx_backend.HttpxHTTPBackend):
    @contextlib.contextmanager
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.Iterator[backends.StreamResponse]:
        client = self.build_client()
        if read_timeout is not backends.UNSET:
            kwargs["timeout"] = httpx2.Timeout(5.0, read=read_timeout)
        with client.stream(method, url, **kwargs) as response:
            yield backends.StreamResponse(
                status_code=response.status_code,
                headers=response.headers,
                request_method=method,
                request_url=str(response.url),
                chunks=response.iter_bytes(),
            )

    def is_timeout(self, error: Exception) -> bool:
        return isinstance(error, httpx2.TimeoutException)


http_backend = MyBackend(client_options={"base_url": "https://api.clientele.dev"})
client = api.APIClient(config=api.BaseConfig(base_url="https://api.clientele.dev", http_backend=http_backend))


@client.get("/books/{book_id}/summary", streaming_response=True)
def summary(result: api.Stream[dict], book_id: int) -> api.Stream[dict]:
    return result


print("".join(item["text"] for item in summary(book_id=1)))
#> A young noble must survive on the desert planet that every empire needs.
```

## WebSockets

[WebSockets](api-websocket.md) work with `HttpxHTTPBackend`, and in async functions with `AiohttpHTTPBackend`. With other backends, the call raises `NotImplementedError`.

A custom backend can support them. `open_sync_websocket` and `open_async_websocket` are optional: the default raises `NotImplementedError`. Each returns a context manager that does the handshake and yields a `WebSocketResponse` (or an `AsyncWebSocketResponse`). If the server accepts, its `connection` is an object with three methods:

```python {.no-run}
class AsyncWebSocketConnection(Protocol):
    async def send(self, data: str | bytes) -> None: ...
    async def receive(self) -> str | bytes | CloseFrame: ...
    async def close(self, code: int, reason: str) -> None: ...
```

If the server refuses, return its status, and `None` for `connection`. Do not raise. The docstrings in `clientele/http/backends.py` have the full rules, and `open_async_websocket` of `AiohttpHTTPBackend` is an example.

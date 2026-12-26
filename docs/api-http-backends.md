# HTTP Backends

## Overview

Clientele supports pluggable HTTP backends.

## Architecture

### Core Components

1. **`clientele.http.response.Response`** - Generic HTTP response abstraction
2. **`clientele.http.backends.HTTPBackend`** - Abstract base class for backends
3. **`clientele.http.httpx_backend.HttpxHTTPBackend`** - Default httpx implementation
4. **`clientele.http.fake_backend.FakeHTTPBackend`** - Testing/mocking backend

### Design Principles

The backend abstraction follows these key principles:

1. **Library Agnostic**: The core APIClient doesn't depend on any library-specific implementation.
2. **Generic Response**: All backends return `clientele.http.Response`, not library-specific responses.
3. **Simple Interface**: Backends only need to implement 9 methods.
4. **Conversion Layer**: Each backend converts its native response to the generic format.

## Generic Response

The `clientele.http.response.Response` class provides a library-agnostic interface:

```python
class Response:
    status_code: int
    headers: dict[str, str]
    content: bytes
    text: str
    
    def json(self) -> Any: ...
    def raise_for_status(self) -> None: ...
```

## HTTPBackend Interface

All backends must implement:

```python
class HTTPBackend(abc.ABC):
    @abc.abstractmethod
    def build_client(self) -> Any:
        """Build synchronous HTTP client"""
        
    @abc.abstractmethod
    def build_async_client(self) -> Any:
        """Build asynchronous HTTP client"""
        
    @abc.abstractmethod
    def send_sync_request(self, method: str, url: str, **kwargs) -> typing.Any:
        """Send sync request"""
        
    @abc.abstractmethod
    async def send_async_request(self, method: str, url: str, **kwargs) -> typing.Any:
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

## Built-in Backends

### HttpxHTTPBackend (Default)

The default backend using httpx:

```python
from clientele.http import httpx_backend
from clientele.api import config

# Note: this will be configured by default,
# this example is just a demonstration.
http_backend = httpx_backend.HttpxHTTPBackend(
    client_options={
        "base_url": "https://api.example.com",
        "timeout": 30.0,
    }
)

cfg = config.BaseConfig(
    base_url="https://api.example.com",
    http_backend=http_backend,
)
```

The backend uses only its own `client_options`, not the `base_url`, `headers` or `timeout` of the config. To make a backend from a config, use `HttpxHTTPBackend.from_config(cfg)`.

For HTTP/2, install `httpx2[http2]` and add `"http2": True` to the options.

### FakeHTTPBackend

A testing backend that captures requests and returns fake responses:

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

print(create_user(data={"name": "Ada"}))  # {"id": 123, "created": True}

# All requests are captured
print(backend.requests)  # [{"method": "POST", "url": "...", "kwargs": {...}}]

# Reset for next test
backend.reset()
```

**Use cases:**

- Unit testing without network calls
- Integration tests with predictable responses
- Demonstrations and examples
- Development mode with fake data

### RequestsHTTPBackend

A synchronous-only backend using the popular [requests](https://requests.readthedocs.io/) library.

!!! note "requests is not installed by default"
    This backend requires `requests` to be installed separately:
    ```
    pip install requests
    ```
    Importing `clientele.http.requests_backend` without `requests` installed will raise an `ImportError` with instructions.

!!! warning "Async not supported"
    `RequestsHTTPBackend` only supports synchronous requests. Calling any async method
    (`send_async_request`, `open_async_stream`, `build_async_client`) will raise
    `NotImplementedError`. Use `HttpxHTTPBackend` if you need async support.

#### Usage

```python
from clientele.http.requests_backend import RequestsHTTPBackend
from clientele.api import config, client

http_backend = RequestsHTTPBackend(
    base_url="https://api.example.com",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
    follow_redirects=True,
    verify=True,
)

cfg = config.BaseConfig(
    base_url="https://api.example.com",
    http_backend=http_backend,
)   

api = client.APIClient(config=cfg)

@api.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result
```

#### Options

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `base_url` | `str` | `""` | Base URL prepended to all relative paths |
| `headers` | `dict` | `{}` | Default headers sent on every request |
| `timeout` | `float \| None` | `5.0` | Timeout in seconds. `None` disables timeout |
| `follow_redirects` | `bool` | `False` | Whether to follow HTTP redirects |
| `verify` | `bool \| str` | `True` | SSL verification. `False` to disable, or path to CA bundle |
| `persist_cookies` | `bool` | `False` | Whether to store the cookies of responses. See [Cookies](#cookies) |

#### Limitations

- **Sync only** — async methods raise `NotImplementedError`
- **No HTTP/2** — `requests` does not support HTTP/2; use `HttpxHTTPBackend` with `http2=True` if needed
- **Compressed streams can arrive late when niquests is installed** — installing `niquests` replaces `urllib3` with `urllib3-future`, which holds back small gzip- or deflate-compressed stream chunks until more data arrives. If the server compresses streams, send `headers={"Accept-Encoding": "identity"}` with the request, or set it in `BaseConfig(headers=...)`

### AiohttpHTTPBackend

An asynchronous-only backend using the popular [aiohttp](https://docs.aiohttp.org/) library.

!!! note "aiohttp is not installed by default"
    This backend requires `aiohttp` to be installed separately:
    ```
    pip install aiohttp
    ```
    Importing `clientele.http.aiohttp_backend` without `aiohttp` installed will raise an `ImportError` with instructions.

!!! warning "Sync not supported"
    `AiohttpHTTPBackend` only supports asynchronous requests. Calling any sync method
    (`send_sync_request`, `open_sync_stream`, `build_client`) will raise
    `NotImplementedError`. Use `HttpxHTTPBackend` if you need sync support.

#### Usage

```python
from clientele.http.aiohttp_backend import AiohttpHTTPBackend
from clientele.api import config, client

http_backend = AiohttpHTTPBackend(
    base_url="https://api.example.com",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
    follow_redirects=True,
    verify=True,
)

cfg = config.BaseConfig(
    base_url="https://api.example.com",
    http_backend=http_backend,
)

api = client.APIClient(config=cfg)

@api.get("/users/{user_id}")
async def get_user(result: dict, user_id: int) -> dict:
    return result
```

#### Options

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `base_url` | `str` | `""` | Base URL prepended to all relative paths |
| `headers` | `dict` | `{}` | Default headers sent on every request |
| `timeout` | `float \| None` | `5.0` | Timeout in seconds. `None` disables timeout |
| `follow_redirects` | `bool` | `False` | Whether to follow HTTP redirects |
| `verify` | `bool \| str` | `True` | SSL verification. `False` to disable, or path to CA bundle |
| `persist_cookies` | `bool` | `False` | Whether to store the cookies of responses. See [Cookies](#cookies) |

#### Limitations

- **Async only** — sync methods raise `NotImplementedError`
- **No HTTP/2** — `aiohttp` does not support HTTP/2 natively

### NiquestsHTTPBackend

A full sync **and** async backend using the [niquests](https://niquests.readthedocs.io/) library — a modern drop-in replacement for `requests` with HTTP/2 support and native async.

!!! note "niquests is not installed by default"
    This backend requires `niquests` to be installed separately:
    ```
    pip install niquests
    ```
    Importing `clientele.http.niquests_backend` without `niquests` installed will raise an `ImportError` with instructions.

#### Usage

```python
from clientele.http.niquests_backend import NiquestsHTTPBackend
from clientele.api import config, client

http_backend = NiquestsHTTPBackend(
    base_url="https://api.example.com",
    headers={"Authorization": "Bearer my-token"},
    timeout=30.0,
    follow_redirects=True,
    verify=True,
)

cfg = config.BaseConfig(
    base_url="https://api.example.com",
    http_backend=http_backend,
)

api = client.APIClient(config=cfg)

# Works with both sync and async decorated functions
@api.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result

@api.get("/users/{user_id}")
async def get_user_async(result: dict, user_id: int) -> dict:
    return result
```

#### Options

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `base_url` | `str` | `""` | Base URL prepended to all relative paths |
| `headers` | `dict` | `{}` | Default headers sent on every request |
| `timeout` | `float \| None` | `5.0` | Timeout in seconds. `None` disables timeout |
| `follow_redirects` | `bool` | `False` | Whether to follow HTTP redirects |
| `verify` | `bool \| str` | `True` | SSL verification. `False` to disable, or path to CA bundle |
| `persist_cookies` | `bool` | `False` | Whether to store the cookies of responses. See [Cookies](#cookies) |

#### Limitations

- **Compressed streams can arrive late** — small gzip- or deflate-compressed stream chunks are held back until more data arrives. If the server compresses streams, send `headers={"Accept-Encoding": "identity"}` with the request, or set it in `BaseConfig(headers=...)`

#### When to use niquests vs httpx

Both backends support sync and async. Prefer `niquests` if your project already uses it or if you need `requests`-compatible behaviour. Prefer `HttpxHTTPBackend` (the default) for HTTP/2 with `http2=True` or if you are already in an httpx-based stack.

## Cookies

A client does not store the cookies of a response, so one user's session cookie is never sent with another user's request. This is the same for all built-in backends, and for streams.

If the API needs cookies between calls, for example after a login, set `persist_cookies` in the config, and use one client for each user:

```python
from clientele import api

client = api.APIClient(config=api.BaseConfig(base_url="https://api.example.com", persist_cookies=True))
```

If you make the backend yourself, give `persist_cookies=True` to the backend, because it does not read the config:

```python
from clientele.http import httpx_backend

client_options = {"base_url": "https://api.example.com"}
http_backend = httpx_backend.HttpxHTTPBackend(client_options, persist_cookies=True)
```

Cookies that you set yourself are always sent: a `Cookie` header, or the `cookies` in the `client_options` of `HttpxHTTPBackend`. If those `cookies` are a `http.cookiejar.CookieJar`, the client uses that jar as it is, and also stores cookies in it.

With `follow_redirects`, the httpx and aiohttp backends also don't send a cookie that a redirect sets to the page it redirects to. Set `persist_cookies` if the API needs it.

## Creating Custom Backends

To implement your own backend, subclass `clientele.http.backends.HTTPBackend` and implement all abstract methods. Backends that only support one mode (sync or async) should raise `NotImplementedError` in the unsupported methods — see `RequestsHTTPBackend` (sync-only) and `AiohttpHTTPBackend` (async-only) in the source for reference implementations.

The streaming methods return a context manager that sends the request on entry and yields a `StreamResponse` (or `AsyncStreamResponse`) with the status, headers and the body as raw byte chunks, read as they arrive. Do not raise on 4xx or 5xx statuses or split the body into lines: clientele raises `HTTPStatusError` and splits lines itself. Close the response on exit, even if the body was not fully read.

`read_timeout` is the number of seconds to wait for the response headers and for each read of the body. `None` means no limit, so the call can then wait forever for the headers. If the caller does not set it, its value is `backends.UNSET`: use your backend's own timeout.

You can give `StreamResponse` any mapping of headers. It stores them so that lookup ignores case: `stream.headers["content-type"]` finds `Content-Type`.

If the HTTP library raises an exception while the body is read, let it through. Clientele raises `StreamConnectionError` with it as the cause. Clientele raises `StreamTimeout` instead if `is_timeout(error)` is true. Override that method if the timeout of the library is not a `TimeoutError`.

### Default Behavior

If no backend is provided, clientele uses httpx as the backend:

```python
# This still works and uses httpx internally
cfg = config.BaseConfig(base_url="https://api.example.com")
api_client = client.APIClient(config=cfg)
```

### Migrate a custom backend to 4.0.0

Clientele 4.0.0 replaces `handle_sync_stream` and `handle_async_stream`, which returned lines, with `open_sync_stream` and `open_async_stream`:

1. Return a context manager that yields a `StreamResponse`, not an iterator of lines.
2. Give the bytes of the body in `chunks`, as they arrive. Do not split lines or skip empty ones.
3. Remove the code that parses items, and the check of the status.
4. Use `read_timeout` for this request if it is not `UNSET`.
5. Close the response when the context manager exits.

For a library with the API of httpx, a sync stream is:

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


http_backend = MyBackend(client_options={"base_url": "https://api.example.com"})
client = api.APIClient(config=api.BaseConfig(base_url="https://api.example.com", http_backend=http_backend))
```

## WebSockets

[WebSockets](api-websocket.md) work with `HttpxHTTPBackend`, and in async functions with `AiohttpHTTPBackend`. With other backends, the call raises `NotImplementedError`.

A custom backend can support them. `open_sync_websocket` and `open_async_websocket` are optional: the default raises `NotImplementedError`. Each returns a context manager that does the handshake and yields a `WebSocketResponse` (or an `AsyncWebSocketResponse`). If the server accepts, its `connection` is an object with three methods:

```python
class AsyncWebSocketConnection(Protocol):
    async def send(self, data: str | bytes) -> None: ...
    async def receive(self) -> str | bytes | CloseFrame: ...
    async def close(self, code: int, reason: str) -> None: ...
```

If the server refuses, return its status, and `None` for `connection`. Do not raise. The docstrings in `clientele/http/backends.py` have the full rules, and `open_async_websocket` of `AiohttpHTTPBackend` is an example.

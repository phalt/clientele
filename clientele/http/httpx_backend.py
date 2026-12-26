from __future__ import annotations

import contextlib
import http.cookiejar
import selectors
import socket
import ssl
import threading
import time
import typing

import httpx2

from clientele.http import backends, cookies, response

# Limits for the body of a refused WebSocket handshake
_REFUSED_BODY_BYTES = 1024 * 1024
_REFUSED_BODY_SECONDS = 5.0

T = typing.TypeVar("T")


class HttpxHTTPBackend(backends.HTTPBackend):
    """Default HTTP backend using the httpx library.

    This is the default backend for clientele and provides full support
    for synchronous and asynchronous HTTP requests using httpx2.

    This backend converts httpx2.Response objects to generic clientele.http.Response
    objects to maintain abstraction from the underlying HTTP library.

    Args:
        client_options: Dictionary of options to pass to httpx2.Client and httpx2.AsyncClient.
            See https://www.python-httpx2.org/api/#client for available options.
        persist_cookies: Whether to store the cookies of responses and send them with later requests.
            The `cookies` in `client_options` are always sent. If they are a `CookieJar`, it is used
            as it is, so its own policy decides what to store.
    """

    _sync_client: httpx2.Client | None = None
    _async_client: httpx2.AsyncClient | None = None
    # Only used if the other clients use HTTP/2, which can't do the WebSocket handshake
    _sync_http1_client: httpx2.Client | None = None
    _async_http1_client: httpx2.AsyncClient | None = None

    def __init__(self, client_options: dict[str, typing.Any] | None = None, persist_cookies: bool = False) -> None:
        self.client_options = client_options or {}
        self.persist_cookies = persist_cookies

    @classmethod
    def from_config(cls, config: typing.Any) -> "HttpxHTTPBackend":
        return cls(
            client_options={
                "base_url": config.base_url,
                "headers": config.headers,
                "timeout": config.timeout,
                "follow_redirects": config.follow_redirects,
                "verify": config.verify,
                "http2": config.http2,
            },
            persist_cookies=config.persist_cookies,
        )

    def build_client(self) -> httpx2.Client:
        """Build and return a synchronous httpx2.Client."""
        if not self._sync_client:
            self._sync_client = httpx2.Client(**self.client_options)
            self._limit_cookies(self._sync_client)
        return self._sync_client

    def build_async_client(self) -> httpx2.AsyncClient:
        """Build and return an asynchronous httpx2.AsyncClient."""
        if not self._async_client:
            self._async_client = httpx2.AsyncClient(**self.client_options)
            self._limit_cookies(self._async_client)
        return self._async_client

    @property
    def _http1_options(self) -> dict[str, typing.Any]:
        return {**self.client_options, "http2": False}

    def _websocket_client(self) -> httpx2.Client:
        if not self.client_options.get("http2"):
            return self.build_client()
        if not self._sync_http1_client:
            self._sync_http1_client = httpx2.Client(**self._http1_options)
            self._limit_cookies(self._sync_http1_client)
        return self._sync_http1_client

    def _async_websocket_client(self) -> httpx2.AsyncClient:
        if not self.client_options.get("http2"):
            return self.build_async_client()
        if not self._async_http1_client:
            self._async_http1_client = httpx2.AsyncClient(**self._http1_options)
            self._limit_cookies(self._async_http1_client)
        return self._async_http1_client

    def _limit_cookies(self, client: httpx2.Client | httpx2.AsyncClient) -> None:
        if not self.persist_cookies and not isinstance(self.client_options.get("cookies"), http.cookiejar.CookieJar):
            client.cookies.jar.set_policy(cookies.SendOnlyPolicy())

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        """Convert an httpx2.Response to a generic clientele Response.

        Args:
            native_response: An httpx2.Response object

        Returns:
            A generic clientele.http.Response object
        """
        # Accept any httpx2.Response or response-like object
        httpx_response = native_response

        # Handle case where request might not be set (e.g., in tests)
        request_method = httpx_response.request.method
        request_url = str(httpx_response.request.url)

        return response.Response(
            status_code=httpx_response.status_code,
            headers=dict(httpx_response.headers),
            content=httpx_response.content,
            text=httpx_response.text,
            request_method=request_method,
            request_url=request_url,
        )

    def _adapt_request(self, url: str, kwargs: dict[str, typing.Any]) -> str:
        """
        Return the URL to use, and change `kwargs`, for the ways that httpx2 isn't like the others:
        it adds a slash to the base URL when the path is empty (as for GraphQL), `params` replace a
        query that the URL has already, and an encoded body is `content`, not `data`.
        """
        if "data" in kwargs:
            kwargs["content"] = kwargs.pop("data")
        if not url:
            return str(self.client_options.get("base_url") or "")
        if "?" in url and kwargs.get("params"):
            return str(httpx2.URL(url).copy_merge_params(kwargs.pop("params")))
        return url

    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Send a synchronous HTTP request using httpx2.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, etc.)

        Returns:
            A generic clientele.http.Response object
        """
        client = self.build_client()
        url = self._adapt_request(url, kwargs)
        httpx_response = client.request(method, url, **kwargs)
        return self.convert_to_response(httpx_response)

    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Send an asynchronous HTTP request using httpx2.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, etc.)

        Returns:
            A generic clientele.http.Response object
        """
        client = self.build_async_client()
        url = self._adapt_request(url, kwargs)
        httpx_response = await client.request(method, url, **kwargs)
        return self.convert_to_response(httpx_response)

    def close(self) -> None:
        """Close the synchronous httpx client."""
        if self._sync_client is not None:
            self._sync_client.close()
            self._sync_client = None
        if self._sync_http1_client is not None:
            self._sync_http1_client.close()
            self._sync_http1_client = None

    async def aclose(self) -> None:
        """Asynchronously close the async httpx client."""
        if self._async_client is not None:
            await self._async_client.aclose()
            self._async_client = None
        if self._async_http1_client is not None:
            await self._async_http1_client.aclose()
            self._async_http1_client = None

    @contextlib.contextmanager
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.Generator[backends.StreamResponse, None, None]:
        """Open a synchronous streaming request with httpx2.Client.stream()."""
        client = self.build_client()
        if read_timeout is not backends.UNSET:
            kwargs["timeout"] = _with_read_timeout(client.timeout, read_timeout)
        url = self._adapt_request(url, kwargs)
        with client.stream(method, url, **kwargs) as httpx_response:
            yield backends.StreamResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                chunks=httpx_response.iter_bytes(),
            )

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncStreamResponse, None]:
        """Open an asynchronous streaming request with httpx2.AsyncClient.stream()."""
        client = self.build_async_client()
        if read_timeout is not backends.UNSET:
            kwargs["timeout"] = _with_read_timeout(client.timeout, read_timeout)
        url = self._adapt_request(url, kwargs)
        async with client.stream(method, url, **kwargs) as httpx_response:
            yield backends.AsyncStreamResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                chunks=httpx_response.aiter_bytes(),
            )

    @contextlib.contextmanager
    def open_sync_websocket(
        self,
        url: str,
        *,
        subprotocols: typing.Sequence[str] = (),
        max_message_size: int | None = None,
        ping_interval: float | None = None,
        **kwargs: typing.Any,
    ) -> typing.Generator[backends.WebSocketResponse, None, None]:
        """Open a synchronous WebSocket over a connection of httpx2.Client. It needs `clientele[ws]`."""
        from clientele.http import websocket_engine

        client = self._websocket_client()
        handshake = websocket_engine.Handshake(subprotocols)
        kwargs["headers"] = {**(kwargs.get("headers") or {}), **handshake.headers}
        url = self._adapt_request(url, kwargs)
        with client.stream("GET", url, **kwargs) as httpx_response:
            accepted = httpx_response.status_code == 101
            yield backends.WebSocketResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                subprotocol=handshake.subprotocol(httpx_response.headers) if accepted else None,
                connection=websocket_engine.Connection(
                    _Transport(httpx_response.extensions["network_stream"], client.timeout.write),
                    max_message_size=max_message_size,
                    ping_interval=ping_interval,
                )
                if accepted
                else None,
                content=b"" if accepted else _refused_body(httpx_response),
            )

    @contextlib.asynccontextmanager
    async def open_async_websocket(
        self,
        url: str,
        *,
        subprotocols: typing.Sequence[str] = (),
        max_message_size: int | None = None,
        ping_interval: float | None = None,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncWebSocketResponse, None]:
        """Open an asynchronous WebSocket over a connection of httpx2.AsyncClient. It needs `clientele[ws]`."""
        from clientele.http import websocket_engine

        client = self._async_websocket_client()
        handshake = websocket_engine.Handshake(subprotocols)
        kwargs["headers"] = {**(kwargs.get("headers") or {}), **handshake.headers}
        url = self._adapt_request(url, kwargs)
        async with client.stream("GET", url, **kwargs) as httpx_response:
            accepted = httpx_response.status_code == 101
            yield backends.AsyncWebSocketResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                subprotocol=handshake.subprotocol(httpx_response.headers) if accepted else None,
                connection=websocket_engine.AsyncConnection(
                    _AsyncTransport(httpx_response.extensions["network_stream"], client.timeout.write),
                    max_message_size=max_message_size,
                    ping_interval=ping_interval,
                )
                if accepted
                else None,
                content=b"" if accepted else await _arefused_body(httpx_response),
            )

    def is_timeout(self, error: Exception) -> bool:
        return isinstance(error, httpx2.TimeoutException)


def _with_read_timeout(timeout: httpx2.Timeout, read_timeout: float | None) -> httpx2.Timeout:
    return httpx2.Timeout(connect=timeout.connect, read=read_timeout, write=timeout.write, pool=timeout.pool)


class _Transport:
    """Implements websocket_engine.Transport over the connection of a 101 response.

    One thread can read while another one writes, but OpenSSL allows only one call at a time for a connection.
    So each call is short and holds a lock, and a thread waits for the socket without the lock.
    """

    def __init__(self, network_stream: typing.Any, write_timeout: float | None) -> None:
        self._stream = network_stream
        self._write_timeout = write_timeout
        self._socket: socket.socket = network_stream.get_extra_info("socket")
        self._lock = threading.Lock()
        # With an https:// proxy, the socket has only the TLS of the proxy, and the stream adds the server's
        self._tls_in_tls = isinstance(network_stream.get_extra_info("ssl_object"), ssl.SSLObject)
        if not self._tls_in_tls:
            self._socket.setblocking(False)

    def read(self, timeout: float | None) -> bytes:
        return self._perform(self._read_now, selectors.EVENT_READ, timeout)

    def write(self, data: bytes) -> None:
        import httpcore2

        view = memoryview(data)
        while view:
            try:
                sent = self._perform(lambda: self._write_now(view), selectors.EVENT_WRITE, self._write_timeout)
            except TimeoutError as error:
                # Not a TimeoutError, which means that a read can be tried again
                raise httpcore2.WriteTimeout("The server does not read the data") from error
            view = view[sent:]

    def close(self) -> None:
        # Closing a socket does not wake a thread that reads from it, but this does. SSLSocket.shutdown would
        # also remove the TLS, and that thread could then read encrypted data.
        with contextlib.suppress(OSError):
            socket.socket.shutdown(self._socket, socket.SHUT_RDWR)

    def _perform(self, operation: typing.Callable[[], T], event: int, timeout: float | None) -> T:
        """Call `operation` until it does not raise BlockingIOError or its TLS counterparts."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            wait_for = event
            with self._lock:
                try:
                    return operation()
                except ssl.SSLWantReadError:
                    wait_for = selectors.EVENT_READ
                except ssl.SSLWantWriteError:
                    wait_for = selectors.EVENT_WRITE
                except BlockingIOError:
                    pass
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise TimeoutError
            self._wait(wait_for, remaining)

    def _wait(self, event: int, timeout: float | None) -> bool:
        with selectors.DefaultSelector() as selector:
            selector.register(self._socket, event)
            return bool(selector.select(timeout))

    def _read_now(self) -> bytes:
        import httpcore2

        # Not from the socket: the stream can hold data that arrived together with the 101 response
        try:
            return self._stream.read(_READ_BYTES, timeout=0)
        except httpcore2.ReadError as error:
            if isinstance(error.__cause__, (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError)):
                raise error.__cause__ from None
            raise

    def _write_now(self, data: memoryview) -> int:
        if not self._tls_in_tls:
            return self._socket.send(data)
        # The stream can't write a part and return, so write only what the socket has space for
        if not self._wait(selectors.EVENT_WRITE, 0):
            raise BlockingIOError
        part = data[:_TLS_RECORD_BYTES]
        self._stream.write(part, timeout=self._write_timeout)
        return len(part)


class _AsyncTransport:
    """Implements websocket_engine.AsyncTransport over the connection of a 101 response."""

    def __init__(self, network_stream: typing.Any, write_timeout: float | None) -> None:
        self._stream = network_stream
        self._write_timeout = write_timeout

    async def read(self, timeout: float | None) -> bytes:
        with _read_timeouts():
            return await self._stream.read(_READ_BYTES, timeout=timeout)

    async def write(self, data: bytes) -> None:
        await self._stream.write(data, timeout=self._write_timeout)

    async def close(self) -> None:
        await self._stream.aclose()


_READ_BYTES = 64 * 1024
_TLS_RECORD_BYTES = 16 * 1024


@contextlib.contextmanager
def _read_timeouts() -> typing.Iterator[None]:
    import httpcore2

    try:
        yield
    except httpcore2.ReadTimeout as error:
        raise TimeoutError from error


# If reading the body of a refusal fails, the refusal is still the thing to report, with what arrived.


def _refused_body(httpx_response: httpx2.Response) -> bytes:
    body = bytearray()
    deadline = time.monotonic() + _REFUSED_BODY_SECONDS
    with contextlib.suppress(httpx2.HTTPError):
        for chunk in httpx_response.iter_bytes():
            body += chunk
            if len(body) >= _REFUSED_BODY_BYTES or time.monotonic() > deadline:
                break
    return bytes(body[:_REFUSED_BODY_BYTES])


async def _arefused_body(httpx_response: httpx2.Response) -> bytes:
    body = bytearray()
    deadline = time.monotonic() + _REFUSED_BODY_SECONDS
    with contextlib.suppress(httpx2.HTTPError):
        async for chunk in httpx_response.aiter_bytes():
            body += chunk
            if len(body) >= _REFUSED_BODY_BYTES or time.monotonic() > deadline:
                break
    return bytes(body[:_REFUSED_BODY_BYTES])

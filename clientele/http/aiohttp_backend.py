from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import ssl
import time
import typing

try:
    import aiohttp as aiohttp_lib
except ImportError as exc:
    raise ImportError(
        "The AiohttpHTTPBackend requires the 'aiohttp' library. Install it with: pip install aiohttp"
    ) from exc

from clientele.http import backends, keepalive, response

# How long to wait for the server's answer to a close message
_CLOSE_SECONDS = 5.0


class AiohttpHTTPBackend(backends.HTTPBackend):
    """Asynchronous-only HTTP backend using the aiohttp library.

    Sync methods (build_client, send_sync_request, open_sync_stream) raise
    NotImplementedError. Use HttpxHTTPBackend for sync support.

    Args:
        base_url: Base URL prepended to all relative request paths.
        headers: Default headers applied to every request.
        timeout: Request timeout in seconds. None means no timeout. Applies to the whole
            request, except for streams, where it limits connecting and the wait for each read.
        follow_redirects: Whether to follow HTTP redirects.
        verify: SSL certificate verification. True, False, or path to CA bundle.
        persist_cookies: Whether to store the cookies of responses and send them with later requests.
    """

    _async_client: aiohttp_lib.ClientSession | None = None

    def __init__(
        self,
        base_url: str = "",
        headers: dict[str, str] | None = None,
        timeout: float | None = 5.0,
        follow_redirects: bool = False,
        verify: bool | str = True,
        persist_cookies: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = headers or {}
        self.aiohttp_timeout = (
            aiohttp_lib.ClientTimeout(total=timeout) if timeout is not None else aiohttp_lib.ClientTimeout(total=None)
        )
        # A stream can run indefinitely, so it gets no total limit: the timeout applies to
        # connecting and to each socket read instead, failing only when the server goes quiet
        # for that long. connect also covers waiting for a pooled connection, as httpx2's does.
        self.stream_timeout = aiohttp_lib.ClientTimeout(total=None, connect=timeout, sock_read=timeout)
        self.timeout = timeout
        self.follow_redirects = follow_redirects
        self.persist_cookies = persist_cookies
        self._ssl = _ssl_option(backends.verify_option(verify))

    @classmethod
    def from_config(cls, config: typing.Any) -> "AiohttpHTTPBackend":
        return cls(
            base_url=config.base_url,
            headers=config.headers,
            timeout=config.timeout,
            follow_redirects=config.follow_redirects,
            verify=config.verify,
            persist_cookies=config.persist_cookies,
        )

    def _full_url(self, url: str) -> str:
        return backends.join_url(self.base_url, url)

    def build_client(self) -> typing.Any:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    def build_async_client(self) -> aiohttp_lib.ClientSession:
        if not self._async_client or self._async_client.closed:
            # None gives the session a jar of its own.
            cookie_jar = None if self.persist_cookies else aiohttp_lib.DummyCookieJar()
            self._async_client = aiohttp_lib.ClientSession(
                headers=self.headers, cookie_jar=cookie_jar, trace_configs=[_websocket_redirects()]
            )
        return self._async_client

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        # Body must be pre-read via await resp.read() before calling this
        content: bytes = native_response._body or b""
        text = backends.decode_body(content, native_response.get_encoding())
        return response.Response(
            status_code=native_response.status,
            headers=dict(native_response.headers),
            content=content,
            text=text,
            request_method=native_response.method.upper(),
            request_url=str(native_response.url),
        )

    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        session = self.build_async_client()
        kwargs["params"] = backends.plain_params(kwargs.get("params"))
        async with session.request(
            method,
            self._full_url(url),
            timeout=self.aiohttp_timeout,
            allow_redirects=self.follow_redirects,
            ssl=self._ssl,
            **kwargs,
        ) as resp:
            await resp.read()
            return self.convert_to_response(resp)

    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.ContextManager[backends.StreamResponse]:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncStreamResponse, None]:
        session = self.build_async_client()
        timeout = self.stream_timeout
        if read_timeout is not backends.UNSET:
            timeout = aiohttp_lib.ClientTimeout(total=None, connect=timeout.connect, sock_read=read_timeout)
        kwargs["params"] = backends.plain_params(kwargs.get("params"))
        async with session.request(
            method,
            self._full_url(url),
            timeout=timeout,
            allow_redirects=self.follow_redirects,
            ssl=self._ssl,
            **kwargs,
        ) as resp:
            yield backends.AsyncStreamResponse(
                status_code=resp.status,
                headers=dict(resp.headers),
                request_method=resp.method.upper(),
                request_url=str(resp.url),
                # iter_any yields whatever has been received, without waiting for a full buffer.
                chunks=resp.content.iter_any(),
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
        """Open an asynchronous WebSocket with ClientSession.ws_connect(). The body of a refusal is not available."""
        kwargs["params"] = backends.plain_params(kwargs.get("params"))
        try:
            socket = await self._ws_connect(
                self._full_url(url),
                protocols=subprotocols,
                # aiohttp refuses a message of exactly the maximum size, and reads 0 as no limit
                max_msg_size=0 if max_message_size is None else max_message_size + 1,
                # Pings are answered by _Connection, which also counts the pongs
                autoping=False,
                **kwargs,
            )
        except _HandshakeRefused as refused:
            yield refused.response
            return
        # The headers of the handshake have no public attribute
        handshake = socket._response
        try:
            yield backends.AsyncWebSocketResponse(
                status_code=handshake.status,
                headers=dict(handshake.headers),
                request_method=handshake.method,
                request_url=str(handshake.url),
                connection=_Connection(socket, ping_interval, self.timeout),
                subprotocol=socket.protocol,
            )
        finally:
            handshake.close()

    async def _ws_connect(self, url: str, **kwargs: typing.Any) -> aiohttp_lib.ClientWebSocketResponse:
        if self._ssl is not None:
            # Unlike request(), ws_connect gives a warning for None, which is its default in aiohttp 3.9
            kwargs["ssl"] = self._ssl
        refuse_redirects = _refuse_redirects.set(not self.follow_redirects)
        try:
            async with asyncio.timeout(self.timeout):
                return await self.build_async_client().ws_connect(url, **kwargs)
        except aiohttp_lib.WSServerHandshakeError as error:
            if error.status == 101:
                raise
            raise _HandshakeRefused(
                backends.AsyncWebSocketResponse(
                    status_code=error.status,
                    headers=dict(error.headers or {}),
                    request_method=error.request_info.method,
                    request_url=str(error.request_info.real_url),
                    connection=None,
                )
            ) from error
        finally:
            _refuse_redirects.reset(refuse_redirects)

    def close(self) -> None:
        pass

    async def aclose(self) -> None:
        if self._async_client and not self._async_client.closed:
            await self._async_client.close()
            self._async_client = None


def _ssl_option(verify: bool | str) -> ssl.SSLContext | bool:
    """Convert `verify` to aiohttp's `ssl` argument."""
    if isinstance(verify, str):
        if os.path.isdir(verify):
            return ssl.create_default_context(capath=verify)
        return ssl.create_default_context(cafile=verify)
    # None, not True, although aiohttp's types ask for True: aiohttp 3.9.0, which we allow,
    # reads True as "don't verify".
    return typing.cast(bool, None if verify else False)


class _Connection:
    """Implements backends.AsyncWebSocketConnection."""

    def __init__(
        self, socket: aiohttp_lib.ClientWebSocketResponse, ping_interval: float | None, write_timeout: float | None
    ) -> None:
        self._socket = socket
        self._keepalive = keepalive.Keepalive(ping_interval)
        self._write_timeout = write_timeout
        self._lost = False

    async def send(self, data: str | bytes) -> None:
        async with asyncio.timeout(self._write_timeout):
            if isinstance(data, str):
                await self._socket.send_str(data)
            else:
                await self._socket.send_bytes(data)

    async def receive(self) -> str | bytes | backends.CloseFrame:
        try:
            return await self._next_item()
        except Exception:
            self._lost = True
            raise

    async def _next_item(self) -> str | bytes | backends.CloseFrame:
        while True:
            if self._keepalive.ping_due():
                await self._socket.ping()
            message = await self._next_message()
            if message is None:
                continue
            match message.type:
                case aiohttp_lib.WSMsgType.TEXT | aiohttp_lib.WSMsgType.BINARY:
                    return message.data
                case aiohttp_lib.WSMsgType.PING:
                    await self._socket.pong(message.data)
                case aiohttp_lib.WSMsgType.CLOSE:
                    return backends.CloseFrame(int(message.data or 1005), message.extra or "")
                case aiohttp_lib.WSMsgType.ERROR if isinstance(message.data, aiohttp_lib.WebSocketError):
                    return backends.CloseFrame(int(message.data.code), str(message.data))
                case aiohttp_lib.WSMsgType.ERROR:
                    raise message.data
                case aiohttp_lib.WSMsgType.CLOSED | aiohttp_lib.WSMsgType.CLOSING:
                    raise ConnectionResetError("The connection was closed without a close message")

    async def _next_message(self) -> aiohttp_lib.WSMessage | None:
        """The next message, or None if nothing arrived before a ping is due."""
        started = time.monotonic()
        try:
            async with asyncio.timeout(self._keepalive.remaining):
                message = await self._socket.receive()
        except TimeoutError:
            return None
        finally:
            self._keepalive.add_wait(time.monotonic() - started)
        self._keepalive.data_received()
        return message

    async def close(self, code: int, reason: str) -> None:
        if self._lost:
            return
        # The connection is closed anyway, so an error here has no meaning
        with contextlib.suppress(Exception):
            async with asyncio.timeout(_CLOSE_SECONDS):
                await self._socket.close(code=code, message=reason.encode())


# ws_connect always follows redirects, and has no argument to stop it. A trace can, by raising an exception.
_refuse_redirects = contextvars.ContextVar("_refuse_redirects", default=False)


class _HandshakeRefused(Exception):
    def __init__(self, response: backends.AsyncWebSocketResponse) -> None:
        self.response = response


def _websocket_redirects() -> aiohttp_lib.TraceConfig:
    async def on_redirect(
        session: aiohttp_lib.ClientSession, context: typing.Any, params: aiohttp_lib.TraceRequestRedirectParams
    ) -> None:
        if _refuse_redirects.get():
            params.response.close()
            raise _HandshakeRefused(
                backends.AsyncWebSocketResponse(
                    status_code=params.response.status,
                    headers=dict(params.response.headers),
                    request_method=params.method,
                    request_url=str(params.url),
                    connection=None,
                )
            )

    trace_config = aiohttp_lib.TraceConfig()
    trace_config.on_request_redirect.append(on_redirect)
    return trace_config

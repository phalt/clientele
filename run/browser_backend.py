"""
Make Clientele's default HTTP backend stream and open WebSockets in a browser (Pyodide).

Only the Run buttons of the docs use this: see worker.js. It changes private parts of Clientele and
httpx2-jsfetch, so packages.json pins their versions. Run the examples again when you change a version.
"""

import asyncio
import collections
import contextlib
import warnings

import httpx2
import js
from pyodide.ffi import can_run_sync, create_proxy, run_sync, to_js

from clientele.http import backends, httpx_backend

_CLOSE_SECONDS = 5.0


class AsyncBrowserConnection:
    """Implements backends.AsyncWebSocketConnection over the browser's WebSocket, which answers pings itself."""

    def __init__(self, url, subprotocols, max_message_size):
        self._max_message_size = max_message_size
        self._items = collections.deque()
        self._changed = asyncio.Event()
        self._opened = asyncio.get_running_loop().create_future()
        self._end = None
        self._socket = js.WebSocket.new(url, to_js(list(subprotocols)))
        self._socket.binaryType = "arraybuffer"
        self._handlers = {
            "open": create_proxy(self._on_open),
            "message": create_proxy(self._on_message),
            "close": create_proxy(self._on_close),
        }
        for name, handler in self._handlers.items():
            self._socket.addEventListener(name, handler)

    @property
    def subprotocol(self):
        return self._socket.protocol or None

    def _on_open(self, _event):
        if not self._opened.done():
            self._opened.set_result(True)

    def _on_message(self, event):
        if self._end is not None:
            return
        data = event.data if isinstance(event.data, str) else event.data.to_bytes()
        size = len(data.encode()) if isinstance(data, str) else len(data)
        if self._max_message_size is not None and size > self._max_message_size:
            self._end = backends.CloseFrame(1009, f"A message is larger than {self._max_message_size} bytes")
            self._socket.close()
        else:
            self._items.append(data)
        self._changed.set()

    def _on_close(self, event):
        if self._end is None:
            self._end = backends.CloseFrame(event.code, event.reason)
        if not self._opened.done():
            self._opened.set_result(False)
        self._changed.set()

    async def opened(self, timeout):
        async with asyncio.timeout(timeout):
            return await self._opened

    async def send(self, data):
        if self._socket.readyState != js.WebSocket.OPEN:
            raise ConnectionError("The WebSocket is not open")
        self._socket.send(data if isinstance(data, str) else to_js(data))

    async def receive(self):
        while not self._items:
            if self._end is not None:
                if self._end.code == 1006:
                    raise ConnectionResetError("The server closed the connection without a close message")
                return self._end
            self._changed.clear()
            await self._changed.wait()
        return self._items.popleft()

    async def close(self, code, reason):
        # A browser refuses the other codes
        self._socket.close(code if code == 1000 or 3000 <= code <= 4999 else 1000, reason)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_CLOSE_SECONDS):
                while self._socket.readyState != js.WebSocket.CLOSED or self._end is None:
                    self._changed.clear()
                    await self._changed.wait()

    def dispose(self):
        for name, handler in self._handlers.items():
            self._socket.removeEventListener(name, handler)
            handler.destroy()
        self._socket.close()


class BrowserConnection:
    """Implements backends.WebSocketConnection: waits for the asynchronous one."""

    def __init__(self, connection):
        self._connection = connection

    def send(self, data):
        run_sync(self._connection.send(data))

    def receive(self, timeout=None):
        async def receive():
            async with asyncio.timeout(timeout):
                return await self._connection.receive()

        return run_sync(receive())

    def close(self, code, reason):
        run_sync(self._connection.close(code, reason))


def _url(backend, url, kwargs):
    if kwargs.get("headers") or backend.client_options.get("headers"):
        warnings.warn("A browser can't send headers with a WebSocket. They are ignored.", stacklevel=2)
    full = httpx2.URL(backends.join_url(str(backend.client_options.get("base_url") or ""), url))
    if kwargs.get("params"):
        full = full.copy_merge_params(kwargs["params"])
    return str(full.copy_with(scheme={"http": "ws", "https": "wss"}.get(full.scheme, full.scheme)))


async def _open(backend, url, subprotocols, max_message_size, kwargs):
    url = _url(backend, url, kwargs)
    connection = AsyncBrowserConnection(url, subprotocols, max_message_size)
    try:
        if await connection.opened(httpx2.Timeout(backend.client_options.get("timeout", 5.0)).connect):
            return url, connection
        # A browser hides why: a refusal and a lost connection look the same
        raise ConnectionError(f"The browser could not open a WebSocket to {url}")
    except BaseException:
        connection.dispose()
        raise


@contextlib.asynccontextmanager
async def open_async_websocket(self, url, *, subprotocols=(), max_message_size=None, ping_interval=None, **kwargs):
    url, connection = await _open(self, url, subprotocols, max_message_size, kwargs)
    try:
        yield backends.AsyncWebSocketResponse(101, {}, "GET", url, connection, connection.subprotocol)
    finally:
        connection.dispose()


@contextlib.contextmanager
def open_sync_websocket(self, url, *, subprotocols=(), max_message_size=None, ping_interval=None, **kwargs):
    if not can_run_sync():
        raise NotImplementedError("This browser can't open a WebSocket in a function without `async`.")
    url, connection = run_sync(_open(self, url, subprotocols, max_message_size, kwargs))
    try:
        yield backends.WebSocketResponse(101, {}, "GET", url, BrowserConnection(connection), connection.subprotocol)
    finally:
        connection.dispose()


def install():
    """Patch the default backend. The fetch transport of httpx2 gives memoryviews, not bytes."""
    import httpx2_jsfetch

    def as_bytes(stream_class):
        sync_iter = getattr(stream_class, "__iter__", None)
        async_iter = getattr(stream_class, "__aiter__", None)

        def iterate(self):
            for chunk in sync_iter(self):
                yield bytes(chunk)

        async def aiterate(self):
            async for chunk in async_iter(self):
                yield bytes(chunk)

        if async_iter:
            stream_class.__aiter__ = aiterate
        else:
            stream_class.__iter__ = iterate

    as_bytes(httpx2_jsfetch.EmscriptenStream)
    as_bytes(httpx2_jsfetch.AsyncEmscriptenStream)
    httpx_backend.HttpxHTTPBackend.open_async_websocket = open_async_websocket
    httpx_backend.HttpxHTTPBackend.open_sync_websocket = open_sync_websocket

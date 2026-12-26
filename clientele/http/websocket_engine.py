"""
WebSocket connections over the raw connection of an HTTP library, with wsproto.

For HTTP backends that can give the raw connection after a 101 response. Import this module only when a
WebSocket is opened: wsproto is not a base dependency.
"""

from __future__ import annotations

import base64
import collections
import contextlib
import hashlib
import secrets
import threading
import time
import typing

import anyio

from clientele.http import backends, keepalive

try:
    import wsproto
    from wsproto import connection as ws_connection
    from wsproto import events as ws_events
    from wsproto import utilities as ws_utilities
except ImportError as exc:
    raise ImportError(
        "WebSockets with this HTTP backend require the 'wsproto' library. "
        'Install it with: pip install "clientele[ws]"'
    ) from exc

# How long to wait for the server's answer to a close message, and for a small control message to be written
_CLOSE_SECONDS = 5.0
_ACCEPT_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Handshake:
    """The headers of one handshake request, and the check of the answer."""

    def __init__(self, subprotocols: typing.Sequence[str]) -> None:
        self._key = base64.b64encode(secrets.token_bytes(16))
        self._subprotocols = subprotocols

    @property
    def headers(self) -> dict[str, str]:
        headers = {
            "Connection": "Upgrade",
            "Upgrade": "websocket",
            "Sec-WebSocket-Key": self._key.decode(),
            "Sec-WebSocket-Version": "13",
        }
        if self._subprotocols:
            headers["Sec-WebSocket-Protocol"] = ", ".join(self._subprotocols)
        return headers

    def subprotocol(self, headers: typing.Mapping[str, str]) -> str | None:
        """Check the headers of a 101 response, and return the subprotocol that the server chose.

        Raises:
            ConnectionError: If the answer is not for this handshake.
        """
        headers = backends.Headers(headers)
        digest = hashlib.sha1(self._key + _ACCEPT_GUID, usedforsecurity=False).digest()
        if headers.get("sec-websocket-accept", "").strip() != base64.b64encode(digest).decode():
            raise ConnectionError("The server's answer to the WebSocket handshake is not valid")
        chosen = headers.get("sec-websocket-protocol")
        if chosen is not None and chosen not in self._subprotocols:
            raise ConnectionError(f"The server chose the subprotocol {chosen!r}, which was not offered")
        return chosen


class _Protocol:
    """The state of one WebSocket, without input or output."""

    def __init__(self, max_message_size: int | None) -> None:
        self._max_message_size = max_message_size
        self._connection = ws_connection.Connection(wsproto.ConnectionType.CLIENT)
        self._events = self._connection.events()
        self._parts: list[typing.Any] = []
        self._size = 0
        self._server_close: ws_events.CloseConnection | None = None
        self._failed = False
        self._lost = False
        # Pings and pongs that must be sent
        self.pending: collections.deque[ws_events.Event] = collections.deque()

    @property
    def ended(self) -> bool:
        """True if nothing more can be received."""
        return self._failed or self._lost or self._server_close is not None

    def connection_lost(self) -> None:
        self._lost = True

    def encode(self, event: ws_events.Event) -> bytes:
        return self._connection.send(event)

    def encode_message(self, data: str | bytes) -> bytes:
        return self.encode(ws_events.TextMessage(data) if isinstance(data, str) else ws_events.BytesMessage(data))

    def encode_close(self, code: int, reason: str) -> bytes:
        if self._server_close is not None:
            return self.encode(self._server_close.response())
        return self.encode(ws_events.CloseConnection(code, reason))

    def feed(self, data: bytes) -> None:
        if not data:
            raise ConnectionResetError("The server closed the connection without a close message")
        self._connection.receive_data(data)
        self._events = self._connection.events()

    def next_item(self) -> str | bytes | backends.CloseFrame | None:
        """The next message or the end, or None if more data is needed."""
        try:
            for event in self._events:
                if isinstance(event, ws_events.Ping):
                    self.pending.append(event.response())
                elif isinstance(event, ws_events.CloseConnection):
                    self._server_close = event
                    return backends.CloseFrame(int(event.code), event.reason or "")
                elif isinstance(event, ws_events.Message):
                    part = typing.cast(str | bytes, event.data)
                    self._size += len(part.encode()) if isinstance(part, str) else len(part)
                    if self._max_message_size is not None and self._size > self._max_message_size:
                        return self._fail(1009, f"A message is larger than {self._max_message_size} bytes")
                    self._parts.append(part)
                    if event.message_finished:
                        parts, self._parts, self._size = self._parts, [], 0
                        return "".join(parts) if isinstance(part, str) else b"".join(parts)
        except ws_utilities.RemoteProtocolError as error:
            hint = error.event_hint
            code = int(hint.code) if isinstance(hint, ws_events.CloseConnection) else 1002
            return self._fail(code, f"The server broke the WebSocket protocol: {error}")
        return None

    def _fail(self, code: int, reason: str) -> backends.CloseFrame:
        self._failed = True
        self._parts = []
        return backends.CloseFrame(code, reason)


class Transport(typing.Protocol):
    """The raw connection. If a write fails or stops in the middle, the connection is not used again."""

    def read(self, timeout: float | None) -> bytes:
        """The next data, or b"" at the end. Raises TimeoutError."""

    def write(self, data: bytes) -> None: ...

    def close(self) -> None:
        """Close the connection. A thread that reads must stop."""


class AsyncTransport(typing.Protocol):
    """The asynchronous counterpart of Transport."""

    async def read(self, timeout: float | None) -> bytes: ...

    async def write(self, data: bytes) -> None: ...

    async def close(self) -> None: ...


class Connection:
    """Implements backends.WebSocketConnection."""

    def __init__(self, transport: Transport, *, max_message_size: int | None, ping_interval: float | None) -> None:
        self._transport = transport
        self._protocol = _Protocol(max_message_size)
        self._keepalive = keepalive.Keepalive(ping_interval)
        self._write_lock = threading.Lock()
        self._write_failed = False
        self._idle = threading.Event()
        self._idle.set()

    def send(self, data: str | bytes) -> None:
        with self._write_lock:
            self._write(self._protocol.encode_message(data))
        self._send_pending()

    def receive(self, timeout: float | None = None) -> str | bytes | backends.CloseFrame:
        deadline = None if timeout is None else time.monotonic() + timeout
        self._idle.clear()
        try:
            self._send_pending()
            while (item := self._protocol.next_item()) is None:
                if self._keepalive.ping_due():
                    self._protocol.pending.append(ws_events.Ping())
                self._send_pending()
                self._read(deadline)
            return item
        except Exception as error:
            if not isinstance(error, TimeoutError):
                self._protocol.connection_lost()
            raise
        finally:
            self._idle.set()

    def _read(self, deadline: float | None) -> None:
        started = time.monotonic()
        limits = [limit for limit in (self._keepalive.remaining, deadline and deadline - started) if limit is not None]
        # The last wait can end a little late. Read once more then, for data that has arrived already.
        wait = max(min(limits), 0.001) if limits else None
        try:
            data = self._transport.read(wait)
        except TimeoutError:
            if deadline is not None and time.monotonic() >= deadline:
                raise
            return
        finally:
            self._keepalive.add_wait(time.monotonic() - started)
        self._keepalive.data_received()
        self._protocol.feed(data)

    def _send_pending(self) -> None:
        """
        Send pings and pongs, unless another thread is writing. That thread then sends them. Waiting for it
        could be a deadlock: the server may not read its message until we read the server's.
        """
        while self._protocol.pending and self._write_lock.acquire(blocking=False):
            try:
                while self._protocol.pending:
                    self._write(self._protocol.encode(self._protocol.pending.popleft()))
            finally:
                self._write_lock.release()

    def _write(self, data: bytes) -> None:
        if self._write_failed:
            raise ConnectionError("An earlier message was not sent completely")
        self._write_failed = True
        self._transport.write(data)
        self._write_failed = False

    def close(self, code: int, reason: str) -> None:
        deadline = time.monotonic() + _CLOSE_SECONDS
        try:
            # The connection is closed anyway, so an error here has no meaning
            with contextlib.suppress(Exception):
                if self._write_lock.acquire(timeout=_CLOSE_SECONDS):
                    try:
                        self._write(self._protocol.encode_close(code, reason))
                    finally:
                        self._write_lock.release()
                    self._wait_for_server(deadline)
        finally:
            self._transport.close()
            # The caller frees the socket next
            self._idle.wait(_CLOSE_SECONDS)

    def _wait_for_server(self, deadline: float) -> None:
        """Read until the server has closed too. If it isn't done, the last messages can be lost."""
        if not self._idle.wait(deadline - time.monotonic()):
            return
        while not self._protocol.ended and (wait := deadline - time.monotonic()) > 0:
            if self._protocol.next_item() is None:
                self._protocol.feed(self._transport.read(wait))


class AsyncConnection:
    """Implements backends.AsyncWebSocketConnection."""

    def __init__(self, transport: AsyncTransport, *, max_message_size: int | None, ping_interval: float | None) -> None:
        self._transport = transport
        self._protocol = _Protocol(max_message_size)
        self._keepalive = keepalive.Keepalive(ping_interval)
        self._write_lock = anyio.Lock()
        self._write_failed = False
        # Set while a task receives. The task sets the event when it is done.
        self._reader_left: anyio.Event | None = None

    async def send(self, data: str | bytes) -> None:
        async with self._write_lock:
            await self._write(self._protocol.encode_message(data))
        await self._send_pending()

    async def receive(self) -> str | bytes | backends.CloseFrame:
        reader_left = self._reader_left = anyio.Event()
        try:
            await self._send_pending()
            while (item := self._protocol.next_item()) is None:
                if self._keepalive.ping_due():
                    self._protocol.pending.append(ws_events.Ping())
                await self._send_pending()
                await self._read()
            # No await after next_item, so a cancelled task can't lose a message
            return item
        except Exception:
            self._protocol.connection_lost()
            raise
        finally:
            self._reader_left = None
            reader_left.set()

    async def _read(self) -> None:
        started = time.monotonic()
        try:
            data = await self._transport.read(self._keepalive.remaining)
        except TimeoutError:
            return
        finally:
            self._keepalive.add_wait(time.monotonic() - started)
        self._keepalive.data_received()
        self._protocol.feed(data)

    async def _send_pending(self) -> None:
        """Send pings and pongs, unless another task is writing. See Connection._send_pending."""
        while self._protocol.pending:
            try:
                self._write_lock.acquire_nowait()
            except anyio.WouldBlock:
                return
            try:
                while self._protocol.pending:
                    # Shielded, because a timeout of receive() must not break the connection
                    with anyio.move_on_after(_CLOSE_SECONDS, shield=True):
                        await self._write(self._protocol.encode(self._protocol.pending.popleft()))
            finally:
                self._write_lock.release()

    async def _write(self, data: bytes) -> None:
        if self._write_failed:
            raise ConnectionError("An earlier message was not sent completely")
        self._write_failed = True
        await self._transport.write(data)
        self._write_failed = False

    async def close(self, code: int, reason: str) -> None:
        try:
            # The connection is closed anyway, so an error here has no meaning
            with contextlib.suppress(Exception), anyio.move_on_after(_CLOSE_SECONDS):
                async with self._write_lock:
                    await self._write(self._protocol.encode_close(code, reason))
                await self._wait_for_server()
        finally:
            with anyio.CancelScope(shield=True):
                await self._transport.close()

    async def _wait_for_server(self) -> None:
        """Read until the server has closed too. If it isn't done, the last messages can be lost."""
        if self._reader_left is not None:
            await self._reader_left.wait()
        while not self._protocol.ended:
            if self._protocol.next_item() is None:
                self._protocol.feed(await self._transport.read(None))

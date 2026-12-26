"""The objects that functions with @client.websocket return."""

from __future__ import annotations

import contextlib
import time
import types
import typing
import warnings

import anyio

from clientele.api import stream
from clientele.api.websocket import errors, messages
from clientele.http import backends

if typing.TYPE_CHECKING:
    import logging

ReceiveT = typing.TypeVar("ReceiveT")
SendT = typing.TypeVar("SendT")

# 1005 is a close message without a code
_NORMAL_CODES = (1000, 1001, 1005)


class _BaseWebSocket(typing.Generic[ReceiveT, SendT]):
    """State that WebSocket and AsyncWebSocket share. Nothing here uses the network."""

    # A class attribute, so that __del__ also works if __init__ did not finish
    _closed = True

    def __init__(
        self,
        handshake: backends.WebSocketResponse | backends.AsyncWebSocketResponse,
        codec: messages.Codec,
        to_jsonable: typing.Callable[[typing.Any], typing.Any],
        logger: logging.Logger | None,
    ) -> None:
        self._response = stream.StreamInfo(
            status_code=handshake.status_code,
            headers=handshake.headers,
            request_method=handshake.request_method,
            request_url=handshake.request_url,
        )
        self._subprotocol = handshake.subprotocol
        self._error_response = handshake.to_response()
        self._codec = codec
        self._to_jsonable = to_jsonable
        self._logger = logger
        self._receiving = False
        self._closed_by_user = False
        self._end: backends.CloseFrame | errors.WebSocketConnectionError | None = None
        self._closed = False

    @property
    def response(self) -> stream.StreamInfo:
        """The status, headers and request of the handshake."""
        return self._response

    @property
    def subprotocol(self) -> str | None:
        """The subprotocol that the server chose, or None."""
        return self._subprotocol

    def _end_error(self) -> errors.WebSocketError:
        """Why the socket can't be used any more."""
        if isinstance(self._end, backends.CloseFrame):
            return errors.WebSocketClosed(self._error_response, self._end.code, self._end.reason)
        if self._end is not None:
            # A new exception each time, so that tracebacks don't grow
            error = errors.WebSocketConnectionError(self._error_response, self._end.reason)
            error.__cause__ = self._end.__cause__
            return error
        return errors.WebSocketClosed(self._error_response, 1000, "")

    def _ended_normally(self, error: errors.WebSocketClosed) -> bool:
        return self._closed_by_user or error.code in _NORMAL_CODES

    def _connection_error(self, error: Exception) -> errors.WebSocketError:
        """Remember that the connection is lost, unless it is closed already."""
        if self._end is None:
            self._end = errors.WebSocketConnectionError(
                self._error_response, f"The connection of the WebSocket failed: {error!r}"
            )
            self._end.__cause__ = error
        return self._end_error()

    def _encode(self, message: SendT) -> str | bytes:
        if self._closed:
            raise self._end_error()
        data = self._codec.encode(message, self._to_jsonable)
        self._log("sent", data)
        return data

    def _decode(self, data: str | bytes) -> typing.Any:
        self._log("received", data)
        try:
            return self._codec.decode(data)
        except messages.InvalidMessage as error:
            raise errors.WebSocketValidationError(self._error_response, error.reason, data) from error.validation_error

    def _log(self, direction: str, data: str | bytes) -> None:
        # Only the size: a message can hold secrets
        if self._logger is not None:
            unit = "characters" if isinstance(data, str) else "bytes"
            self._logger.debug(f"WebSocket message {direction}: {len(data)} {unit}")

    def _start_receiving(self) -> None:
        if self._closed:
            raise self._end_error()
        if self._receiving:
            raise RuntimeError("Another task or thread is receiving from this WebSocket.")
        self._receiving = True

    def _warn_if_open(self) -> None:
        if not self._closed:
            warnings.warn(
                f"{type(self).__name__} was not closed. Use it as a context manager.",
                ResourceWarning,
                stacklevel=3,
                source=self,
            )


class WebSocket(_BaseWebSocket[ReceiveT, SendT]):
    """An open WebSocket. Iterate over it for the messages, and send with send().

    The loop ends when the server closes the socket normally, or after close(). Use it as a context
    manager, which closes it. The server's pings are answered only while you receive.
    """

    def __init__(
        self,
        owner: contextlib.ExitStack,
        connection: backends.WebSocketConnection,
        handshake: backends.WebSocketResponse,
        codec: messages.Codec,
        to_jsonable: typing.Callable[[typing.Any], typing.Any],
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(handshake, codec, to_jsonable, logger)
        self._owner = owner
        self._connection = connection

    def send(self, message: SendT) -> None:
        """Send a message. Any thread can send, also while another one receives.

        Raises:
            WebSocketClosed: If the socket is closed.
            WebSocketConnectionError: If the connection is lost.
        """
        data = self._encode(message)
        try:
            self._connection.send(data)
        except Exception as error:
            raise self._connection_error(error) from error

    def receive(self, *, timeout: float | None = None) -> ReceiveT:
        """Wait for the next message.

        Args:
            timeout: The most seconds to wait. None means no limit.

        Raises:
            TimeoutError: If no message arrived in time. The socket stays open.
            WebSocketValidationError: If the message does not match the type. The socket stays open.
            WebSocketClosed: If the socket is closed.
            WebSocketConnectionError: If the connection is lost.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        self._start_receiving()
        try:
            while (item := self._decode(self._receive_data(deadline))) is messages.SKIP:
                pass
            return item
        finally:
            self._receiving = False

    def _receive_data(self, deadline: float | None) -> str | bytes:
        remaining = None if deadline is None else max(deadline - time.monotonic(), 0)
        try:
            data = self._connection.receive(remaining)
        except TimeoutError:
            if self._closed:
                raise self._end_error() from None
            raise
        except Exception as error:
            failure = self._connection_error(error)
            self._shut(1000, "")
            raise failure from failure.__cause__
        if self._closed:
            raise self._end_error()
        if isinstance(data, backends.CloseFrame):
            self._end = data
            self._shut(data.code, data.reason)
            raise self._end_error()
        return data

    def close(self, code: int = 1000, reason: str = "") -> None:
        """Close the socket. Does nothing if it is closed already. Any thread can do this."""
        if not self._closed:
            self._closed_by_user = True
            if self._end is None:
                self._end = backends.CloseFrame(code, reason)
            self._shut(code, reason)

    def _shut(self, code: int, reason: str) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._connection.close(code, reason)
        finally:
            self._owner.close()

    def __iter__(self) -> typing.Self:
        return self

    def __next__(self) -> ReceiveT:
        try:
            return self.receive()
        except errors.WebSocketClosed as error:
            if self._ended_normally(error):
                raise StopIteration from None
            raise

    def __enter__(self) -> typing.Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: types.TracebackType | None,
    ) -> None:
        self.close()

    def __del__(self) -> None:
        if not self._closed:
            try:
                self._warn_if_open()
            finally:
                # Without the closing handshake, which can take seconds
                self._closed = True
                self._owner.close()


class AsyncWebSocket(_BaseWebSocket[ReceiveT, SendT]):
    """An open WebSocket. Iterate over it for the messages, and send with send().

    The loop ends when the server closes the socket normally, or after aclose(). Use it as a context
    manager, which closes it. The server's pings are answered only while you receive.
    """

    def __init__(
        self,
        owner: contextlib.AsyncExitStack,
        connection: backends.AsyncWebSocketConnection,
        handshake: backends.AsyncWebSocketResponse,
        codec: messages.Codec,
        to_jsonable: typing.Callable[[typing.Any], typing.Any],
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(handshake, codec, to_jsonable, logger)
        self._owner = owner
        self._connection = connection

    async def send(self, message: SendT) -> None:
        """Send a message. Any task can send, also while another one receives.

        If a send is cancelled, a part of the message may be sent, and the socket can't send any more.

        Raises:
            WebSocketClosed: If the socket is closed.
            WebSocketConnectionError: If the connection is lost.
        """
        data = self._encode(message)
        try:
            await self._connection.send(data)
        except Exception as error:
            raise self._connection_error(error) from error

    async def receive(self, *, timeout: float | None = None) -> ReceiveT:
        """Wait for the next message. If this is cancelled, no message is lost.

        Args:
            timeout: The most seconds to wait. None means no limit.

        Raises:
            TimeoutError: If no message arrived in time. The socket stays open.
            WebSocketValidationError: If the message does not match the type. The socket stays open.
            WebSocketClosed: If the socket is closed.
            WebSocketConnectionError: If the connection is lost.
        """
        self._start_receiving()
        try:
            with anyio.fail_after(timeout):
                while (item := self._decode(await self._receive_data())) is messages.SKIP:
                    pass
            return item
        finally:
            self._receiving = False

    async def _receive_data(self) -> str | bytes:
        try:
            data = await self._connection.receive()
        except Exception as error:
            failure = self._connection_error(error)
            await self._shut(1000, "")
            raise failure from failure.__cause__
        if self._closed:
            raise self._end_error()
        if isinstance(data, backends.CloseFrame):
            self._end = data
            await self._shut(data.code, data.reason)
            raise self._end_error()
        return data

    async def aclose(self, code: int = 1000, reason: str = "") -> None:
        """Close the socket. Does nothing if it is closed already. Any task can do this."""
        if not self._closed:
            self._closed_by_user = True
            if self._end is None:
                self._end = backends.CloseFrame(code, reason)
            await self._shut(code, reason)

    async def _shut(self, code: int, reason: str) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._connection.close(code, reason)
        finally:
            with anyio.CancelScope(shield=True):
                await self._owner.aclose()

    def __aiter__(self) -> typing.Self:
        return self

    async def __anext__(self) -> ReceiveT:
        try:
            return await self.receive()
        except errors.WebSocketClosed as error:
            if self._ended_normally(error):
                raise StopAsyncIteration from None
            raise

    async def __aenter__(self) -> typing.Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: types.TracebackType | None,
    ) -> None:
        await self.aclose()

    def __del__(self) -> None:
        self._warn_if_open()

"""The objects that streamed functions return."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import threading
import types
import typing
import warnings

from clientele.api.stream import errors
from clientele.http import backends
from clientele.http import response as http_response

_T = typing.TypeVar("_T")
_END: typing.Any = object()
_MIN_BACKOFF_SECONDS = 0.05
_MAX_BACKOFF_SECONDS = 60.0
# A longer time from the server can't be right, and could be more than a timer accepts
_MAX_SERVER_DELAY_MS = 24 * 60 * 60 * 1000


@dataclasses.dataclass(frozen=True, slots=True)
class StreamInfo:
    """What is known about a streamed response before its body is read.

    Attributes:
        status_code: HTTP status code
        headers: Response headers. Lookup ignores case
        request_method: HTTP method of the request
        request_url: Full URL of the request
    """

    status_code: int
    headers: typing.Mapping[str, str]
    request_method: str
    request_url: str


class BodyParser(typing.Protocol[_T]):
    """Turns the chunks of one body into items. Read all items of a chunk before you feed the next."""

    @property
    def finished(self) -> bool:
        """True if the server has sent the whole stream, even if there is more in the body."""

    @property
    def last_event_id(self) -> str: ...

    @property
    def reconnection_time(self) -> int | None:
        """The milliseconds that the server wants us to wait before we connect again."""

    def feed(self, chunk: bytes) -> typing.Iterator[_T]: ...

    def end(self) -> typing.Iterator[_T]:
        """The items that are left when the body ends."""


ParserFactory = typing.Callable[[http_response.Response, str], BodyParser[typing.Any]]
"""Takes the response, and the last event ID of the connection before it, or an empty string."""

_ConnectionT = typing.TypeVar("_ConnectionT")


@dataclasses.dataclass(frozen=True, slots=True)
class Reconnection(typing.Generic[_ConnectionT]):
    """How a stream connects again.

    Attributes:
        max_tries: The most tries in a row. None means no limit
        delay: Seconds to wait before the first try
        connect: Sends the request again, with this last event ID
    """

    max_tries: int | None
    delay: float
    connect: typing.Callable[[str], _ConnectionT]


SyncConnection = tuple[contextlib.ExitStack, backends.StreamResponse]
AsyncConnection = tuple[contextlib.AsyncExitStack, backends.AsyncStreamResponse]


class _BaseStream(typing.Generic[_T]):
    """State that Stream and AsyncStream share. Nothing here reads from the network."""

    # A class attribute, so that __del__ also works if __init__ did not finish
    _closed = True

    def __init__(
        self,
        backend: backends.HTTPBackend,
        stream_response: backends.StreamResponse | backends.AsyncStreamResponse,
        new_parser: ParserFactory,
        reconnection: Reconnection[typing.Any] | None,
    ) -> None:
        self._backend = backend
        self._new_parser = new_parser
        self._reconnection = reconnection
        self._delay = reconnection.delay if reconnection else 0.0
        # Tries to connect again since the server last sent something
        self._tries = 0
        self._start(stream_response, last_event_id="")
        self._closed = False

    def _start(
        self, stream_response: backends.StreamResponse | backends.AsyncStreamResponse, last_event_id: str
    ) -> None:
        """Begin to parse the body of a new response."""
        self._response = StreamInfo(
            status_code=stream_response.status_code,
            headers=stream_response.headers,
            request_method=stream_response.request_method,
            request_url=stream_response.request_url,
        )
        # Exceptions need a Response, and the body of a stream is not kept.
        self._error_response = stream_response.to_response(b"")
        self._parser = self._new_parser(self._error_response, last_event_id)
        self._items: typing.Iterator[_T] = iter(())
        # A 204 response has no body, so it has no sentinel or content type either.
        self._body_ended = stream_response.status_code == 204

    @property
    def response(self) -> StreamInfo:
        """The status, headers and request of this stream. After a reconnection, those of the new response."""
        return self._response

    @property
    def last_event_id(self) -> str:
        """The last event ID that the server sent. Always empty for a stream of lines."""
        return self._parser.last_event_id

    def _next_item(self) -> typing.Any:
        """The next item of the chunks that have arrived, or _END."""
        return next(self._items, _END)

    @property
    def _finished(self) -> bool:
        return self._body_ended or self._parser.finished

    def _receive(self, chunk: bytes | None) -> None:
        if chunk is None:
            self._body_ended = True
            self._items = self._parser.end()
            if self._reconnection is not None and not self._parser.finished:
                raise errors.StreamConnectionError(self._error_response, "The server closed the connection")
        else:
            self._tries = 0
            self._items = self._parser.feed(chunk)

    def _next_delay(self, error: http_response.APIException) -> float:
        """The seconds to wait before the next try to connect. Raises the error if there are no more tries."""
        reconnection = self._reconnection
        if reconnection is None or (reconnection.max_tries is not None and self._tries >= reconnection.max_tries):
            raise error
        if self._parser.reconnection_time is not None:
            self._delay = min(self._parser.reconnection_time, _MAX_SERVER_DELAY_MS) / 1000
        backoff = 0.0
        if self._tries:
            # Failed tries need a wait even if the delay is 0.
            backoff = min(max(self._delay, _MIN_BACKOFF_SECONDS) * 2 ** min(self._tries, 10), _MAX_BACKOFF_SECONDS)
        self._tries += 1
        return max(self._delay, backoff)

    def _failed_try(self, error: Exception) -> http_response.APIException:
        """The error of a try to connect that failed. Raises it if another try can't help."""
        if not isinstance(error, http_response.APIException):
            connection_error = self._connection_error(error)
            connection_error.__cause__ = error
            if isinstance(error, UnicodeError):
                # Most HTTP libraries refuse a last event ID that is not ASCII.
                raise connection_error
            return connection_error
        if isinstance(error, http_response.HTTPStatusError) and (
            error.response.status_code >= 500 or error.response.status_code in (408, 429)
        ):
            return error
        raise error

    def _connection_error(self, error: Exception) -> errors.StreamConnectionError:
        if self._backend.is_timeout(error):
            return errors.StreamTimeout(
                self._error_response,
                "Nothing arrived within the read timeout. Set a longer one with "
                "BaseConfig(timeout=...), or SSE(read_timeout=...) for server-sent events",
            )
        return errors.StreamConnectionError(
            self._error_response, f"The connection failed while reading the stream: {error!r}"
        )

    def _warn_if_open(self) -> None:
        if not self._closed:
            warnings.warn(
                f"{type(self).__name__} of {self._error_response.request_method} request was not closed. "
                "Read it to the end, or use it as a context manager.",
                ResourceWarning,
                stacklevel=3,
                source=self,
            )


class Stream(_BaseStream[_T], typing.Iterator[_T]):
    """The items of a streaming response, as they arrive.

    It closes itself at the end of the stream or if reading fails. Use it as a context
    manager, or call close(), if you may stop before that. Iteration ends after close().
    """

    def __init__(
        self,
        owner: contextlib.ExitStack,
        backend: backends.HTTPBackend,
        stream_response: backends.StreamResponse,
        new_parser: ParserFactory,
        reconnection: Reconnection[SyncConnection] | None = None,
    ) -> None:
        # Set by close(), to stop a wait before a reconnection in another thread
        self._closing = threading.Event()
        super().__init__(backend, stream_response, new_parser, reconnection)
        self._owner = owner
        self._chunks = stream_response.chunks

    def __iter__(self) -> typing.Self:
        return self

    def __next__(self) -> _T:
        if self._closed:
            raise StopIteration
        try:
            while (item := self._next_item()) is _END and not self._finished:
                self._advance()
        except BaseException as error:
            if self._closed and isinstance(error, Exception):
                # close() in another thread is what made the read fail.
                raise StopIteration from None
            self.close()
            raise
        if item is _END:
            self.close()
            raise StopIteration
        return item

    def _advance(self) -> None:
        try:
            self._receive(self._read())
        except (errors.StreamConnectionError, errors.StreamIncomplete) as error:
            if self._reconnection is None or self._closed:
                raise
            self._reconnect(self._reconnection, error)

    def _reconnect(self, reconnection: Reconnection[SyncConnection], error: http_response.APIException) -> None:
        with contextlib.suppress(Exception):
            self._owner.close()
        while True:
            if self._closing.wait(self._next_delay(error)):
                raise error
            try:
                self._owner, response = reconnection.connect(self.last_event_id)
            except Exception as failure:
                error = self._failed_try(failure)
                continue
            if self._closed:
                # close() may have run too early to see the new connection.
                self._owner.close()
                raise error
            self._start(response, self.last_event_id)
            self._chunks = response.chunks
            return

    def _read(self) -> bytes | None:
        try:
            return next(self._chunks, None)
        except Exception as error:
            raise self._connection_error(error) from error

    def close(self) -> None:
        """Close the response. Does nothing if it is closed already."""
        if not self._closed:
            self._closed = True
            self._closing.set()
            self._owner.close()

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
        try:
            self._warn_if_open()
        finally:
            self.close()


class AsyncStream(_BaseStream[_T], typing.AsyncIterator[_T]):
    """The items of a streaming response, as they arrive.

    It closes itself at the end of the stream or if reading fails. Use it as a context
    manager, or call aclose(), if you may stop before that. Iteration ends after aclose(),
    also for a task that is waiting for the next item.

    A stream that is garbage collected while it is open can't await its own closing. The
    event loop closes the connection later, or not at all if the loop has stopped.
    """

    def __init__(
        self,
        owner: contextlib.AsyncExitStack,
        backend: backends.HTTPBackend,
        stream_response: backends.AsyncStreamResponse,
        new_parser: ParserFactory,
        reconnection: Reconnection[typing.Awaitable[AsyncConnection]] | None = None,
    ) -> None:
        super().__init__(backend, stream_response, new_parser, reconnection)
        self._owner = owner
        self._chunks = stream_response.chunks
        self._reading = False
        self._reader: asyncio.Task[typing.Any] | None = None
        # Set by aclose() when it interrupts a reader in another task.
        self._reader_left: asyncio.Event | None = None

    def __aiter__(self) -> typing.Self:
        return self

    async def __anext__(self) -> _T:
        if self._closed:
            raise StopAsyncIteration
        if self._reading:
            raise RuntimeError("Another task is reading this stream.")
        self._reading = True
        self._reader = current_task()
        try:
            while (item := self._next_item()) is _END and not self._finished:
                await self._advance()
        except BaseException:
            if self._reader_left is not None:
                self._forget_interruption()
                raise StopAsyncIteration from None
            await self.aclose()
            raise
        finally:
            self._reading = False
            self._reader = None
            if self._reader_left is not None:
                self._reader_left.set()
        if item is _END:
            await self.aclose()
            raise StopAsyncIteration
        return item

    async def _advance(self) -> None:
        try:
            self._receive(await self._read())
        except (errors.StreamConnectionError, errors.StreamIncomplete) as error:
            if self._reconnection is None or self._closed:
                raise
            await self._reconnect(self._reconnection, error)

    async def _reconnect(
        self, reconnection: Reconnection[typing.Awaitable[AsyncConnection]], error: http_response.APIException
    ) -> None:
        with contextlib.suppress(Exception):
            await self._owner.aclose()
        while True:
            await asyncio.sleep(self._next_delay(error))
            try:
                self._owner, response = await reconnection.connect(self.last_event_id)
            except Exception as failure:
                error = self._failed_try(failure)
                continue
            self._start(response, self.last_event_id)
            self._chunks = response.chunks
            return

    async def _read(self) -> bytes | None:
        try:
            return await anext(self._chunks, None)
        except Exception as error:
            raise self._connection_error(error) from error

    def _forget_interruption(self) -> None:
        """Take back the cancellation from aclose(). If the task is also cancelled by others, that still counts."""
        if self._reader is not None and self._reader.uncancel() > 0:
            raise asyncio.CancelledError

    async def aclose(self) -> None:
        """Close the response. Does nothing if it is closed already."""
        if self._closed:
            return
        self._closed = True
        try:
            if self._reader is not None and self._reader is not current_task():
                self._reader_left = asyncio.Event()
                self._reader.cancel()
                await self._reader_left.wait()
        finally:
            await self._owner.aclose()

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


def current_task() -> asyncio.Task[typing.Any] | None:
    """The current asyncio task, or None in another event loop such as trio."""
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None

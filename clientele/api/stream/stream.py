"""The objects that streamed functions return."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import types
import typing
import warnings

from clientele.api.stream import errors
from clientele.http import backends
from clientele.http import response as http_response

_T = typing.TypeVar("_T")
_END: typing.Any = object()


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
        """True if the stream ended before the body did."""

    @property
    def last_event_id(self) -> str: ...

    def feed(self, chunk: bytes) -> typing.Iterator[_T]: ...

    def end(self) -> typing.Iterator[_T]:
        """The items that are left when the body ends."""


ParserFactory = typing.Callable[[http_response.Response], BodyParser[typing.Any]]


class _BaseStream(typing.Generic[_T]):
    """State that Stream and AsyncStream share. Nothing here reads from the network."""

    # A class attribute, so that __del__ also works if __init__ did not finish
    _closed = True

    def __init__(
        self,
        backend: backends.HTTPBackend,
        stream_response: backends.StreamResponse | backends.AsyncStreamResponse,
        new_parser: ParserFactory,
    ) -> None:
        self._backend = backend
        self._response = StreamInfo(
            status_code=stream_response.status_code,
            headers=stream_response.headers,
            request_method=stream_response.request_method,
            request_url=stream_response.request_url,
        )
        # Exceptions need a Response, and the body of a stream is not kept.
        self._error_response = stream_response.to_response(b"")
        self._parser = new_parser(self._error_response)
        self._items: typing.Iterator[_T] = iter(())
        # A 204 response has no body, so it has no sentinel or content type either.
        self._body_ended = stream_response.status_code == 204
        self._closed = False

    @property
    def response(self) -> StreamInfo:
        """The status, headers and request of this stream."""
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
        else:
            self._items = self._parser.feed(chunk)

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
    ) -> None:
        super().__init__(backend, stream_response, new_parser)
        self._owner = owner
        self._chunks = stream_response.chunks

    def __iter__(self) -> typing.Self:
        return self

    def __next__(self) -> _T:
        if self._closed:
            raise StopIteration
        try:
            while (item := self._next_item()) is _END and not self._finished:
                self._receive(self._read())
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

    def _read(self) -> bytes | None:
        try:
            return next(self._chunks, None)
        except Exception as error:
            raise self._connection_error(error) from error

    def close(self) -> None:
        """Close the response. Does nothing if it is closed already."""
        if not self._closed:
            self._closed = True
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
    ) -> None:
        super().__init__(backend, stream_response, new_parser)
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
                self._receive(await self._read())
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

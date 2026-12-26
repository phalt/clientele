from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
import typing
import warnings

import pydantic

from clientele.http import backends, response

_QUEUE_RESPONSE_STREAM_DEPRECATION = (
    "Streaming a response queued with FakeHTTPBackend.queue_response() is deprecated; use queue_stream() instead."
)

# Frames inside clientele and the standard library (contextlib, asyncio) sit between the
# user's call and the warning; skipping them points the warning at the user's code.
_INTERNAL_PREFIXES = (
    os.path.dirname(os.path.dirname(__file__)) + os.sep,
    os.path.dirname(contextlib.__file__) + os.sep,
)


def _warn_queue_response_stream() -> None:
    if sys.version_info >= (3, 12):
        warnings.warn(_QUEUE_RESPONSE_STREAM_DEPRECATION, DeprecationWarning, skip_file_prefixes=_INTERNAL_PREFIXES)
    else:
        warnings.warn(_QUEUE_RESPONSE_STREAM_DEPRECATION, DeprecationWarning, stacklevel=2)


@dataclasses.dataclass(frozen=True, slots=True)
class _QueuedStream:
    chunks: tuple[bytes, ...]
    status_code: int
    headers: dict[str, str]


@dataclasses.dataclass(slots=True)
class FakeWebSocket:
    """A WebSocket of FakeHTTPBackend.queue_websocket, with what the client did.

    Attributes:
        sent: The messages that the client sent, as they would be on the network
        close_code: The code that the client closed the socket with, or None if it is open or the
            server closed it first
    """

    sent: list[str | bytes] = dataclasses.field(default_factory=list)
    close_code: int | None = None


class _FakeConnection:
    """Implements backends.WebSocketConnection."""

    def __init__(
        self, messages: typing.Iterable[str | bytes | Exception], end: backends.CloseFrame, record: FakeWebSocket
    ) -> None:
        self._messages = iter(messages)
        self._end = end
        self._ended = False
        self._record = record

    def send(self, data: str | bytes) -> None:
        self._record.sent.append(data)

    def receive(self, timeout: float | None = None) -> str | bytes | backends.CloseFrame:
        message = next(self._messages, self._end)
        if isinstance(message, Exception):
            self._ended = True
            raise message
        self._ended = isinstance(message, backends.CloseFrame)
        return message

    def close(self, code: int, reason: str) -> None:
        if not self._ended:
            self._record.close_code = code


class _AsyncFakeConnection:
    """Implements backends.AsyncWebSocketConnection."""

    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def send(self, data: str | bytes) -> None:
        self._connection.send(data)

    async def receive(self) -> str | bytes | backends.CloseFrame:
        return self._connection.receive()

    async def close(self, code: int, reason: str) -> None:
        self._connection.close(code, reason)


@dataclasses.dataclass(frozen=True, slots=True)
class _QueuedWebSocket:
    connection: _FakeConnection
    subprotocol: str | None


def _message_data(message: typing.Any) -> str | bytes | Exception:
    if isinstance(message, (str, bytes, Exception)):
        return message
    if isinstance(message, pydantic.BaseModel):
        return message.model_dump_json(by_alias=True)
    return json.dumps(message)


def _most_specific_first(paths: typing.Iterable[str]) -> list[str]:
    """Order queued paths so a request to `/users/99` gets the response for `/users/99`, not for `/users`."""
    return sorted(paths, key=lambda path: len(path), reverse=True)


class FakeHTTPBackend(backends.HTTPBackend):
    """Fake HTTP backend for testing and demonstration.

    This backend doesn't make real HTTP requests. Instead, it stores
    all requests made and returns configurable fake responses.

    This is useful for:
    - Testing clientele integrations without hitting real APIs
    - Demonstrating how to build custom HTTP backends
    - Unit testing API clients

    Args:
        default_response: Default Response object to return if no queued response matches.
                          If not provided, returns a 200 OK with empty content.

    Example:
        >>> fake_backend = FakeHTTPBackend(
        ...     default_response=Response(
        ...         status_code=200,
        ...         content=b'{"message": "success"}',
        ...         headers={"content-type": "application/json"},
        ...     )
        ... )
        >>> config = Config(http_backend=fake_backend)
        >>> client = APIClient(config=config)
        >>> # Make requests - they'll be stored but not sent
        >>> # Check what was requested:
        >>> fake_backend.requests
    """

    def __init__(
        self,
        default_response: response.Response | None = None,
    ) -> None:
        if default_response is None:
            default_response = response.Response(
                status_code=200,
                content=b"",
                headers={"content-type": "application/json"},
            )
        self.default_response = default_response

        # Storage for captured requests
        self.requests: list[dict[str, typing.Any]] = []

        # Map request paths to lists of Response objects (FIFO queue per path)
        self._response_map: dict[str, list[response.Response]] = {}

        # Map request paths to queued streaming responses (FIFO queue per path)
        self._stream_map: dict[str, list[_QueuedStream]] = {}

        # Map request paths to queued WebSockets (FIFO queue per path)
        self._websocket_map: dict[str, list[_QueuedWebSocket]] = {}

        # Map request paths to lists of Exceptions (FIFO queue per path)
        self._error_map: dict[str, list[Exception]] = {}

    def build_client(self) -> None:
        """Return None as no real client is needed."""
        return None

    def build_async_client(self) -> None:
        """Return None as no real client is needed."""
        return None

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        """Convert a response to generic Response.

        For FakeHTTPBackend, the response is already in the generic format,
        so this is a no-op that just returns the input.

        Args:
            native_response: A clientele.http.Response object

        Returns:
            The same Response object
        """
        # FakeHTTPBackend already creates generic Response objects,
        # so no conversion needed
        return native_response

    def queue_response(
        self,
        path: str,
        response_obj: response.Response,
    ) -> None:
        """Queue a specific response for a request path.

        Responses are consumed in FIFO order for each path.

        Args:
            path: The request path (e.g., "/users/{user_id}")
            response_obj: A Response object to queue
        """
        if path not in self._response_map:
            self._response_map[path] = []
        self._response_map[path].append(response_obj)

    def queue_stream(
        self,
        path: str,
        chunks: typing.Sequence[bytes | str],
        *,
        status_code: int = 200,
        headers: typing.Mapping[str, str] | None = None,
    ) -> None:
        """Queue a streaming response for a request path.

        Each chunk is delivered separately, exactly as given, so tests can
        control where chunk boundaries fall. str chunks are encoded as UTF-8.
        Streams are consumed in FIFO order for each path.

        Args:
            path: The request path (e.g., "/events")
            chunks: The response body, as the chunks a server would send
            status_code: HTTP status code of the response
            headers: Response headers
        """
        queued = _QueuedStream(
            chunks=tuple(chunk.encode("utf-8") if isinstance(chunk, str) else chunk for chunk in chunks),
            status_code=status_code,
            headers=dict(headers or {}),
        )
        self._stream_map.setdefault(path, []).append(queued)

    def queue_error(self, path: str, error: Exception) -> None:
        """Queue an error to raise for requests to a path.

        Errors are consumed FIFO, same as responses.
        Errors take priority over queued responses.

        Args:
            path: URL path pattern to match
            error: Exception instance to raise
        """
        if path not in self._error_map:
            self._error_map[path] = []
        self._error_map[path].append(error)

    def queue_websocket(
        self,
        path: str,
        messages: typing.Sequence[str | bytes | dict[str, typing.Any] | pydantic.BaseModel | Exception] = (),
        *,
        close_code: int = 1000,
        close_reason: str = "",
        subprotocol: str | None = None,
    ) -> FakeWebSocket:
        """Queue a WebSocket for a request path.

        The client receives the messages, and then the server closes the socket. To refuse the
        handshake, use `queue_response` with an error status. For a handshake that can't connect, use
        `queue_error`. WebSockets are consumed in FIFO order for each path.

        Args:
            path: The request path (e.g., "/rooms/general")
            messages: What the server sends. A dict or a model is sent as JSON, a str as text, and bytes
                as a binary message. An exception is raised, as if the connection failed there.
            close_code: The code that the server closes the socket with
            close_reason: The text that comes with the code
            subprotocol: The subprotocol that the server chooses

        Returns:
            A record of what the client sent, and how it closed the socket
        """
        record = FakeWebSocket()
        end = backends.CloseFrame(close_code, close_reason)
        connection = _FakeConnection([_message_data(message) for message in messages], end, record)
        self._websocket_map.setdefault(path, []).append(_QueuedWebSocket(connection, subprotocol))
        return record

    def _get_next_error(self, url: str) -> Exception | None:
        """Get next queued error for URL, or None."""
        for path in _most_specific_first(self._error_map):
            if path in url:
                errors = self._error_map[path]
                if errors:
                    return errors.pop(0)
        return None

    def _get_next_response(self, url: str) -> response.Response | None:
        """Get the next response for the given URL path or None if no queued responses.

        Args:
            url: The request URL

        Returns:
            A Response object if one is queued for this URL, otherwise None
        """
        # Try to find a matching path in the response map
        for path in _most_specific_first(self._response_map):
            if path in url:
                responses = self._response_map[path]
                if responses:
                    return responses.pop(0)
        return None

    def _create_response(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Create a fake generic Response object."""
        # Capture the request
        request_details: dict[str, typing.Any] = {
            "method": method,
            "url": url,
            "kwargs": kwargs,
        }

        # Try to get a queued response for this URL
        queued_response = self._get_next_response(url)
        if queued_response is not None:
            request_details["response"] = queued_response
            self.requests.append(request_details)
            return queued_response

        # Return the default response
        resp = response.Response(
            status_code=self.default_response.status_code,
            content=self.default_response.content,
            headers=self.default_response.headers.copy(),
            request_method=method,
            request_url=url,
        )
        request_details["response"] = resp
        self.requests.append(request_details)
        return resp

    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Capture request and return a fake response synchronously.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (stored but not used)

        Returns:
            A generic clientele.http.Response object

        Raises:
            Exception: If an error is queued for this URL path
        """
        # Check for queued error FIRST (errors take priority)
        error = self._get_next_error(url)
        if error is not None:
            self.requests.append(
                {
                    "method": method,
                    "url": url,
                    "kwargs": kwargs,
                    "error": error,
                }
            )
            raise error

        return self._create_response(method, url, **kwargs)

    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Capture request and return a fake response asynchronously.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (stored but not used)

        Returns:
            A generic clientele.http.Response object

        Raises:
            Exception: If an error is queued for this URL path
        """
        # Check for queued error FIRST (errors take priority)
        error = self._get_next_error(url)
        if error is not None:
            self.requests.append(
                {
                    "method": method,
                    "url": url,
                    "kwargs": kwargs,
                    "error": error,
                }
            )
            raise error

        return self._create_response(method, url, **kwargs)

    def close(self) -> None:
        """No-op: FakeHTTPBackend has no resources to close."""
        pass

    async def aclose(self) -> None:
        """No-op: FakeHTTPBackend has no resources to close."""
        pass

    def reset(self) -> None:
        """Clear all captured requests, queued responses, and errors."""
        self.requests.clear()
        self._response_map.clear()
        self._stream_map.clear()
        self._websocket_map.clear()
        self._error_map.clear()

    def _get_next_stream(self, url: str) -> _QueuedStream:
        """Get the next queued stream for the URL.

        Falls back to a queued Response (deprecated), then to an empty 200 stream.
        """
        for path in _most_specific_first(self._stream_map):
            if path in url:
                streams = self._stream_map[path]
                if streams:
                    return streams.pop(0)

        queued_response = self._get_next_response(url)
        if queued_response is not None:
            _warn_queue_response_stream()
            return _QueuedStream(
                chunks=(queued_response.content or queued_response.text.encode("utf-8"),),
                status_code=queued_response.status_code,
                headers=dict(queued_response.headers),
            )

        return _QueuedStream(chunks=(), status_code=200, headers={})

    def _record_stream_request(
        self,
        method: str,
        url: str,
        kwargs: dict[str, typing.Any],
        read_timeout: float | None | backends.Unset,
    ) -> _QueuedStream:
        request_details: dict[str, typing.Any] = {"method": method, "url": url, "kwargs": kwargs, "streaming": True}
        if read_timeout is not backends.UNSET:
            request_details["read_timeout"] = read_timeout
        self.requests.append(request_details)
        # Errors take priority, as they do for requests that don't stream.
        error = self._get_next_error(url)
        if error is not None:
            request_details["error"] = error
            raise error
        return self._get_next_stream(url)

    @contextlib.contextmanager
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.Generator[backends.StreamResponse, None, None]:
        """Open a fake synchronous stream from the next queued stream for the URL."""
        queued = self._record_stream_request(method, url, kwargs, read_timeout)
        yield backends.StreamResponse(
            status_code=queued.status_code,
            headers=dict(queued.headers),
            request_method=method,
            request_url=url,
            chunks=iter(queued.chunks),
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
        """Open a fake asynchronous stream from the next queued stream for the URL."""
        queued = self._record_stream_request(method, url, kwargs, read_timeout)

        async def chunks() -> typing.AsyncGenerator[bytes, None]:
            for chunk in queued.chunks:
                yield chunk

        yield backends.AsyncStreamResponse(
            status_code=queued.status_code,
            headers=dict(queued.headers),
            request_method=method,
            request_url=url,
            chunks=chunks(),
        )

    def _next_websocket(self, url: str, kwargs: dict[str, typing.Any]) -> _QueuedWebSocket | response.Response:
        """The next queued WebSocket or refusal for the URL, or a socket that closes at once."""
        request_details: dict[str, typing.Any] = {"method": "GET", "url": url, "kwargs": kwargs, "websocket": True}
        self.requests.append(request_details)
        error = self._get_next_error(url)
        if error is not None:
            request_details["error"] = error
            raise error
        for path in _most_specific_first(self._websocket_map):
            if path in url and self._websocket_map[path]:
                return self._websocket_map[path].pop(0)
        if (refusal := self._get_next_response(url)) is not None:
            return refusal
        return _QueuedWebSocket(_FakeConnection((), backends.CloseFrame(1000), FakeWebSocket()), None)

    @contextlib.contextmanager
    def open_sync_websocket(
        self,
        url: str,
        **kwargs: typing.Any,
    ) -> typing.Generator[backends.WebSocketResponse, None, None]:
        """Open a fake synchronous WebSocket from the next queued one for the URL."""
        queued = self._next_websocket(url, kwargs)
        yield backends.WebSocketResponse(
            **_handshake_answer(queued, url),
            connection=queued.connection if isinstance(queued, _QueuedWebSocket) else None,
        )

    @contextlib.asynccontextmanager
    async def open_async_websocket(
        self,
        url: str,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncWebSocketResponse, None]:
        """Open a fake asynchronous WebSocket from the next queued one for the URL."""
        queued = self._next_websocket(url, kwargs)
        yield backends.AsyncWebSocketResponse(
            **_handshake_answer(queued, url),
            connection=_AsyncFakeConnection(queued.connection) if isinstance(queued, _QueuedWebSocket) else None,
        )


def _handshake_answer(queued: _QueuedWebSocket | response.Response, url: str) -> dict[str, typing.Any]:
    answer: dict[str, typing.Any] = {"request_method": "GET", "request_url": url}
    if isinstance(queued, _QueuedWebSocket):
        return {**answer, "status_code": 101, "headers": {}, "subprotocol": queued.subprotocol}
    return {
        **answer,
        "status_code": queued.status_code,
        "headers": queued.headers,
        "content": queued.content or queued.text.encode(),
    }

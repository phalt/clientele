from __future__ import annotations

import abc
import dataclasses
import decimal
import email.message
import enum
import typing
from collections import abc as collections_abc

from clientele.http import response as http_response


class Unset(enum.Enum):
    """The type of UNSET, for parameters where None has its own meaning."""

    UNSET = "UNSET"


UNSET: typing.Final = Unset.UNSET


class Headers(collections_abc.Mapping[str, str]):
    """Read-only response headers. Lookup ignores case; iteration keeps the names as they were received."""

    __slots__ = ("_items",)

    def __init__(self, headers: typing.Mapping[str, str]) -> None:
        self._items = {name.lower(): (name, value) for name, value in headers.items()}

    def __getitem__(self, name: str) -> str:
        return self._items[name.lower()][1]

    def __iter__(self) -> typing.Iterator[str]:
        return (name for name, _ in self._items.values())

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"Headers({dict(self)!r})"


@dataclasses.dataclass(frozen=True, slots=True)
class StreamResponse:
    """An open, unread streaming HTTP response returned by a synchronous backend.

    Backends report the status and headers as received and expose the body
    as raw byte chunks. They do not raise on error statuses or split the body
    into lines; clientele.api does both.

    Attributes:
        status_code: HTTP status code
        headers: Response headers, as any mapping. Stored as Headers, so lookup ignores case
        request_method: HTTP method of the request
        request_url: Full URL of the request
        chunks: The response body as it arrives, unmodified
    """

    status_code: int
    headers: typing.Mapping[str, str]
    request_method: str
    request_url: str
    chunks: typing.Iterator[bytes]

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", Headers(self.headers))

    def to_response(self, content: bytes) -> http_response.Response:
        """Build a buffered Response from this stream's metadata and its body."""
        return _buffered_response(self, content)


@dataclasses.dataclass(frozen=True, slots=True)
class AsyncStreamResponse:
    """An open, unread streaming HTTP response returned by an asynchronous backend.

    The asynchronous counterpart of StreamResponse: chunks is an async iterator.
    """

    status_code: int
    headers: typing.Mapping[str, str]
    request_method: str
    request_url: str
    chunks: typing.AsyncIterator[bytes]

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", Headers(self.headers))

    def to_response(self, content: bytes) -> http_response.Response:
        """Build a buffered Response from this stream's metadata and its body."""
        return _buffered_response(self, content)


@dataclasses.dataclass(frozen=True, slots=True)
class CloseFrame:
    """The end of a WebSocket: why the server closed it, or why the backend had to.

    Attributes:
        code: The close code. 1005 means that the server gave none
        reason: The text that came with the code
    """

    code: int
    reason: str = ""


class WebSocketConnection(typing.Protocol):
    """An open WebSocket of a synchronous backend. It carries text and binary messages, and doesn't parse them.

    One thread receives at a time. Any thread can send or close, also while another receives. If the
    connection is lost, the methods raise an exception of any type. clientele.api converts it.
    """

    def send(self, data: str | bytes) -> None:
        """Send a text message for a str, and a binary message for bytes."""

    def receive(self, timeout: float | None = None) -> str | bytes | CloseFrame:
        """Wait for the next whole message, or the end.

        Raises:
            TimeoutError: If there is none within `timeout` seconds. The connection stays usable.
        """

    def close(self, code: int, reason: str) -> None:
        """Do the closing handshake, for a few seconds at most. A thread that receives must then stop."""


class AsyncWebSocketConnection(typing.Protocol):
    """An open WebSocket of an asynchronous backend. The asynchronous counterpart of WebSocketConnection."""

    async def send(self, data: str | bytes) -> None:
        """Send a text message for a str, and a binary message for bytes."""

    async def receive(self) -> str | bytes | CloseFrame:
        """Wait for the next whole message, or the end. If it is cancelled, no message is lost."""

    async def close(self, code: int, reason: str) -> None:
        """Do the closing handshake, for a few seconds at most. A task that receives must then stop."""


@dataclasses.dataclass(frozen=True, slots=True)
class WebSocketResponse:
    """The answer to a WebSocket handshake, returned by a synchronous backend.

    Attributes:
        status_code: HTTP status code: 101 if the server accepted
        headers: Response headers, as any mapping. Stored as Headers, so lookup ignores case
        request_method: HTTP method of the request
        request_url: Full URL of the request
        connection: The open WebSocket, or None if the server refused
        subprotocol: The subprotocol that the server chose
        content: The body of the response if the server refused, or as much of it as the backend can get
    """

    status_code: int
    headers: typing.Mapping[str, str]
    request_method: str
    request_url: str
    connection: WebSocketConnection | None
    subprotocol: str | None = None
    content: bytes = b""

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", Headers(self.headers))

    def to_response(self) -> http_response.Response:
        """Build a buffered Response, for exceptions."""
        return _buffered_response(self, self.content)


@dataclasses.dataclass(frozen=True, slots=True)
class AsyncWebSocketResponse:
    """The answer to a WebSocket handshake, returned by an asynchronous backend.

    The asynchronous counterpart of WebSocketResponse.
    """

    status_code: int
    headers: typing.Mapping[str, str]
    request_method: str
    request_url: str
    connection: AsyncWebSocketConnection | None
    subprotocol: str | None = None
    content: bytes = b""

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", Headers(self.headers))

    def to_response(self) -> http_response.Response:
        """Build a buffered Response, for exceptions."""
        return _buffered_response(self, self.content)


def _buffered_response(
    response: StreamResponse | AsyncStreamResponse | WebSocketResponse | AsyncWebSocketResponse, content: bytes
) -> http_response.Response:
    return http_response.Response(
        status_code=response.status_code,
        headers=dict(response.headers),
        content=content,
        text=decode_body(content, _charset(response.headers)),
        request_method=response.request_method,
        request_url=response.request_url,
    )


def decode_body(content: bytes, charset: str) -> str:
    """
    Decode a body with the charset that the server gave, or as UTF-8 if Python can't use it. That can be an
    unknown name, or a codec that isn't for text or has no replacement of errors (e.g. `zlib` or `idna`).
    """
    try:
        return content.decode(charset, errors="replace")
    except (LookupError, UnicodeError):
        return content.decode("utf-8", errors="replace")


def _charset(headers: typing.Mapping[str, str]) -> str:
    """Return the charset declared in Content-Type, or utf-8 if missing."""
    message = email.message.Message()
    message["content-type"] = headers.get("content-type", "")
    return message.get_content_charset("utf-8")


def join_url(base_url: str, url: str) -> str:
    """Append a request path to a base URL with one slash between them. An absolute URL is returned as it is."""
    if url.startswith(("http://", "https://")):
        return url
    if not url or url.startswith(("/", "?")):
        return base_url + url
    return f"{base_url}/{url}"


def verify_option(verify: bool | str | None) -> bool | str:
    """
    The `verify` setting for an HTTP library. Only `False` turns verification off: the libraries also
    do that for an empty string, which is what an empty `VERIFY=` environment variable gives.
    """
    return verify if verify or verify is False else True


def plain_params(params: typing.Any) -> typing.Any:
    """
    Convert query values that the HTTP libraries don't agree on to text, so every backend sends the
    same URL: a bool is `true` or `false`, and a `Decimal` keeps all its digits.
    """

    def plain(value: typing.Any) -> typing.Any:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, decimal.Decimal):
            return str(value)
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        return value

    return {name: plain(value) for name, value in params.items()} if isinstance(params, dict) else params


class HTTPBackend(abc.ABC):
    """Abstract base class for HTTP backends."""

    @abc.abstractmethod
    def build_client(self) -> typing.Any:
        """Build and return a synchronous HTTP client.

        Returns:
            A client object suitable for making synchronous requests.
        """

    @abc.abstractmethod
    def build_async_client(self) -> typing.Any:
        """Build and return an asynchronous HTTP client.

        Returns:
            A client object suitable for making asynchronous requests.
        """

    @staticmethod
    @abc.abstractmethod
    def convert_to_response(native_response: typing.Any) -> http_response.Response:
        """Convert a native HTTP response to a generic clientele Response.

        Each backend must implement this to convert their library's response
        object (e.g., httpx.Response, requests.Response) to the generic
        clientele.http.Response format.

        Args:
            native_response: The native response object from the HTTP library

        Returns:
            A generic clientele.http.Response object
        """

    @abc.abstractmethod
    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> http_response.Response:
        """Send a synchronous HTTP request.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, data, etc.)

        Returns:
            A generic clientele.http.Response object
        """

    @abc.abstractmethod
    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> http_response.Response:
        """Send an asynchronous HTTP request.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, data, etc.)

        Returns:
            A generic clientele.http.Response object
        """

    @abc.abstractmethod
    def close(self) -> None:
        """Close the synchronous HTTP client and release resources."""

    @abc.abstractmethod
    async def aclose(self) -> None:
        """Asynchronously close the async HTTP client and release resources."""

    @abc.abstractmethod
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | Unset = UNSET,
        **kwargs: typing.Any,
    ) -> typing.ContextManager[StreamResponse]:
        """Open a synchronous streaming request.

        Returns a context manager. Entering it sends the request and yields a
        StreamResponse once the status and headers have arrived; the body is
        read lazily through StreamResponse.chunks. Exiting it closes the
        response.

        Implementations must not raise on 4xx/5xx statuses, must not buffer or
        split the body, and must close the response on exit even if the body
        was not fully read. clientele.api checks the status and parses the body.

        A backend that cannot stream synchronously should raise
        NotImplementedError from this method.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            read_timeout: Seconds to wait for the response headers and for each read of the
                body. None means no limit. UNSET means the backend's own timeout. Other
                limits, such as connecting, always use the backend's own timeout.
            **kwargs: Additional request parameters (headers, params, json, data, etc.)
        """

    @abc.abstractmethod
    def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | Unset = UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncContextManager[AsyncStreamResponse]:
        """Open an asynchronous streaming request.

        The asynchronous counterpart of open_sync_stream: returns an async
        context manager that yields an AsyncStreamResponse.

        A backend that cannot stream asynchronously should raise
        NotImplementedError from this method.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            read_timeout: Seconds to wait for the response headers and for each read of the
                body. None means no limit. UNSET means the backend's own timeout. Other
                limits, such as connecting, always use the backend's own timeout.
            **kwargs: Additional request parameters (headers, params, json, data, etc.)
        """

    def open_sync_websocket(
        self,
        url: str,
        *,
        subprotocols: typing.Sequence[str] = (),
        max_message_size: int | None = None,
        ping_interval: float | None = None,
        **kwargs: typing.Any,
    ) -> typing.ContextManager[WebSocketResponse]:
        """Open a synchronous WebSocket. Optional: the default raises NotImplementedError.

        Returns a context manager. Entering it does the handshake, within the backend's own
        timeout, and yields a WebSocketResponse. Exiting it closes the connection without the
        closing handshake, if WebSocketConnection.close was not called.

        Implementations must not raise if the server refuses. They return its status, and no
        connection. clientele.api checks the status and parses the messages.

        Args:
            url: URL to request, with the same rules as for send_sync_request
            subprotocols: The subprotocols to offer, with the preferred one first
            max_message_size: The most bytes in one received message. A larger one closes the
                connection with code 1009, and receive returns that CloseFrame. None means no limit
            ping_interval: Send a ping if nothing arrives for this number of seconds while
                receiving, and fail if nothing arrives in the same time again. None sends no pings
            **kwargs: Additional request parameters (headers, params)
        """
        raise self._no_websockets("sync")

    def open_async_websocket(
        self,
        url: str,
        *,
        subprotocols: typing.Sequence[str] = (),
        max_message_size: int | None = None,
        ping_interval: float | None = None,
        **kwargs: typing.Any,
    ) -> typing.AsyncContextManager[AsyncWebSocketResponse]:
        """Open an asynchronous WebSocket. Optional: the default raises NotImplementedError.

        The asynchronous counterpart of open_sync_websocket.
        """
        raise self._no_websockets("async")

    def _no_websockets(self, kind: str) -> NotImplementedError:
        return NotImplementedError(
            f"{type(self).__name__} does not support WebSockets in {kind} functions. Use a second APIClient "
            "with the default backend, HttpxHTTPBackend, for them."
        )

    def is_timeout(self, error: Exception) -> bool:
        """True if an error from reading a stream means that nothing arrived within the read timeout.

        clientele.api raises StreamTimeout for these, and StreamConnectionError for all others.
        Override it if the HTTP library's timeout is not a TimeoutError.
        """
        return isinstance(error, TimeoutError)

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


def _buffered_response(stream_response: StreamResponse | AsyncStreamResponse, content: bytes) -> http_response.Response:
    return http_response.Response(
        status_code=stream_response.status_code,
        headers=dict(stream_response.headers),
        content=content,
        text=decode_body(content, _charset(stream_response.headers)),
        request_method=stream_response.request_method,
        request_url=stream_response.request_url,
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

    def is_timeout(self, error: Exception) -> bool:
        """True if an error from reading a stream means that nothing arrived within the read timeout.

        clientele.api raises StreamTimeout for these, and StreamConnectionError for all others.
        Override it if the HTTP library's timeout is not a TimeoutError.
        """
        return isinstance(error, TimeoutError)

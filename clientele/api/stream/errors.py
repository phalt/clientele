"""Exceptions for streams. clientele.api.exceptions re-exports them."""

from __future__ import annotations

from clientele.api.stream import sse
from clientele.http import response as http_response


class StreamError(http_response.APIException):
    """A streamed response could not be read to its end.

    `response` has the status and headers of the stream. Its body is empty, except in
    UnexpectedContentType.
    """


class UnexpectedContentType(StreamError):
    """The response of an SSE function is not text/event-stream. `response` has the first 4 KiB of the body."""


class StreamValidationError(StreamError):
    """An event does not match the item type of the stream. `__cause__` is the pydantic.ValidationError.

    Attributes:
        event: The event as the server sent it
    """

    def __init__(self, response: http_response.Response, reason: str, event: sse.ServerSentEvent) -> None:
        super().__init__(response, reason)
        self.event = event


class EventTooLarge(StreamError):
    """An event is larger than SSE(max_event_size=...)."""


class LineTooLarge(StreamError):
    """A line is larger than Lines(max_line_size=...)."""


class StreamIncomplete(StreamError):
    """The body ended before the sentinel that SSE(sentinel=...) sets."""


class StreamConnectionError(StreamError):
    """The connection failed while reading a stream. `__cause__` is the exception of the HTTP library."""


class StreamTimeout(StreamConnectionError):
    """Nothing arrived within the read timeout."""

"""Exceptions for the clientele api.

They are defined beside the code that raises them: APIException and HTTPStatusError in
clientele.http.response, the errors of streams in clientele.api.stream.errors, and those of WebSockets
in clientele.api.websocket.errors.
"""

from clientele.api.stream.errors import (
    EventTooLarge,
    LineTooLarge,
    StreamConnectionError,
    StreamError,
    StreamIncomplete,
    StreamTimeout,
    StreamValidationError,
    UnexpectedContentType,
)
from clientele.api.websocket.errors import (
    WebSocketClosed,
    WebSocketConnectionError,
    WebSocketError,
    WebSocketValidationError,
)
from clientele.http.response import APIException, HTTPStatusError

__all__ = [
    "APIException",
    "EventTooLarge",
    "HTTPStatusError",
    "LineTooLarge",
    "StreamConnectionError",
    "StreamError",
    "StreamIncomplete",
    "StreamTimeout",
    "StreamValidationError",
    "UnexpectedContentType",
    "WebSocketClosed",
    "WebSocketConnectionError",
    "WebSocketError",
    "WebSocketValidationError",
]

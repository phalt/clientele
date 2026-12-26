"""Exceptions for the clientele api.

They are defined beside the code that raises them: APIException and HTTPStatusError in
clientele.http.response, and the errors of streams in clientele.api.stream.errors.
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
]

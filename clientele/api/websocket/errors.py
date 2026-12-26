"""Exceptions for WebSockets. clientele.api.exceptions re-exports them."""

from __future__ import annotations

from clientele.http import response as http_response


class WebSocketError(http_response.APIException):
    """A message could not be sent or received. `response` has the status and headers of the handshake."""


class WebSocketValidationError(WebSocketError):
    """A message does not match the type of the socket. The socket stays open.

    `__cause__` is the pydantic.ValidationError, if the message was validated as JSON.

    Attributes:
        message: The message as the server sent it
    """

    def __init__(self, response: http_response.Response, reason: str, message: str | bytes) -> None:
        super().__init__(response, reason)
        self.message = message


class WebSocketClosed(WebSocketError):
    """The socket is closed.

    Attributes:
        code: The close code. 1000 is a normal end, and 1005 means that the server gave no code
        reason: The text that came with the code
    """

    def __init__(self, response: http_response.Response, code: int, reason: str) -> None:
        explanation = f": {reason}" if reason else ""
        super().__init__(response, reason, f"The WebSocket is closed with code {code}{explanation}")
        self.code = code


class WebSocketConnectionError(WebSocketError):
    """The connection was lost, or the server stopped answering pings. `__cause__` is the original exception."""

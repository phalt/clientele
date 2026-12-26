from __future__ import annotations

import json
import re
import typing

import pydantic

from clientele import api
from clientele.api import client as api_client
from clientele.http import Response, fake_backend
from clientele.http.status_codes import codes

# Type alias for response data that can be serialized
ResponseData = dict[str, typing.Any] | typing.List[typing.Any] | str | bytes | None


def configure_client_for_testing(
    client: api_client.APIClient,
) -> fake_backend.FakeHTTPBackend:
    """Function that provides a FakeHTTPBackend for testing.

    This function takes an APIClient instance and
    configures it to use a FakeHTTPBackend.

    The function returns the FakeHTTPBackend instance so you can queue responses
    in your test.

    Args:
        client: An APIClient instance to configure with the fake backend.
    Returns:
        A FakeHTTPBackend instance configured with the client.

    """

    # Create the fake backend
    backend = fake_backend.FakeHTTPBackend()

    # Configure the client to use the fake backend
    config = client.config
    config.http_backend = backend
    client.configure(config=config)

    # Return the backend
    return backend


def _prep_content(data: ResponseData) -> bytes:
    if data is None:
        return b""
    if isinstance(data, str):
        return data.encode("utf-8")
    if isinstance(data, bytes):
        return data
    return json.dumps(data).encode("utf-8")


_EVENT_FIELDS = ("event", "data", "id", "retry")


def _event_block(event: str | dict[str, typing.Any] | api.ServerSentEvent | pydantic.BaseModel) -> str:
    """One server-sent event, as a server sends it."""
    if isinstance(event, dict):
        if unknown := event.keys() - set(_EVENT_FIELDS):
            raise TypeError(f"An event can't have the fields {sorted(unknown)}. Put JSON data in 'data'.")
        fields = event
    elif isinstance(event, (api.ServerSentEvent, api.SSEEvent)):
        fields = {name: getattr(event, name) for name in _EVENT_FIELDS}
    else:
        fields = {"data": event}

    lines = []
    if (name := fields.get("event", "message")) != "message":
        lines.append(f"event: {_one_line('event', name)}")
    if event_id := fields.get("id"):
        lines.append(f"id: {_one_line('id', event_id)}")
    if (retry := fields.get("retry")) is not None:
        lines.append(f"retry: {retry}")
    data = fields.get("data", "")
    if isinstance(data, pydantic.BaseModel):
        data = data.model_dump_json(by_alias=True)
    elif not isinstance(data, str):
        data = json.dumps(data)
    lines += [f"data: {line}" for line in re.split("\r\n|\r|\n", data)]
    return "\n".join(lines) + "\n\n"


def _one_line(field: str, value: typing.Any) -> str:
    if re.search("[\r\n\0]", str(value)):
        raise ValueError(f"The {field!r} of an event can't have line breaks or null characters: {value!r}")
    return str(value)


class ResponseFactory:
    """Factory for creating common HTTP responses.

    Simplifies creating mock responses for testing by providing
    convenience methods for common HTTP status codes.

    Example:
        >>> from clientele.testing import ResponseFactory
        >>> backend.queue_response("/users", ResponseFactory.ok([{"id": 1}]))
        >>> backend.queue_response("/users/99", ResponseFactory.not_found())
    """

    @staticmethod
    def ok(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 200 OK Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.OK,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def created(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 201 Created Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.CREATED,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def accepted(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 202 Accepted Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.ACCEPTED,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def no_content(
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 204 No Content Response."""
        return Response(
            status_code=codes.NO_CONTENT,
            headers=headers or {},
            content=b"",
        )

    @staticmethod
    def bad_request(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 400 Bad Request Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.BAD_REQUEST,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def unauthorized(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 401 Unauthorized Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.UNAUTHORIZED,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def forbidden(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 403 Forbidden Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.FORBIDDEN,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def not_found(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 404 Not Found Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.NOT_FOUND,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def internal_server_error(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 500 Internal Server Error Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.INTERNAL_SERVER_ERROR,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def unprocessable_entity(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 422 Unprocessable Entity Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.UNPROCESSABLE_ENTITY,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def service_unavailable(
        data: ResponseData = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Create a generic 503 Service Unavailable Response.

        Args:
            data: Optional JSON data to include in the response body.
        """
        return Response(
            status_code=codes.SERVICE_UNAVAILABLE,
            headers=headers or {"Content-Type": "application/json"},
            content=_prep_content(data),
        )

    @staticmethod
    def sse(*events: str | dict[str, typing.Any] | api.ServerSentEvent | pydantic.BaseModel) -> list[str]:
        """Create the chunks of a server-sent events response, for `queue_stream`. Each event is one chunk.

        Queue it with the header `content-type: text/event-stream`.

        Args:
            events: Each is a dict with `event`, `data`, `id` and `retry` (all optional), a
                ServerSentEvent, a subclass of SSEEvent, or only the data: a str or a model.
                Data that is not a str is sent as JSON.

        Example:
            >>> backend.queue_stream(
            ...     "/chat",
            ...     ResponseFactory.sse({"event": "token", "data": {"text": "Hi"}}, "[DONE]"),
            ...     headers={"content-type": "text/event-stream"},
            ... )
        """
        return [_event_block(event) for event in events]


class NetworkErrorFactory:
    """Factory for network error simulation.

    These errors simulate network-level failures that occur
    before receiving an HTTP response.

    Example:
        >>> from clientele.testing import NetworkErrorFactory
        >>> backend.queue_error("/users", NetworkErrorFactory.timeout())
    """

    @staticmethod
    def timeout(message: str = "Request timed out") -> TimeoutError:
        """Simulate a request timeout."""
        return TimeoutError(message)

    @staticmethod
    def connection_refused(message: str = "Connection refused") -> ConnectionRefusedError:
        """Simulate connection refused by server."""
        return ConnectionRefusedError(message)

    @staticmethod
    def connection_reset(message: str = "Connection reset by peer") -> ConnectionResetError:
        """Simulate connection reset during request."""
        return ConnectionResetError(message)

    @staticmethod
    def dns_failure(host: str = "unknown") -> OSError:
        """Simulate DNS resolution failure."""
        return OSError(f"Failed to resolve hostname: {host}")

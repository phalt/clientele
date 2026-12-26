"""Server-sent events (SSE) types."""

from __future__ import annotations

import dataclasses
import json
import typing

import pydantic

from clientele.http import backends


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SSE:
    """Read a streaming response as server-sent events: `streaming_response=SSE()`.

    Attributes:
        sentinel: The data of the event that ends the stream, such as "[DONE]". It is compared
            before validation and is not given to you. StreamIncomplete is raised if the body
            ends without it.
        ignore_unknown: Skip the events that no member of the discriminated union accepts,
            except those named "error". Other invalid events still raise.
        allow_json: Also accept an application/json response, and give its body as one event.
            For endpoints that answer the same request with JSON or with events, as MCP servers do.
        max_event_size: The most bytes in one event, or in a JSON response. None means no limit.
        read_timeout: Seconds to wait for the response headers and for each read of the body.
            None means no limit. The default is the timeout of the HTTP backend.
        max_reconnects: Connect again when the connection ends or fails, after the last event
            that arrived. This is the most tries in a row before the error is raised, and None
            means no limit. For GET requests only.
        reconnect_delay: Seconds to wait before a new connection, unless the server sets it with
            a retry field. The time doubles for each try in a row, up to 60 seconds.
    """

    sentinel: str | None = None
    ignore_unknown: bool = False
    allow_json: bool = False
    max_event_size: int | None = 1024 * 1024
    read_timeout: float | None | backends.Unset = backends.UNSET
    max_reconnects: int | None = 0
    reconnect_delay: float = 3.0


def is_event_stream(content_type: str) -> bool:
    return _media_type(content_type) == "text/event-stream"


def is_json(content_type: str) -> bool:
    media_type = _media_type(content_type)
    return media_type == "application/json" or (media_type.startswith("application/") and media_type.endswith("+json"))


def _media_type(content_type: str) -> str:
    return content_type.partition(";")[0].strip().lower()


@dataclasses.dataclass(frozen=True, slots=True)
class ServerSentEvent:
    """One event from a text/event-stream response.

    Attributes:
        event: The event name, or "message" if the server gave none
        data: The data lines, joined with newlines
        id: The last event ID of the stream so far, which an earlier event may have set
        retry: The reconnection time in milliseconds, if this event has one
    """

    event: str = "message"
    data: str = ""
    id: str = ""
    retry: int | None = None

    def json(self) -> object:
        """Parse data as JSON."""
        return json.loads(self.data)


class SSEEvent(pydantic.BaseModel):
    """Base class for items that have the fields of the event, and not only its data.

    Use `Json[Model]` for data that is JSON:

        class TokenEvent(SSEEvent):
            event: Literal["token"]
            data: Json[Token]
    """

    # Frozen, so a subclass can narrow the type of a field and type checkers accept it.
    model_config = pydantic.ConfigDict(frozen=True)

    event: str = "message"
    data: typing.Any = ""
    id: str = ""
    retry: int | None = None

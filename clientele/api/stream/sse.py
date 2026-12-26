"""Server-sent events (SSE) types."""

from __future__ import annotations

import dataclasses
import json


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

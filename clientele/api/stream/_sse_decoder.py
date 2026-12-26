"""
Decode a text/event-stream body into events.

Derived from httpx2 2.18.2 (httpx2/_sse.py), which is derived from httpx-sse:

    Copyright (c) 2022 Florimond Manca (MIT License)
    Copyright (c) 2026 to present Pydantic Services Inc. and individual contributors (BSD-3-Clause License)

The full licences are in the third-party section of LICENSE.

Changed from httpx2: it reads bytes, and it follows the WHATWG standard
(https://html.spec.whatwg.org/multipage/server-sent-events.html) where httpx2 does not:

- A block without a data field gives no event, but still updates last_event_id.
- retry takes ASCII digits only.
- A byte order mark at the start is ignored.
- A lone CR ends a line at once, without waiting for the next chunk.
- The body is always UTF-8, whatever charset the response declares.
"""

from __future__ import annotations

import re
import typing

from clientele.api.stream import sse

_LINE_END = re.compile(rb"\r\n|\n|\r")
_BYTE_ORDER_MARK = b"\xef\xbb\xbf"


class EventSizeError(ValueError):
    """An event is larger than max_event_size."""


class SSEDecoder:
    """
    Incrementally decode byte chunks into events.

    Chunks may split a line, a line ending or a multi-byte character at any
    point. Invalid UTF-8 is replaced with U+FFFD.

    An event that has no blank line after it when the body ends is incomplete,
    and the standard says to drop it. Check in_event after the last chunk to
    find out if that happened.

    Args:
        max_event_size: The most bytes to hold for one event. None means no limit.
        last_event_id: The last event ID of the connection before this one.
    """

    def __init__(self, max_event_size: int | None = None, last_event_id: str = "") -> None:
        self._max_event_size = max_event_size
        self._at_start = True
        self._skip_line_feed = False
        # Bytes since the last line ending, kept as parts so that a long line
        # spread over many chunks is joined once, not re-copied per chunk.
        self._pending: list[bytes] = []
        self._pending_size = 0
        self._last_event_id = last_event_id
        self._id = last_event_id
        # The last retry field so far, in milliseconds. It also counts without an event.
        self.reconnection_time: int | None = None
        self._reset_event()

    @property
    def last_event_id(self) -> str:
        """The last event ID so far. A block with an id but no data also sets it."""
        return self._last_event_id

    @property
    def in_event(self) -> bool:
        """True after part of an event: its closing blank line has not arrived."""
        pending = self._pending_line()
        return self._has_fields or bool(pending and not pending.startswith(b":"))

    @property
    def incomplete_data(self) -> str | None:
        """The data of the event that in_event is about, or None if it has no data field yet."""
        data = list(self._data)
        name, _, value = self._pending_line().decode("utf-8", errors="replace").partition(":")
        if name == "data":
            data.append(value.removeprefix(" "))
        return "\n".join(data) if data else None

    def _pending_line(self) -> bytes:
        """What has arrived of a line that has no line ending yet."""
        line = b"".join(self._pending)
        return line.removeprefix(_BYTE_ORDER_MARK) if self._at_start else line

    def decode(self, chunk: bytes) -> typing.Generator[sse.ServerSentEvent, None, None]:
        """Feed one chunk and yield the events it completes. Read every event before you feed the next chunk.

        Raises:
            EventSizeError: If an event is larger than max_event_size.
        """
        if not chunk:
            return
        if self._skip_line_feed and chunk.startswith(b"\n"):
            chunk = chunk[1:]
        # The CR of a CRLF ends its line, so a LF at the start of the next chunk isn't a second line.
        self._skip_line_feed = chunk.endswith(b"\r")

        *completed, rest = _LINE_END.split(chunk)
        for line in completed:
            if self._pending:
                line = b"".join([*self._pending, line])
                self._pending = []
                self._pending_size = 0
            event = self._decode_line(line)
            if event is not None:
                yield event

        if rest:
            self._pending.append(rest)
            self._pending_size += len(rest)
            self._check_size(self._pending_size)

    def _decode_line(self, line: bytes) -> sse.ServerSentEvent | None:
        if self._at_start:
            self._at_start = False
            line = line.removeprefix(_BYTE_ORDER_MARK)
        if not line:
            return self._dispatch()
        if line.startswith(b":"):
            return None

        self._event_size += len(line)
        self._check_size()
        self._has_fields = True

        name, _, value = line.decode("utf-8", errors="replace").partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
        elif name == "id":
            if "\0" not in value:
                self._id = value
        elif name == "retry" and value.isascii() and value.isdigit():
            try:
                self._retry = self.reconnection_time = int(value)
            except ValueError:
                # Python refuses to convert thousands of digits
                pass
        return None

    def _dispatch(self) -> sse.ServerSentEvent | None:
        self._last_event_id = self._id
        event = None
        if self._data:
            event = sse.ServerSentEvent(
                event=self._event or "message",
                data="\n".join(self._data),
                id=self._last_event_id,
                retry=self._retry,
            )
        self._reset_event()
        return event

    def _reset_event(self) -> None:
        self._event = ""
        self._data: list[str] = []
        self._retry: int | None = None
        self._event_size = 0
        self._has_fields = False

    def _check_size(self, pending_size: int = 0) -> None:
        if self._max_event_size is not None and self._event_size + pending_size > self._max_event_size:
            raise EventSizeError(
                f"A server-sent event is larger than max_event_size ({self._max_event_size} bytes). "
                "Set a higher max_event_size, or None for no limit."
            )

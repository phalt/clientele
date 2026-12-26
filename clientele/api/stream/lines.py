"""
Split a streamed HTTP body into lines.

HTTP backends hand clientele.api raw byte chunks; this module turns them into
lines for line-delimited streams such as JSONL.

Only ``\\n`` ends a line, and one trailing ``\\r`` is stripped. The HTTP
libraries' own line iterators follow ``str.splitlines`` and also break on
characters such as U+2028, which JSON allows unescaped inside strings, so a
JSONL record containing one would be cut in half.
"""

from __future__ import annotations

import dataclasses
import typing


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Lines:
    """Read a streaming response as lines, such as JSONL. `streaming_response=True` is the same as `Lines()`.

    Attributes:
        max_line_size: The most bytes in one line. None means no limit.
    """

    max_line_size: int | None = 10 * 1024 * 1024


class LineSizeError(ValueError):
    """A line is larger than max_line_size."""


class LineDecoder:
    """
    Incrementally decode UTF-8 byte chunks into complete lines.

    Chunks may split a line or a multi-byte character at any point. Empty
    lines are dropped. Invalid UTF-8 is replaced with U+FFFD.

    Args:
        max_line_size: The most bytes to hold for one line. None means no limit.
    """

    def __init__(self, max_line_size: int | None = None) -> None:
        self._max_line_size = max_line_size
        # Bytes received since the last newline, kept as parts so that a long
        # line spread over many chunks is joined once, not re-copied per chunk.
        self._pending: list[bytes] = []
        self._pending_size = 0

    def decode(self, chunk: bytes) -> typing.Generator[str, None, None]:
        """Feed one chunk and yield the lines it completes. Read every line before you feed the next chunk.

        Raises:
            LineSizeError: If a line is larger than max_line_size.
        """
        # No byte of a multi-byte UTF-8 character is a newline, so it is safe to split before decoding.
        *completed, rest = chunk.split(b"\n")
        for part in completed:
            self._add(part)
            yield from self.flush()
        if rest:
            self._add(rest)

    def flush(self) -> typing.Generator[str, None, None]:
        """Yield the line that has arrived so far, if any. Call it at the end: the last line may have no newline."""
        line = b"".join(self._pending).removesuffix(b"\r")
        self._pending = []
        self._pending_size = 0
        if line:
            yield line.decode("utf-8", errors="replace")

    def _add(self, part: bytes) -> None:
        self._pending_size += len(part)
        if self._max_line_size is not None and self._pending_size > self._max_line_size:
            raise LineSizeError(
                f"A line is larger than max_line_size ({self._max_line_size} bytes). "
                "Set a higher one with streaming_response=Lines(max_line_size=...), or None for no limit"
            )
        self._pending.append(part)

"""
Open a backend stream when the decorated function is called.

The request is sent, and its status and content type are checked, immediately. So these
errors are raised by the call itself rather than on first iteration.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import typing

from clientele.api.stream import errors, stream
from clientele.api.stream import sse as sse_types
from clientele.http import backends, redact
from clientele.http import response as http_response

# Limits for the body of an error, which can be a stream that never ends
_STATUS_ERROR_BYTES = 1024 * 1024
_CONTENT_TYPE_ERROR_BYTES = 4 * 1024
_ERROR_BODY_SECONDS = 5.0


def open_sync_stream(
    backend: backends.HTTPBackend,
    method: str,
    url: str,
    *,
    new_parser: stream.ParserFactory,
    sse: sse_types.SSE | None = None,
    logger: logging.Logger | None = None,
    **kwargs: typing.Any,
) -> stream.Stream[typing.Any]:
    """Send a streaming request now, and return a Stream over its items.

    Raises:
        HTTPStatusError: If the response status is 3xx, 4xx or 5xx.
        UnexpectedContentType: If sse is set and the response is not text/event-stream, or JSON if sse allows it.
    """
    kwargs = _with_read_timeout(kwargs, sse)

    def connect(last_event_id: str) -> stream.SyncConnection:
        started = time.perf_counter()
        with contextlib.ExitStack() as stack:
            response = stack.enter_context(backend.open_sync_stream(method, url, **_resume(kwargs, last_event_id)))
            _log_response(logger, method, url, response, started)
            if (problem := _find_problem(response, sse)) is not None:
                raise problem.error(response, _read_error_body(response.chunks, problem.max_bytes))
            return stack.pop_all(), response

    owner, response = connect("")
    return stream.Stream(owner, backend, response, new_parser, _reconnection(sse, connect))


async def open_async_stream(
    backend: backends.HTTPBackend,
    method: str,
    url: str,
    *,
    new_parser: stream.ParserFactory,
    sse: sse_types.SSE | None = None,
    logger: logging.Logger | None = None,
    **kwargs: typing.Any,
) -> stream.AsyncStream[typing.Any]:
    """Send a streaming request now, and return an AsyncStream over its items.

    Raises:
        HTTPStatusError: If the response status is 3xx, 4xx or 5xx.
        UnexpectedContentType: If sse is set and the response is not text/event-stream, or JSON if sse allows it.
    """
    kwargs = _with_read_timeout(kwargs, sse)

    async def connect(last_event_id: str) -> stream.AsyncConnection:
        started = time.perf_counter()
        async with contextlib.AsyncExitStack() as stack:
            response = await stack.enter_async_context(
                backend.open_async_stream(method, url, **_resume(kwargs, last_event_id))
            )
            _log_response(logger, method, url, response, started)
            if (problem := _find_problem(response, sse)) is not None:
                raise problem.error(response, await _aread_error_body(response.chunks, problem.max_bytes))
            return stack.pop_all(), response

    owner, response = await connect("")
    return stream.AsyncStream(owner, backend, response, new_parser, _reconnection(sse, connect))


_ConnectionT = typing.TypeVar("_ConnectionT")


def _reconnection(
    sse: sse_types.SSE | None, connect: typing.Callable[[str], _ConnectionT]
) -> stream.Reconnection[_ConnectionT] | None:
    if sse is None or sse.max_reconnects == 0:
        return None
    return stream.Reconnection(sse.max_reconnects, sse.reconnect_delay, connect)


def _resume(kwargs: dict[str, typing.Any], last_event_id: str) -> dict[str, typing.Any]:
    """Ask for the events after this one. Without an ID, the request stays as the user made it."""
    if not last_event_id:
        return kwargs
    headers = {n: v for n, v in kwargs.get("headers", {}).items() if n.lower() != "last-event-id"}
    return {**kwargs, "headers": {**headers, "Last-Event-ID": last_event_id}}


def _with_read_timeout(kwargs: dict[str, typing.Any], sse: sse_types.SSE | None) -> dict[str, typing.Any]:
    if sse is None or sse.read_timeout is backends.UNSET:
        return kwargs
    return {**kwargs, "read_timeout": sse.read_timeout}


def _log_response(
    logger: logging.Logger | None,
    method: str,
    url: str,
    response: backends.StreamResponse | backends.AsyncStreamResponse,
    started: float,
) -> None:
    if logger is not None:
        elapsed = time.perf_counter() - started
        logger.debug(f"HTTP Streaming Response: {method} {url} -> {response.status_code} ({elapsed:.3f}s)")
        logger.debug(f"Response Headers: {redact.redact(dict(response.headers))}")


class _Problem(typing.NamedTuple):
    exception: type[http_response.APIException]
    reason: str
    max_bytes: int

    def error(
        self, response: backends.StreamResponse | backends.AsyncStreamResponse, body: bytes
    ) -> http_response.APIException:
        return self.exception(response.to_response(body), self.reason)


def _find_problem(
    response: backends.StreamResponse | backends.AsyncStreamResponse, sse: sse_types.SSE | None
) -> _Problem | None:
    if 300 <= response.status_code < 600:
        return _Problem(http_response.HTTPStatusError, f"HTTP {response.status_code}", _STATUS_ERROR_BYTES)
    if sse is None or response.status_code == 204:
        return None
    content_type = response.headers.get("content-type", "")
    if sse_types.is_event_stream(content_type):
        return None
    expected, hint = "text/event-stream", ""
    if sse.allow_json:
        # A 202 response usually has no body, and so no content type.
        if sse_types.is_json(content_type) or (response.status_code == 202 and not content_type):
            return None
        expected = "text/event-stream or application/json"
    elif sse_types.is_json(content_type):
        hint = ". Use SSE(allow_json=True) to accept JSON too"
    return _Problem(
        errors.UnexpectedContentType,
        f"Expected a {expected} response, but the content type is {content_type!r}{hint}",
        _CONTENT_TYPE_ERROR_BYTES,
    )


# If reading the body of an error fails, the error is still the thing to report, with what arrived.


def _read_error_body(chunks: typing.Iterator[bytes], max_bytes: int) -> bytes:
    """Read until max_bytes or the time limit. One read can take as long as the read timeout of the backend."""
    body = bytearray()
    deadline = time.monotonic() + _ERROR_BODY_SECONDS
    with contextlib.suppress(Exception):
        for chunk in chunks:
            body += chunk
            if len(body) >= max_bytes or time.monotonic() > deadline:
                break
    return bytes(body[:max_bytes])


async def _aread_error_body(chunks: typing.AsyncIterator[bytes], max_bytes: int) -> bytes:
    """Read until max_bytes or the time limit."""
    body = bytearray()
    deadline = time.monotonic() + _ERROR_BODY_SECONDS
    # asyncio.timeout needs an asyncio task, which trio doesn't have
    limit = asyncio.timeout(_ERROR_BODY_SECONDS) if stream.current_task() else contextlib.nullcontext()
    with contextlib.suppress(Exception):
        async with limit:
            async for chunk in chunks:
                body += chunk
                if len(body) >= max_bytes or time.monotonic() > deadline:
                    break
    return bytes(body[:max_bytes])

"""
Do the handshake when the decorated function is called.

So a refused handshake is raised by the call itself, and not by the first message.
"""

from __future__ import annotations

import contextlib
import dataclasses
import time
import typing

from clientele.api.websocket import messages, socket
from clientele.http import backends, redact
from clientele.http import response as http_response

if typing.TYPE_CHECKING:
    import logging


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Options:
    """The arguments of APIClient.websocket that the HTTP backend gets."""

    subprotocols: tuple[str, ...]
    max_message_size: int | None
    ping_interval: float | None


def open_sync_websocket(
    backend: backends.HTTPBackend,
    url: str,
    *,
    options: Options,
    codec: messages.Codec,
    to_jsonable: typing.Callable[[typing.Any], typing.Any],
    logger: logging.Logger | None = None,
    **kwargs: typing.Any,
) -> socket.WebSocket[typing.Any, typing.Any]:
    """Do the handshake now, and return the open socket.

    Raises:
        HTTPStatusError: If the server refused the handshake.
        NotImplementedError: If the backend has no WebSockets.
    """
    started = time.perf_counter()
    with contextlib.ExitStack() as stack:
        response = stack.enter_context(backend.open_sync_websocket(url, **_backend_kwargs(options), **kwargs))
        _log_response(logger, url, response, started)
        if response.connection is None:
            raise _refusal(response)
        return socket.WebSocket(stack.pop_all(), response.connection, response, codec, to_jsonable, logger)


async def open_async_websocket(
    backend: backends.HTTPBackend,
    url: str,
    *,
    options: Options,
    codec: messages.Codec,
    to_jsonable: typing.Callable[[typing.Any], typing.Any],
    logger: logging.Logger | None = None,
    **kwargs: typing.Any,
) -> socket.AsyncWebSocket[typing.Any, typing.Any]:
    """Do the handshake now, and return the open socket.

    Raises:
        HTTPStatusError: If the server refused the handshake.
        NotImplementedError: If the backend has no WebSockets.
    """
    started = time.perf_counter()
    async with contextlib.AsyncExitStack() as stack:
        response = await stack.enter_async_context(
            backend.open_async_websocket(url, **_backend_kwargs(options), **kwargs)
        )
        _log_response(logger, url, response, started)
        if response.connection is None:
            raise _refusal(response)
        return socket.AsyncWebSocket(stack.pop_all(), response.connection, response, codec, to_jsonable, logger)


def _backend_kwargs(options: Options) -> dict[str, typing.Any]:
    return {field.name: getattr(options, field.name) for field in dataclasses.fields(options)}


def _refusal(response: backends.WebSocketResponse | backends.AsyncWebSocketResponse) -> http_response.HTTPStatusError:
    return http_response.HTTPStatusError(
        response.to_response(), f"The server refused the WebSocket with HTTP {response.status_code}"
    )


def _log_response(
    logger: logging.Logger | None,
    url: str,
    response: backends.WebSocketResponse | backends.AsyncWebSocketResponse,
    started: float,
) -> None:
    if logger is not None:
        elapsed = time.perf_counter() - started
        logger.debug(f"WebSocket Response: {url} -> {response.status_code} ({elapsed:.3f}s)")
        logger.debug(f"Response Headers: {redact.redact(dict(response.headers))}")

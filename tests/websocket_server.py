"""A real WebSocket server for tests. The path says what it does."""

from __future__ import annotations

import asyncio
import contextlib
import http
import json
import ssl
import threading
import typing
from urllib import parse

import websockets
from websockets.asyncio import server as ws_server


class Server:
    def __init__(self, scheme: str = "http", host: str = "127.0.0.1", ssl_context: ssl.SSLContext | None = None):
        self._scheme = scheme
        self._host = host
        self._ssl = ssl_context
        # The close code that the client sent, for each connection to /echo and /quiet
        self.close_codes: list[int | None] = []
        self.closed = threading.Event()
        self.pongs = 0

    async def _handle(self, connection: ws_server.ServerConnection) -> None:
        assert connection.request is not None
        url = parse.urlsplit(connection.request.path)
        with contextlib.suppress(websockets.ConnectionClosed):
            await getattr(self, f"_{url.path.strip('/').split('/')[0]}")(connection, dict(parse.parse_qsl(url.query)))

    async def _echo(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        try:
            async for message in connection:
                await connection.send(message)
        finally:
            self.close_codes.append(connection.close_code)
            self.closed.set()

    async def _request(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        assert connection.request is not None
        headers = {name.lower(): value for name, value in connection.request.headers.raw_items()}
        await connection.send(json.dumps({"path": connection.request.path, "headers": headers}))

    async def _close(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        await connection.send("last")
        await connection.close(int(query.get("code", 1000)), query.get("reason", ""))

    async def _nocode(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        connection.transport.write(b"\x88\x00")
        await connection.wait_closed()

    async def _drop(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        await connection.send("last")
        connection.transport.abort()

    async def _finish(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        """End the TCP connection without a close message."""
        connection.transport.close()

    async def _big(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        await connection.send("x" * int(query["size"]))
        await connection.wait_closed()
        self.close_codes.append(connection.close_code)
        self.closed.set()

    async def _later(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        """Quiet for a while, but alive."""
        await asyncio.sleep(float(query["after"]))
        await connection.send("later")
        await connection.wait_closed()

    async def _frozen(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        """Alive for TCP, but it reads nothing."""
        connection.transport.pause_reading()
        await self._stop.wait()

    async def _ping(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        pong = await connection.ping()
        await asyncio.wait_for(pong, 5)
        await connection.send("ponged")
        await connection.wait_closed()

    async def _flood(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        for number in range(int(query["count"])):
            await connection.send(str(number))

    async def _mixed(self, connection: ws_server.ServerConnection, query: dict[str, str]) -> None:
        for text in ('{"type": "said", "text": "a"}', '{"type": "new"}', '{"type": "error"}', "not json"):
            await connection.send(text)
        await connection.send(b'{"type": "said", "text": "binary"}')

    @staticmethod
    def _process_request(connection: ws_server.ServerConnection, request: typing.Any) -> typing.Any:
        if request.path.startswith("/deny"):
            return connection.respond(http.HTTPStatus.FORBIDDEN, "no entry")
        if request.path.startswith("/broken"):
            return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "try later")
        if request.path.startswith("/moved"):
            response = connection.respond(http.HTTPStatus.TEMPORARY_REDIRECT, "")
            response.headers["Location"] = "/echo"
            return response
        return None

    @staticmethod
    def _select_subprotocol(connection: ws_server.ServerConnection, offered: typing.Sequence[str]) -> typing.Any:
        return "v2" if "v2" in offered else None

    async def _run(self, started: threading.Event) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        async with ws_server.serve(
            self._handle,
            self._host,
            0,
            ssl=self._ssl,
            process_request=self._process_request,
            select_subprotocol=self._select_subprotocol,
            max_size=None,
            ping_interval=None,
            close_timeout=0.5,
        ) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            self.url = f"{self._scheme}://{self._host}:{port}"
            started.set()
            await self._stop.wait()

    def __enter__(self) -> typing.Self:
        started = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run(started)), daemon=True)
        self._thread.start()
        assert started.wait(5)
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=5)

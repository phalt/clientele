"""Typed events from a real FastAPI server, over a real socket."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
import typing

import fastapi
import pytest
import uvicorn
from fastapi import sse as fastapi_sse
from pydantic import BaseModel

from clientele.api import SSE, APIClient, AsyncStream, BaseConfig, ServerSentEvent, exceptions

ITEMS = 3


class Item(BaseModel):
    name: str


app = fastapi.FastAPI()
# When the server sent its last item, to show that the client did not wait for it
finished_at: list[float] = []


@app.get("/items", response_class=fastapi_sse.EventSourceResponse)
async def items(gap: float = 0) -> typing.AsyncIterable[Item]:
    for number in range(ITEMS):
        if number:
            await asyncio.sleep(gap)
        yield Item(name=f"café {number}")
    finished_at.append(time.monotonic())


@app.get("/events", response_class=fastapi_sse.EventSourceResponse)
async def events() -> typing.AsyncIterable[fastapi_sse.ServerSentEvent]:
    for number in range(ITEMS):
        yield fastapi_sse.ServerSentEvent(data=Item(name="a\nb"), event="item", id=str(number), retry=10)


@app.get("/words", response_class=fastapi_sse.EventSourceResponse)
async def words() -> typing.AsyncIterable[str]:
    yield "hello"


@pytest.fixture(scope="module")
def server_url() -> typing.Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=5)


async def collect(call: typing.Callable[[APIClient], typing.Awaitable[typing.Any]], config: BaseConfig) -> typing.Any:
    client = APIClient(config=config)
    try:
        return await call(client)
    finally:
        await client.aclose()


async def read_items(client: APIClient, sse: SSE = SSE(), **query: typing.Any) -> list[tuple[Item, float]]:
    @client.get("/items", streaming_response=sse)
    async def get_items(result: AsyncStream[Item]) -> AsyncStream[Item]:
        return result

    async with await get_items(**query) as stream:
        return [(item, time.monotonic()) async for item in stream]


@pytest.mark.asyncio
async def test_items_arrive_before_the_server_finishes(server_url):
    finished_at.clear()
    received = await collect(lambda client: read_items(client, gap=0.2), BaseConfig(base_url=server_url))
    assert [item for item, _ in received] == [Item(name=f"café {number}") for number in range(ITEMS)]
    assert received[0][1] < finished_at[0] - 0.2


@pytest.mark.asyncio
async def test_event_fields(server_url):
    async def read(client: APIClient) -> tuple[list[ServerSentEvent], str]:
        @client.get("/events", streaming_response=SSE())
        async def get_events(result: AsyncStream[ServerSentEvent]) -> AsyncStream[ServerSentEvent]:
            return result

        async with await get_events() as stream:
            return [event async for event in stream], stream.last_event_id

    received, last_event_id = await collect(read, BaseConfig(base_url=server_url))
    assert [(e.event, e.id, e.retry, e.json()) for e in received] == [
        ("item", str(number), 10, {"name": "a\nb"}) for number in range(ITEMS)
    ]
    assert last_event_id == "2"


@pytest.mark.asyncio
async def test_fastapi_sends_a_str_as_json(server_url):
    """The docs say so, because `AsyncStream[str]` then has the quotes."""

    async def read(client: APIClient) -> list[str]:
        @client.get("/words", streaming_response=SSE())
        async def get_words(result: AsyncStream[str]) -> AsyncStream[str]:
            return result

        return [word async for word in await get_words()]

    assert await collect(read, BaseConfig(base_url=server_url)) == ['"hello"']


class TestQuietServer:
    """The real times are 5 seconds (clientele's timeout) and 15 seconds (between FastAPI's keep-alive comments)."""

    @pytest.mark.asyncio
    async def test_default_timeout_is_too_short(self, server_url):
        config = BaseConfig(base_url=server_url, timeout=0.2)
        with pytest.raises(exceptions.StreamTimeout):
            await collect(lambda client: read_items(client, gap=0.6), config)

    @pytest.mark.asyncio
    async def test_read_timeout_that_covers_the_quiet_time(self, server_url):
        config = BaseConfig(base_url=server_url, timeout=0.2)
        received = await collect(lambda client: read_items(client, SSE(read_timeout=5), gap=0.6), config)
        assert len(received) == ITEMS

    @pytest.mark.asyncio
    async def test_keep_alive_comments_restart_the_timeout(self, server_url, monkeypatch):
        monkeypatch.setattr("fastapi.routing._PING_INTERVAL", 0.1)
        config = BaseConfig(base_url=server_url, timeout=0.4)
        received = await collect(lambda client: read_items(client, gap=0.8), config)
        assert len(received) == ITEMS

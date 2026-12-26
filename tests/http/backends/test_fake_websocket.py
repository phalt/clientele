from __future__ import annotations

import asyncio
import typing

import pytest
from pydantic import BaseModel

from clientele import api, testing
from clientele.api import exceptions


class Item(BaseModel):
    name: str


client = api.APIClient(base_url="http://localhost")


@client.websocket("/items/{shop}")
async def watch(result: api.AsyncWebSocket[Item, Item], shop: str) -> api.AsyncWebSocket[Item, Item]:
    return result


@client.websocket("/items/{shop}")
def watch_sync(result: api.WebSocket[Item, Item], shop: str) -> api.WebSocket[Item, Item]:
    return result


@pytest.fixture
def fake():
    return testing.configure_client_for_testing(client)


def test_async(fake):
    record = fake.queue_websocket("/items/a", [Item(name="1"), {"name": "2"}, '{"name": "3"}', b'{"name": "4"}'])

    async def main():
        call: typing.Any = watch  # `headers` is not in the signature
        async with await call("a", headers={"X-A": "b"}) as socket:
            await socket.send(Item(name="mine"))
            return [item.name async for item in socket]

    assert asyncio.run(main()) == ["1", "2", "3", "4"]
    assert record.sent == ['{"name":"mine"}']
    assert record.close_code is None
    [request] = fake.requests
    assert request["url"] == "/items/a"
    assert request["kwargs"]["headers"] == {"X-A": "b"}


def test_sync_and_the_ways_to_end(fake):
    record = fake.queue_websocket("/items/a", [Item(name="1")], subprotocol="v1")
    fake.queue_websocket("/items/a", close_code=4001, close_reason="no")
    fake.queue_websocket("/items/a", [ConnectionResetError("cut")])

    with watch_sync("a") as socket:
        assert next(socket) == Item(name="1")
        assert socket.subprotocol == "v1"
        socket.close(4002)
    with watch_sync("a") as socket, pytest.raises(exceptions.WebSocketClosed, match="4001: no"):
        next(socket)
    with watch_sync("a") as socket, pytest.raises(exceptions.WebSocketConnectionError, match="cut"):
        next(socket)

    assert record.close_code == 4002


def test_refusals_and_errors(fake):
    fake.queue_response("/items/a", testing.ResponseFactory.unauthorized({"detail": "who?"}))
    with pytest.raises(exceptions.HTTPStatusError) as caught:
        watch_sync("a")
    assert caught.value.response.json() == {"detail": "who?"}

    fake.queue_error("/items/a", testing.NetworkErrorFactory.connection_refused())
    with pytest.raises(ConnectionRefusedError):
        watch_sync("a")


def test_nothing_queued_and_reset(fake):
    fake.queue_websocket("/items/a", [Item(name="1")])
    fake.reset()

    with watch_sync("a") as socket:
        assert list(socket) == []

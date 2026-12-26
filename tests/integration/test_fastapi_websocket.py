"""Typed messages to and from a real FastAPI server."""

from __future__ import annotations

import asyncio
import socket
import threading
import typing

import fastapi
import pytest
import uvicorn
from pydantic import BaseModel

from clientele.api import APIClient, AsyncWebSocket, WebSocket, exceptions


class Item(BaseModel):
    name: str
    price: float | None = None


app = fastapi.FastAPI()


@app.websocket("/prices/{shop}")
async def prices(websocket: fastapi.WebSocket, shop: str, factor: int) -> None:
    if shop == "closed":
        # Before accept(), so the server answers with 403
        await websocket.close()
        return
    await websocket.accept()
    async for text in websocket.iter_text():
        item = Item.model_validate_json(text)
        if item.name == "stop":
            await websocket.close(4000, "stopped")
            return
        await websocket.send_json({"name": item.name, "price": len(item.name) * factor})


@pytest.fixture(scope="module")
def server_url() -> typing.Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))
    # Pings that a client must answer
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws_ping_interval=0.1, ws_ping_timeout=0.3))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=5)


def test_async(server_url):
    client = APIClient(base_url=server_url)

    @client.websocket("/prices/{shop}")
    async def watch(result: AsyncWebSocket[Item, Item], shop: str, factor: int) -> AsyncWebSocket[Item, Item]:
        return result

    async def main() -> None:
        async with await watch("books", factor=2) as prices:
            await prices.send(Item(name="café"))
            assert await prices.receive() == Item(name="café", price=8)
            with pytest.raises(TimeoutError):
                await prices.receive(timeout=0.7)
            await prices.send(Item(name="stop"))
            with pytest.raises(exceptions.WebSocketClosed, match="4000: stopped"):
                await prices.receive()
        with pytest.raises(exceptions.HTTPStatusError) as caught:
            await watch("closed", factor=1)
        assert caught.value.response.status_code == 403
        await client.aclose()

    asyncio.run(main())


def test_sync(server_url):
    client = APIClient(base_url=server_url)

    @client.websocket("/prices/{shop}")
    def watch(result: WebSocket[Item, Item], shop: str, factor: int) -> WebSocket[Item, Item]:
        return result

    with watch("books", factor=3) as prices:
        prices.send(Item(name="tea"))
        assert next(prices) == Item(name="tea", price=9)
    client.close()

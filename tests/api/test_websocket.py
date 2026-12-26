"""WebSockets through APIClient, against a real server, with every HTTP backend that has them."""

from __future__ import annotations

import asyncio
import gc
import logging
import socket as sockets
import threading
import time
import typing
import warnings

import anyio
import pytest
import pytest_asyncio
from pydantic import BaseModel, Field, ValidationError

from clientele import api, cache, retries
from clientele.api import AsyncWebSocket, WebSocket, exceptions
from clientele.http import aiohttp_backend, httpx_backend, niquests_backend, requests_backend
from tests import websocket_server

ASYNC_BACKENDS = [httpx_backend.HttpxHTTPBackend, aiohttp_backend.AiohttpHTTPBackend]


class Said(BaseModel):
    type: typing.Literal["said"] = "said"
    text: str


class Left(BaseModel):
    type: typing.Literal["left"] = "left"
    after: int | None = None


Message = typing.Annotated[Said | Left, Field(discriminator="type")]


@pytest.fixture(scope="module")
def server() -> typing.Iterator[websocket_server.Server]:
    with websocket_server.Server() as server:
        yield server


@pytest.fixture(autouse=True)
def forget_connections(server):
    server.closed.clear()
    server.close_codes.clear()


@pytest_asyncio.fixture(params=ASYNC_BACKENDS, ids=lambda backend: backend.__name__)
async def client(request, server) -> typing.AsyncIterator[api.APIClient]:
    config = api.BaseConfig(base_url=server.url, headers={"X-Client": "a"})
    config.http_backend = request.param.from_config(config)
    client = api.APIClient(config=config)
    yield client
    await client.aclose()


@pytest.fixture
def sync_client(server) -> typing.Iterator[api.APIClient]:
    client = api.APIClient(base_url=server.url)
    yield client
    client.close()


async def wait_until(condition: typing.Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def opener(client: api.APIClient, path: str, received: typing.Any = str, sent: typing.Any = str, **options: typing.Any):
    """A decorated async function for a path."""

    async def connect(result: typing.Any) -> typing.Any:
        return result

    connect.__annotations__["result"] = AsyncWebSocket[received, sent]
    return client.websocket(path, **options)(connect)


def sync_opener(client: api.APIClient, path: str, received: typing.Any = str, sent: typing.Any = str, **options):
    def connect(result: typing.Any) -> typing.Any:
        return result

    connect.__annotations__["result"] = WebSocket[received, sent]
    return client.websocket(path, **options)(connect)


@pytest.mark.asyncio
class TestAsync:
    async def test_models_in_both_directions(self, client):
        @client.websocket("/echo/{room}")
        async def join(result: AsyncWebSocket[Message, Said | Left], room: str) -> AsyncWebSocket[Message, Said | Left]:
            return result

        async with await join("general") as socket:
            await socket.send(Said(text="é"))
            await socket.send(Left())
            received = [await socket.receive(), await anext(socket)]

        assert received == [Said(text="é"), Left()]
        assert socket.response.status_code == 101
        assert "/echo/general" in socket.response.request_url

    async def test_the_request(self, client):
        @client.websocket("/request/{room}", subprotocols=["v1", "v2"])
        async def join(
            result: AsyncWebSocket[dict, typing.Never],
            room: str,
            page_size: typing.Annotated[int, api.Query(alias="pageSize")],
            since: int | None = None,
        ) -> AsyncWebSocket[dict, typing.Never]:
            return result

        async with await join("a b", page_size=5, headers={"x-client": "b"}) as socket:
            request = await socket.receive()

        assert request["path"] == "/request/a%20b?pageSize=5"
        assert request["headers"]["x-client"] == "b"
        assert socket.subprotocol == "v2"

    async def test_text_and_bytes(self, client):
        async with await opener(client, "/echo", str | bytes, str | bytes)() as socket:
            await socket.send("a")
            await socket.send(b"\xff")
            assert [await socket.receive(), await socket.receive()] == ["a", b"\xff"]
            with pytest.raises(TypeError, match="sends str or bytes, not dict"):
                await socket.send({})

    async def test_body_rules_apply_to_messages(self, client):
        client.config.request_body_exclude_unset = True

        async with await opener(client, "/echo", dict, Left)() as socket:
            await socket.send(Left(type="left"))
            assert await socket.receive() == {"type": "left"}

    @pytest.mark.parametrize("path", ["/close", "/close?code=1001", "/nocode"])
    async def test_a_normal_close_ends_the_loop(self, client, path):
        async with await opener(client, path)() as socket:
            assert [message async for message in socket] in (["last"], [])
            with pytest.raises(exceptions.WebSocketClosed):
                await socket.receive()
            with pytest.raises(exceptions.WebSocketClosed):
                await socket.send("a")

    async def test_another_close_code_raises(self, client):
        async with await opener(client, "/close")(code=4001, reason="no more") as socket:
            with pytest.raises(exceptions.WebSocketClosed) as caught:
                async for message in socket:
                    assert message == "last"

        assert (caught.value.code, caught.value.reason) == (4001, "no more")
        assert "closed with code 4001: no more" in str(caught.value)

    @pytest.mark.parametrize("path", ["/drop", "/finish"])
    async def test_a_lost_connection_raises(self, client, path):
        async with await opener(client, path)() as socket:
            with pytest.raises(exceptions.WebSocketConnectionError) as caught:
                async for _ in socket:
                    pass
            with pytest.raises(exceptions.WebSocketConnectionError):
                await socket.send("a")

        assert caught.value.__cause__ is not None

    @pytest.mark.parametrize("compared_to_limit", [0, 1])
    async def test_max_message_size(self, client, server, compared_to_limit):
        async with await opener(client, "/big", max_message_size=200_000)(size=200_000 + compared_to_limit) as socket:
            if not compared_to_limit:
                assert len(await socket.receive()) == 200_000
                return
            with pytest.raises(exceptions.WebSocketClosed) as caught:
                await socket.receive()

        assert caught.value.code == 1009
        await wait_until(lambda: 1009 in server.close_codes)

    async def test_no_max_message_size(self, client):
        async with await opener(client, "/big", max_message_size=None)(size=5_000_000) as socket:
            assert len(await socket.receive()) == 5_000_000

    async def test_invalid_messages_leave_the_socket_open(self, client):
        async with await opener(client, "/mixed", Message)() as socket:
            assert await socket.receive() == Said(text="a")
            for expected in ('{"type": "new"}', '{"type": "error"}', "not json"):
                with pytest.raises(exceptions.WebSocketValidationError) as caught:
                    await socket.receive()
                assert caught.value.message == expected
                assert isinstance(caught.value.__cause__, ValidationError)
            assert await socket.receive() == Said(text="binary")

    async def test_ignore_unknown_skips_new_tags_but_not_errors(self, client):
        async with await opener(client, "/mixed", Message, ignore_unknown=True)() as socket:
            assert await socket.receive() == Said(text="a")
            with pytest.raises(exceptions.WebSocketValidationError) as caught:
                await socket.receive()

        assert caught.value.message == '{"type": "error"}'

    async def test_the_wrong_kind_of_message(self, client):
        async with await opener(client, "/echo", str, bytes)() as socket:
            await socket.send(b"a")
            with pytest.raises(exceptions.WebSocketValidationError, match="binary message"):
                await socket.receive()

    async def test_never_receives_nothing_and_sends_nothing(self, client):
        async with await opener(client, "/close", typing.Never, typing.Never)() as socket:
            with pytest.raises(TypeError, match="sends no messages"):
                await socket.send("a")
            with pytest.raises(exceptions.WebSocketValidationError):
                await socket.receive()

    async def test_receive_timeout_leaves_the_socket_open(self, client):
        async with await opener(client, "/later")(after=0.4) as socket:
            started = time.monotonic()
            for _ in range(2):
                with pytest.raises(TimeoutError):
                    await socket.receive(timeout=0.1)
            assert time.monotonic() - started < 0.35
            assert await socket.receive(timeout=5) == "later"

    async def test_a_cancelled_receive_loses_no_message(self, client):
        received = []
        async with await opener(client, "/flood")(count=2000) as socket:
            while len(received) < 2000:
                try:
                    async with asyncio.timeout(0.0005):
                        while len(received) < 2000:
                            received.append(await socket.receive())
                except TimeoutError:
                    pass

        assert received == [str(number) for number in range(2000)]

    async def test_send_while_receiving(self, client):
        async with await opener(client, "/echo")() as socket:
            receiving = asyncio.create_task(socket.receive())
            await asyncio.sleep(0.05)
            await asyncio.gather(*(socket.send(str(number)) for number in range(50)))
            received = {await receiving} | {await socket.receive() for _ in range(49)}

        assert received == {str(number) for number in range(50)}

    async def test_only_one_receiver(self, client):
        async with await opener(client, "/echo")() as socket:
            receiving = asyncio.create_task(socket.receive())
            await asyncio.sleep(0.05)
            with pytest.raises(RuntimeError, match="Another task or thread"):
                await socket.receive()
            await socket.send("a")
            assert await receiving == "a"

    async def test_large_messages_in_both_directions(self, client):
        """Neither side can finish its message before the other one reads."""
        text = "x" * 8_000_000

        async with await opener(client, "/echo", max_message_size=None)() as socket:
            async with asyncio.TaskGroup() as group:
                sends = [group.create_task(socket.send(text)) for _ in range(2)]
                received = [await socket.receive(), await socket.receive()]
            await asyncio.gather(*sends)

        assert received == [text, text]

    async def test_pings_are_answered(self, client):
        async with await opener(client, "/ping")() as socket:
            assert await socket.receive(timeout=5) == "ponged"

    async def test_a_quiet_server_is_not_a_lost_connection(self, client):
        async with await opener(client, "/later", ping_interval=0.1)(after=0.7) as socket:
            assert await socket.receive() == "later"

    async def test_a_server_that_does_not_answer_pings_is_lost(self, client):
        async with await opener(client, "/frozen", ping_interval=0.1)() as socket:
            # Short waits must also add up
            with pytest.raises(exceptions.WebSocketConnectionError, match="did not answer a ping"):
                while True:
                    try:
                        await socket.receive(timeout=0.03)
                    except TimeoutError:
                        pass

    async def test_a_busy_program_does_not_lose_the_connection(self, client):
        async with await opener(client, "/later", ping_interval=0.1)(after=1) as socket:
            with pytest.raises(TimeoutError):
                await socket.receive(timeout=0.15)
            await asyncio.sleep(0.3)
            assert await socket.receive() == "later"

    async def test_close_code_reaches_the_server(self, client, server):
        socket = await opener(client, "/echo")()
        await socket.aclose(4005, "done")
        await socket.aclose()

        await wait_until(lambda: 4005 in server.close_codes)
        with pytest.raises(exceptions.WebSocketClosed) as caught:
            await socket.send("a")
        assert caught.value.code == 4005

    async def test_aclose_from_another_task_ends_the_loop(self, client):
        socket = await opener(client, "/echo")()

        async def read() -> list[str]:
            return [message async for message in socket]

        reading = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        await asyncio.create_task(socket.aclose(4000))

        assert await asyncio.wait_for(reading, 5) == []

    async def test_sockets_close_in_any_order_and_any_task(self, client):
        connect = opener(client, "/echo")
        first, second = await asyncio.create_task(connect()), await connect()
        await first.aclose()
        await second.send("a")
        assert await second.receive() == "a"
        await asyncio.create_task(second.aclose())

    async def test_an_exception_in_the_block_is_not_wrapped(self, client):
        with pytest.raises(KeyError):
            async with await opener(client, "/echo")():
                raise KeyError

    async def test_closes_if_the_function_raises(self, client, server):
        @client.websocket("/echo")
        async def connect(result: AsyncWebSocket[str, str]) -> None:
            raise KeyError

        with pytest.raises(KeyError):
            await connect()

        assert await asyncio.to_thread(server.closed.wait, 5)

    @pytest.mark.parametrize(("path", "status"), [("/deny", 403), ("/moved", 307)])
    async def test_a_refused_handshake(self, client, path, status):
        with pytest.raises(exceptions.HTTPStatusError, match=f"refused the WebSocket with HTTP {status}") as caught:
            await opener(client, path)()

        assert caught.value.response.status_code == status
        if status == 403 and isinstance(client.config.http_backend, httpx_backend.HttpxHTTPBackend):
            assert "no entry" in caught.value.response.text

    async def test_follow_redirects(self, client, server):
        config = api.BaseConfig(base_url=server.url, follow_redirects=True)
        config.http_backend = type(client.config.http_backend).from_config(config)
        redirected = api.APIClient(config=config)

        async with await opener(redirected, "/moved")() as socket:
            await socket.send("a")
            assert await socket.receive() == "a"
        await redirected.aclose()

    async def test_retry_covers_the_handshake(self, client):
        calls = []

        class Logger(logging.Logger):
            def debug(self, msg, *args, **kwargs):
                calls.append(msg)

        client.config.logger = Logger("test")
        connect = retries.retry(attempts=2)(opener(client, "/broken"))

        with pytest.raises(exceptions.HTTPStatusError):
            await connect()

        assert len([call for call in calls if call.startswith("WebSocket Response: /broken -> 503")]) == 2

    async def test_the_log_has_no_messages(self, client, caplog):
        client.config.logger = logging.getLogger("websocket-test")
        with caplog.at_level(logging.DEBUG, "websocket-test"):
            async with await opener(client, "/echo")() as socket:
                await socket.send("secret")
                await socket.receive()

        assert "WebSocket message sent: 6 characters" in caplog.messages
        assert "WebSocket message received: 6 characters" in caplog.messages
        assert "secret" not in caplog.text

    async def test_a_socket_that_is_not_closed_gives_a_warning(self, client):
        socket = await opener(client, "/echo")()
        with pytest.warns(ResourceWarning, match="AsyncWebSocket was not closed"):
            del socket
            gc.collect()


class TestSync:
    def test_send_and_receive(self, sync_client):
        with sync_opener(sync_client, "/echo", Message, Said)() as socket:
            socket.send(Said(text="a"))
            assert socket.receive() == Said(text="a")

    def test_the_loop_ends(self, sync_client):
        with sync_opener(sync_client, "/close")() as socket:
            assert list(socket) == ["last"]

    def test_errors(self, sync_client):
        with sync_opener(sync_client, "/close")(code=4001) as socket:
            with pytest.raises(exceptions.WebSocketClosed):
                list(socket)
        with sync_opener(sync_client, "/drop")() as socket:
            with pytest.raises(exceptions.WebSocketConnectionError):
                list(socket)
        with pytest.raises(exceptions.HTTPStatusError) as caught:
            sync_opener(sync_client, "/deny")()
        assert "no entry" in caught.value.response.text

    def test_receive_timeout(self, sync_client):
        with sync_opener(sync_client, "/later", ping_interval=0.1)(after=0.5) as socket:
            with pytest.raises(TimeoutError):
                socket.receive(timeout=0.25)
            assert socket.receive(timeout=5) == "later"

    def test_a_server_that_does_not_answer_pings_is_lost(self, sync_client):
        with sync_opener(sync_client, "/frozen", ping_interval=0.1)() as socket:
            with pytest.raises(exceptions.WebSocketConnectionError, match="did not answer a ping"):
                socket.receive()

    def test_send_while_another_thread_receives(self, sync_client):
        text = "x" * 8_000_000
        with sync_opener(sync_client, "/echo", max_message_size=None)() as socket:
            threads = [threading.Thread(target=socket.send, args=(text,)) for _ in range(3)]
            timer = threading.Timer(0.1, lambda: [thread.start() for thread in threads])
            timer.start()
            received = [socket.receive() for _ in threads]
            timer.join()
            for thread in threads:
                thread.join()

        assert received == [text] * 3

    def test_close_from_another_thread_ends_the_loop(self, sync_client):
        with sync_opener(sync_client, "/echo")() as socket:
            timer = threading.Timer(0.1, socket.close)
            timer.start()
            started = time.monotonic()
            assert list(socket) == []
            assert time.monotonic() - started < 2
            timer.join()

    def test_close_ends_a_reader_if_the_server_is_frozen(self, sync_client, monkeypatch):
        from clientele.http import websocket_engine

        monkeypatch.setattr(websocket_engine, "_CLOSE_SECONDS", 0.2)
        with sync_opener(sync_client, "/frozen", ping_interval=None)() as socket:
            timer = threading.Timer(0.1, socket.close)
            timer.start()
            started = time.monotonic()
            assert list(socket) == []
            assert time.monotonic() - started < 2
            timer.join()

    def test_a_socket_that_is_not_closed_gives_a_warning(self, sync_client):
        socket = sync_opener(sync_client, "/echo")()
        with pytest.warns(ResourceWarning, match="WebSocket was not closed"):
            del socket
            gc.collect()

    def test_closes_if_the_function_raises(self, sync_client, server):
        @sync_client.websocket("/echo")
        def connect(result: WebSocket[str, str]) -> None:
            raise KeyError

        with pytest.raises(KeyError):
            connect()

        assert server.closed.wait(5)

    def test_no_warning_if_it_is_closed(self, sync_client):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            with sync_opener(sync_client, "/echo")():
                pass
            gc.collect()


def test_trio(server):
    async def main() -> None:
        client = api.APIClient(base_url=server.url)
        async with await opener(client, "/later", ping_interval=0.1)(after=0.3) as socket:
            with pytest.raises(TimeoutError):
                await socket.receive(timeout=0.05)
            assert await socket.receive() == "later"
        socket = await opener(client, "/echo")()
        async with anyio.create_task_group() as group:
            group.start_soon(socket.send, "a")
            assert await socket.receive() == "a"

            async def close() -> None:
                await anyio.sleep(0.05)
                await socket.aclose()

            group.start_soon(close)
            assert [message async for message in socket] == []
        await client.aclose()

    anyio.run(main, backend="trio")


NO_SYNC = [aiohttp_backend.AiohttpHTTPBackend, requests_backend.RequestsHTTPBackend]
NO_ASYNC = [requests_backend.RequestsHTTPBackend, niquests_backend.NiquestsHTTPBackend]


@pytest.mark.parametrize("backend", [*NO_SYNC, niquests_backend.NiquestsHTTPBackend])
def test_backends_without_sync_websockets(backend):
    config = api.BaseConfig(base_url="http://localhost:1")
    config.http_backend = backend.from_config(config)

    with pytest.raises(NotImplementedError, match=f"{backend.__name__} does not support WebSockets in sync functions"):
        sync_opener(api.APIClient(config=config), "/echo")()


@pytest.mark.parametrize("backend", NO_ASYNC)
@pytest.mark.asyncio
async def test_backends_without_async_websockets(backend):
    config = api.BaseConfig(base_url="http://localhost:1")
    config.http_backend = backend.from_config(config)

    with pytest.raises(NotImplementedError, match="in async functions.*HttpxHTTPBackend"):
        await opener(api.APIClient(config=config), "/echo")()


class TestDecoration:
    client = api.APIClient(base_url="http://localhost:1")

    def test_result_must_be_a_websocket(self):
        with pytest.raises(TypeError, match=r"must be WebSocket\[ReceivedType, SentType\]"):

            @self.client.websocket("/")
            def connect(result: str) -> str:
                return result

    def test_sync_and_async_do_not_mix(self):
        with pytest.raises(TypeError, match=r"must be AsyncWebSocket\["):

            @self.client.websocket("/")
            async def connect(result: WebSocket[str, str]) -> WebSocket[str, str]:
                return result

    def test_no_data(self):
        with pytest.raises(TypeError, match="can't have a 'data' parameter"):

            @self.client.websocket("/")
            def connect(result: WebSocket[str, str], data: dict) -> WebSocket[str, str]:
                return result

    @pytest.mark.parametrize("types", [(str | Said, str), (str, bytes | Said)])
    def test_raw_and_json_do_not_mix(self, types):
        with pytest.raises(TypeError, match="mixes str or bytes with other types"):
            opener(self.client, "/", *types)

    @pytest.mark.parametrize("received", [str, dict, Said, Said | Left])
    def test_ignore_unknown_needs_a_discriminated_union(self, received):
        with pytest.raises(TypeError, match="needs a discriminated union"):
            opener(self.client, "/", received, ignore_unknown=True)

    def test_subprotocols_is_a_list(self):
        with pytest.raises(TypeError, match="must be a list"):
            self.client.websocket("/", subprotocols="v1")

    def test_memoize(self):
        with pytest.raises(TypeError, match="can't be used on 'connect'"):
            cache.memoize(ttl=1)(opener(self.client, "/"))


def test_a_handshake_that_cannot_connect_raises_the_error_of_the_library():
    import httpx2

    with sockets.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    client = api.APIClient(base_url=f"http://127.0.0.1:{port}")

    with pytest.raises(httpx2.ConnectError):
        sync_opener(client, "/echo")()

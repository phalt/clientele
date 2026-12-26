"""Reconnection of server-sent events: SSE(max_reconnects=...)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
import typing

import pytest

from clientele.api import SSE, APIClient, AsyncStream, BaseConfig, Stream, exceptions
from clientele.http import backends, fake_backend

DROP = ConnectionResetError("reset")
EVENTS = {"content-type": "text/event-stream"}


class Reply(typing.NamedTuple):
    """What the server does with one connection."""

    steps: typing.Sequence[bytes | Exception] = ()
    status_code: int = 200
    headers: dict[str, str] = EVENTS


class Server(fake_backend.FakeHTTPBackend):
    """Gives one reply, or one error, for each connection. The last one is repeated."""

    def __init__(self, *replies: Reply | Exception) -> None:
        super().__init__()
        self.replies = replies
        self.sent_headers: list[dict[str, str]] = []
        self.open = 0

    def _reply(self, headers: dict[str, str]) -> Reply:
        self.sent_headers.append(headers)
        reply = self.replies[min(len(self.sent_headers), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        self.open += 1
        return reply

    @contextlib.contextmanager
    def open_sync_stream(self, method: str, url: str, **kwargs: typing.Any) -> typing.Iterator[backends.StreamResponse]:
        reply = self._reply(kwargs["headers"])

        def chunks() -> typing.Iterator[bytes]:
            for step in reply.steps:
                if isinstance(step, Exception):
                    raise step
                yield step

        try:
            yield backends.StreamResponse(reply.status_code, reply.headers, method, url, chunks())
        finally:
            self.open -= 1

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self, method: str, url: str, **kwargs: typing.Any
    ) -> typing.AsyncIterator[backends.AsyncStreamResponse]:
        reply = self._reply(kwargs["headers"])

        async def chunks() -> typing.AsyncIterator[bytes]:
            for step in reply.steps:
                if isinstance(step, Exception):
                    raise step
                yield step

        try:
            yield backends.AsyncStreamResponse(reply.status_code, reply.headers, method, url, chunks())
        finally:
            self.open -= 1


def open_sync(server: Server, sse: SSE, **call: typing.Any) -> Stream[str]:
    @APIClient(config=BaseConfig(base_url="http://test", http_backend=server)).get("/events", streaming_response=sse)
    def events(result: Stream[str]) -> Stream[str]:
        return result

    return events(**call)


async def open_async(server: Server, sse: SSE, **call: typing.Any) -> AsyncStream[str]:
    @APIClient(config=BaseConfig(base_url="http://test", http_backend=server)).get("/events", streaming_response=sse)
    async def events(result: AsyncStream[str]) -> AsyncStream[str]:
        return result

    return await events(**call)


Outcome = tuple[list[str], Exception | None]


@pytest.fixture(params=["sync", "async"])
def read(request) -> typing.Callable[..., Outcome]:
    """Read a stream to its end. Gives the items, and the error if there was one."""

    def read_sync(server: Server, **options: typing.Any) -> Outcome:
        items: list[str] = []
        try:
            for item in open_sync(server, make_sse(options), **options):
                items.append(item)
        except exceptions.APIException as error:
            return items, error
        return items, None

    async def read_async(server: Server, **options: typing.Any) -> Outcome:
        items: list[str] = []
        try:
            async for item in await open_async(server, make_sse(options), **options):
                items.append(item)
        except exceptions.APIException as error:
            return items, error
        return items, None

    def make_sse(options: dict[str, typing.Any]) -> SSE:
        settings: dict[str, typing.Any] = {"max_reconnects": 2, "reconnect_delay": 0, **options.pop("sse", {})}
        return SSE(**settings)

    def run(server: Server, **options: typing.Any) -> Outcome:
        if request.param == "sync":
            outcome = read_sync(server, **options)
        else:
            outcome = asyncio.run(read_async(server, **options))
        assert server.open == 0, "a connection was not closed"
        return outcome

    return run


END = Reply(status_code=204, headers={})


@pytest.fixture
def delays(monkeypatch) -> list[float]:
    """Records the waits, and does not wait."""
    waits: list[float] = []

    class Event(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            assert timeout is not None
            waits.append(timeout)
            return False

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("clientele.api.stream.stream.threading.Event", Event)
    monkeypatch.setattr("clientele.api.stream.stream.asyncio.sleep", sleep)
    return waits


class TestReconnects:
    @pytest.mark.parametrize("end", [[DROP], [TimeoutError()], []], ids=["dropped", "timeout", "normal end"])
    def test_continues_after_the_last_event(self, read, end):
        server = Server(Reply([b"id: 1\ndata: a\n\nid: 2\ndata: lost", *end]), Reply([b"id: 2\ndata: b\n\n"]), END)
        assert read(server) == (["a", "b"], None)
        assert [headers.get("Last-Event-ID") for headers in server.sent_headers] == [None, "1", "2"]

    def test_the_id_is_kept_if_the_next_connection_has_none(self, read):
        server = Server(Reply([b"id: 1\ndata: a\n\n"]), Reply([b"data: b\n\n"]), END)
        assert read(server)[0] == ["a", "b"]
        assert server.sent_headers[2]["Last-Event-ID"] == "1"

    def test_an_id_from_the_caller_is_used_until_the_server_sends_one(self, read):
        server = Server(Reply(), Reply([b"id: 9\ndata: a\n\n"]), END)
        read(server, headers={"last-event-id": "7"})
        ids = [{n: v for n, v in h.items() if n.lower() == "last-event-id"} for h in server.sent_headers]
        assert ids == [{"last-event-id": "7"}, {"last-event-id": "7"}, {"Last-Event-ID": "9"}]

    def test_sentinel_ends_the_stream(self, read):
        server = Server(Reply([b"data: a\n\n"]), Reply([b"data: b\n\ndata: [DONE]\n\n"]))
        assert read(server, sse={"sentinel": "[DONE]"}) == (["a", "b"], None)
        assert len(server.sent_headers) == 2

    def test_sentinel_without_a_blank_line_ends_the_stream(self, read):
        server = Server(Reply([b"data: a\n\ndata: [DONE]"]))
        assert read(server, sse={"sentinel": "[DONE]"}) == (["a"], None)
        assert len(server.sent_headers) == 1

    def test_json_response_ends_the_stream(self, read):
        server = Server(Reply([DROP]), Reply([b"{}"], headers={"content-type": "application/json"}))
        assert read(server, sse={"allow_json": True}) == (["{}"], None)

    def test_response_is_the_newest_one(self):
        server = Server(Reply([b"data: a\n\n"]), Reply([b"data: b\n\n"], headers={**EVENTS, "x-server": "2"}))
        with open_sync(server, SSE(max_reconnects=1, reconnect_delay=0)) as stream:
            assert next(stream) == "a"
            assert "x-server" not in stream.response.headers
            assert next(stream) == "b"
            assert stream.response.headers["x-server"] == "2"


class TestFailures:
    def test_off_by_default(self, read):
        server = Server(Reply([b"data: a\n\n", DROP]))
        items, error = read(server, sse={"max_reconnects": 0})
        assert items == ["a"] and isinstance(error, exceptions.StreamConnectionError)
        assert len(server.sent_headers) == 1

    def test_raises_the_last_error_after_the_last_try(self, read):
        refused = ConnectionRefusedError("refused")
        server = Server(Reply([b"data: a\n\n", DROP]), refused)
        items, error = read(server)
        assert items == ["a"]
        assert isinstance(error, exceptions.StreamConnectionError)
        assert error.__cause__ is refused
        assert len(server.sent_headers) == 3

    def test_the_count_starts_again_when_something_arrives(self, read):
        alive = Reply([b": hi\n", DROP])
        server = Server(alive, DROP, alive, DROP, alive, DROP, END)
        assert read(server) == ([], None)

    @pytest.mark.parametrize("status_code", [408, 429, 500, 503])
    def test_temporary_status_is_a_failed_try(self, read, status_code):
        failure = Reply(status_code=status_code)
        assert read(Server(Reply(), failure, Reply([b"data: a\n\n"]), END)) == (["a"], None)
        _, error = read(Server(Reply(), failure))
        assert isinstance(error, exceptions.HTTPStatusError)
        assert error.response.status_code == status_code

    @pytest.mark.parametrize(
        ("reply", "expected"),
        [
            (Reply(status_code=401), exceptions.HTTPStatusError),
            (Reply(status_code=302), exceptions.HTTPStatusError),
            (Reply(headers={"content-type": "text/html"}), exceptions.UnexpectedContentType),
            (UnicodeEncodeError("ascii", "é", 0, 1, "no"), exceptions.StreamConnectionError),
        ],
    )
    def test_other_errors_raise_immediately(self, read, reply, expected):
        server = Server(Reply(), reply)
        assert type(read(server)[1]) is expected
        assert len(server.sent_headers) == 2

    def test_missing_sentinel(self, read):
        server = Server(Reply())
        assert isinstance(read(server, sse={"sentinel": "[DONE]"})[1], exceptions.StreamIncomplete)
        assert len(server.sent_headers) == 3

    def test_an_invalid_event_is_not_a_connection_problem(self, read):
        server = Server(Reply([b"data: " + b"a" * 100]))
        assert isinstance(read(server, sse={"max_event_size": 50})[1], exceptions.EventTooLarge)
        assert len(server.sent_headers) == 1

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_only_for_get(self, method):
        client = APIClient(base_url="http://test")

        def events(result: Stream[str]) -> Stream[str]:
            return result

        with pytest.raises(TypeError, match="only GET"):
            getattr(client, method)("/events", streaming_response=SSE(max_reconnects=1))(events)


class TestDelay:
    def test_doubles_up_to_a_limit(self, read, delays):
        read(Server(Reply(), DROP), sse={"max_reconnects": 7, "reconnect_delay": 3})
        assert delays == [3, 6, 12, 24, 48, 60, 60]

    def test_failed_tries_wait_even_if_the_delay_is_zero(self, read, delays):
        read(Server(Reply([b"retry: 0\n\n"]), DROP), sse={"max_reconnects": 3})
        assert delays == [0, 0.1, 0.2]

    def test_server_sets_it_and_it_is_kept(self, read, delays):
        read(Server(Reply([b"retry: 100\n\n"]), Reply([b"data: a\n\n"]), END), sse={"reconnect_delay": 3})
        assert delays == [0.1, 0.1]

    @pytest.mark.parametrize(("retry", "delay"), [(b"90000", 90), (b"9" * 400, 24 * 60 * 60)], ids=["90 s", "huge"])
    def test_long_time_from_the_server(self, read, delays, retry, delay):
        read(Server(Reply([b"retry: " + retry + b"\n\n"]), DROP))
        assert delays == [delay, delay]


class TestCloseWhileWaiting:
    def test_sync(self):
        server = Server(Reply([b"data: a\n\n"]))
        stream = open_sync(server, SSE(max_reconnects=1, reconnect_delay=30))
        assert next(stream) == "a"
        timer = threading.Timer(0.05, stream.close)
        started = time.monotonic()
        timer.start()
        assert list(stream) == []
        timer.join()
        assert time.monotonic() - started < 5
        assert (len(server.sent_headers), server.open) == (1, 0)

    @pytest.mark.asyncio
    async def test_async(self):
        server = Server(Reply([b"data: a\n\n"]))
        stream = await open_async(server, SSE(max_reconnects=1, reconnect_delay=30))
        assert await anext(stream) == "a"
        reader = asyncio.create_task(anext(stream, "ended"))
        await asyncio.sleep(0.05)
        await stream.aclose()
        assert await asyncio.wait_for(reader, 5) == "ended"
        assert (len(server.sent_headers), server.open) == (1, 0)

    def test_close_during_the_new_connection(self):
        """The connection that opens after close() is closed too."""
        streams: list[Stream[str]] = []

        class ClosesWhileConnecting(Server):
            def _reply(self, headers: dict[str, str]) -> Reply:
                if streams:
                    streams[0].close()
                return super()._reply(headers)

        server = ClosesWhileConnecting(Reply([b"data: a\n\n"]))
        streams.append(open_sync(server, SSE(max_reconnects=1, reconnect_delay=0)))
        assert list(streams[0]) == ["a"]
        assert (len(server.sent_headers), server.open) == (2, 0)

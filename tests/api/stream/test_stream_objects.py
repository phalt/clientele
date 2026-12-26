"""Stream and AsyncStream: what they expose, and when they close the response."""

from __future__ import annotations

import asyncio
import collections.abc
import contextlib
import gc
import logging
import threading
import typing
import warnings
from typing import AsyncIterator, Iterator

import pytest
from pydantic import BaseModel

from clientele import cache
from clientele.api import APIClient, AsyncStream, BaseConfig, Lines, Stream, exceptions
from clientele.http import backends, fake_backend


class ScriptedBackend(fake_backend.FakeHTTPBackend):
    """Streams given steps: bytes are sent and exceptions are raised. Records if the response was closed."""

    def __init__(
        self,
        *steps: bytes | BaseException,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        hang: bool = False,
    ) -> None:
        super().__init__()
        self.steps = steps
        self.status_code = status_code
        self.headers = headers or {}
        self.hang = hang
        self.sent = 0
        self.closed = 0
        self.released = threading.Event()

    def _next(self, step: bytes | BaseException) -> bytes:
        if isinstance(step, BaseException):
            raise step
        self.sent += 1
        return step

    @contextlib.contextmanager
    def open_sync_stream(self, method: str, url: str, **kwargs: typing.Any) -> typing.Iterator[backends.StreamResponse]:
        def chunks() -> Iterator[bytes]:
            for step in self.steps:
                yield self._next(step)
            if self.hang:
                self.released.wait(5)
                raise OSError("closed while reading")

        try:
            yield backends.StreamResponse(self.status_code, self.headers, method, url, chunks())
        finally:
            self.closed += 1
            self.released.set()

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self, method: str, url: str, **kwargs: typing.Any
    ) -> typing.AsyncIterator[backends.AsyncStreamResponse]:
        async def chunks() -> AsyncIterator[bytes]:
            for step in self.steps:
                yield self._next(step)
            if self.hang:
                await asyncio.sleep(5)

        try:
            yield backends.AsyncStreamResponse(self.status_code, self.headers, method, url, chunks())
        finally:
            self.closed += 1


def make_client(backend: backends.HTTPBackend, **config: typing.Any) -> APIClient:
    return APIClient(config=BaseConfig(base_url="http://test", http_backend=backend, **config))


def open_sync(backend: backends.HTTPBackend) -> Stream[str]:
    @make_client(backend).get("/lines", streaming_response=True)
    def read_lines(result: Stream[str]) -> Stream[str]:
        return result

    return read_lines()


async def open_async(backend: backends.HTTPBackend) -> AsyncStream[str]:
    @make_client(backend).get("/lines", streaming_response=True)
    async def read_lines(result: AsyncStream[str]) -> AsyncStream[str]:
        return result

    return await read_lines()


@contextlib.contextmanager
def resource_warnings() -> typing.Iterator[list[str]]:
    messages: list[str] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        yield messages
        gc.collect()
    messages.extend(
        str(w.message) for w in caught if w.category is ResourceWarning and "was not closed" in str(w.message)
    )


class TestSync:
    @pytest.mark.parametrize("annotation", [Iterator[str], Stream[str]])
    def test_both_annotations_give_a_stream(self, annotation):
        backend = ScriptedBackend(b"a\nb\n")

        def read_lines(result):
            return result

        read_lines.__annotations__ = {"result": annotation, "return": annotation}
        stream = make_client(backend).get("/lines", streaming_response=True)(read_lines)()
        assert isinstance(stream, Stream)
        assert isinstance(stream, collections.abc.Iterator)
        assert list(stream) == ["a", "b"]

    def test_response_details(self):
        stream = open_sync(ScriptedBackend(b"a\n", status_code=201, headers={"X-Request-Id": "7"}))
        with stream:
            assert stream.response.status_code == 201
            assert stream.response.headers["x-request-id"] == "7"
            assert stream.response.request_method == "GET"
            assert stream.response.request_url.endswith("/lines")
            assert stream.last_event_id == ""

    def test_closes_when_exhausted(self):
        backend = ScriptedBackend(b"a\n")
        stream = open_sync(backend)
        assert list(stream) == ["a"]
        assert backend.closed == 1

    def test_break_inside_with_closes(self):
        backend = ScriptedBackend(b"a\nb\n", b"c\n")
        with open_sync(backend) as stream:
            for _ in stream:
                break
            assert backend.closed == 0
        assert backend.closed == 1
        assert backend.sent == 1

    def test_close_before_the_first_item(self):
        backend = ScriptedBackend(b"a\n")
        open_sync(backend).close()
        assert (backend.closed, backend.sent) == (1, 0)

    def test_iteration_ends_after_close_and_close_twice_is_harmless(self):
        backend = ScriptedBackend(b"a\nb\n")
        stream = open_sync(backend)
        assert next(stream) == "a"
        stream.close()
        stream.close()
        assert list(stream) == []
        assert backend.closed == 1

    def test_items_before_a_failure_are_delivered(self):
        backend = ScriptedBackend(b"a\nb\n", ConnectionResetError("reset"))
        stream = open_sync(backend)
        assert [next(stream), next(stream)] == ["a", "b"]
        with pytest.raises(exceptions.StreamConnectionError) as exc_info:
            next(stream)
        assert not isinstance(exc_info.value, exceptions.StreamTimeout)
        assert isinstance(exc_info.value.__cause__, ConnectionResetError)
        assert exc_info.value.response.status_code == 200
        assert backend.closed == 1
        assert list(stream) == []

    def test_timeout_is_its_own_error(self):
        with pytest.raises(exceptions.StreamTimeout, match="read timeout"):
            next(open_sync(ScriptedBackend(TimeoutError())))

    def test_close_from_another_thread_ends_iteration(self):
        backend = ScriptedBackend(b"a\n", hang=True)
        stream = open_sync(backend)
        assert next(stream) == "a"
        timer = threading.Timer(0.05, stream.close)
        timer.start()
        assert list(stream) == []
        timer.join()

    def test_leaked_stream_warns_and_closes(self):
        backend = ScriptedBackend(b"a\nb\n")
        with resource_warnings() as messages:
            stream = open_sync(backend)
            next(stream)
            del stream
        assert len(messages) == 1
        assert backend.closed == 1

    @pytest.mark.parametrize("finish", [list, Stream.close])
    def test_finished_stream_does_not_warn(self, finish):
        with resource_warnings() as messages:
            stream = open_sync(ScriptedBackend(b"a\n"))
            finish(stream)
            del stream
        assert messages == []


class TestAsync:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("annotation", [AsyncIterator[str], AsyncStream[str]])
    async def test_both_annotations_give_a_stream(self, annotation):
        async def read_lines(result):
            return result

        read_lines.__annotations__ = {"result": annotation, "return": annotation}
        client = make_client(ScriptedBackend(b"a\nb\n"))
        stream = await client.get("/lines", streaming_response=True)(read_lines)()
        assert isinstance(stream, AsyncStream)
        assert isinstance(stream, collections.abc.AsyncIterator)
        assert [item async for item in stream] == ["a", "b"]

    @pytest.mark.asyncio
    async def test_break_inside_async_with_closes(self):
        backend = ScriptedBackend(b"a\nb\n")
        async with await open_async(backend) as stream:
            async for _ in stream:
                break
            assert backend.closed == 0
        assert backend.closed == 1
        assert [item async for item in stream] == []

    @pytest.mark.asyncio
    async def test_close_before_the_first_item(self):
        backend = ScriptedBackend(b"a\n")
        stream = await open_async(backend)
        await stream.aclose()
        await stream.aclose()
        assert (backend.closed, backend.sent) == (1, 0)

    @pytest.mark.asyncio
    async def test_failure_while_reading(self):
        backend = ScriptedBackend(b"a\n", ConnectionResetError("reset"))
        stream = await open_async(backend)
        assert await anext(stream) == "a"
        with pytest.raises(exceptions.StreamConnectionError) as exc_info:
            await anext(stream)
        assert isinstance(exc_info.value.__cause__, ConnectionResetError)
        assert backend.closed == 1

    @pytest.mark.asyncio
    async def test_aclose_from_another_task_ends_the_reader(self):
        backend = ScriptedBackend(b"a\n", hang=True)
        stream = await open_async(backend)

        async def read() -> list[str]:
            items = [item async for item in stream]
            # The task is not left in a cancelled state
            await asyncio.sleep(0)
            return items

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        await asyncio.wait_for(stream.aclose(), 1)
        assert await asyncio.wait_for(reader, 1) == ["a"]
        assert reader.cancelling() == 0
        assert backend.closed == 1

    @pytest.mark.asyncio
    async def test_cancelling_the_reader_cancels_it_and_closes(self):
        backend = ScriptedBackend(b"a\n", hang=True)
        stream = await open_async(backend)
        reader = asyncio.create_task(_drain(stream))
        await asyncio.sleep(0.05)
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
        assert backend.closed == 1

    @pytest.mark.asyncio
    async def test_cancel_and_aclose_together_still_cancel_the_reader(self):
        stream = await open_async(ScriptedBackend(hang=True))
        reader = asyncio.create_task(_drain(stream))
        await asyncio.sleep(0.05)
        reader.cancel()
        await stream.aclose()
        with pytest.raises(asyncio.CancelledError):
            await reader

    @pytest.mark.asyncio
    async def test_two_readers_are_an_error(self):
        stream = await open_async(ScriptedBackend(hang=True))
        async with stream:
            reader = asyncio.create_task(_drain(stream))
            await asyncio.sleep(0.05)
            with pytest.raises(RuntimeError, match="Another task"):
                await anext(stream)
        assert await reader == []

    @pytest.mark.asyncio
    async def test_leaked_stream_warns(self):
        with resource_warnings() as messages:
            stream = await open_async(ScriptedBackend(b"a\nb\n"))
            await anext(stream)
            del stream
        assert len(messages) == 1

    @pytest.mark.asyncio
    async def test_finished_stream_does_not_warn(self):
        with resource_warnings() as messages:
            stream = await open_async(ScriptedBackend(b"a\n"))
            await _drain(stream)
            del stream
        assert messages == []


async def _drain(stream: AsyncStream[str]) -> list[str]:
    return [item async for item in stream]


class TestStatus:
    @pytest.mark.parametrize("status_code", [302, 304, 404, 500])
    def test_error_statuses_raise(self, status_code):
        backend = ScriptedBackend(b"body", status_code=status_code)
        with pytest.raises(exceptions.HTTPStatusError) as exc_info:
            open_sync(backend)
        assert exc_info.value.response.text == "body"
        assert backend.closed == 1

    def test_no_content_is_an_empty_stream(self):
        backend = ScriptedBackend(status_code=204)
        assert list(open_sync(backend)) == []
        assert backend.closed == 1

    def test_the_error_has_what_arrived_if_the_body_fails(self):
        with pytest.raises(exceptions.HTTPStatusError) as exc_info:
            open_sync(ScriptedBackend(b"part", ConnectionResetError(), status_code=500))
        assert exc_info.value.response.text == "part"

    def test_error_body_size_is_limited(self):
        with pytest.raises(exceptions.HTTPStatusError) as exc_info:
            open_sync(ScriptedBackend(*[b"x" * 100_000] * 20, status_code=500))
        assert len(exc_info.value.response.content) == 1024 * 1024

    @pytest.mark.asyncio
    async def test_error_body_time_is_limited(self, monkeypatch):
        monkeypatch.setattr("clientele.api.stream.opener._ERROR_BODY_SECONDS", 0.05)
        with pytest.raises(exceptions.HTTPStatusError) as exc_info:
            await asyncio.wait_for(open_async(ScriptedBackend(b"part", status_code=500, hang=True)), 2)
        assert exc_info.value.response.text == "part"

    def test_status_is_logged(self, caplog):
        logger = logging.getLogger("clientele-test")
        client = make_client(ScriptedBackend(b"", headers={"Set-Cookie": "secret"}), logger=logger)

        @client.get("/lines", streaming_response=True)
        def read_lines(result: Stream[str]) -> Stream[str]:
            return result

        with caplog.at_level(logging.DEBUG):
            list(read_lines())
        assert "HTTP Streaming Response: GET /lines -> 200" in caplog.text
        assert "secret" not in caplog.text


class Cat(BaseModel):
    meows: int


class Dog(BaseModel):
    barks: int


class TestLineItems:
    def read(self, annotation: typing.Any, body: bytes, **options: typing.Any) -> list[typing.Any]:
        def read_lines(result):
            return result

        read_lines.__annotations__ = {"result": Iterator[annotation]}
        client = make_client(ScriptedBackend(body))
        options.setdefault("streaming_response", True)
        return list(client.get("/lines", **options)(read_lines)())

    def test_union_gives_models(self):
        assert self.read(Cat | Dog, b'{"barks": 1}\n{"meows": 2}\n') == [Dog(barks=1), Cat(meows=2)]

    def test_line_that_matches_no_member_raises(self):
        import pydantic

        with pytest.raises(pydantic.ValidationError):
            self.read(Cat | Dog, b'{"moos": 1}\n')

    def test_union_with_str_keeps_text_that_is_not_json(self):
        assert self.read(Cat | str, b'{"meows": 1}\nplain text\n') == [Cat(meows=1), "plain text"]

    def test_annotated_model(self):
        assert self.read(typing.Annotated[Cat, "note"], b'{"meows": 1}\n') == [Cat(meows=1)]

    def test_parser_skips_an_item_with_none(self):
        def parse(line: str) -> Cat | None:
            return Cat(meows=len(line)) if line != "skip" else None

        assert self.read(Cat, b"a\nskip\nbb\n", response_parser=parse) == [Cat(meows=1), Cat(meows=2)]

    def test_null_without_a_parser_is_an_item(self):
        assert self.read(Cat | None, b'null\n{"meows": 1}\n') == [None, Cat(meows=1)]


class TestLineLimit:
    def stream(self, *chunks: bytes, **options: typing.Any) -> tuple[Stream[str], ScriptedBackend]:
        backend = ScriptedBackend(*chunks)
        options.setdefault("streaming_response", Lines(max_line_size=4))

        @make_client(backend).get("/lines", **options)
        def read_lines(result: Stream[str]) -> Stream[str]:
            return result

        return read_lines(), backend

    @pytest.mark.parametrize("chunks", [[b"ab\nabcd\nabcde\n"], [b"ab\nab", b"cd\nab", b"cd", b"e"]])
    def test_a_longer_line_raises_after_the_lines_before_it(self, chunks):
        stream, backend = self.stream(*chunks)
        assert [next(stream), next(stream)] == ["ab", "abcd"]
        with pytest.raises(exceptions.LineTooLarge, match=r"max_line_size \(4 bytes\)"):
            next(stream)
        assert backend.closed == 1

    def test_a_line_that_never_ends_is_not_read_forever(self):
        stream, backend = self.stream(*[b"ab"] * 100)
        with pytest.raises(exceptions.LineTooLarge):
            next(stream)
        assert backend.sent == 3

    def test_the_limit_counts_bytes(self):
        with pytest.raises(exceptions.LineTooLarge):
            list(self.stream("ééé\n".encode())[0])

    def test_default_limit(self):
        limit = 10 * 1024 * 1024
        stream, _ = self.stream(b"a" * limit, b"\n", b"a" * limit, b"a", streaming_response=True)
        assert len(next(stream)) == limit
        with pytest.raises(exceptions.LineTooLarge):
            next(stream)

    def test_no_limit(self):
        body = b"a" * (10 * 1024 * 1024 + 1)
        stream, _ = self.stream(body, streaming_response=Lines(max_line_size=None))
        assert len(next(stream)) == len(body)
        stream.close()


@pytest.mark.parametrize("is_async", [False, True])
def test_memoize_rejects_a_streamed_function(is_async):
    client = make_client(ScriptedBackend())
    with pytest.raises(TypeError, match="read only once"):
        if is_async:

            @cache.memoize()
            @client.get("/lines", streaming_response=True)
            async def aread_lines(result: AsyncStream[str]) -> AsyncStream[str]:
                return result
        else:

            @cache.memoize()
            @client.get("/lines", streaming_response=True)
            def read_lines(result: Stream[str]) -> Stream[str]:
                return result

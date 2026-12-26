"""Server-sent events through the API client: streaming_response=SSE(...)."""

from __future__ import annotations

import asyncio
import sys
import textwrap
import threading
import typing
from typing import Annotated, Literal

import pytest
import typing_extensions
import werkzeug
from pydantic import BaseModel, Field, Json, ValidationError

from clientele import testing
from clientele.api import (
    SSE,
    APIClient,
    AsyncStream,
    BaseConfig,
    ServerSentEvent,
    SSEEvent,
    Stream,
    exceptions,
)
from clientele.http import aiohttp_backend, backends, httpx_backend, niquests_backend, requests_backend

EVENT_STREAM = {"content-type": "text/event-stream; charset=utf-8"}


class Delta(BaseModel):
    type: Literal["delta"]
    text: str


class Usage(BaseModel):
    type: Literal["usage"]
    output_tokens: int


ChatChunk = Annotated[Delta | Usage, Field(discriminator="type")]


class Token(BaseModel):
    text: str


class TokenEvent(SSEEvent):
    event: Literal["token"]
    data: Json[Token]


class DoneEvent(SSEEvent):
    event: Literal["done"]


BuildEvent = Annotated[TokenEvent | DoneEvent, Field(discriminator="event")]


def open_events(
    item_type: typing.Any,
    body: str | list[str],
    sse: SSE = SSE(),
    *,
    status_code: int = 200,
    headers: dict[str, str] = EVENT_STREAM,
    **options: typing.Any,
) -> Stream[typing.Any]:
    client = APIClient(base_url="http://test")
    fake = testing.configure_client_for_testing(client)
    fake.queue_stream("/events", [body] if isinstance(body, str) else body, status_code=status_code, headers=headers)

    def read_events(result):
        return result

    read_events.__annotations__ = {"result": Stream[item_type]}
    return client.get("/events", streaming_response=sse, **options)(read_events)()


class TestItemTypes:
    def test_str_gives_the_raw_data(self):
        assert list(open_events(str, 'data: a\ndata: b\n\ndata: "c"\n\n')) == ["a\nb", '"c"']

    def test_server_sent_event_gives_everything(self):
        events = open_events(ServerSentEvent, 'id: 1\nevent: x\nretry: 5\ndata: {"a": 1}\n\n')
        (event,) = events
        assert event == ServerSentEvent(event="x", data='{"a": 1}', id="1", retry=5)
        assert event.json() == {"a": 1}
        assert events.last_event_id == "1"

    def test_model(self):
        assert list(open_events(Token, 'data: {"text": "a"}\n\n')) == [Token(text="a")]

    def test_union_of_models(self):
        body = 'data: {"type": "delta", "text": "a"}\n\ndata: {"type": "usage", "output_tokens": 1}\n\n'
        assert list(open_events(ChatChunk, body)) == [
            Delta(type="delta", text="a"),
            Usage(type="usage", output_tokens=1),
        ]

    def test_other_types_are_json(self):
        assert list(open_events(dict, 'data: {"a": 1}\n\n')) == [{"a": 1}]
        assert list(open_events(int, "data: 1\n\ndata: 2\n\n")) == [1, 2]
        assert list(open_events(list[Token], 'data: [{"text": "a"}]\n\n')) == [[Token(text="a")]]

    def test_envelopes(self):
        items = list(open_events(BuildEvent, 'event: token\nid: 3\ndata: {"text": "a"}\n\nevent: done\ndata:\n\n'))
        assert [type(item) for item in items] == [TokenEvent, DoneEvent]
        assert items[0].data == Token(text="a")
        assert (items[0].id, items[1].id, items[1].data) == ("3", "3", "")

    @pytest.mark.parametrize("mixed", [TokenEvent | Token, ServerSentEvent | Token])
    def test_events_mixed_with_data_types_are_rejected(self, mixed):
        with pytest.raises(TypeError, match="mixes events with other types"):
            open_events(mixed, "")

    def test_last_event_id_is_that_of_the_item_read(self):
        events = open_events(str, "id: 1\ndata: a\n\nid: 2\ndata: b\n\n")
        with events:
            next(events)
            assert events.last_event_id == "1"
            next(events)
            assert events.last_event_id == "2"


class TestSentinel:
    def test_ends_the_stream_without_validation(self):
        body = 'data: {"text": "a"}\n\ndata: [DONE]\n\ndata: not json\n\n'
        assert list(open_events(Token, body, SSE(sentinel="[DONE]"))) == [Token(text="a")]

    def test_does_not_wait_for_the_body_to_end(self):
        chunks = ["data: a\n\ndata: [DONE]\n\n", "data: \xff"]
        assert list(open_events(str, chunks, SSE(sentinel="[DONE]"))) == ["a"]

    @pytest.mark.parametrize(("tail", "where"), [("", "after an event"), ("data: b\n", "inside an event")])
    def test_missing_sentinel_raises(self, tail, where):
        events = open_events(str, "data: a\n\n" + tail, SSE(sentinel="[DONE]"))
        assert next(events) == "a"
        with pytest.raises(exceptions.StreamIncomplete, match=where):
            next(events)
        assert list(events) == []

    @pytest.mark.parametrize("end", ["data: [DONE]", "data: [DONE]\n", "id: 2\r\ndata:[DONE]\r\n"])
    def test_sentinel_without_a_blank_line_after_it(self, end):
        assert list(open_events(str, "data: a\n\n" + end, SSE(sentinel="[DONE]"))) == ["a"]

    @pytest.mark.parametrize("end", ["data: [DON", "data: a\ndata: [DONE]", "event: [DONE]\n", ": [DONE]"])
    def test_other_incomplete_events_are_not_the_sentinel(self, end):
        with pytest.raises(exceptions.StreamIncomplete):
            list(open_events(str, end, SSE(sentinel="[DONE]")))

    def test_without_a_sentinel_the_end_of_the_body_is_normal(self):
        assert list(open_events(str, "data: a\n\ndata: b\n")) == ["a"]

    def test_no_content_needs_no_sentinel(self):
        assert list(open_events(str, "", SSE(sentinel="[DONE]"), status_code=204, headers={})) == []


class TestIgnoreUnknown:
    def test_skips_unknown_tags_only(self):
        body = 'data: {"type": "new"}\n\ndata: {"type": "delta", "text": "a"}\n\n'
        assert list(open_events(ChatChunk, body, SSE(ignore_unknown=True))) == [Delta(type="delta", text="a")]

    def test_skips_unknown_event_names(self):
        body = "event: ping\ndata:\n\nevent: done\ndata:\n\n"
        assert [e.event for e in open_events(BuildEvent, body, SSE(ignore_unknown=True))] == ["done"]

    @pytest.mark.parametrize(
        "event",
        [
            'data: {"type": "delta"}',
            'data: {"no": "type"}',
            "data: not json",
            'data: {"type": "error", "message": "overloaded"}',
            'event: error\ndata: {"type": "overloaded"}',
        ],
    )
    def test_everything_else_raises(self, event):
        with pytest.raises(exceptions.StreamValidationError):
            next(open_events(ChatChunk, event + "\n\n", SSE(ignore_unknown=True)))

    def test_unknown_tag_inside_an_item_raises(self):
        class Outer(BaseModel):
            type: Literal["outer"]
            chunk: ChatChunk

        class Other(BaseModel):
            type: Literal["other"]

        union = Annotated[Outer | Other, Field(discriminator="type")]
        with pytest.raises(exceptions.StreamValidationError):
            next(open_events(union, 'data: {"type": "outer", "chunk": {"type": "new"}}\n\n', SSE(ignore_unknown=True)))

    @pytest.mark.parametrize("item_type", [str, ServerSentEvent, Token, Delta | Usage, dict, list[ChatChunk]])
    def test_needs_a_discriminated_union(self, item_type):
        with pytest.raises(TypeError, match="discriminated union"):
            open_events(item_type, "", SSE(ignore_unknown=True))

    def test_cannot_be_used_with_a_parser(self):
        def parse(event: ServerSentEvent) -> str:
            return event.data

        with pytest.raises(TypeError, match="response_parser"):
            open_events(str, "", SSE(ignore_unknown=True), response_parser=parse)


class TestResponseParser:
    def test_gets_the_event_and_skips_with_none(self):
        def parse(event: ServerSentEvent) -> Token | None:
            return Token(text=event.data) if event.event == "token" else None

        body = "event: token\ndata: a\n\ndata: b\n\nevent: token\ndata: c\n\n"
        assert list(open_events(Token, body, response_parser=parse)) == [Token(text="a"), Token(text="c")]

    def test_its_errors_are_not_changed(self):
        def parse(event: ServerSentEvent) -> Token:
            return Token.model_validate_json(event.data)

        with pytest.raises(ValidationError):
            next(open_events(Token, "data: x\n\n", response_parser=parse))

    def test_return_type_must_match(self):
        def parse(event: ServerSentEvent) -> int | None:
            return 1

        with pytest.raises(TypeError, match="does not match"):
            open_events(Token, "", response_parser=parse)


class TestErrors:
    def test_validation_error_has_the_event_and_the_cause(self):
        events = open_events(Token, 'event: x\ndata: {"text": 1}\n\ndata: {"text": "a"}\n\n')
        with pytest.raises(exceptions.StreamValidationError) as exc_info:
            next(events)
        error = exc_info.value
        assert error.event == ServerSentEvent(event="x", data='{"text": 1}')
        assert isinstance(error.__cause__, ValidationError)
        assert error.response.status_code == 200
        assert isinstance(error, exceptions.APIException)
        assert list(events) == []

    def test_event_too_large(self):
        events = open_events(str, "data: a\n\ndata: " + "b" * 100 + "\n\n", SSE(max_event_size=50))
        assert next(events) == "a"
        with pytest.raises(exceptions.EventTooLarge, match="max_event_size"):
            next(events)

    @pytest.mark.parametrize("headers", [{"content-type": "application/json"}, {}])
    def test_wrong_content_type_raises_at_the_call(self, headers):
        with pytest.raises(exceptions.UnexpectedContentType) as exc_info:
            open_events(str, '{"error": "quota"}' + " " * 5000, headers=headers)
        assert exc_info.value.response.status_code == 200
        assert exc_info.value.response.text.startswith('{"error": "quota"}')
        assert len(exc_info.value.response.content) == 4096

    @pytest.mark.parametrize("content_type", ["text/event-stream", "Text/Event-Stream;charset=UTF-8"])
    def test_content_type_parameters_and_case_are_ignored(self, content_type):
        assert list(open_events(str, "data: a\n\n", headers={"Content-Type": content_type})) == ["a"]

    def test_status_is_checked_before_the_content_type(self):
        with pytest.raises(exceptions.HTTPStatusError):
            open_events(str, "no", status_code=500, headers={})

    @pytest.mark.parametrize("value", [SSE, None, "sse"])
    def test_streaming_response_must_be_a_bool_or_sse(self, value):
        with pytest.raises(TypeError, match="streaming_response must be"):
            open_events(str, "", typing.cast(typing.Any, value))


class TestAllowJson:
    """An endpoint that answers with events or with one JSON document, as MCP servers do."""

    def open(self, item_type: typing.Any, body: str | list[str], *, sse=SSE(allow_json=True), **options: typing.Any):
        options.setdefault("headers", {"Content-Type": "application/json"})
        return open_events(item_type, body, sse, **options)

    @pytest.mark.parametrize(
        "content_type", ["application/json", "Application/JSON; charset=utf-8", "application/a+json"]
    )
    def test_json_is_one_item(self, content_type):
        stream = self.open(Token, ['{"text":', '\n"é"}'], headers={"Content-Type": content_type})
        assert list(stream) == [Token(text="é")]
        assert stream.last_event_id == ""

    def test_events_still_work(self):
        assert list(self.open(Token, 'data: {"text": "a"}\n\n', headers=EVENT_STREAM)) == [Token(text="a")]

    def test_json_needs_no_sentinel_but_events_do(self):
        sse = SSE(allow_json=True, sentinel="[DONE]")
        assert list(self.open(Token, '{"text": "a"}', sse=sse)) == [Token(text="a")]
        with pytest.raises(exceptions.StreamIncomplete):
            list(self.open(Token, "", sse=sse, headers=EVENT_STREAM))

    def test_other_item_types(self):
        event = ServerSentEvent(data='{"a": 1}')
        assert list(self.open(str, event.data)) == [event.data]
        assert list(self.open(ServerSentEvent, event.data)) == [event]

        def parse(event: ServerSentEvent) -> Token | None:
            return None

        assert list(self.open(Token, "a", response_parser=parse)) == []

    def test_ignore_unknown(self):
        sse = SSE(allow_json=True, ignore_unknown=True)
        assert list(self.open(ChatChunk, '{"type": "new"}', sse=sse)) == []

    def test_invalid_json_response(self):
        with pytest.raises(exceptions.StreamValidationError, match="The JSON response does not match") as exc_info:
            next(self.open(Token, "{}"))
        assert exc_info.value.event == ServerSentEvent(data="{}")

    def test_max_event_size(self):
        assert list(self.open(str, ["12", "34"], sse=SSE(allow_json=True, max_event_size=4))) == ["1234"]
        with pytest.raises(exceptions.EventTooLarge, match="JSON response is larger than max_event_size"):
            next(self.open(str, ["12", "345"], sse=SSE(allow_json=True, max_event_size=4)))

    @pytest.mark.parametrize("headers", [{}, {"Content-Type": "application/json"}])
    def test_accepted_without_a_body(self, headers):
        assert list(self.open(Token, "", status_code=202, headers=headers)) == []

    def test_an_empty_body_is_otherwise_invalid(self):
        with pytest.raises(exceptions.StreamValidationError):
            next(self.open(Token, ""))

    @pytest.mark.parametrize("headers", [{}, {"content-type": "text/html"}])
    def test_other_content_types_raise(self, headers):
        with pytest.raises(exceptions.UnexpectedContentType, match="text/event-stream or application/json"):
            self.open(Token, "x", headers=headers)

    def test_the_error_without_it_names_the_setting(self):
        with pytest.raises(exceptions.UnexpectedContentType, match=r"SSE\(allow_json=True\)"):
            self.open(Token, "{}", sse=SSE())


class TestRequest:
    def sent(self, sse: SSE | bool, config_headers: dict[str, str], **call: typing.Any) -> dict[str, typing.Any]:
        client = APIClient(config=BaseConfig(base_url="http://test", headers=config_headers))
        fake = testing.configure_client_for_testing(client)
        fake.queue_stream("/events", [], headers=EVENT_STREAM)

        @client.get("/events", streaming_response=sse)
        def read_events(result: Stream[str]) -> Stream[str]:
            return result

        list(read_events(**call))
        return fake.requests[0]

    def test_default_headers(self):
        assert self.sent(SSE(), {})["kwargs"]["headers"] == {
            "Accept": "text/event-stream",
            "Accept-Encoding": "identity",
            "Cache-Control": "no-store",
        }

    def test_the_user_can_override_them_in_any_case(self):
        headers = self.sent(SSE(), {"cache-control": "no-cache"}, headers={"accept": "a, b"})["kwargs"]["headers"]
        assert headers == {"Accept-Encoding": "identity", "cache-control": "no-cache", "accept": "a, b"}

    @pytest.mark.parametrize(
        ("config_accept", "sent"),
        [
            ("application/json", "text/event-stream"),
            ("application/json, text/event-stream", "application/json, text/event-stream"),
        ],
    )
    def test_accept_of_the_client_is_kept_only_if_it_allows_events(self, config_accept, sent):
        headers = self.sent(SSE(), {"accept": config_accept})["kwargs"]["headers"]
        assert [value for name, value in headers.items() if name.lower() == "accept"] == [sent]

    def test_allow_json_asks_for_both(self):
        headers = self.sent(SSE(allow_json=True), {"accept": "application/json"})["kwargs"]["headers"]
        assert headers["Accept"] == "application/json, text/event-stream"
        assert "accept" not in headers

    def test_line_mode_does_not_send_them(self):
        assert self.sent(True, {})["kwargs"]["headers"] == {}

    def test_read_timeout_is_given_to_the_backend(self):
        assert self.sent(SSE(read_timeout=60), {})["read_timeout"] == 60
        assert self.sent(SSE(read_timeout=None), {})["read_timeout"] is None
        assert "read_timeout" not in self.sent(SSE(), {})


BACKENDS: dict[str, typing.Callable[[str, float], backends.HTTPBackend]] = {
    "httpx-sync": lambda url, t: httpx_backend.HttpxHTTPBackend(client_options={"base_url": url, "timeout": t}),
    "httpx-async": lambda url, t: httpx_backend.HttpxHTTPBackend(client_options={"base_url": url, "timeout": t}),
    "requests-sync": lambda url, t: requests_backend.RequestsHTTPBackend(url, timeout=t),
    "niquests-sync": lambda url, t: niquests_backend.NiquestsHTTPBackend(url, timeout=t),
    "niquests-async": lambda url, t: niquests_backend.NiquestsHTTPBackend(url, timeout=t),
    "aiohttp-async": lambda url, t: aiohttp_backend.AiohttpHTTPBackend(url, timeout=t),
}


@pytest.fixture(params=BACKENDS)
def read_events(request, httpserver):
    """Read typed events from a real server with one backend. Returns the items, then the error if there was one."""

    def read(sse: SSE, timeout: float = 5.0) -> list[typing.Any]:
        url = httpserver.url_for("").rstrip("/")
        client = APIClient(config=BaseConfig(base_url=url, http_backend=BACKENDS[request.param](url, timeout)))
        items: list[typing.Any] = []

        @client.get("/events", streaming_response=sse)
        def sync_events(result: Stream[BuildEvent]) -> Stream[BuildEvent]:
            return result

        @client.get("/events", streaming_response=sse)
        async def async_events(result: AsyncStream[BuildEvent]) -> AsyncStream[BuildEvent]:
            return result

        def read_sync() -> None:
            with sync_events() as events:
                for item in events:
                    items.append((item.event, item.data, events.last_event_id))

        async def read_async() -> None:
            try:
                async with await async_events() as events:
                    async for item in events:
                        items.append((item.event, item.data, events.last_event_id))
            finally:
                await client.aclose()

        try:
            if request.param.endswith("-sync"):
                read_sync()
                client.close()
            else:
                asyncio.run(read_async())
        except exceptions.StreamError as error:
            items.append(type(error))
        return items

    return read


@pytest.fixture
def serve(httpserver):
    """Serve chunks at /events, with a quiet time between them."""
    # The server handles one request at a time, so a handler that still waits would delay the next test.
    released = threading.Event()

    def start(*chunks: bytes, quiet: float = 0) -> None:
        def body() -> typing.Iterator[bytes]:
            for index, chunk in enumerate(chunks):
                if index:
                    released.wait(quiet)
                yield chunk

        httpserver.expect_request("/events").respond_with_handler(
            lambda _: werkzeug.Response(body(), headers=EVENT_STREAM)
        )

    yield start
    released.set()


FIRST = b': hi\r\nid: 1\r\nevent: token\r\ndata: {"text": "caf\xc3'
SECOND = b'\xa9"}\r\n\r\nevent: ping\r\ndata:\r\n\r\nevent: done\r\ndata:\r\n\r\ndata: END\r\n\r\n'
EXPECTED = [("token", Token(text="café"), "1"), ("done", "", "1")]


class TestEveryBackend:
    def test_the_same_scenario(self, read_events, serve):
        serve(FIRST, SECOND)
        assert read_events(SSE(sentinel="END", ignore_unknown=True)) == EXPECTED

    def test_read_timeout_shorter_than_the_backend_timeout(self, read_events, serve):
        serve(b"event: done\ndata:\n\n", SECOND, quiet=1.0)
        assert read_events(SSE(read_timeout=0.2)) == [("done", "", ""), exceptions.StreamTimeout]

    def test_read_timeout_longer_than_the_backend_timeout(self, read_events, serve):
        serve(FIRST, SECOND, quiet=0.4)
        assert read_events(SSE(sentinel="END", ignore_unknown=True, read_timeout=5), timeout=0.2) == EXPECTED

    def test_dropped_connection(self, read_events, httpserver):
        def handler(_: werkzeug.Request) -> werkzeug.Response:
            response = werkzeug.Response(b"event: done\ndata:\n\n", headers=EVENT_STREAM)
            response.automatically_set_content_length = False
            response.headers["Content-Length"] = "1000"
            return response

        httpserver.expect_request("/events").respond_with_handler(handler)
        assert read_events(SSE()) == [("done", "", ""), exceptions.StreamConnectionError]

    def test_reconnects_after_a_dropped_connection(self, read_events, httpserver):
        ids = []

        def handler(request: werkzeug.Request) -> werkzeug.Response:
            ids.append(request.headers.get("Last-Event-ID"))
            if len(ids) == 3:
                return werkzeug.Response(status=204)
            response = werkzeug.Response(f"id: {len(ids)}\nevent: done\ndata:\n\n", headers=EVENT_STREAM)
            if len(ids) == 1:
                response.automatically_set_content_length = False
                response.headers["Content-Length"] = "1000"
            return response

        httpserver.expect_request("/events").respond_with_handler(handler)
        assert read_events(SSE(max_reconnects=1, reconnect_delay=0)) == [("done", "", "1"), ("done", "", "2")]
        assert ids == [None, "1", "2"]

    def test_json_response(self, read_events, httpserver):
        """The items are events with a name, so the JSON is read, but does not match."""
        httpserver.expect_request("/events").respond_with_json({"text": "a"})
        assert read_events(SSE()) == [exceptions.UnexpectedContentType]
        assert read_events(SSE(allow_json=True)) == [exceptions.StreamValidationError]


def test_type_alias_type_for_python_3_11():
    alias = typing_extensions.TypeAliasType("alias", ChatChunk)
    body = 'data: {"type": "new"}\n\ndata: {"type": "delta", "text": "a"}\n\n'
    assert list(open_events(alias, body, SSE(ignore_unknown=True))) == [Delta(type="delta", text="a")]


SPEC_EXAMPLES = textwrap.dedent("""
    from typing import Annotated, Literal

    from pydantic import BaseModel, Field, Json

    from clientele import api
    from clientele.api import SSE, AsyncStream, SSEEvent, Stream

    client = api.APIClient(base_url="https://api.example.com")


    class Delta(BaseModel):
        type: Literal["delta"]
        text: str


    class Usage(BaseModel):
        type: Literal["usage"]
        output_tokens: int


    type ChatChunk = Annotated[Delta | Usage, Field(discriminator="type")]


    class ChatRequest(BaseModel):
        prompt: str


    @client.post("/chat", streaming_response=SSE(sentinel="[DONE]", ignore_unknown=True))
    async def chat(*, result: AsyncStream[ChatChunk], data: ChatRequest) -> AsyncStream[ChatChunk]:
        return result


    class Token(BaseModel):
        text: str


    class TokenEvent(SSEEvent):
        event: Literal["token"]
        data: Json[Token]


    class DoneEvent(SSEEvent):
        event: Literal["done"]


    type BuildEvent = Annotated[TokenEvent | DoneEvent, Field(discriminator="event")]


    @client.get("/builds/{build_id}/events", streaming_response=SSE())
    def build_events(build_id: int, *, result: Stream[BuildEvent]) -> Stream[BuildEvent]:
        return result
""")


@pytest.mark.skipif(sys.version_info < (3, 12), reason="The examples use the type statement")
def test_the_examples_in_the_spec():
    example: dict[str, typing.Any] = {}
    exec(compile(SPEC_EXAMPLES, "<spec>", "exec", dont_inherit=True), example)
    fake = testing.configure_client_for_testing(example["client"])
    fake.queue_stream(
        "/chat",
        ['data: {"type": "delta", "text": "hi"}\n\ndata: {"type": "new"}\n\ndata: [DONE]\n\n'],
        headers=EVENT_STREAM,
    )
    fake.queue_stream(
        "/builds/42/events",
        ['id: 5\nevent: token\ndata: {"text": "ok"}\n\nevent: done\ndata:\n\n'],
        headers=EVENT_STREAM,
    )

    async def main() -> list[typing.Any]:
        async with await example["chat"](data=example["ChatRequest"](prompt="hi")) as stream:
            return [chunk async for chunk in stream]

    assert [chunk.text for chunk in asyncio.run(main())] == ["hi"]
    with example["build_events"](42) as events:
        assert [event.event for event in events] == ["token", "done"]
        assert events.last_event_id == "5"

"""An operation that answers with JSON or with a stream gives two functions, because each has its own item type."""

import inspect
import json
import typing

import pytest
import werkzeug

from clientele import api
from clientele.api import exceptions

EVENTS = "text/event-stream"
LINES = "application/jsonl"
REPLY = {"$ref": "#/components/schemas/Reply"}
CHUNK = {"$ref": "#/components/schemas/Chunk"}
JSON = {"application/json": {"schema": REPLY}}
STREAM = {EVENTS: {"itemSchema": {"properties": {"data": {"contentSchema": CHUNK}}}}}
ERROR = {"description": "Error", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}


def operation(responses: dict, **details: typing.Any) -> dict:
    return {
        "operationId": "chat",
        "requestBody": {
            "content": {"application/x-www-form-urlencoded": {"schema": {"$ref": "#/components/schemas/ChatRequest"}}}
        },
        "responses": responses,
        **details,
    }


def content(*media_types: dict) -> dict:
    return {"description": "OK", "content": {name: details for each in media_types for name, details in each.items()}}


def document(post: dict, **paths: dict) -> dict:
    return {
        "openapi": "3.2.0",
        "info": {"title": "Chat", "version": "1"},
        "paths": {
            "/chat/{room}": {"post": post},
            **{f"/{name}": {"get": details} for name, details in paths.items()},
        },
        "components": {
            "schemas": {
                name: {"type": "object", "properties": {field: {"type": kind}}, "required": [field]}
                for name, field, kind in (
                    ("Reply", "text", "string"),
                    ("Chunk", "delta", "string"),
                    ("Error", "error", "string"),
                    ("ChatRequest", "stream", "boolean"),
                )
            }
        },
    }


def functions(client) -> dict[str, typing.Any]:
    """The return type of each function of a client."""
    return {
        name: typing.get_type_hints(function)["return"]
        for name, function in vars(client).items()
        if inspect.isfunction(function) and function.__module__ == client.__name__
    }


def serve(httpserver) -> None:
    """Answer as `stream` in the request says, as many APIs of language models do."""

    def respond(request: werkzeug.Request) -> werkzeug.Response:
        if request.path != "/chat/a":
            return werkzeug.Response('{"error": "no room"}', status=404, content_type="application/json")
        if json.loads(request.form["stream"]):
            events = 'data: {"delta": "a"}\n\ndata: {"delta": "b"}\n\n'
            return werkzeug.Response(events, content_type=f"{EVENTS}; charset=utf-8")
        return werkzeug.Response('{"text": "ab"}', content_type="application/json")

    httpserver.expect_request("/chat/a").respond_with_handler(respond)
    httpserver.expect_request("/chat/b").respond_with_handler(respond)


def test_both_functions_work_against_one_server(generate, httpserver) -> None:
    client = generate(document(operation({"200": content(JSON, STREAM), "404": ERROR}, summary="Talk")))
    client.client.configure(config=client.config.Config(base_url=httpserver.url_for("")))
    serve(httpserver)
    schemas = client.schemas

    assert client.chat(room="a", data=schemas.ChatRequest(stream=False)) == schemas.Reply(text="ab")
    assert client.chat(room="b", data=schemas.ChatRequest(stream=False)) == schemas.Error(error="no room")
    assert list(client.chat_stream(room="a", data=schemas.ChatRequest(stream=True))) == [
        schemas.Chunk(delta="a"),
        schemas.Chunk(delta="b"),
    ]
    with pytest.raises(exceptions.HTTPStatusError) as error:
        client.chat_stream(room="b", data=schemas.ChatRequest(stream=True))
    assert schemas.Error.model_validate(error.value.response.json()) == schemas.Error(error="no room")
    with pytest.raises(exceptions.UnexpectedContentType):
        client.chat_stream(room="a", data=schemas.ChatRequest(stream=False))
    assert inspect.getdoc(client.chat) == inspect.getdoc(client.chat_stream) == "Talk"


@pytest.mark.asyncio
async def test_both_functions_can_be_async(generate, httpserver) -> None:
    client = generate(document(operation({"200": content(JSON, STREAM)})), asyncio=True)
    client.client.configure(config=client.config.Config(base_url=httpserver.url_for("")))
    serve(httpserver)
    schemas = client.schemas

    assert await client.chat(room="a", data=schemas.ChatRequest(stream=False)) == schemas.Reply(text="ab")
    async with await client.chat_stream(room="a", data=schemas.ChatRequest(stream=True)) as stream:
        assert [chunk async for chunk in stream] == [schemas.Chunk(delta="a"), schemas.Chunk(delta="b")]


@pytest.mark.parametrize(
    "responses",
    [
        {"200": content(STREAM)},
        {"200": content(STREAM), "204": {"description": "Nothing"}},
        {"202": {"description": "Accepted"}, "200": content(STREAM)},
        {"200": content(STREAM), "404": ERROR, "default": ERROR},
        {"default": content(STREAM), "404": ERROR},
        {"200": content(STREAM, {LINES: {"schema": REPLY}, "application/json-seq": {"itemSchema": REPLY}})},
        {"200": content(STREAM, {"multipart/mixed": {"schema": REPLY}})},
        {"200": content(STREAM, {"application/stream+json": {"itemSchema": REPLY}})},
    ],
)
def test_a_stream_and_no_other_content_gives_one_function(generate, responses: dict) -> None:
    client = generate(document(operation(responses)))

    assert functions(client) == {"chat": api.Stream[client.schemas.Chunk]}


@pytest.mark.parametrize(
    "responses",
    [
        {"200": content(JSON, STREAM)},
        {"200": content(STREAM, JSON)},
        {"200": content(JSON), "202": content(STREAM)},
        {"200": content(STREAM), "201": content(JSON)},
        {"2XX": content(JSON, STREAM)},
        {"default": content(JSON, STREAM)},
        {"200": content(JSON, STREAM, {"application/json-seq": {"itemSchema": CHUNK}, LINES: {"schema": CHUNK}})},
        {"200": content(JSON, STREAM), "500": content(STREAM)},
    ],
)
def test_a_stream_and_other_content_gives_two_functions(generate, responses: dict) -> None:
    client = generate(document(operation(responses)))

    assert functions(client) == {"chat": client.schemas.Reply, "chat_stream": api.Stream[client.schemas.Chunk]}


def test_the_function_for_json_keeps_its_other_responses(generate) -> None:
    responses = {"200": content(JSON, STREAM), "204": {"description": "Nothing"}, "404": ERROR}
    client = generate(document(operation(responses)))

    assert functions(client) == {
        "chat": client.schemas.Error | client.schemas.Reply | None,
        "chat_stream": api.Stream[client.schemas.Chunk],
    }


def test_a_shared_response_can_have_both(generate) -> None:
    doc = document(operation({"200": {"$ref": "#/components/responses/Chat"}}))
    doc["components"]["responses"] = {"Chat": content(JSON, STREAM)}
    client = generate(doc)

    assert functions(client) == {"chat": client.schemas.Reply, "chat_stream": api.Stream[client.schemas.Chunk]}


def test_an_operation_keeps_a_name_that_a_stream_would_take(generate) -> None:
    other = {"responses": {"200": content(JSON)}}
    client = generate(
        document(
            operation({"200": content(JSON, STREAM)}),
            first={**other, "operationId": "chatStream"},
            second={**other, "operationId": "chat_stream_2"},
        )
    )

    assert functions(client) == {
        "chat": client.schemas.Reply,
        "chat_stream_3": api.Stream[client.schemas.Chunk],
        "chat_stream": client.schemas.Reply,
        "chat_stream_2": client.schemas.Reply,
    }


def test_the_functions_of_an_operation_have_classes_of_their_own(generate) -> None:
    inline = {"type": "object", "properties": {"n": {"type": "integer"}}}
    responses = {"200": content({"application/json": {"schema": inline}}, {LINES: {"itemSchema": inline}})}
    client = generate(document(operation(responses)))

    assert functions(client) == {
        "chat": client.schemas.Chat200Response,
        "chat_stream": api.Stream[client.schemas.ChatStreamItem],
    }

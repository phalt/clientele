"""A `text/event-stream` response with `itemSchema` gives a function that returns typed events or their data."""

import typing

import pytest

from clientele import api, testing
from clientele.api import exceptions

TOKEN = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
COMPONENTS = {
    "Token": TOKEN,
    "Color": {"type": "string", "enum": ["red", "blue"]},
    "Event": {
        "type": "object",
        "required": ["data"],
        "properties": {
            "data": {"type": "string"},
            "event": {"type": "string"},
            "id": {"type": "string"},
            "retry": {"type": "integer", "minimum": 0},
        },
    },
    "JsonToken": {
        "type": "string",
        "contentMediaType": "application/json",
        "contentSchema": {"$ref": "#/components/schemas/Token"},
    },
}


def ref(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def as_json(schema: typing.Any) -> dict:
    """The schema of a string that holds JSON."""
    return {"type": "string", "contentMediaType": "application/json", "contentSchema": schema}


def event(**properties: typing.Any) -> dict:
    return {"type": "object", "properties": properties}


def document(item_schema: typing.Any, extension: dict | None = None, components: dict | None = None) -> dict:
    content = {"text/event-stream": {"itemSchema": item_schema, **(extension or {})}}
    return {
        "openapi": "3.2.0",
        "info": {"title": "Events", "version": "1"},
        "paths": {
            "/builds": {
                "get": {
                    "operationId": "buildEvents",
                    "responses": {"200": {"description": "Events", "content": content}},
                }
            }
        },
        "components": {"schemas": {**COMPONENTS, **(components or {})}},
    }


def queue(client, *events: typing.Any) -> None:
    backend = testing.configure_client_for_testing(client.client)
    chunks = testing.ResponseFactory.sse(*events)
    backend.queue_stream("/builds", chunks, headers={"content-type": "text/event-stream"})


def read(client, *events: typing.Any) -> list:
    """Call the function, and read every item of a response with these events."""
    queue(client, *events)
    return list(client.build_events())


def item_type(client) -> typing.Any:
    annotation = typing.get_type_hints(client.build_events, include_extras=True)["return"]
    assert typing.get_origin(annotation) is api.Stream
    return typing.get_args(annotation)[0]


@pytest.mark.parametrize(
    "item_schema",
    [
        event(data=as_json(ref("Token"))),
        event(data={"type": "string", "contentSchema": ref("Token")}),
        event(data=ref("JsonToken")),
        event(data=ref("Token")),
        event(data={"anyOf": [as_json(ref("Token")), {"type": "null"}]}),
        event(data=as_json(ref("Token")), event={"type": "string"}, id={"type": "string"}, retry={"type": "integer"}),
        {"allOf": [ref("Event"), event(data=as_json(ref("Token")))]},
        {"allOf": [ref("Event"), event(data=ref("Token"))]},
        {**ref("Event"), **event(data={"contentSchema": ref("Token")})},
        ref("Token"),
    ],
)
def test_an_event_with_json_gives_its_payload(generate, item_schema: dict) -> None:
    client = generate(document(item_schema))

    assert item_type(client) is client.schemas.Token
    assert read(client, {"id": "1", "data": {"text": "a"}}, {"event": "x", "data": {"text": "b"}}) == [
        client.schemas.Token(text="a"),
        client.schemas.Token(text="b"),
    ]


@pytest.mark.parametrize(
    "payload,name,data,value",
    [
        (TOKEN, "BuildEventsEventData", '{"text": "a"}', {"text": "a"}),
        ({**TOKEN, "title": "Word"}, "Word", '{"text": "a"}', {"text": "a"}),
        (ref("Color"), "BuildEventsEventData", '"red"', "red"),
        ({"type": "string"}, "BuildEventsEventData", '"hi"', "hi"),
        ({"type": ["integer", "null"]}, "BuildEventsEventData", "null", None),
        ({"type": "object"}, "BuildEventsEventData", '{"a": 1}', {"a": 1}),
        ({"type": "array", "items": ref("Token")}, "BuildEventsEventData", '[{"text": "a"}]', [{"text": "a"}]),
    ],
)
@pytest.mark.parametrize("in_envelope", [True, False])
def test_a_payload_gets_a_model(generate, payload: dict, name: str, data: str, value, in_envelope: bool) -> None:
    client = generate(document(event(data=as_json(payload)) if in_envelope else payload))

    [item] = read(client, data)

    assert type(item) is item_type(client) is getattr(client.schemas, name)
    assert item.model_dump(mode="json") == value
    with pytest.raises(exceptions.StreamValidationError):
        read(client, "[[]]")


@pytest.mark.parametrize("payload", [ref("Token"), {"type": "integer"}])
def test_a_union_of_payloads_is_an_alias(generate, payload: dict) -> None:
    client = generate(document(event(data=as_json({"anyOf": [ref("Token"), {"type": "integer"}]}))))

    assert item_type(client) == client.schemas.BuildEventsEventData == client.schemas.Token | int
    assert read(client, '{"text": "a"}', "7") == [client.schemas.Token(text="a"), 7]


@pytest.mark.parametrize(
    "item_schema",
    [
        {},
        True,
        event(data={"type": "string", "contentMediaType": "application/json"}),
        event(data={"contentMediaType": "application/vnd.api+json; charset=utf-8"}),
        event(data=as_json(True)),
    ],
)
def test_json_of_an_unknown_type_gives_any(generate, item_schema: typing.Any) -> None:
    client = generate(document(item_schema))

    assert item_type(client) is typing.Any
    assert read(client, '{"a": 1}', "[1]") == [{"a": 1}, [1]]


@pytest.mark.parametrize(
    "item_schema",
    [
        ref("Event"),
        event(data={"type": "string"}),
        event(data={"type": ["string", "null"]}),
        event(data={"anyOf": [{"type": "string"}, {"type": "null"}]}),
        event(data={"type": "string", "format": "int64"}),
        event(data={"type": "string", "contentMediaType": "text/plain"}),
        event(data={"description": "The standard says that this is a string"}),
        event(data={"enum": ["a", "b"]}),
        event(event={"type": "string"}),
        {"allOf": [ref("Event"), event(id={"type": "string"})]},
    ],
)
def test_an_event_with_text_is_a_server_sent_event(generate, item_schema: dict) -> None:
    client = generate(document(item_schema))

    assert item_type(client) is api.ServerSentEvent
    assert read(client, {"event": "x", "id": "1", "data": "not JSON"}) == [
        api.ServerSentEvent(event="x", id="1", data="not JSON")
    ]


def test_an_object_with_another_property_is_a_payload(generate) -> None:
    item_schema = {
        **event(data={"type": "string"}, event={"type": "string"}, extra={"type": "integer"}),
        "title": "Log",
    }
    client = generate(document(item_schema))

    assert read(client, '{"data": "a", "event": "b", "extra": 1}') == [client.schemas.Log(data="a", event="b", extra=1)]


def test_the_sentinel_ends_the_stream(generate) -> None:
    client = generate(document(event(data=as_json(ref("Token"))), {"x-speakeasy-sse-sentinel": "[DONE]"}))

    assert read(client, '{"text": "a"}', "[DONE]") == [client.schemas.Token(text="a")]
    with pytest.raises(exceptions.StreamIncomplete):
        read(client, '{"text": "a"}')


@pytest.mark.parametrize("extension", [{}, {"x-speakeasy-sse-sentinel": True}, {"x-sentinel": "[DONE]"}])
def test_a_sentinel_is_never_a_guess(generate, extension: dict) -> None:
    client = generate(document(event(data=as_json(ref("Token"))), extension))

    with pytest.raises(exceptions.StreamValidationError):
        read(client, "[DONE]")


def test_a_shared_response_keeps_its_sentinel(generate) -> None:
    doc = document(ref("Event"), {"x-speakeasy-sse-sentinel": "[DONE]"})
    responses = doc["paths"]["/builds"]["get"]["responses"]
    doc["components"]["responses"] = {"Events": responses["200"]}
    responses["200"] = {"$ref": "#/components/responses/Events"}
    client = generate(doc)

    assert read(client, "a", "[DONE]", "b") == [api.ServerSentEvent(data="a")]


@pytest.mark.parametrize("lines_first", [True, False])
def test_events_win_over_lines(generate, lines_first: bool) -> None:
    doc = document(ref("Event"))
    content = doc["paths"]["/builds"]["get"]["responses"]["200"]["content"]
    content["application/jsonl"] = {"itemSchema": ref("Token")}
    if lines_first:
        content["text/event-stream; charset=utf-8"] = content.pop("text/event-stream")
    client = generate(doc)

    assert item_type(client) is api.ServerSentEvent


@pytest.mark.asyncio
async def test_an_async_client_reads_the_events(generate) -> None:
    client = generate(document(event(data=as_json(ref("Token")))), asyncio=True)
    queue(client, '{"text": "a"}')

    assert [item async for item in await client.build_events()] == [client.schemas.Token(text="a")]


CODE = "PWNED.run()"
HOSTILE = [
    CODE,
    f'" + {CODE} + "',
    f"' + {CODE} + '",
    f'"""\n{CODE}\n"""',
    f'"))\n{CODE}\n#',
    "it's",
    "\\",
    "{{ func_name }}",
    "\u2028\x00",
]


@pytest.mark.parametrize("text", [*HOSTILE, "\ud800"])
def test_a_sentinel_never_becomes_code(generate, monkeypatch, text: str) -> None:
    used = []
    monkeypatch.setattr(api, "SSE", lambda **options: used.append(options) or api.stream.SSE(**options))

    generate(document(ref("Event"), {"x-speakeasy-sse-sentinel": text}))

    assert used == [{"sentinel": text}]


ITEM_SCHEMA = "#/paths/~1builds/get/responses/200/content/text~1event-stream/itemSchema"


@pytest.mark.parametrize(
    "item_schema",
    [
        event(data=as_json({"$ref": "#/components/schemas/Batch/properties/first"})),
        {"$ref": "#/components/schemas/Batch/properties/event"},
        {"allOf": [{"$ref": "#/components/schemas/Batch/properties/event"}]},
        event(data={"$ref": "#/components/schemas/Batch/properties/data"}),
    ],
)
def test_a_reference_can_point_to_part_of_a_component(generate, item_schema: dict) -> None:
    batch = event(first=ref("Token"), event=event(data=as_json(ref("Token"))), data=as_json(ref("Token")))
    client = generate(document(item_schema, components={"Batch": batch}))

    assert item_type(client) is client.schemas.Token
    assert read(client, {"data": {"text": "a"}}) == [client.schemas.Token(text="a")]


@pytest.mark.parametrize(
    "item_schema",
    [
        {"$ref": ITEM_SCHEMA},
        {"allOf": [{"$ref": ITEM_SCHEMA}]},
        {"oneOf": [{"$ref": ITEM_SCHEMA}, event(data={"type": "string"}, event={"const": "a"})]},
        event(data=as_json({"$ref": f"{ITEM_SCHEMA}/properties/data"})),
        event(data=as_json({"$ref": ITEM_SCHEMA}), event={"const": "a"}),
        event(data={"$ref": f"{ITEM_SCHEMA}/properties/data"}, event={"const": "a"}),
    ],
)
def test_a_schema_that_contains_itself_does_not_stop_the_generator(generate, item_schema: dict) -> None:
    assert item_type(generate(document(item_schema))) is not None

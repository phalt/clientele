"""A response with `itemSchema` and a media type for JSON lines gives a function that returns `Stream[T]`."""

import inspect
import json
import typing

import pydantic
import pytest

from clientele import api, testing
from clientele.api import client as api_client

TOKEN = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
COMPONENTS = {
    "Token": TOKEN,
    "Color": {"type": "string", "enum": ["red", "blue"]},
    "UserId": {"type": "string", "format": "uuid"},
    "Anything": {},
    "TokenList": {"type": "array", "items": {"$ref": "#/components/schemas/Token"}},
    "TokenOrCount": {"oneOf": [{"$ref": "#/components/schemas/Token"}, {"type": "integer"}]},
    "TokenAlias": {"$ref": "#/components/schemas/Token"},
    "OnlyColor": {"oneOf": [{"$ref": "#/components/schemas/Color"}]},
}


def ref(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def document(responses: dict, method: str = "get", shared: dict | None = None) -> dict:
    return {
        "openapi": "3.2.0",
        "info": {"title": "Lines", "version": "1"},
        "paths": {"/items": {method: {"operationId": "listItems", "responses": responses}}},
        "components": {"schemas": COMPONENTS, "responses": shared or {}},
    }


def lines(item_schema: typing.Any, media_type: str = "application/jsonl") -> dict:
    return {"200": {"description": "Lines", "content": {media_type: {"itemSchema": item_schema}}}}


def read(client, body: str) -> list:
    """Call the function, and read every item of a response with this body."""
    backend = testing.configure_client_for_testing(client.client)
    backend.queue_stream("/items", [body])
    return list(client.list_items())


def item_type(function: typing.Callable) -> typing.Any:
    annotation = typing.get_type_hints(function, include_extras=True)["return"]
    assert typing.get_origin(annotation) is api.Stream
    return typing.get_args(annotation)[0]


@pytest.mark.parametrize(
    "media_type",
    [
        "application/jsonl",
        "application/x-ndjson",
        "application/ndjson",
        "application/x-jsonlines",
        "Application/JSONL; charset=utf-8",
    ],
)
def test_each_media_type_for_lines_is_a_stream(generate, media_type: str) -> None:
    client = generate(document(lines(ref("Token"), media_type)))

    assert read(client, '{"text": "a"}\n{"text": "b"}\n') == [
        client.schemas.Token(text="a"),
        client.schemas.Token(text="b"),
    ]
    assert item_type(client.list_items) is client.schemas.Token


@pytest.mark.parametrize("code", ["200", "202", "2XX", "2xx", "default"])
def test_a_success_response_can_be_a_stream(generate, code: str) -> None:
    client = generate(document({code: lines(ref("Token"))["200"], "404": {"description": "Not found"}}))

    assert read(client, '{"text": "a"}\n') == [client.schemas.Token(text="a")]


@pytest.mark.parametrize(
    "item_schema,name,body,values",
    [
        (ref("Token"), "Token", '{"text": "a"}\n', [{"text": "a"}]),
        (ref("TokenAlias"), "Token", '{"text": "a"}\n', [{"text": "a"}]),
        ({"allOf": [ref("Token")]}, "Token", '{"text": "a"}\n', [{"text": "a"}]),
        (TOKEN, "ListItemsItem", '{"text": "a"}\n', [{"text": "a"}]),
        ({**TOKEN, "title": "Word"}, "Word", '{"text": "a"}\n', [{"text": "a"}]),
        ({**TOKEN, "title": "!"}, "ListItemsItem", '{"text": "a"}\n', [{"text": "a"}]),
        (
            {"allOf": [ref("Token"), {"properties": {"n": {"type": "integer"}}}]},
            "ListItemsItem",
            '{"text": "a", "n": 1}\n',
            [{"text": "a", "n": 1}],
        ),
        (ref("Color"), "ListItemsItem", '"red"\n', ["red"]),
        (ref("OnlyColor"), "ListItemsItem", '"red"\n', ["red"]),
        (ref("UserId"), "ListItemsItem", '"1d0f3b8a-0000-4000-8000-000000000000"\n', None),
        (COMPONENTS["Color"], "ListItemsItem", '"red"\n', ["red"]),
        ({"type": "string"}, "ListItemsItem", '"hi"\n', ["hi"]),
        ({"type": ["integer", "null"]}, "ListItemsItem", "3\nnull\n", [3, None]),
        ({"type": "object", "additionalProperties": {"type": "integer"}}, "ListItemsItem", '{"a": 1}\n', [{"a": 1}]),
        ({"type": "object"}, "ListItemsItem", '{"a": 1}\n', [{"a": 1}]),
        ({"type": "array", "items": ref("Token")}, "ListItemsItem", '[{"text": "a"}]\n', [[{"text": "a"}]]),
        ({"type": "array", "items": True}, "ListItemsItem", "[1, null]\n", [[1, None]]),
        (ref("TokenList"), "TokenList", '[{"text": "a"}]\n', [[{"text": "a"}]]),
        (
            {"anyOf": [{"type": "string", "format": "uri"}, {"type": "string", "format": "email"}]},
            "ListItemsItem",
            '"a@example.com"\n',
            ["a@example.com"],
        ),
    ],
)
def test_the_item_type_is_a_model(generate, item_schema: dict, name: str, body: str, values: list | None) -> None:
    client = generate(document(lines(item_schema)))

    items = read(client, body)

    assert item_type(client.list_items) is getattr(client.schemas, name)
    assert all(type(item) is getattr(client.schemas, name) for item in items)
    if values is not None:
        assert [item.model_dump(mode="json") for item in items] == values


@pytest.mark.parametrize(
    "item_schema,line",
    [
        (ref("Token"), '{"text": 1}'),
        (TOKEN, "{}"),
        (ref("Color"), '"green"'),
        (COMPONENTS["Color"], '"green"'),
        ({"type": "string"}, "1"),
        ({"type": "integer"}, '"x"'),
        ({"type": "object", "additionalProperties": {"type": "integer"}}, '{"a": "x"}'),
        ({"type": "array", "items": ref("Token")}, "[1]"),
        (ref("TokenOrCount"), '"x"'),
    ],
)
def test_each_item_is_validated(generate, item_schema: dict, line: str) -> None:
    client = generate(document(lines(item_schema)))

    with pytest.raises(pydantic.ValidationError):
        read(client, line)


@pytest.mark.parametrize(
    "item_schema,name",
    [
        (ref("TokenOrCount"), "TokenOrCount"),
        ({"oneOf": [ref("Token"), {"type": "integer"}]}, "ListItemsItem"),
        ({"anyOf": [ref("Token"), {"type": "integer"}, {"type": "null"}]}, "ListItemsItem"),
        ({"title": "Mixed", "anyOf": [ref("Token"), {"type": "integer"}]}, "Mixed"),
    ],
)
def test_the_item_type_of_a_union_is_an_alias(generate, item_schema: dict, name: str) -> None:
    client = generate(document(lines(item_schema)))
    null = [None] if {"type": "null"} in item_schema.get("anyOf", []) else []

    assert item_type(client.list_items) == getattr(client.schemas, name)
    assert read(client, '{"text": "a"}\n7\n' + "null\n" * len(null)) == [client.schemas.Token(text="a"), 7, *null]


@pytest.mark.parametrize(
    "item_schema",
    [
        {**TOKEN, "type": ["object", "null"]},
        {"allOf": [ref("Token")], "nullable": True},
        {"oneOf": [ref("Token"), {"type": "integer"}], "nullable": True},
    ],
)
def test_a_nullable_item_can_be_null(generate, item_schema: dict) -> None:
    client = generate(document(lines(item_schema)))

    token, null = read(client, '{"text": "a"}\nnull\n')

    assert token.text == "a"
    assert null is None


@pytest.mark.parametrize("item_schema", [{}, True, {"description": "Any JSON value"}, ref("Anything"), None])
def test_an_item_schema_that_says_nothing_gives_any(generate, item_schema: typing.Any) -> None:
    client = generate(document(lines(item_schema)))

    assert item_type(client.list_items) is typing.Any
    assert read(client, '{"a": 1}\n"b"\n') == [{"a": 1}, "b"]


def test_an_async_client_returns_an_async_stream(generate) -> None:
    client = generate(document(lines(ref("Token"))), asyncio=True)

    assert inspect.iscoroutinefunction(client.list_items)
    assert typing.get_type_hints(client.list_items)["return"] == api.AsyncStream[client.schemas.Token]


async def _read_async(client) -> list:
    backend = testing.configure_client_for_testing(client.client)
    backend.queue_stream("/items", ['{"text": "a"}\n'])
    return [item async for item in await client.list_items()]


@pytest.mark.asyncio
async def test_an_async_stream_gives_the_items(generate) -> None:
    client = generate(document(lines(ref("Token"))), asyncio=True)

    assert await _read_async(client) == [client.schemas.Token(text="a")]


def test_a_shared_response_can_be_a_stream(generate) -> None:
    responses = {"200": {"$ref": "#/components/responses/Lines"}, "204": {"description": "Nothing"}}
    client = generate(document(responses, shared={"Lines": lines(ref("Token"))["200"]}))

    assert read(client, '{"text": "a"}\n') == [client.schemas.Token(text="a")]


def test_a_stream_function_keeps_the_arguments_and_the_documentation(generate, httpserver) -> None:
    doc = document(lines(ref("Token")), method="post")
    operation = doc["paths"]["/items"]["post"]
    operation |= {
        "summary": "List the items",
        "description": "One line for each",
        "deprecated": True,
        "parameters": [
            {"name": "pageSize", "in": "query", "required": True, "schema": {"type": "integer"}},
            {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
        ],
        "requestBody": {"content": {"application/x-www-form-urlencoded": {"schema": {**TOKEN, "title": "Search"}}}},
    }
    client = generate(doc)
    client.client.configure(config=client.config.Config(base_url=httpserver.url_for("")))
    httpserver.expect_request(
        "/items", query_string={"pageSize": "5"}, headers={"content-type": "application/x-www-form-urlencoded"}
    ).respond_with_data('{"text": "a"}\n', content_type="application/jsonl")

    items = list(client.list_items(page_size=5, data=client.schemas.Search(text="b")))

    assert items == [client.schemas.Token(text="a")]
    assert httpserver.log[0][0].form["text"] == "b"
    assert inspect.cleandoc(client.list_items.__doc__).startswith("List the items\n\nOne line for each")
    assert "deprecated" in client.list_items.__doc__


def test_the_base_class_applies_to_the_items(generate) -> None:
    client = generate(document(lines(TOKEN)), base_class="tests.generators.api.test_streams_of_lines.Base")

    assert issubclass(client.schemas.ListItemsItem, Base)


class Base(pydantic.BaseModel):
    pass


def test_an_inline_union_with_a_discriminator_selects_the_model(generate) -> None:
    union = {
        "oneOf": [ref("Delta"), ref("Usage")],
        "discriminator": {
            "propertyName": "type",
            "mapping": {"d": "#/components/schemas/Delta", "u": "#/components/schemas/Usage"},
        },
    }
    doc = document(lines(union))
    doc["components"] = {
        "schemas": {
            name: {"type": "object", "properties": {"type": {"type": "string"}, "n": {"type": "integer"}}}
            for name in ("Delta", "Usage")
        }
    }
    client = generate(doc)

    assert read(client, '{"type": "u", "n": 1}\n') == [client.schemas.Usage(type="u", n=1)]


# Names


def two_operations(first: dict, second: dict, **schemas: dict) -> dict:
    doc = document({})
    doc["paths"] = {
        "/items": {"get": {"operationId": "listItems", "responses": first}},
        "/other": {"get": {"operationId": "other", "responses": second}},
    }
    doc["components"]["schemas"] = schemas
    return doc


def as_json(schema: dict) -> dict:
    return {"200": {"description": "JSON", "content": {"application/json": {"schema": schema}}}}


COUNT = {"type": "object", "title": "Token", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
TITLED = {**TOKEN, "title": "Token"}


@pytest.mark.parametrize("streams_first", [True, False])
def test_a_class_of_an_equal_schema_is_used_again(generate, streams_first: bool) -> None:
    pair = (lines(TITLED), as_json(TITLED))
    client = generate(two_operations(*(pair if streams_first else reversed(pair))))
    stream, other = (client.list_items, client.other) if streams_first else (client.other, client.list_items)

    assert item_type(stream) is client.schemas.Token is typing.get_type_hints(other)["return"]
    assert not hasattr(client.schemas, "Token_2")


@pytest.mark.parametrize("streams_first", [True, False])
def test_a_name_that_a_different_schema_has_gets_a_number(generate, streams_first: bool) -> None:
    pair = (lines(TITLED), as_json(COUNT))
    client = generate(two_operations(*(pair if streams_first else reversed(pair))))
    stream, other = (client.list_items, client.other) if streams_first else (client.other, client.list_items)

    assert item_type(stream) is client.schemas.Token_2
    assert set(client.schemas.Token_2.model_fields) == {"text"}
    assert typing.get_type_hints(other)["return"] is client.schemas.Token
    assert set(client.schemas.Token.model_fields) == {"count"}


def test_a_component_keeps_its_name(generate) -> None:
    client = generate(two_operations(lines(COUNT), lines({**COUNT, "description": "Other"}), Token=TOKEN))

    assert set(client.schemas.Token.model_fields) == {"text"}
    assert item_type(client.list_items) is client.schemas.Token_2
    assert item_type(client.other) is client.schemas.Token_3


# Streams that no function reads


def warnings(monkeypatch: pytest.MonkeyPatch, generate, doc: dict) -> tuple[typing.Any, str]:
    logged: list[str] = []
    monkeypatch.setattr("clientele.generators.api.clients.console.log", lambda text: logged.append(text))
    client = generate(doc)
    return client, "\n".join(line for line in logged if "Warning" in line)


def is_stream(function: typing.Callable) -> bool:
    return "Stream" in str(typing.get_type_hints(function)["return"])


@pytest.mark.parametrize(
    "media_type", ["application/json-seq", "multipart/mixed", "application/json", "text/plain", "[red]x\x1b[2J"]
)
def test_another_media_type_gives_a_warning(generate, monkeypatch, media_type: str) -> None:
    client, logged = warnings(monkeypatch, generate, document(lines(ref("Token"), media_type)))

    assert not is_stream(client.list_items)
    assert client.schemas.ListItems200Response in typing.get_type_hints(client.list_items).values()
    assert "list_items" in logged
    assert "\x1b" not in logged and "[red]" not in logged.replace("\\[red]", "")
    if media_type.isprintable():
        assert media_type in logged


def test_an_error_response_is_never_a_stream(generate, monkeypatch) -> None:
    responses = {**as_json(ref("Token")), "404": lines(ref("Token"))["200"]}
    client, logged = warnings(monkeypatch, generate, document(responses))

    assert not is_stream(client.list_items)
    assert "application/jsonl of response 404" in logged


def test_the_first_response_with_a_stream_is_used(generate, monkeypatch) -> None:
    responses = {"202": lines(ref("Token"))["200"], "200": lines({"type": "integer"})["200"]}
    client, logged = warnings(monkeypatch, generate, document(responses))

    assert item_type(client.list_items) is client.schemas.Token
    assert "application/jsonl of response 200" in logged
    assert "202" not in logged


@pytest.mark.parametrize("responses", [lines(ref("Token")), as_json(ref("Token"))])
def test_an_extension_in_the_responses_is_not_a_response(generate, responses: dict) -> None:
    client = generate(document({"x-codes": "all", **responses, "404": {"description": "Not found"}}))

    assert is_stream(client.list_items) == (responses != as_json(ref("Token")))


def test_the_first_media_type_of_the_table_is_used(generate, monkeypatch) -> None:
    responses = lines({"type": "integer"}, "application/x-ndjson")
    responses["200"]["content"]["application/jsonl"] = {"itemSchema": ref("Token")}
    client, logged = warnings(monkeypatch, generate, document(responses))

    assert item_type(client.list_items) is client.schemas.Token
    assert "application/x-ndjson of response 200" in logged


def test_item_schema_wins_over_schema(generate) -> None:
    responses = lines(ref("Token"))
    responses["200"]["content"]["application/jsonl"]["schema"] = {"type": "array", "items": {"type": "integer"}}
    client = generate(document(responses))

    assert read(client, '{"text": "a"}\n') == [client.schemas.Token(text="a")]


def test_lines_without_an_item_schema_are_not_a_stream(generate, monkeypatch) -> None:
    responses = {"200": {"description": "", "content": {"application/jsonl": {"schema": ref("Token")}}}}
    client, logged = warnings(monkeypatch, generate, document(responses))

    assert typing.get_type_hints(client.list_items)["return"] is client.schemas.Token
    assert logged == ""


@pytest.mark.parametrize(
    "item_schema",
    [
        ref("Missing"),
        {"$ref": "other.yaml#/Token"},
        {"$ref": 5},
        {"oneOf": "x", "properties": [], "title": 5, "enum": 1},
        {"type": "nonsense"},
        {"properties": {"any": True, "never": False}},
        {"oneOf": [True, ref("Token")]},
        {"type": "array", "items": False},
        {"type": "array", "items": ref("Token/properties/text")},
        {"oneOf": [ref("Token"), {"$ref": "other.yaml#/Token"}]},
        {"type": "object", "properties": {"text": ref("Missing")}},
        {"const": {"a": 1}},
        {"const": 1.5},
    ],
)
def test_an_odd_schema_never_stops_the_generator(generate, item_schema: dict) -> None:
    client = generate(document(lines(item_schema)))

    assert is_stream(client.list_items)
    assert api_client.APIClient is type(client.client)


CODE = "PWNED.run()"


@pytest.mark.parametrize(
    "text", [CODE, f'" + {CODE} + "', f"' + {CODE} + '", f'"""\n{CODE}\n"""', f"x]\n{CODE}\n[", "'", "\\", "\u2028\x00"]
)
def test_text_in_an_item_schema_never_becomes_code(generate, text: str) -> None:
    item = {
        "title": text,
        "type": "object",
        "properties": {
            text: {"type": "string"},
            "constant": {"const": text},
            "choice": {"enum": [text]},
            "type": {"type": text},
        },
        "required": [text, "constant", "choice"],
    }
    client = generate(two_operations(lines(item), lines({"enum": [text, "b"]})))

    [parsed] = read(client, json_line({text: "a", "constant": text, "choice": text}))
    backend = testing.configure_client_for_testing(client.client)
    backend.queue_stream("/other", [json_line(text)])

    assert (parsed.constant, parsed.choice) == (text, text)
    assert [value.root for value in client.other()] == [text]


def json_line(value: typing.Any) -> str:
    return json.dumps(value) + "\n"

"""A request body that is a stream has `itemSchema`, and often no `schema`. The caller encodes it."""

import json
import typing

import pytest
import pytest_httpserver

ITEM = {"type": "object", "title": "Item", "properties": {"name": {"type": "string"}}}
OK = {"200": {"description": "OK", "content": {"application/json": {"schema": {"type": "object", "title": "Done"}}}}}


def _document(request_body: dict, **components: dict) -> dict:
    return {
        "openapi": "3.2.0",
        "info": {"title": "Uploads", "version": "1"},
        "paths": {"/upload": {"post": {"operationId": "upload", "requestBody": request_body, "responses": OK}}},
        "components": components,
    }


def _sent(client, server: pytest_httpserver.HTTPServer, data) -> tuple[bytes, str]:
    """The body and the content type that a server receives."""
    server.expect_request("/upload").respond_with_json({})
    client.client.configure(config=client.config.Config(base_url=server.url_for("")))
    client.upload(data=data)
    request, _ = server.log[0]
    return request.data, request.headers["content-type"]


JSON_IN_NAME = pytest.mark.xfail(
    strict=True, reason="clientele.http.body.is_json: the runtime encodes any content type with 'json' in it as JSON"
)


@pytest.mark.parametrize(
    "media_type",
    [
        "text/event-stream",
        "application/vnd.lines",
        pytest.param("application/jsonl", marks=JSON_IN_NAME),
        pytest.param("application/x-ndjson", marks=JSON_IN_NAME),
    ],
)
def test_a_body_with_only_an_item_schema_is_sent_as_it_is(generate, httpserver, media_type: str) -> None:
    client = generate(_document({"content": {media_type: {"itemSchema": ITEM}}}))

    assert _sent(client, httpserver, '{"name": "a"}\n{"name": "b"}\n') == (
        b'{"name": "a"}\n{"name": "b"}\n',
        media_type,
    )


@pytest.mark.parametrize("media_type", ["application/jsonl", "application/json", "multipart/form-data"])
@pytest.mark.parametrize("shared", [False, True])
def test_the_caller_encodes_a_body_with_only_an_item_schema(generate, media_type: str, shared: bool) -> None:
    body = {"content": {media_type: {"itemSchema": ITEM}}}
    reference = {"$ref": "#/components/requestBodies/Upload"}

    client = generate(_document(reference, requestBodies={"Upload": body}) if shared else _document(body))

    assert typing.get_type_hints(client.upload)["data"] == str | bytes


def test_json_is_used_if_the_operation_also_accepts_it(generate, httpserver) -> None:
    client = generate(
        _document({"content": {"application/jsonl": {"itemSchema": ITEM}, "application/json": {"schema": ITEM}}})
    )

    content, content_type = _sent(client, httpserver, client.schemas.Item(name="a"))

    assert json.loads(content) == {"name": "a"}
    assert content_type == "application/json"

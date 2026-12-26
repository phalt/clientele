"""
Every HTTP backend must send the same request, and read the same response, for the same call.

Each test runs against a real HTTP server, for each backend in each mode (sync or async) it supports.
"""

import asyncio
import datetime
import decimal
import enum
import json
import typing
import uuid
from urllib import parse

import pydantic
import pytest
from werkzeug import Request, Response

from clientele import api, graphql, http
from clientele.http import aiohttp_backend, httpx_backend, niquests_backend, requests_backend

BACKENDS = {
    "httpx-sync": httpx_backend.HttpxHTTPBackend,
    "httpx-async": httpx_backend.HttpxHTTPBackend,
    "requests-sync": requests_backend.RequestsHTTPBackend,
    "aiohttp-async": aiohttp_backend.AiohttpHTTPBackend,
    "niquests-sync": niquests_backend.NiquestsHTTPBackend,
    "niquests-async": niquests_backend.NiquestsHTTPBackend,
}
NOON = datetime.datetime(2026, 1, 2, 12, tzinfo=datetime.timezone.utc)


class Colour(str, enum.Enum):
    RED = "bright-red"


class Event(pydantic.BaseModel):
    at: datetime.datetime
    kind: str = "event"


class Harness:
    """Make one call with one backend, in its sync or async mode."""

    def __init__(self, name: str, server) -> None:
        self.backend = BACKENDS[name]
        self.is_async = name.endswith("async")
        self.server = server

    def client(self, base_path: str = "", client_class: typing.Any = api.APIClient, **options) -> typing.Any:
        config = api.BaseConfig(base_url=self.server.url_for(base_path), **options)
        config.http_backend = self.backend.from_config(config)
        return client_class(config=config)

    def request(self, method: str, path: str, *, base_path: str = "", **options) -> typing.Any:
        """Use `request()` or `arequest()`, and return the body of the response."""
        client = self.client(base_path)
        options.setdefault("response_map", {200: typing.Any})
        if not self.is_async:
            try:
                return client.request(method, path, **options)
            finally:
                client.close()

        async def call() -> typing.Any:
            try:
                return await client.arequest(method, path, **options)
            finally:
                await client.aclose()

        return asyncio.run(call())


def echo(request: Request) -> Response:
    body = {
        "method": request.method,
        "path": request.path,
        "query": parse.unquote_plus(request.query_string.decode()),
        "body": json.loads(request.data) if request.data else None,
        "header": request.headers.get("X-Test"),
    }
    return Response(json.dumps(body), content_type="application/json")


@pytest.fixture(params=BACKENDS)
def harness(request, httpserver) -> Harness:
    httpserver.expect_request("/api/echo").respond_with_handler(echo)
    httpserver.expect_request("/graphql").respond_with_handler(echo)
    return Harness(request.param, httpserver)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, "q=true"),
        ([True, False], "q=true&q=false"),
        ([1, 2], "q=1&q=2"),
        (Colour.RED, "q=bright-red"),
        ([Colour.RED], "q=bright-red"),
        (decimal.Decimal("1.50"), "q=1.50"),
        (NOON, "q=2026-01-02T12:00:00Z"),
        (uuid.UUID(int=1), "q=00000000-0000-0000-0000-000000000001"),
        ("a b&c", "q=a b&c"),
        (None, ""),
    ],
    ids=str,
)
def test_query_values(harness, value, expected):
    assert harness.request("GET", "/api/echo", query={"q": value})["query"] == expected


def test_bool_in_the_path(httpserver):
    httpserver.expect_request("/flags/true").respond_with_json({"on": True})
    client = api.APIClient(base_url=httpserver.url_for(""))

    @client.get("/flags/{on}")
    def get_flag(result: dict, on: bool) -> dict:
        return result

    assert get_flag(True) == {"on": True}


def test_query_is_added_to_a_query_in_the_path(harness):
    assert harness.request("GET", "/api/echo?version=2", query={"q": 1})["query"] == "version=2&q=1"


@pytest.mark.parametrize("base_path", ["/api", "/api/"])
@pytest.mark.parametrize("path", ["echo", "/echo"])
def test_base_url_and_path_are_joined_with_one_slash(harness, base_path, path):
    assert harness.request("GET", path, base_path=base_path)["path"] == "/api/echo"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"at": NOON}, {"at": "2026-01-02T12:00:00Z"}),
        (Event(at=NOON), {"at": "2026-01-02T12:00:00Z", "kind": "event"}),
        ([Event(at=NOON)], [{"at": "2026-01-02T12:00:00Z", "kind": "event"}]),
        ({"events": [Event(at=NOON)]}, {"events": [{"at": "2026-01-02T12:00:00Z", "kind": "event"}]}),
    ],
    ids=["dict", "model", "list of models", "nested models"],
)
def test_json_bodies(harness, method, data, expected):
    received = harness.request(method, "/api/echo", data=data)
    assert (received["method"], received["body"]) == (method, expected)


def show_body(request: Request) -> Response:
    """Describe a form, or raw content, as the server reads it."""
    body = {
        "type": request.mimetype,
        "form": request.form.to_dict(flat=False),
        "files": {name: [file.filename, file.read().decode("latin-1")] for name, file in request.files.items()},
        "raw": request.get_data().decode("latin-1"),
    }
    return Response(json.dumps(body), content_type="application/json")


class Upload(pydantic.BaseModel):
    title: str
    at: datetime.datetime = NOON
    public: bool = True
    tags: list[str] = []
    price: decimal.Decimal = decimal.Decimal("1.50")
    extra: dict[str, int] = {}
    note: str | None = None
    file: bytes = b"\xff\x00"


FORM_FIELDS = {
    "title": ["a b&c"],
    "at": ["2026-01-02T12:00:00Z"],
    "public": ["true"],
    "tags": ["x", "y"],
    "price": ["1.50"],
    "extra": ['{"n": 1}'],
}


@pytest.mark.parametrize("as_dict", [False, True], ids=["model", "dict"])
def test_multipart_body(harness, as_dict):
    harness.server.expect_request("/body").respond_with_handler(show_body)
    upload = Upload(title="a b&c", tags=["x", "y"], extra={"n": 1})
    data = dict(upload) if as_dict else upload

    received = harness.request("POST", "/body", data=data, content_type="multipart/form-data")

    assert received["type"] == "multipart/form-data"
    assert received["form"] == FORM_FIELDS
    assert received["files"] == {"file": ["file", "\xff\x00"]}


def test_urlencoded_body(harness):
    harness.server.expect_request("/body").respond_with_handler(show_body)
    upload = Upload(title="a b&c", tags=["x", "y"], extra={"n": 1}).model_dump(exclude={"file"})

    # The client's own content type doesn't win over the one that describes the body
    options = {"content_type": "application/x-www-form-urlencoded", "headers": {"content-type": "application/json"}}
    received = harness.request("POST", "/body", data=upload, **options)

    assert received["type"] == "application/x-www-form-urlencoded"
    assert received["form"] == FORM_FIELDS


@pytest.mark.parametrize("data", [b"\xff\x00", "caf\xe9"], ids=["bytes", "text"])
def test_raw_body(harness, data):
    harness.server.expect_request("/body").respond_with_handler(show_body)
    received = harness.request("PUT", "/body", data=data, content_type="application/octet-stream")

    sent = data if isinstance(data, bytes) else data.encode()
    assert (received["type"], received["raw"]) == ("application/octet-stream", sent.decode("latin-1"))


def test_a_decorated_function_can_send_a_form(httpserver):
    httpserver.expect_request("/body").respond_with_handler(show_body)
    client = api.APIClient(base_url=httpserver.url_for(""))

    @client.post("/body", content_type="application/x-www-form-urlencoded")
    def login(result: dict, data: dict) -> dict:
        return result

    assert login(data={"user": "phalt"})["form"] == {"user": ["phalt"]}


@pytest.mark.parametrize("content_type", ["application/xml", "multipart/form-data"])
def test_a_body_that_does_not_fit_its_content_type(content_type):
    client = api.APIClient(base_url="http://localhost")
    with pytest.raises(TypeError, match="body"):
        client.request("POST", "/", response_map={}, data=[1], content_type=content_type)


def test_headers(harness):
    assert harness.request("GET", "/api/echo", headers={"X-Test": "yes"})["header"] == "yes"


@pytest.mark.parametrize("charset", ["utf-8", "latin-1"])
def test_text_responses(harness, charset):
    body = "café".encode(charset)
    harness.server.expect_request("/text").respond_with_data(body, content_type=f"text/plain; charset={charset}")
    assert harness.request("GET", "/text") == "café"


def test_text_that_looks_like_json_is_still_text(harness):
    harness.server.expect_request("/text").respond_with_data("123", content_type="text/plain")
    assert harness.request("GET", "/text") == "123"


def test_error_responses_say_what_failed(harness):
    harness.server.expect_request("/missing").respond_with_json({"detail": "no"}, status=404)
    with pytest.raises(http.HTTPStatusError, match=r"HTTP 404 \(GET http://.*/missing\)") as caught:
        harness.request("GET", "/missing", response_map=None)
    assert caught.value.response.json() == {"detail": "no"}


def test_streamed_lines(harness):
    harness.server.expect_request("/lines").respond_with_data(b'{"n": 1}\n\n{"n": 2}\n', content_type="text/plain")
    client = harness.client()

    if harness.is_async:

        @client.get("/lines", streaming_response=True)
        async def stream_async(result: typing.AsyncIterator[dict]) -> typing.AsyncIterator[dict]:
            return result

        async def collect() -> list[dict]:
            try:
                return [item async for item in await stream_async()]
            finally:
                await client.aclose()

        items = asyncio.run(collect())
    else:

        @client.get("/lines", streaming_response=True)
        def stream(result: typing.Iterator[dict]) -> typing.Iterator[dict]:
            return result

        items = list(stream())
        client.close()

    assert items == [{"n": 1}, {"n": 2}]


@pytest.mark.parametrize("arguments", [(("phalt",), {}), ((), {"owner": "phalt"})], ids=["positional", "keyword"])
def test_graphql_request(harness, arguments):
    args, kwargs = arguments
    client = harness.client("/graphql", graphql.GraphQLClient)
    query = "query($owner: String!) { user(login: $owner) { name } }"

    if harness.is_async:

        @client.query(query)
        async def get_user_async(result: dict, owner: str, since: datetime.datetime = NOON) -> dict:
            return result

        async def call() -> dict:
            try:
                return await get_user_async(*args, **kwargs, headers={"X-Test": "yes"})
            finally:
                await client.aclose()

        received = asyncio.run(call())
    else:

        @client.query(query)
        def get_user(result: dict, owner: str, since: datetime.datetime = NOON) -> dict:
            return result

        received = get_user(*args, **kwargs, headers={"X-Test": "yes"})
        client.close()

    assert received["path"] == "/graphql"
    assert received["header"] == "yes"
    assert received["body"] == {"query": query, "variables": {"owner": "phalt", "since": "2026-01-02T12:00:00Z"}}

"""A client generated from the document that FastAPI writes, reading the streams of that same app."""

from __future__ import annotations

import asyncio
import json
import pathlib
import socket
import subprocess
import sys
import threading
import time
import types
import typing

import fastapi
import pydantic
import pytest
import uvicorn
from fastapi import sse as fastapi_sse

from clientele import http
from clientele.api import ServerSentEvent
from tests.e2e import harness

GAP = 1.0


class Item(pydantic.BaseModel):
    name: str


class Delta(pydantic.BaseModel):
    type: typing.Literal["delta"]
    text: str


class Usage(pydantic.BaseModel):
    type: typing.Literal["usage"]
    tokens: int


Chunk = typing.Annotated[Delta | Usage, pydantic.Field(discriminator="type")]

app = fastapi.FastAPI()


@app.get("/items", operation_id="items", response_class=fastapi_sse.EventSourceResponse)
async def items(gap: float = 0) -> typing.AsyncIterable[Item]:
    yield Item(name="café")
    await asyncio.sleep(gap)
    yield Item(name="last")


@app.post("/chat", operation_id="chat", response_class=fastapi_sse.EventSourceResponse)
async def chat(question: Item) -> typing.AsyncIterable[Chunk]:
    yield Delta(type="delta", text=question.name)
    yield Usage(type="usage", tokens=1)


@app.get("/raw", operation_id="raw", response_class=fastapi_sse.EventSourceResponse)
async def raw() -> typing.AsyncIterable[fastapi_sse.ServerSentEvent]:
    yield fastapi_sse.ServerSentEvent(data=Item(name="a"), event="item", id="1")


@app.get("/words", operation_id="words", response_class=fastapi_sse.EventSourceResponse)
async def words() -> typing.AsyncIterable[str]:
    yield "hello"


@app.get("/lines", operation_id="lines")
async def lines() -> typing.AsyncIterable[Item]:
    yield Item(name="a\u2028b")


@app.get("/untyped", operation_id="untyped")
async def untyped():
    yield {"a": 1}


@pytest.fixture(scope="module")
def server_url() -> typing.Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def document(tmp_path_factory) -> pathlib.Path:
    path = tmp_path_factory.mktemp("fastapi") / "fastapi_streams.json"
    path.write_text(json.dumps(app.openapi()))
    return path


@pytest.fixture(scope="module")
def client(document, server_url) -> typing.Iterator[types.ModuleType]:
    with harness.import_client(harness.generate_client(document, document.parent)) as module:
        module.client.configure(config=type(module.client.config)(base_url=server_url))
        yield module


def test_each_kind_of_stream(client):
    schemas = client.schemas

    assert list(client.items()) == [schemas.Item(name="café"), schemas.Item(name="last")]
    assert list(client.chat(data=schemas.Item(name="hi"))) == [
        schemas.Delta(type="delta", text="hi"),
        schemas.Usage(type="usage", tokens=1),
    ]
    assert list(client.raw()) == [ServerSentEvent(event="item", data='{"name":"a"}', id="1")]
    assert [word.root for word in client.words()] == ["hello"]
    assert list(client.lines()) == [schemas.Item(name="a\u2028b")]
    assert list(client.untyped()) == [{"a": 1}]


def test_an_item_arrives_before_the_stream_ends(client):
    started = time.monotonic()
    with client.items(gap=GAP) as stream:
        next(stream)
        assert time.monotonic() - started < GAP


def test_an_error_status_raises(client):
    with pytest.raises(http.HTTPStatusError) as error:
        client.items(gap="x")
    assert client.schemas.HTTPValidationError.model_validate_json(error.value.response.text).detail


def test_async_client(document, server_url):
    async def read(module: types.ModuleType) -> list[typing.Any]:
        module.client.configure(config=type(module.client.config)(base_url=server_url))
        async with await module.chat(data=module.schemas.Item(name="hi")) as stream:
            chunks = [chunk async for chunk in stream]
        found = [*chunks, *[item async for item in await module.lines()]]
        await module.client.aclose()
        return found

    package = harness.generate_client(document, document.parent, "--asyncio")
    with harness.import_client(package) as module:
        schemas = module.schemas
        assert asyncio.run(read(module)) == [
            schemas.Delta(type="delta", text="hi"),
            schemas.Usage(type="usage", tokens=1),
            schemas.Item(name="a\u2028b"),
        ]


USE = """
import typing

from {package} import client, schemas

with client.build_events(build_id=1) as events:
    for event in events:
        typing.assert_type(event, schemas.TokenEvent | schemas.DoneEvent)
        if isinstance(event, schemas.TokenEvent):
            typing.assert_type(event.data, schemas.Token)
for token in client.chat_stream(data=schemas.Question(prompt="hi")):
    typing.assert_type(token, schemas.Token)
"""


@pytest.mark.parametrize("checker", [["mypy"], ["ty", "check"]], ids=["mypy", "ty"])
def test_type_checkers_know_the_items(checker, tmp_path):
    spec = pathlib.Path(__file__).parents[1] / "e2e/specs/streams_sse.yaml"
    package = harness.generate_client(spec, tmp_path)
    (tmp_path / "use.py").write_text(USE.format(package=package.name))
    options = ["--python", sys.executable] if checker[0] == "ty" else ["--python-executable", sys.executable]

    completed = subprocess.run(
        [sys.executable, "-m", *checker, *options, "use.py", package.name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr

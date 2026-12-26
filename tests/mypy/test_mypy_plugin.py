from io import StringIO
from pathlib import Path

import pytest
from mypy.__main__ import main as mypy_main
from pydantic import BaseModel

from clientele.api import APIClient


class CreateUserRequest(BaseModel):
    name: str


class User(BaseModel):
    id: int
    name: str


FILE = Path(__file__).absolute()
PWD = FILE.parent.absolute()

client = APIClient(base_url="http://example.com")


@client.post("/users")
def create_user(result: User, data: CreateUserRequest) -> User:
    return result


def example_usage_with_pydantic_model() -> None:
    user = create_user(data=CreateUserRequest(name="Charlie"))
    assert user.name == "Charlie"


def example_usage_with_dict() -> None:
    user = create_user(data={"name": "Charlie"})  # type: ignore[arg-type]
    assert user.name == "Charlie"


def example_usage_with_errors() -> None:
    user = create_user(data={"name": "Charlie"}, non_existent_param="value")  # type: ignore[arg-type]
    assert user.non_existent_attribute == "Charlie"


def test_mypy_plugin() -> None:
    print(FILE)
    stdout = StringIO()
    stderr = StringIO()
    with pytest.raises(SystemExit):
        mypy_main(
            args=["--config-file", f"{PWD}/mypy_plugin_test_config.ini", str(FILE)],
            clean_exit=True,
            stdout=stdout,
            stderr=stderr,
        )
    # no errors on mypy execution (not check results)
    assert stderr.getvalue().strip() == ""

    mypy_output = stdout.getvalue()
    # check for expected errors but nothing else
    assert 'error: Unexpected keyword argument "non_existent_param" for "create_user"' in mypy_output
    assert 'error: "User" has no attribute "non_existent_attribute' in mypy_output
    assert "Found 2 errors in 1 file (checked 1 source file)" in mypy_output


STREAM_EXAMPLE = """
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Literal

from pydantic import BaseModel, Field, Json

from clientele.api import SSE, APIClient, AsyncStream, ServerSentEvent, SSEEvent, Stream

client = APIClient(base_url="http://example.com")


class Token(BaseModel):
    text: str


class TokenEvent(SSEEvent):
    event: Literal["token"]
    data: Json[Token]


class DoneEvent(SSEEvent):
    event: Literal["done"]


BuildEvent = Annotated[TokenEvent | DoneEvent, Field(discriminator="event")]


def parse(event: ServerSentEvent) -> Token | None:
    return Token(text=event.data) if event.data else None


@client.get("/lines", streaming_response=True)
def lines(result: Stream[Token]) -> Stream[Token]:
    return result


@client.get("/lines", streaming_response=True)
def iterator_lines(result: Iterator[Token]) -> Iterator[Token]:
    return result


@client.get("/builds/{build_id}", streaming_response=SSE(sentinel="[DONE]", read_timeout=None))
def events(result: Stream[BuildEvent], build_id: int) -> Stream[BuildEvent]:
    return result


@client.post("/chat", streaming_response=SSE(), response_parser=parse)
async def chat(result: AsyncStream[Token], data: Token) -> AsyncStream[Token]:
    return result


reveal_type(lines())
reveal_type(iterator_lines())
with events(1) as stream:
    for event in stream:
        reveal_type(event)
        if isinstance(event, TokenEvent):
            reveal_type(event.data)


async def main() -> None:
    reveal_type(await chat(data=Token(text="a")))
    async with await chat(data=Token(text="a")) as tokens:
        async for token in tokens:
            reveal_type(token)
"""


def test_streams(tmp_path: Path) -> None:
    example = tmp_path / "stream_example.py"
    example.write_text(STREAM_EXAMPLE)
    stdout, stderr = StringIO(), StringIO()
    # Returns if there are no errors, and raises SystemExit if there are
    mypy_main(
        args=["--config-file", f"{PWD}/mypy_plugin_test_config.ini", str(example)],
        clean_exit=True,
        stdout=stdout,
        stderr=stderr,
    )
    output = stdout.getvalue()
    assert stderr.getvalue().strip() == ""
    revealed = [line.split('"')[1] for line in output.splitlines() if "Revealed type" in line]
    assert [name.replace("clientele.api.stream.stream.", "") for name in revealed] == [
        "Stream[stream_example.Token]",
        "typing.Iterator[stream_example.Token]",
        "stream_example.TokenEvent | stream_example.DoneEvent",
        "stream_example.Token",
        "AsyncStream[stream_example.Token]",
        "stream_example.Token",
    ]


WEBSOCKET_EXAMPLE = """
from pydantic import BaseModel

from clientele.api import APIClient, AsyncWebSocket, WebSocket

client = APIClient(base_url="http://example.com")


class Say(BaseModel):
    text: str


class Said(BaseModel):
    author: str


@client.websocket("/rooms/{room}")
def join(result: WebSocket[Said, Say], room: str) -> WebSocket[Said, Say]:
    return result


@client.websocket("/rooms/{room}")
async def join_async(result: AsyncWebSocket[Said, Say], room: str) -> AsyncWebSocket[Said, Say]:
    return result


with join("a") as socket:
    reveal_type(socket.receive())
    for message in socket:
        reveal_type(message)
    socket.send(Said(author="a"))


async def main() -> None:
    async with await join_async(room="a") as socket:
        await socket.send(Say(text="a"))
        reveal_type(await socket.receive())
        async for message in socket:
            reveal_type(message)
    await join_async()
"""


def test_websockets(tmp_path: Path) -> None:
    example = tmp_path / "websocket_example.py"
    example.write_text(WEBSOCKET_EXAMPLE)
    stdout, stderr = StringIO(), StringIO()
    with pytest.raises(SystemExit):
        mypy_main(
            args=["--config-file", f"{PWD}/mypy_plugin_test_config.ini", str(example)],
            clean_exit=True,
            stdout=stdout,
            stderr=stderr,
        )
    output = stdout.getvalue()
    assert stderr.getvalue().strip() == ""
    assert output.count('Revealed type is "websocket_example.Said"') == 4
    assert 'Argument 1 to "send" of "WebSocket" has incompatible type "Said"; expected "Say"' in output
    assert 'Missing positional argument "room" in call to "join_async"' in output
    assert "Found 2 errors" in output


def test_retry_keeps_the_types_of_the_function() -> None:
    stdout, stderr = StringIO(), StringIO()
    args = ["--strict", "--config-file", f"{PWD}/mypy_plugin_test_config.ini", str(PWD / "retry_types.py")]
    with pytest.raises(SystemExit):
        mypy_main(args=args, clean_exit=True, stdout=stdout, stderr=stderr)

    assert stderr.getvalue().strip() == ""
    # The wrong call is the only error
    assert 'Argument "user_id" to "get_name" has incompatible type "str"; expected "int"' in stdout.getvalue()
    assert "Found 1 error in 1 file" in stdout.getvalue()

# WebSockets

A WebSocket is a decorated function, like any other endpoint. The signature says what you receive and what you send. Clientele connects, converts and validates the messages, answers pings, and closes the socket.

The default HTTP backend needs one more package:

```sh
pip install "clientele[ws]"
```

<div data-run-examples hidden></div>

## Example

```python
from typing import Annotated, Literal

from clientele import api
from clientele.api import AsyncWebSocket
from pydantic import BaseModel, Field

client = api.APIClient(base_url="https://api.clientele.dev")


class Say(BaseModel):
    type: Literal["say"] = "say"
    text: str


class Said(BaseModel):
    type: Literal["said"]
    author: str
    text: str


class Joined(BaseModel):
    type: Literal["joined"]
    author: str


ServerMessage = Annotated[Said | Joined, Field(discriminator="type")]


@client.websocket("/rooms/{room}")
async def join_room(result: AsyncWebSocket[ServerMessage, Say], room: str) -> AsyncWebSocket[ServerMessage, Say]:
    return result


async def talk() -> list[str]:
    authors = []
    async with await join_room(room="general") as socket:
        await socket.send(Say(text="hi"))
        async for message in socket:
            authors.append(message.author)
    return authors


print(await talk())
#> ['bot', 'you', 'bot']
```

You are alone in this room with a bot. It closes the socket after 2 seconds without a message, so the loop ends.

The first type in `AsyncWebSocket[...]` is what you receive, and the second is what you send. Type checkers report a message of the wrong type.

The path, the query and `headers=` work as they do for `@client.get`. The connection is made when you call the function. If the server refuses it, the call raises `HTTPStatusError`.

In a function without `async`, use `WebSocket` and `with`:

```python
from clientele import api
from clientele.api import WebSocket

client = api.APIClient(base_url="https://api.clientele.dev")


@client.websocket("/echo")
def echo(result: WebSocket[str, str]) -> WebSocket[str, str]:
    return result


def shout(text: str) -> str:
    with echo() as socket:
        socket.send(text.upper())
        return socket.receive(timeout=5)


print(shout("hello"))
#> HELLO
```

## Message types

| Type | Received | Sent |
|---|---|---|
| Models, `TypedDict`, `dict`, `list`, or a union of these | JSON, validated | JSON, as a text message |
| `str` | The text of a text message | A text message |
| `bytes` | A binary message | A binary message |
| `str \| bytes` | Both | Both |
| `Never` | Nothing: a message raises `WebSocketValidationError` | Nothing |

## Receive and send

- `receive()` waits for one message. `receive(timeout=5)` raises `TimeoutError` if there is none in 5 seconds, and the socket stays open.
- A loop over the socket gives the messages until the server closes it normally, or you do.
- One task or thread can receive at a time. All others can send while it does.
- `aclose()` (or `close()` without `async`) closes the socket from any task or thread, and takes a code and a reason. `with` and `async with` do it for you.

**Clientele answers the server's pings only while you receive.** Many servers disconnect a client that does not answer. If your program only sends, or works for a long time between messages, receive in another task:

```python {.no-run}
async with asyncio.TaskGroup() as group:
    receiving = group.create_task(handle_messages(socket))
    await send_measurements(socket)
    receiving.cancel()
```

If you cancel a `send()`, the message may be on the network in part, so the socket can't send again.

## Options

```python {.no-run}
@client.websocket(
    "/rooms/{room}",
    subprotocols=["chat.v2", "chat.v1"],
    ignore_unknown=True,
    max_message_size=5 * 1024 * 1024,
    ping_interval=30,
)
```

| Option | Default | Meaning |
|---|---|---|
| `subprotocols` | none | The subprotocols to offer. The server's choice is in `socket.subprotocol` |
| `ignore_unknown` | `False` | Skip messages with a tag that no member of the discriminated union has. The tag `error` is never skipped |
| `max_message_size` | 1 MiB | The most bytes in a message that you receive. `None` means no limit |
| `ping_interval` | 20 seconds | Send a ping if nothing arrives for this time while you receive. If nothing arrives in the same time again, the connection is lost. `None` sends no pings |

The timeout of the HTTP backend limits the time to connect, and each write. It does not limit the wait for a message.

## Errors

| Exception | Meaning | The socket after it |
|---|---|---|
| `HTTPStatusError` | The server refused the connection. Raised by the call | |
| `WebSocketClosed` | The socket is closed. See `.code` and `.reason` | Closed |
| `WebSocketConnectionError` | The connection was lost, or the server did not answer a ping | Closed |
| `WebSocketValidationError` | A message does not match the type. It is in `.message` | Open |

They are in `clientele.api.exceptions`. All of them are subclasses of `APIException`, and the last three of `WebSocketError`.

A loop ends without an exception if the server closes the socket with code 1000 or 1001, or with no code. Another code raises `WebSocketClosed`. A message that is larger than `max_message_size` closes the socket with code 1009.

## Connect again

Clientele does not connect again by itself, because it can't know which messages you missed. Call the function again:

```python
import asyncio

from clientele.api import exceptions

while True:
    try:
        async with await join_room(room="general") as socket:
            async for message in socket:
                print(message)
        break
    except exceptions.WebSocketConnectionError:
        await asyncio.sleep(1)
#> type='joined' author='bot'
```

`@retries.retry` tries again if the server refuses the connection with a 5xx status. It does nothing for a socket that is open.

## HTTP backends

| Backend | Sync | Async |
|---|---|---|
| `HttpxHTTPBackend` (default) | ✅ with `clientele[ws]` | ✅ with `clientele[ws]` |
| `AiohttpHTTPBackend` | ❌ | ✅ |
| `FakeHTTPBackend` | ✅ | ✅ |
| `RequestsHTTPBackend` | ❌ | ❌ |
| `NiquestsHTTPBackend` | ❌ | ❌ |

On a backend without WebSockets, the call raises `NotImplementedError`. Use a second `APIClient` with the default backend for the WebSocket functions.

With `http2=True`, the default backend uses HTTP/1.1 for WebSockets. The aiohttp backend can't give you the body of a refused connection.

## Testing

`queue_websocket` queues what the server sends. It returns a record of what your code sent:

```python
from clientele import api
from clientele.api import WebSocket
from clientele.testing import configure_client_for_testing

client = api.APIClient(base_url="https://api.clientele.dev")


@client.websocket("/numbers")
def numbers(result: WebSocket[dict, dict]) -> WebSocket[dict, dict]:
    return result


def test_numbers():
    fake_backend = configure_client_for_testing(client)
    record = fake_backend.queue_websocket("/numbers", [{"number": 1}, {"number": 2}])

    with numbers() as socket:
        socket.send({"start": 1})
        assert [message["number"] for message in socket] == [1, 2]

    assert record.sent == ['{"start":1}']


test_numbers()
```

After the last message, the server closes the socket with `close_code=1000`, which you can change. An exception in the list is raised there, as if the connection failed. To refuse the connection, use `queue_response` with an error status.

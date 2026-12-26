# Spec: WebSocket runtime (`websocket-runtime`)

Status: approved 26 December 2026, and built the same day. "Amendments" wins over the text before it. Release: 4.0.0. Paul decided this after the build, so 4.1.0 in the text below means 4.0.0.

## Objective

A WebSocket is a decorated function, as every other endpoint is. The signature says what you send and what you receive, and Clientele does the handshake, JSON, validation, pings and closing.

Goals:

1. One decorator, `@client.websocket(path)`, for sync and async functions.
2. Types for both directions. mypy and ty reject a message of the wrong type.
3. The same behaviour and the same exceptions on every backend that has WebSockets.
4. A clear error, before any request is sent, on a backend that does not.
5. No breaking change, and no new package in `pip install clientele`.

Non-goals: automatic reconnection (see Open Questions), compression (`permessage-deflate`), WebSockets over HTTP/2, generated clients (OpenAPI does not describe WebSockets), and protocols on top of WebSockets, such as Socket.IO or `graphql-ws`.

## Public API

```python
import asyncio
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from clientele import api
from clientele.api import AsyncWebSocket

client = api.APIClient(base_url="https://chat.example.com")


class Say(BaseModel):
    type: Literal["say"] = "say"
    text: str


class Leave(BaseModel):
    type: Literal["leave"] = "leave"


class Said(BaseModel):
    type: Literal["said"]
    author: str
    text: str


class Joined(BaseModel):
    type: Literal["joined"]
    author: str


ServerMessage = Annotated[Said | Joined, Field(discriminator="type")]
ClientMessage = Say | Leave


@client.websocket("/rooms/{room}")
async def join_room(
    result: AsyncWebSocket[ServerMessage, ClientMessage], room: str, since: int | None = None
) -> AsyncWebSocket[ServerMessage, ClientMessage]:
    return result


async def main() -> None:
    async with await join_room("general", since=42) as socket:  # connected here
        await socket.send(Say(text="hi"))
        async for message in socket:  # Said | Joined
            print(message.author)


asyncio.run(main())
```

The function follows the rules of streamed functions: `result` is injected, the other parameters become the path and the query, `headers=` adds headers, and the call returns when the handshake is done. A function without `async` uses `WebSocket` and `with`.

### Signatures

```python
class APIClient:
    def websocket(
        self,
        path: str,
        *,
        subprotocols: Sequence[str] = (),
        ignore_unknown: bool = False,
        max_message_size: int | None = 1024 * 1024,   # bytes, received messages only
        ping_interval: float | None = 20.0,           # seconds; None sends no pings
    ) -> Callable[[Callable[Concatenate[Any, P], R]], Callable[P, R]]: ...


class AsyncWebSocket(Generic[ReceiveT, SendT]):
    @property
    def response(self) -> StreamInfo: ...             # status, headers and URL of the handshake
    @property
    def subprotocol(self) -> str | None: ...          # the one that the server chose

    async def send(self, message: SendT) -> None: ...
    async def receive(self, *, timeout: float | None = None) -> ReceiveT: ...
    async def aclose(self, code: int = 1000, reason: str = "") -> None: ...

    def __aiter__(self) -> Self: ...
    async def __anext__(self) -> ReceiveT: ...
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *exc_info: object) -> None: ...


class WebSocket(Generic[ReceiveT, SendT]):
    """The same without async: send, receive, close, iteration and `with`."""
```

`ReceiveT` is first, as in `Generator[Yield, Send]` and `Stream[T]`. Use `Never` for a direction that is not used: `AsyncWebSocket[Price, Never]`.

New exports from `clientele.api`: `WebSocket`, `AsyncWebSocket`.

### Message types

| Type | Received | Sent |
|---|---|---|
| Model, TypedDict, `dict`, `list`, or a union of these | A text or binary message, validated as JSON | JSON, as a text message |
| `str` | The text of a text message | A text message |
| `bytes` | A binary message | A binary message |
| `str \| bytes` | Both, not validated | Both |

- Each type is resolved once, when the function is decorated. A union that mixes `str` or `bytes` with other types raises `TypeError` there.
- Sent models follow the rules of request bodies, including `request_body_exclude_unset`.
- `ignore_unknown` has the rules of `SSE(ignore_unknown=True)`: it needs a discriminated union, and skips only a tag that no member has, but never `error`.

### Errors

```
APIException
├── HTTPStatusError              # the server refused the handshake; raised by the call
└── WebSocketError               # new
    ├── WebSocketValidationError # a message does not match ReceiveT: .message, __cause__ = ValidationError
    ├── WebSocketClosed          # the socket is closed: .code, .reason
    └── WebSocketConnectionError # the connection was lost, or the server stopped answering pings
```

| Event | `receive()` | Loop | `send()` |
|---|---|---|---|
| Server closes with 1000 or 1001 | `WebSocketClosed` | Ends | `WebSocketClosed` |
| Server closes with another code | `WebSocketClosed` | `WebSocketClosed` | `WebSocketClosed` |
| You close it | `WebSocketClosed` | Ends | `WebSocketClosed` |
| Connection lost without a close message | `WebSocketConnectionError` | Same | Same |
| Message larger than `max_message_size` | `WebSocketClosed`, code 1009 | Same | Not applicable |
| Message does not validate | `WebSocketValidationError` | Same | Not applicable |
| Nothing within `timeout` | `TimeoutError` | Not applicable | Not applicable |

If the handshake can't connect, the call raises the error of the HTTP library, as it does for streams and requests.

After `WebSocketValidationError` and `TimeoutError` the socket is still open, and the next `receive()` works. An SSE stream closes itself instead, but a socket can still be useful in the other direction.

### Lifecycle

- One task or thread receives at a time; a second one gets `RuntimeError`. Any number can send, also while another receives.
- `aclose()` works from any task, and `close()` from any thread. The reader then stops.
- Sockets can be closed in any order.
- A socket that is not closed gives a `ResourceWarning`, as a stream does.
- There is no background task or thread. Clientele answers the server's pings while you receive. **An application that only sends must also call `receive()`**, or a server that sends pings can disconnect it. The docs must say this.
- The timeout of the backend limits the handshake only. A quiet socket is normal, so there is no read timeout: if nothing arrives for `ping_interval`, `receive()` sends a ping, and raises `WebSocketConnectionError` if nothing arrives for `ping_interval` again.

### Other features

- `@retries.retry` retries a handshake that fails with a 5xx status. It does not cover an open socket.
- `@cache.memoize` raises `TypeError`, as for a stream.
- The logger gets the handshake, and the size of each message but not its content.
- The mypy plugin gets `websocket` in its list of decorators.

## Backends

| Backend | Sync | Async | How |
|---|---|---|---|
| httpx2 (default) | Yes | Yes | The connection from its response, and a small engine in Clientele on [wsproto](https://pypi.org/project/wsproto/) |
| aiohttp | No (async only) | Yes | Its own `ws_connect` |
| Fake | Yes | Yes | Queued messages |
| requests | No | No | It has no WebSockets |
| niquests | Not in this version | Not in this version | See below |
| Custom | If it adds the methods | If it adds the methods | |

### Backends without WebSockets

**The call raises `NotImplementedError` before any request is sent.** The message names the backend and the solution. This is what aiohttp does today for a sync call. The backend can change after decoration, so the check can't be earlier.

Clientele does not change to another library by itself. The other library would not have the backend's proxy, certificates, cookies or connection limits, and the user would not know.

The solution for these users needs nothing new, because httpx2 is always installed: use a second `APIClient` with the default backend for the WebSocket functions.

### Install

`httpx2` needs `wsproto`, which becomes an extra: `pip install "clientele[ws]"`. Without it, the call raises `ImportError` with this command. aiohttp needs no extra.

### Contract

Two methods on `HTTPBackend`. They are **not** abstract: the default raises `NotImplementedError`, so custom backends continue to work and this can be a minor release.

```python
@dataclass(frozen=True, slots=True)
class CloseFrame:
    code: int
    reason: str = ""


class AsyncWebSocketConnection(Protocol):
    async def send(self, data: str | bytes) -> None: ...
    async def receive(self) -> str | bytes | CloseFrame: ...   # must be safe to cancel
    async def close(self, code: int, reason: str) -> None: ...


@dataclass(frozen=True, slots=True)
class AsyncWebSocketResponse:
    status_code: int
    headers: Mapping[str, str]
    request_method: str
    request_url: str
    connection: AsyncWebSocketConnection | None   # None if the server refused
    subprotocol: str | None = None
    content: bytes = b""                          # the body, if the server refused


class HTTPBackend(abc.ABC):
    def open_async_websocket(
        self,
        url: str,
        *,
        subprotocols: Sequence[str] = (),
        max_message_size: int | None = None,
        ping_interval: float | None = None,
        **kwargs: Any,                            # params and headers
    ) -> AbstractAsyncContextManager[AsyncWebSocketResponse]: ...
```

`open_sync_websocket`, `WebSocketResponse` and `WebSocketConnection` are the same without async; the sync `receive` takes a `timeout`. As for streams, the backend reports and `clientele.api` decides: status errors, validation and exceptions are not the backend's work. An error of the HTTP library from `send` or `receive` becomes `WebSocketConnectionError`, with the original as `__cause__`.

### Why not the session of httpx2

httpx2 has `client.websocket()`. A prototype on httpx2 2.18.2 showed that it does not fit an object that a function returns:

| Test | httpx2 session | wsproto on the httpx2 connection |
|---|---|---|
| Open two sockets, close the first one first | `RuntimeError` | Works |
| Open in one task, close in another | `RuntimeError` | Works |
| Exception inside `async with` | Wrapped in an `ExceptionGroup` | Not wrapped |
| Default message limit | 64 KiB | Ours |
| Close code of the server, lost connection | Reported | Reported |

The cost is that Clientele owns the engine: messages in parts, pings, the close handshake and the size limit. wsproto does the protocol itself.

A client with `http2=True` can't do this handshake, so the backend opens sockets with a second httpx2 client that has the same options and HTTP/1.1.

### Why not niquests now

Tested on niquests 3.21.6 (async):

- Its WebSocket extension returns `None` both for a normal close and for a lost connection, so data loss would look like the end. It does not give the close code.
- Cancelling a read closes the socket. So `receive(timeout=...)` and our pings can't work.
- With its raw extension and our engine, the close code works, but cancelling still closes the socket, and a send during a read ended in a timeout.

It can be added later without a change to the public API.

## Testing API

```python
fake = testing.configure_client_for_testing(client)
socket = fake.queue_websocket(
    "/rooms/general",
    [Joined(type="joined", author="Ada"), '{"type": "said", "author": "Ada", "text": "hi"}'],
)

async with await join_room("general") as room:
    await room.send(Say(text="hello"))
    assert [message.type async for message in room] == ["joined", "said"]

assert socket.sent == ['{"type":"say","text":"hello"}']
```

```python
def queue_websocket(
    self,
    path: str,
    messages: Sequence[str | bytes | dict[str, Any] | BaseModel] = (),
    *,
    close_code: int = 1000,        # the server closes after the last message
    close_reason: str = "",
    subprotocol: str | None = None,
) -> FakeWebSocket: ...            # .sent, .close_code
```

`queue_response` with a 4xx or 5xx status gives a refused handshake, and `queue_error` a failed one.

## Project Structure

```
clientele/http/backends.py            → the contract above
clientele/http/websocket_engine.py    → wsproto engine, sync and async; the only module that imports wsproto
clientele/http/httpx_backend.py       → open_sync_websocket, open_async_websocket
clientele/http/aiohttp_backend.py     → open_async_websocket
clientele/http/fake_backend.py        → queue_websocket
clientele/api/websocket/              → WebSocket, AsyncWebSocket, message types, errors
clientele/api/client.py               → APIClient.websocket
clientele/api/exceptions.py           → exports the WebSocketError tree
clientele/mypy.py                     → "websocket" in the list of decorators
tests/http/test_websocket_engine.py, tests/api/test_websocket.py
docs/api-websocket.md, api-http-backends.md, api-testing.md, api-exceptions.md, CHANGELOG.md
```

import-linter: `wsproto` becomes a forbidden import, with one exception for the engine. The backend imports the engine only when a socket opens.

## Testing Strategy

| Layer | What |
|---|---|
| Engine | Messages in parts, text split inside a UTF-8 character, pings between the parts, the size limit, both sides closing first, data split at every byte offset |
| Backends | The same scenarios on httpx2 sync, httpx2 async and aiohttp, against a real local server |
| API | Every row of the message and error tables, `ignore_unknown`, `ResourceWarning`, closing from another task and thread, sending while receiving |
| TLS | Send and receive at the same time from two threads over `wss://` |
| Integration | A FastAPI `@app.websocket` endpoint, run by uvicorn |
| Types | mypy (with and without the plugin) and ty: a wrong message and a missing argument are errors |

## Boundaries

- Always: keep types of wsproto, httpx2 and aiohttp out of the public API and exceptions. Run each scenario on every backend that has WebSockets.
- Ask first: a new required dependency, or a background task or thread.
- Never: reconnect or send a message again without the user's request. Log the content of messages.

## Delivery

Three PRs after 4.0.0 is released, then 4.1.0.

| PR | Contents |
|---|---|
| 1. Transport | The contract, the engine, httpx2 and aiohttp, the `ws` extra |
| 2. API | `@client.websocket`, `WebSocket`, `AsyncWebSocket`, errors, the mypy plugin, `queue_websocket` |
| 3. Docs | `api-websocket.md`, and the end of the workaround in `api-http-backends.md` |

## Decisions

Proposed. Approval of this spec approves them.

| Decision | Choice | Alternative |
|---|---|---|
| Entry point | `@client.websocket(path)` | `streaming_response=WS()` on `get`, but a socket is not a response |
| Type parameters | `[ReceiveT, SendT]` | Send first |
| Backends without support | `NotImplementedError` when called | Use httpx2 without telling the user |
| New backend methods | Not abstract | Abstract, which breaks custom backends |
| Transport on httpx2 | Our engine on wsproto | The httpx2 session, with the limits above |
| niquests | Later | Support it without close codes |
| Dependency | `clientele[ws]` extra | wsproto for everyone |
| Pings | Only while receiving, no background work | A background task (async) and thread (sync) |
| Invalid message | Raise, socket stays open | Raise and close |

## Open when this was approved

The prototype ran over plain `ws://` on Python 3.12. These need a test in PR 1: TLS, proxies, trio, and the HTTP/1.1 client for `http2=True`. The body of a refused handshake is not available on aiohttp, and aiohttp follows redirects of the handshake whatever `follow_redirects` says; PR 1 must find a way to stop this or document it.

## Open Questions

- [ ] Reconnection. A WebSocket has no `Last-Event-ID`, so Clientele can't know what was missed or what to send again. Proposal: not in 4.1.0. You call the function again in your own loop. If SSE reconnection gets an API that also fits here, add it later.

## Amendments

Found while building.

| Subject | Rule |
|---|---|
| Timeouts | The timeout of the backend limits the handshake and each write. There is still no limit for the wait for a message. |
| Close without a code | Code 1005 ends the loop, as 1000 and 1001 do. |
| Server breaks the protocol | `WebSocketClosed` with the code that the client closes with, such as 1002 or 1007. |
| `send()` after the server closed | `WebSocketClosed` once `receive()` has seen the close. Before that, it can work or raise `WebSocketConnectionError`. |
| A cancelled `send()` | The message can be on the network in part, so the socket can't send again. |
| Closing | Waits up to 5 seconds for the server's answer, so that the last messages are not lost. |
| `data` parameter | `TypeError` at decoration: the request has no body. |
| `queue_websocket` | An exception in the messages is raised there, as a lost connection. |
| Redirects on aiohttp | Refused, unless the backend has `follow_redirects`. A trace of the session stops them. |
| `http2=True` | Works, with a second client that uses HTTP/1.1. |
| Tested | TLS, a CONNECT proxy, trio, and sending during a receive over TLS from threads. The aiohttp backend has no proxy setting. |

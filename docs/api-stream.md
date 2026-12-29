# Streaming

Set `streaming_response` to read a response while it arrives: `True` for a stream of lines such as JSONL, and `SSE()` for [server-sent events](#server-sent-events-sse).

`clientele start-api` writes these functions for you if the OpenAPI document [describes its streams](openapi-cli.md#streams).

<div data-run-examples hidden></div>

## Example

```python
from typing import AsyncIterator

from clientele import api
from pydantic import BaseModel


client = api.APIClient(base_url="https://api.clientele.dev")


class Event(BaseModel):
    id: int
    url: str


@client.get("/stream/{n}", streaming_response=True)
async def stream_events(result: AsyncIterator[Event], n: int) -> AsyncIterator[Event]:
    return result
```

```python
async for event in await stream_events(n=4):
    print(event)
#> id=0 url='https://api.clientele.dev/stream/4'
#> id=1 url='https://api.clientele.dev/stream/4'
#> id=2 url='https://api.clientele.dev/stream/4'
#> id=3 url='https://api.clientele.dev/stream/4'
```

## Type-Based Hydration

The type inside `AsyncIterator[T]` determines how responses are parsed:

**String (no parsing)**:

```python
@client.get("/events", streaming_response=True)
async def stream_text(result: AsyncIterator[str]) -> AsyncIterator[str]:
    return result
```

```python
async for line in await stream_text():
    print(line)  # Raw string
#> {"id": 0, "url": "https://api.clientele.dev/events#0", "text": "event 0"}
#> {"id": 1, "url": "https://api.clientele.dev/events#1", "text": "event 1"}
#> {"id": 2, "url": "https://api.clientele.dev/events#2", "text": "event 2"}
#> {"id": 3, "url": "https://api.clientele.dev/events#3", "text": "event 3"}
```

**Dictionary (JSON parsing)**:

```python
@client.get("/events", streaming_response=True)
async def stream_json(result: AsyncIterator[dict]) -> AsyncIterator[dict]:
    return result
```

```python
async for data in await stream_json():
    print(data["text"])  # Parsed JSON as dict
#> event 0
#> event 1
#> event 2
#> event 3
```

**Pydantic Model (JSON + validation)**:

```python
class Token(BaseModel):
    text: str
    id: int

@client.get("/stream", streaming_response=True)
async def stream_tokens(result: AsyncIterator[Token]) -> AsyncIterator[Token]:
    return result
```

```python
async for token in await stream_tokens():
    print(token.text, token.id)  # Validated Pydantic model
#> Streams  0
#> arrive  1
#> in  2
#> parts. 3
```

## Errors and timeouts

The request is sent when you call the function, before you read the first item. A 4xx or 5xx response raises `clientele.http.HTTPStatusError` from the call, and so does a failure to connect, as an exception from the HTTP library:

```python
from clientele import http

try:
    events = await stream_events(n=4)
except http.HTTPStatusError as e:
    print(e.response.status_code, e.response.text)
```

A 3xx response that was not followed raises `HTTPStatusError` too. A 204 response is an empty stream.

If the connection fails later, the loop raises `clientele.api.exceptions.StreamConnectionError`, or `StreamTimeout` if nothing arrived in time. The exception from the HTTP library is its `__cause__`.

`BaseConfig(timeout=...)` (5 seconds by default) limits the wait for each read, not the length of the whole stream. Set a higher value if the server can be quiet for longer than that.

The [exceptions page](api-exceptions.md#exceptions-from-streams) lists every exception that a stream can raise.

## Close a stream

A streamed function returns a `Stream` (or an `AsyncStream`), which is an iterator. It closes the connection at the end. If you may stop before that, use it as a context manager:

```python
async with await stream_events(n=4) as events:
    print(events.response.status_code, events.response.headers["content-type"])
    async for event in events:
        if event.id == 2:
            break
#> 200 application/x-ndjson
```

You can also call `close()`, or `await aclose()`. A stream that is neither read to the end nor closed gives a `ResourceWarning`.

You can write `Stream[T]` and `AsyncStream[T]` in the annotations in place of `Iterator[T]` and `AsyncIterator[T]`. Import them from `clientele.api`.

`@cache.memoize` can't be used on a streamed function, because a stream can be read only once.

## Support methods

Clientele streams support:

- `HTTP GET`
- `HTTP POST`
- `HTTP PUT`
- `HTTP PATCH`
- `HTTP DELETE`

## Long lines

A line can have at most 10 MiB, so that a server that never ends a line can't use all your memory. A longer line raises `clientele.api.exceptions.LineTooLarge`. Use `Lines` to change the limit. `None` means no limit:

```python
from clientele.api import Lines

@client.get("/export", streaming_response=Lines(max_line_size=50 * 1024 * 1024))
async def export(result: AsyncIterator[dict]) -> AsyncIterator[dict]:
    return result


print(len([book async for book in await export()]))
#> 45
```

`streaming_response=True` is the same as `streaming_response=Lines()`.

## Synchronous Streaming

You can also use synchronous iterators for blocking streams:

```python
from typing import Iterator

@client.get("/events", streaming_response=True)
def stream_events_sync(result: Iterator[Event]) -> Iterator[Event]:
    return result
```

```python
for event in stream_events_sync():
    print(event.url)
#> https://api.clientele.dev/events#0
#> https://api.clientele.dev/events#1
#> https://api.clientele.dev/events#2
#> https://api.clientele.dev/events#3
```

## Server-Sent Events (SSE)

Use `streaming_response=SSE()` for a `text/event-stream` response. The data of each event is parsed as JSON and validated:

```python
from typing import Annotated, Literal

from clientele.api import SSE, AsyncStream
from pydantic import BaseModel, Field


class Delta(BaseModel):
    type: Literal["delta"]
    text: str


class Usage(BaseModel):
    type: Literal["usage"]
    output_tokens: int


ChatChunk = Annotated[Delta | Usage, Field(discriminator="type")]


@client.post("/chat", streaming_response=SSE(sentinel="[DONE]", ignore_unknown=True))
async def chat(result: AsyncStream[ChatChunk], data: dict) -> AsyncStream[ChatChunk]:
    return result
```

```python
async with await chat(data={"prompt": "Hi"}) as chunks:
    async for chunk in chunks:
        if isinstance(chunk, Delta):
            print(chunk.text, end="")
#> You said: Hi
```

The item type sets what you get:

| Item type | You get |
|---|---|
| A model, a union of models, or another type such as `dict` | The data of the event, parsed as JSON |
| `str` | The data of the event, not parsed |
| `ServerSentEvent` | The whole event: `event`, `data`, `id` and `retry` |
| A subclass of `SSEEvent`, or a union of them | The whole event, validated |

Use `SSEEvent` if the name of the event sets the type of its data:

```python
from clientele.api import SSEEvent, Stream
from pydantic import Json


class Token(BaseModel):
    text: str


class TokenEvent(SSEEvent):
    event: Literal["token"]
    data: Json[Token]


class DoneEvent(SSEEvent):
    event: Literal["done"]


BuildEvent = Annotated[TokenEvent | DoneEvent, Field(discriminator="event")]


@client.get("/builds/{build_id}/events", streaming_response=SSE())
def build_events(result: Stream[BuildEvent], build_id: int) -> Stream[BuildEvent]:
    return result
```

```python
with build_events(build_id=42) as events:
    for event in events:
        if isinstance(event, TokenEvent):
            print(event.id, event.data.text)
#> 1 Build 42:
#> 2 compile,
#> 3 test.
```

Without `SSEEvent`, the items do not have the name of the event. Use it if you need the name.

FastAPI sends a `str` that you `yield` as JSON, so an item of `Stream[str]` has quotes around it. Yield `ServerSentEvent(raw_data=...)` in FastAPI to send text without them.

`SSE` has these options:

- `sentinel`: the data of the event that ends the stream. If the body ends without it, the loop raises `StreamIncomplete`.
- `ignore_unknown`: skip the events that no member of a discriminated union accepts. Events named `error` still raise.
- `allow_json`: accept a JSON response too. See [JSON or events](#json-or-events).
- `max_event_size`: the most bytes in one event, 1 MiB by default. A larger event raises `EventTooLarge`.
- `read_timeout`: the longest time to wait for data, in seconds. The default is the timeout of the client, 5 seconds. Many servers are quiet for longer than that (FastAPI sends a comment every 15 seconds), so set it to suit your server. `None` means no limit.

The request has the header `Accept: text/event-stream`. It replaces an `Accept` in `BaseConfig.headers` that does not contain `text/event-stream`. To send another one, use `headers=` in the call.

A response that is not `text/event-stream` raises `UnexpectedContentType` when you call the function. An event that does not match the item type raises `StreamValidationError`, which has the event in `.event`. All of these exceptions are in `clientele.api.exceptions`, and are subclasses of `StreamError`.

The ID of the last event is in `.last_event_id` of the stream.

### JSON or events

Some endpoints answer the same request with `application/json` or with `text/event-stream`. The server chooses. [MCP](https://modelcontextprotocol.io/) servers do this. Use `allow_json=True` to accept both:

```python
class RPCMessage(BaseModel):
    jsonrpc: Literal["2.0"]
    id: int | str | None = None
    method: str | None = None
    params: dict | None = None
    result: dict | None = None
    error: dict | None = None


@client.post("/mcp", streaming_response=SSE(allow_json=True))
async def call_mcp(result: AsyncStream[RPCMessage], data: dict) -> AsyncStream[RPCMessage]:
    return result
```

```python
async with await call_mcp(data={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) as messages:
    async for message in messages:
        print(message.result)
#> {'tools': [{'name': 'search_books', 'inputSchema': {'type': 'object'}}]}
```

- A JSON response gives one item, as if its body was the data of one event. So the code that reads the stream is the same.
- A `202 Accepted` response without a body gives no items.
- The request has the header `Accept: application/json, text/event-stream`.
- A JSON response needs no `sentinel`. `max_event_size` limits its size.

### Reconnection

A connection can end before the stream does. Use `max_reconnects` to connect again and continue after the last event that arrived:

```python
@client.get("/prices", streaming_response=SSE(max_reconnects=5))
def prices(result: Stream[dict]) -> Stream[dict]:
    return result
```

```python
with prices() as events:
    for event in events:
        print(event)
#> {'id': 1, 'price': 101}
#> {'id': 2, 'price': 102}
#> {'id': 3, 'price': 103}
#> {'id': 4, 'price': 104}
#> {'id': 5, 'price': 105}
#> {'id': 6, 'price': 106}
#> {'id': 7, 'price': 107}
#> {'id': 8, 'price': 108}
#> {'id': 9, 'price': 109}
```

This server closes the connection after every 3 prices. The example gets all 9, and then a `204`.

- `max_reconnects`: the most tries in a row. The count starts again when the server sends something. `None` means no limit. The default is `0`: no reconnection.
- `reconnect_delay`: the seconds to wait before a try, 3 by default. A `retry` field from the server replaces it. The time doubles for each try in a row, up to 60 seconds.

The new request is the same, plus the header `Last-Event-ID` if the server sent an ID. A server that does not use this header can send the same events again.

Clientele connects again if the connection fails, if nothing arrives within the read timeout, **and if the server closes the connection normally**. This is what browsers do too. So the stream ends only if:

- the `sentinel` arrives
- the server answers with `204 No Content`
- you close the stream
- the last try fails. The loop then raises the last error, such as `StreamConnectionError`

Do not use `max_reconnects` for a stream that ends without a `sentinel` or a `204`: it would start again from the beginning.

While Clientele reconnects, a status of 408, 429 or 5xx counts as a failed try. Another error status, or a wrong content type, raises immediately. The first connection is not tried again: its errors are raised by the call.

The function must be a `GET`. Another method could do its work twice, so it raises a `TypeError` when you define the function. `.response` of the stream has the status and headers of the newest response.

To test these functions, see [Testing](api-testing.md#streaming-responses).

## Custom Parsing with response_parser

You can provide a custom `response_parser` callback to control how each streamed line is parsed:

```python
from typing import AsyncIterator

def parse_csv_log(line: str) -> dict:
    """Custom parser for CSV-formatted log lines."""
    parts = line.split(",")
    return {
        "timestamp": parts[0],
        "message": parts[1],
        "level": parts[2] if len(parts) > 2 else "info"
    }

@client.get("/logs", streaming_response=True, response_parser=parse_csv_log)
async def stream_logs(result: AsyncIterator[dict]) -> AsyncIterator[dict]:
    return result
```

```python
async for log_entry in await stream_logs():
    print(f"{log_entry['timestamp']}: {log_entry['message']}")
#> 2026-01-01T09:00:00Z: Started
#> 2026-01-01T09:00:01Z: Disk is almost full
```

The `response_parser` is called for each non-empty line received from the stream. With `SSE()`, it is called with a `ServerSentEvent` for each event.

Return `None` to skip an item. You can annotate the parser as `-> LogEntry | None` for a `result` of `AsyncIterator[LogEntry]`.

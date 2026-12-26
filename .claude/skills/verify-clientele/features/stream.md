# Stream a response

With `streaming_response=True`, a function returns an iterator, and each line of the response becomes one validated item while the server is still sending. With `streaming_response=SSE(...)`, each server-sent event becomes one item.

## Sub-features

- `stream-sync` and `stream-async` yield items as they arrive.
- `stream-error` raises an error status at the call, before the first item.
- `sse-sync` and `sse-async` yield typed events as they arrive, and stop at the sentinel.
- `sse-errors` raises a different exception for a missing sentinel, a quiet server and a response that isn't an event stream.

## How to get to it (user POV)

- `@client.get(path, streaming_response=True)` with `result: Iterator[T]` or `AsyncIterator[T]`. The other methods work too.
- `@client.get(path, streaming_response=SSE(...))` with `result: Stream[T]` or `AsyncStream[T]`.

## Driving it with sandbox.py

Preconditions: the baseline.

- **Read a slow stream.** `sandbox exec $RUN stream -- python streaming.py`. The server sends an item every 0.3 seconds. There are three `sync` and three `async` lines, and each item is received less than 0.1 seconds after it was sent.
- **Error status.** In the same output, the last line is `error at the call: HTTP 404 (GET http://.../missing)`.
- **Server-sent events.** `sandbox exec $RUN sse -- python server_sent_events.py`. The status is 200. Then there are three `sync` and three `async` lines with `café 0` to `café 2`, each received less than 0.1 seconds after it was sent. Nothing is printed for the event of an unknown type.
- **SSE errors.** In the same output, the last three lines start with `no sentinel:`, `quiet server:` and `error at the call:`.
- **SSE request.** In `requests.jsonl`, the requests for `/sse` have `"accept": "text/event-stream"`.

## Gotchas

- Correct items don't prove streaming. If the response is buffered, the values are the same, but the first item is about 0.9 seconds late.
- `await` an async stream function before `async for`.
- This drives the default backend, httpx2. The others are in `tests/http/backends`.

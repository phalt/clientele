# Exception handling

A function raises an exception when the API returns a status code that you did not give a type:

| Exception | When |
|---|---|
| `APIException` | The function has a `response_map`, and the status code is not in it |
| `HTTPStatusError` | The function has no `response_map`, and the status code is 4xx or 5xx |

`HTTPStatusError` is a subclass of `APIException`, so you can catch both with one `except`:

<div data-run-examples hidden></div>

```python
from clientele import api
from clientele.http import APIException

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


try:
    get_user(user_id=999)
except APIException as e:
    print(e.reason)
    print(e.response.status_code)
    print(e.response.headers["content-type"])
    print(e.response.text)
#> HTTP 404
#> 404
#> application/json
#> {"error":"User not found","code":404}
```

- `reason` is a text that says why the exception was raised.
- `response` is the `clientele.http.Response`.

A body that does not match the type of `result` raises `pydantic.ValidationError`. A failure to connect, or a timeout, raises the exception of the HTTP library.

## Expected errors

If you know the body of an error, give it a type in [`response_map`](api-overview.md#handling-multiple-response-bodies-and-status-codes). The function then returns it, and type checkers know about it.

If a generated client raises `APIException` for a status code that the API often returns, the OpenAPI schema does not have that status code. Add it to the schema and generate the client again.

## Handle some status codes

```python
from clientele.http import APIException


@client.delete("/users/{user_id}")
def delete_user(result: None, user_id: int) -> None:
    return result


try:
    delete_user(user_id=999)
except APIException as e:
    match e.response.status_code:
        case 404:
            print("User not found")
        case 403:
            print("Permission denied")
        case _:
            raise
#> User not found
```

To send a request again after a 5xx response, use [retries](api-retries.md).

## Exceptions from streams

These exceptions are in `clientele.api.exceptions`. All of them are subclasses of `APIException`, and `response` has the status and headers of the stream.

| Exception | Raised | Meaning |
|---|---|---|
| `HTTPStatusError` | by the call | The status is 3xx, 4xx or 5xx |
| `StreamError` | | The base class of the exceptions below |
| `UnexpectedContentType` | by the call | The response of an `SSE()` function is not `text/event-stream`. `response` has the first 4 KiB of the body |
| `StreamValidationError` | while you read | An event does not match the item type. The event is in `.event`, and the `pydantic.ValidationError` in `.__cause__` |
| `EventTooLarge` | while you read | An event is larger than `SSE(max_event_size=...)` |
| `LineTooLarge` | while you read | A line of a stream without `SSE()` is larger than `Lines(max_line_size=...)` |
| `StreamIncomplete` | while you read | The body ended before the sentinel of `SSE(sentinel=...)` |
| `StreamConnectionError` | while you read | The connection failed. The exception from the HTTP library is in `.__cause__` |
| `StreamTimeout` | while you read | Nothing arrived within the read timeout. A subclass of `StreamConnectionError` |

A failure to connect, before the response starts, raises the exception of the HTTP library from the call. A line that does not match the item type of a stream without `SSE()` raises `pydantic.ValidationError`.

```python
from clientele.api import SSE, Stream, exceptions


@client.get("/prices", streaming_response=SSE(sentinel="[DONE]"))
def prices(result: Stream[dict]) -> Stream[dict]:
    return result


try:
    with prices() as events:
        for event in events:
            print(event)
except exceptions.StreamConnectionError:
    print("The connection was lost")
except exceptions.StreamError as e:
    print(e.reason)
#> {'id': 1, 'price': 101}
#> {'id': 2, 'price': 102}
#> {'id': 3, 'price': 103}
#> The stream ended after an event, before the sentinel '[DONE]'
```

The stream is closed after each of these exceptions. The items before it are valid.

## Exceptions from WebSockets

`WebSocketClosed`, `WebSocketConnectionError` and `WebSocketValidationError` are subclasses of `WebSocketError`, which is an `APIException`. See [WebSockets](api-websocket.md#errors).

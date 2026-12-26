# Testing

`configure_client_for_testing` replaces the HTTP backend of a client with a fake one. The fake backend returns the responses that you queue and records each request, so your tests need no network.

## FakeHTTPBackend

### Example

This test uses a client from your own code:

```python
from my_api_client import client, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing


def test_my_api():
    # Replace the HTTP backend
    fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

    # Queue a response for a path
    fake_backend.queue_response(
        path="/users/1",
        response_obj=ResponseFactory.ok(
            data={"id": 1, "name": "Bob"},
        ),
    )

    # Call your API method
    user = get_user(user_id=1)

    # Verify the response
    assert user.id == 1
    assert user.name == "Bob"

    # Verify what was requested
    assert len(fake_backend.requests) == 1
    assert fake_backend.requests[0]["method"] == "GET"
    assert "/users/1" in fake_backend.requests[0]["url"]
```

### More than one response

Queue a response for each path. If you queue more than one for a path, they are returned in order:

```python
from my_api_client import client, create_user, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing

# Replace the HTTP backend
fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

# Queue responses for a specific path
fake_backend.queue_response(
    path="/users",
    response_obj=ResponseFactory.created(data={"id": 10, "name": "Bob"}),
)
fake_backend.queue_response(
    path="/users/10",
    response_obj=ResponseFactory.ok(data={"id": 10, "name": "Bob"}),
)

# First request gets the /users response
created = create_user(data={"name": "Bob", "email": "bob@example.com"})
assert created.id == 10

# Second request gets the /users/10 response
fetched = get_user(user_id=10)
assert fetched.name == "Bob"
```

### Error responses

Queue an error in the same way. This `get_user` has a model for 404 in its `response_map`:

```python
from my_api_client import client, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing

# Replace the HTTP backend
fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

# Queue a 404 error response
fake_backend.queue_response(
    path="/users/999",
    response_obj=ResponseFactory.not_found(
        data={"error": "User not found"},
    ),
)

error = get_user(user_id=999)
assert error.error == "User not found"
```

Without a `response_map`, the call raises `clientele.http.HTTPStatusError`.

### Streaming responses

Use `queue_stream` for functions with `streaming_response=True`. Each chunk is delivered separately, so a test can control where the body is split:

```python
fake_backend.queue_stream("/events", ['{"id": 1}\n{"i', 'd": 2}\n'])
fake_backend.queue_stream("/events", ["Try later"], status_code=503)
```

`queue_error` also works for streams: the error is raised when the function is called.

For functions with `streaming_response=SSE()`, make the chunks with `ResponseFactory.sse`, and set the content type:

```python
from typing import Literal

from clientele import api
from clientele.api import SSE, SSEEvent, Stream
from clientele.testing import ResponseFactory, configure_client_for_testing
from pydantic import BaseModel, Json

client = api.APIClient(base_url="https://api.example.com")


class Token(BaseModel):
    text: str


class TokenEvent(SSEEvent):
    event: Literal["token"]
    data: Json[Token]


@client.get("/builds/{build_id}/events", streaming_response=SSE(sentinel="[DONE]"))
def build_events(result: Stream[TokenEvent], build_id: int) -> Stream[TokenEvent]:
    return result


def test_build_events():
    fake_backend = configure_client_for_testing(client)
    fake_backend.queue_stream(
        "/builds/42/events",
        ResponseFactory.sse({"event": "token", "id": "1", "data": {"text": "ok"}}, "[DONE]"),
        headers={"content-type": "text/event-stream"},
    )
    with build_events(build_id=42) as events:
        assert [event.data.text for event in events] == ["ok"]
        assert events.last_event_id == "1"
```

Each event is a dict with `event`, `data`, `id` and `retry`, a `ServerSentEvent`, an `SSEEvent`, or only the data. Data that is not a `str` is sent as JSON.

### WebSockets

Use `queue_websocket` for functions with `@client.websocket`. See [the example](api-websocket.md#testing).

## ResponseFactory

`ResponseFactory` makes the common responses:

```python
from clientele.testing import ResponseFactory

backend.queue_response("/users", ResponseFactory.ok([{"id": 1}]))
backend.queue_response("/users/99", ResponseFactory.not_found())
```

## NetworkErrorFactory

`NetworkErrorFactory` makes network errors. The call raises the error that you queue:

```python
from clientele.testing import NetworkErrorFactory

backend.queue_error("/users", NetworkErrorFactory.timeout())
```

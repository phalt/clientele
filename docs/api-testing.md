# 🧪 Testing

Clientele comes with everything you need for testing api integrations.

## FakeHTTPBackend

The `FakeHTTPBackend` allows you to test your API client without making real HTTP requests.

Instead of making real network calls, the fake backend captures all requests and returns configurable responses.

### Basic Example

Assuming you have a pre-written client:

```python
from my_api_client import client, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing


def test_my_api():
    # Configure a fake backend with default response
    fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

    # Configure the HTTP response itself
    fake_backend.queue_response(
        path="/users/1",
        response_obj=ResponseFactory.ok(
            data={"id": 1, "name": "Bob"},
        ),
    )

    # Call your API method
    user = get_user(user_id=123)

    # Verify the response
    assert user.id == 1
    assert user.name == "Bob"

    # Verify what was requested
    assert len(fake_backend.requests) == 1
    assert fake_backend.requests[0]["method"] == "GET"
    assert "/users/1" in fake_backend.requests[0]["url"]
```

### Queuing Different Responses

You can queue different responses for specific request paths:

```python
from my_api_client import client, create_user, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing

# Replace the HTTP backend
fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

# Queue responses for a specific path
fake_backend.queue_response(
    path="/users",
    response_obj=ResponseFactory.created(
            data={"id": 10, "name": "Bob"},
        ),
)
fake_backend.queue_response(
    path="/users/10",
    response_obj=ResponseFactory.ok(
            data={"id": 10, "name": "Bob"},
        ),
)

# First request gets the /users response
created = create_user(data={"name": "Bob", "email": "bob@example.com"})
assert created.id == 11

# Second request gets the /users/10 response
fetched = get_user(user_id=10)
assert fetched.name == "Bob"
```

### Error Responses

You can also simulate error responses:

```python
from my_api_client import client, get_user
from clientele.http import FakeHTTPBackend
from clientele.testing import ResponseFactory, configure_client_for_testing

# Replace the HTTP backend
fake_backend: FakeHTTPBackend = configure_client_for_testing(client)

# Queue a 404 error response
fake_backend.queue_response(
    path="/users/999",
    reponse_obj=ResponseFactory.not_found(
        data={"error": "User not found"},
    ),
)

error = get_user(user_id=999)
assert error.error == "User not found"
```

### Streaming Responses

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

Use `clientele.testing.ResponseFactory` to build common HTTP Responses quickly:

```python
from clientele.testing import ResponseFactory

backend.queue_response("/users", ResponseFactory.ok([{"id": 1}]))
backend.queue_response("/users/99", ResponseFactory.not_found())
```

## NetworkErrorFactory

Use `clientele.testing.NetworkErrorFactory` to build common Network errors quickly:

```python

from clientele.testing import NetworkErrorFactory
backend.queue_error("/users", NetworkErrorFactory.timeout())
```

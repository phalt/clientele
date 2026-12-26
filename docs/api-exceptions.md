# 🚨 Exception Handling

Clientele will handle unexpected API responses by raising an `APIException`.

## When APIException is Raised

The `APIException` is raised when the API returns a response code that doesn't match any of the expected response codes defined in the OpenAPI schema for that endpoint.

Each API function has a mapping of expected response codes to response types. If the actual response code isn't in this mapping, Clientele raises an `APIException` instead of trying to parse the response.

## Catching APIException

Import `APIException` from your client's `http` module:

```python
from my_client import client, http

try:
    user = client.get_user(user_id=999)
except http.APIException as e:
    # Handle unexpected response
    print(f"Unexpected status: {e.response.status_code}")
    print(f"Response body: {e.response.text}")
```

## Exception Attributes

The `APIException` provides access to:

- `response`: The raw `httpx.Response` object for debugging
- `reason`: A string explaining why the exception was raised

```python
try:
    user = client.get_user(user_id=999)
except http.APIException as e:
    print(f"Reason: {e.reason}")
    print(f"Status: {e.response.status_code}")
    print(f"Headers: {e.response.headers}")
    print(f"Body: {e.response.text}")
```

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
from clientele.api import exceptions

try:
    with build_events(build_id=42) as events:
        for event in events:
            print(event)
except exceptions.StreamConnectionError:
    print("The connection was lost")
except exceptions.StreamError as e:
    print(e.reason)
```

The stream is closed after each of these exceptions. The items before it are valid.

## Exceptions from WebSockets

`WebSocketClosed`, `WebSocketConnectionError` and `WebSocketValidationError` are subclasses of `WebSocketError`, which is an `APIException`. See [WebSockets](api-websocket.md#errors).

## Common Scenarios

### Server Error (500)

If the API returns a 500 error and it's not defined in the schema:

```python
try:
    result = client.create_user(data=user_data)
except http.APIException as e:
    if e.response.status_code >= 500:
        # Server error - retry logic
        logger.error(f"Server error: {e.response.status_code}")
```

### Unexpected Client Error

If the API returns an error code you didn't expect:

```python
try:
    result = client.delete_user(user_id=123)
except http.APIException as e:
    if e.response.status_code == 403:
        # Not defined in schema, but API returned it
        logger.warning("Permission denied")
    elif e.response.status_code == 404:
        logger.info("User not found")
```

## Best Practices

1. **Always catch APIException** when calling API functions that might return unexpected responses
2. **Log the full response** for debugging - it contains valuable information
3. **Check the OpenAPI schema** if you consistently get `APIException` for a specific endpoint - the schema might be incomplete
4. **Use pattern matching** for clean error handling:

```python
try:
    result = client.get_user(user_id=999)
except http.APIException as e:
    match e.response.status_code:
        case 404:
            print("User not found")
        case 500:
            print("Server error")
        case _:
            print(f"Unexpected error: {e.response.status_code}")
```

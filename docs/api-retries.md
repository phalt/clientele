# Retries

Put `@retries.retry` above the client decorator to send a request again when it fails.

<div data-run-examples hidden></div>

## Example

```python
import time

from clientele import api, retries

client = api.APIClient(base_url="https://api.clientele.dev")

@retries.retry(attempts=5)
@client.get("/flaky")
def get_flaky(result: dict, ready_at: float) -> dict:
    return result

print(get_flaky(ready_at=time.time() + 0.5))
#> {'ok': True}
```

`/flaky` returns a 503 until the time in `ready_at`. The first request fails, and a later one works.

## Choose the status codes to retry

```python
from clientele import api, retries

client = api.APIClient(base_url="https://api.clientele.dev")

@retries.retry(attempts=3, on_status=[429, 503])
@client.get("/status/{status_code}")
def get_status(result: dict, status_code: int) -> dict:
    return result

try:
    get_status(status_code=503)
except api.APIException as e:
    print(e.response.status_code, "after 3 attempts")
#> 503 after 3 attempts
```

## How it works

- By default, a response with a status of 500 or higher is retried.
- With `on_status`, only those statuses are retried.
- `attempts` includes the first request.
- The wait between attempts gets longer each time, with [backoff and jitter](https://stamina.hynek.me/en/stable/motivation.html) from [stamina](https://stamina.hynek.me/en/stable/).
- A failure to connect, or a timeout, is not retried. Use `stamina.retry` for more control.

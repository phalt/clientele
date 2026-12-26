# Retries

Put `@retries.retry` above the client decorator to send a request again when it fails.

## Example

```python
from clientele import api, retries

client = api.APIClient(base_url="https://httpbin.org")

@retries.retry(attempts=3)
@client.get("/status/{status_code}")
def get_status(result: dict, status_code: int) -> dict:
    return result
```

## Choose the status codes to retry

```python
from clientele import api, retries

client = api.APIClient(base_url="https://httpbin.org")

@retries.retry(attempts=3, on_status=[429, 503])
@client.get("/status/{status_code}")
def get_status(result: dict, status_code: int) -> dict:
    return result
```

## How it works

- By default, a response with a status of 500 or higher is retried.
- With `on_status`, only those statuses are retried.
- `attempts` includes the first request.
- The wait between attempts gets longer each time, with [backoff and jitter](https://stamina.hynek.me/en/stable/motivation.html) from [stamina](https://stamina.hynek.me/en/stable/).
- A failure to connect, or a timeout, is not retried. Use `stamina.retry` for more control.

# Cache and retry

`@cache.memoize` returns a stored result instead of a second request. `@retries.retry` sends the request again after a server error.

## Sub-features

- `cache-hit` sends one request for two equal calls.
- `cache-miss` sends a request when an argument is different.
- `retry-success` returns the result of the first attempt that works.
- `retry-limit` raises `HTTPStatusError` after the last attempt.
- `decorator-types` keeps the types of the function below the decorator.

## How to get to it (user POV)

- `@cache.memoize(ttl=...)` above `@client.get(...)`
- `@retries.retry(attempts=...)` above any `@client` decorator

## Driving it with sandbox.py

Preconditions: the baseline.

- **Call.** `sandbox exec $RUN cache-and-retry -- python cache_and_retries.py`. It prints a `key`, `cached: True`, `another user: Bob`, `retried:` with `'call': 3`, and `gave up: HTTP 503`.
- **Count the requests.** `grep KEY $RUN/evidence/requests.jsonl | cut -d, -f1-2 | sort | uniq -c`, with the `key` from the output. The counts are 1 for `/users/1`, 1 for `/users/2`, 3 for `/flaky/KEY-ok` and 3 for `/flaky/KEY-bad`.

- **Types.** Ask both checkers for the type of the decorated functions:

  ```sh
  (cat $RUN/project/cache_and_retries.py; echo 'reveal_type(get_user)'; echo 'reveal_type(flaky)') > $RUN/project/reveal.py
  sandbox exec $RUN decorator-types -- mypy reveal.py
  sandbox exec $RUN decorator-types -- ty check --output-format concise reveal.py
  ```

  Both show the parameters and `dict[str, object]` for `get_user` and for `flaky`. Neither reveals `Any` or `Unknown`.

## Gotchas

- `cached: True` alone proves nothing, because two requests also return equal results. The count is the proof.
- The cache is in the memory of the process. A second run of the script starts empty.
- `stamina.retry_scheduled` in stderr is normal.
- Known failure: `decorator-types` for `flaky`. `retries.retry` has no return type, so it reveals `Any` (mypy) and `Unknown` (ty), and a wrong call is not found.
- ty warns that `reveal_type` isn't imported, and exits with 1. Read the revealed types, not the exit code.

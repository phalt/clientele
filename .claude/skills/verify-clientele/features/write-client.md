# Write a client

The user decorates a function with a method and a path. Its signature gives the parameters, the body and the type of the result, and clientele does the HTTP. Type checkers see the function as the caller does, without `result`.

## Sub-features

- `write-sync` and `write-async` return validated data from plain and `async` functions.
- `write-body` sends a pydantic model.
- `write-error` raises `HTTPStatusError` with the method and URL.
- `types-correct` accepts correct calls, with mypy and ty.
- `types-mistakes` finds the caller's mistakes, with mypy and ty.
- `types-readme` accepts the first example in `README.md`.

## How to get to it (user POV)

- `client = api.APIClient(base_url=...)`, then `@client.get`, `post`, `put`, `patch` or `delete`
- mypy with `plugins = clientele.mypy`, or ty, which needs no plugin

## Driving it with sandbox.py

Preconditions: the baseline.

- **Call the server.** `sandbox exec $RUN write -- python decorated_client.py`. It prints `sync: Alice`, the created `User`, `read back: True`, and `error: HTTP 404 (GET http://.../missing)`.
- **Check the wire.** `tail -4 $RUN/evidence/requests.jsonl`. It has `GET /users/1`, a `POST /users` with Carol's name and email, `GET /users` and `GET /missing`.
- **Correct calls.** `sandbox exec $RUN types-correct -- mypy decorated_client.py streaming.py`, then the same files with `ty check --output-format concise`. Neither finds an error.
- **Mistakes.** `sandbox exec $RUN types-mistakes -- mypy typed_usage.py`, then `sandbox exec $RUN types-mistakes -- ty check --output-format concise typed_usage.py`. Each finds exactly 3 errors, on the lines with `EXPECT`, and exits with 1. No error is on a line with `assert_type`.
- **README example.** Copy the example, call it, and check it:

  ```sh
  awk '/^```python/ {on=1; next} /^```/ && on {exit} on' README.md > $RUN/project/readme_example.py
  echo 'print(get_pokemon_name(id=1))' >> $RUN/project/readme_example.py
  sandbox exec $RUN types-readme -- mypy readme_example.py
  sandbox exec $RUN types-readme -- ty check --output-format concise readme_example.py
  ```

  Neither finds an error.

## Gotchas

- `result` and `response` must be the first parameters. In another position the call works, but the type checkers see the wrong signature. `docs/injected-parameters.md` gives the reason.
- Known failure: `types-readme`. The README puts `result` last, so mypy and ty refuse the call.
- `typed_usage.py` has mistakes on purpose. A run with fewer than 3 errors is the failure.
- `mypy.ini` in the project turns on strict mode and the plugin. A result without the plugin proves less.

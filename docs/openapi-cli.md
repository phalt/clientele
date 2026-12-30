
# 🏗️ Client creator

`clientele start-api` generates an API client from an OpenAPI schema, or an empty project to fill in yourself. It needs the `cli` extra: `uv add "clientele[cli]"`.

The schema must be OpenAPI 3.0 or later. For Swagger 2.0, convert the schema to OpenAPI 3 first, or `start-api` stops with exit code 1.

## Basic project template

Without a schema, `start-api` creates an empty project:

```sh
uv run clientele start-api -o path/to/my_client
```

![clientele start-api creating a basic API client project](clientele_start_api_basic.svg)

The new directory has these files:

```sh
my_client/
    config.py   # Client configuration
    client.py   # API client functions
    schemas.py  # API models
    MANIFEST.md # Information about the project
```

The files have only the configuration and some imports.

## OpenAPI project template

With a schema, the project also has:

- a typed, decorated function for each operation
- a Pydantic model for each schema

```sh
clientele start-api -u https://api.clientele.dev/openapi.json -o my_client/
```

![clientele start-api generating a typed API client from an OpenAPI schema](clientele_start_api.svg)

### From a URL

Use the `-u` or `--url` argument.

`-o` or `--output` is the target directory for the generated client.

```sh
clientele start-api -u https://api.clientele.dev/openapi.json -o my_client/
```

You can now call the bookshop at `api.clientele.dev`:

```python {.no-run}
from my_client import client

print(client.get_book(book_id=1))
```

### From a file

Use the `-f` or `--file` argument.

```sh
clientele start-api -f path/to/file.json -o my_client/
```

### Async

Add `--asyncio` to generate `async def` functions.

```sh
clientele start-api -f path/to/file.json -o my_client/ --asyncio
```

### Streams

If the document gives the type of the items in a stream, the client has a function that returns a typed [stream](api-stream.md). OpenAPI 3.2 has the keyword `itemSchema` for this. FastAPI writes it for each endpoint that yields its items, from version 0.134 for JSON Lines and from 0.135 for server-sent events.

For example, this FastAPI endpoint:

```python {.no-run}
@app.get("/items", response_class=EventSourceResponse)
async def items() -> AsyncIterable[Item]:
    yield Item(name="Dune")
```

gives this function:

```python {.no-run}
@client.get("/items", streaming_response=clientele_api.SSE())
def items(result: clientele_api.Stream[schemas.Item]) -> clientele_api.Stream[schemas.Item]:
    return result
```

Read it as any other stream:

```python {.no-run}
with client.items() as stream:
    for item in stream:
        print(item.name)
```

With `--asyncio` it returns an `AsyncStream`.

The media type can be `text/event-stream`, `application/jsonl`, `application/x-ndjson`, `application/ndjson` or `application/x-jsonlines`. `start-api` prints a warning for a stream that it can't read, such as `application/json-seq`.

The document sets the type of the items:

| In the document | Items |
|---|---|
| Lines, or events with JSON in `data` | The model of the JSON. A value that is not an object, such as a string or an enum, is in `.root`. |
| Events with a name in `event` | A subclass of `SSEEvent` for each name, with the JSON in `.data` |
| Events with text in `data` | `ServerSentEvent` |

**JSON and a stream.** If an operation can answer with JSON or with a stream, you get two functions, such as `chat` and `chat_stream`. They take the same arguments. If the API needs `stream: true` in the body, set it yourself when you call `chat_stream`.

**Errors.** An error status raises `HTTPStatusError` when you call a stream function. The function does not return the error model of the document. An item that does not match the document raises an exception too, also if it is an event with a new name.

**Timeout.** `timeout` in `config.py` is 5 seconds, and limits the wait for each item. FastAPI sends a comment every 15 seconds when a stream is quiet, so set a higher value for such a stream.

**The last event.** Some APIs end a stream with an event such as `[DONE]`. OpenAPI has no keyword for this. Add the extension `x-speakeasy-sse-sentinel: "[DONE]"` next to `itemSchema`, and the stream ends there.

**The `Accept` header.** A function for server-sent events asks for `text/event-stream`. A function for lines does not ask for a type. If the server needs it, use `headers={"Accept": "application/jsonl"}` in the call.

For other options, such as `max_reconnects`, write the function in your own module with the generated `client` and `schemas`. `--regen` overwrites `client.py`.

### Limits

Add `--limits` to check the limits in the document, such as `maxLength`. It is off by default.

```sh
clientele start-api -f path/to/file.json -o my_client/ --limits
```

The types in the client then have these limits:

| In the document | In the client |
| --- | --- |
| `minLength`, `maxLength`, `pattern` | `min_length`, `max_length`, `pattern` |
| `minimum`, `maximum` | `ge`, `le` |
| `exclusiveMinimum`, `exclusiveMaximum` | `gt`, `lt` |
| `multipleOf` | `multiple_of` |
| `minItems`, `maxItems` | `min_length`, `max_length` |

```python {.no-run}
class Book(pydantic.BaseModel):
    title: typing.Annotated[str, pydantic.Field(max_length=200)]
```

So a model raises a `pydantic.ValidationError` for a value outside the limits, before a request is sent.

- Responses are checked too. If the API doesn't keep to its own document, its responses raise a `ValidationError`.
- The limits of path and query parameters are only in the signature of the function. Clientele doesn't check them.
- Pydantic can't check every limit, e.g. a `pattern` with a lookahead. `start-api` prints a warning for these, and the client doesn't have them.

The option is recorded in `MANIFEST.md`, so the regen command there keeps it.

### Environment variable prefix

The generated `Config` in `config.py` reads its settings from environment variables and `.env`, prefixed with the output directory's name in upper case. For `-o billing_client/` that's `BILLING_CLIENT_BASE_URL`, `BILLING_CLIENT_TIMEOUT`, `BILLING_CLIENT_HEADERS` and so on, so two clients in one app don't share settings, and generic names like `TIMEOUT` don't collide with your app's own.

Use `--env-prefix` to pick a different prefix, or pass `""` to read the unprefixed names (`BASE_URL`, `TIMEOUT`, ...):

```sh
clientele start-api -f path/to/file.json -o billing_client/ --env-prefix BILLING_
```

The prefix is only used when `config.py` is created. `config.py` is never overwritten, so `--regen` keeps the prefix (or no prefix) your existing `config.py` has. To change it, edit `model_config = SettingsConfigDict(env_prefix=...)` in `config.py`.

### Model base class

Generated models subclass `pydantic.BaseModel`. To give them a shared base, for an app-wide `model_config` such as `extra="forbid"`, `frozen=True` or an `alias_generator`, pass a dotted path to your own `pydantic.BaseModel` subclass with `--base-class`:

```python
# my_app/models.py
import pydantic


class Base(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)
```

```sh
clientele start-api -f path/to/file.json -o my_client/ --base-class my_app.models.Base
```

`schemas.py` then imports it as `from my_app.models import Base as _ClienteleBase` and every generated model, including request, response and header models, subclasses it. Enums and list models (`ListResponse`) are unchanged. A model's own `model_config` (e.g. `populate_by_name=True, serialize_by_alias=True` on models with aliased fields) is merged over the base's.

The path is checked for its format but not imported when generating, so the class only has to be importable where the client runs. The option is recorded in `MANIFEST.md`, so the regen command there keeps it. Response models are validated with the base's config too, so `extra="forbid"` makes a response with a field the spec doesn't list fail validation.

### Regenerating

When your API changes, run the same command again with `-r` or `--regen` to update the client in place. Without it, clientele won't overwrite an existing client and will warn you instead. The exact command is also written into your client's `MANIFEST.md`.

```sh
clientele start-api -f path/to/file.json -o my_client/ --regen
```

Then review the git diff before you ship it. Here a new `/widgets/{widget_id}` endpoint was added to the schema:

![clientele regenerating a client and git diff showing the new function and model](clientele_regen.svg)

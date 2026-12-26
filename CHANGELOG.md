# Change log

## 4.0.0

**Upgrade, and generate your clients again.** In versions 0.2.0 to 3.0.0, an OpenAPI document could put Python code in a generated client, and the code ran when the client was imported. An upgrade doesn't change the clients that you have:

1. Run `clientele start-api` again with `--regen`. The command is in the `MANIFEST.md` of the client.
2. Check `config.py` yourself. `--regen` never overwrites it. `base_url` must be only a URL in quotes.

This is a major release: entries marked **Breaking** or **Behaviour change** need attention when upgrading.

- **Security:** the minimum `httpx2` version is now 2.12.0. Earlier versions have [a known problem](https://github.com/advisories/GHSA-8xx6-hgc6-gc2m): a small compressed response can expand to use a lot of memory.
- **Breaking:** Python 3.10 is no longer supported. Clientele needs Python 3.11 or later.
- **Breaking, custom HTTP backends:** `handle_sync_stream` and `handle_async_stream` are replaced by the abstract `open_sync_stream` and `open_async_stream`. Each returns a context manager yielding a `StreamResponse` / `AsyncStreamResponse` (status, headers, request method and URL, and the raw body as byte chunks). Backends no longer raise on error statuses or split lines; clientele does both. Built-in backends are updated; custom backends must [implement the new methods](https://docs.clientele.dev/api-http-backends/#migrate-a-custom-backend-to-400). The methods take an optional `read_timeout`, and header lookup on the stream response ignores case.
- **Server-sent events:** `streaming_response=SSE()` reads a `text/event-stream` response as typed events, with every HTTP backend. See [Streaming](https://docs.clientele.dev/api-stream/).
- **Reconnection:** `streaming_response=SSE(max_reconnects=5)` connects again if the connection ends or fails, and continues after the last event. It is off by default, and for GET only.
- **JSON or server-sent events:** `streaming_response=SSE(allow_json=True)` also accepts an `application/json` response, and gives it as one item. MCP servers answer with either.
- **WebSockets:** `@client.websocket(path)` opens a WebSocket with a type for each direction: `AsyncWebSocket[Received, Sent]`, or `WebSocket[Received, Sent]` in a function without `async`. It works with the default HTTP backend, which needs `pip install "clientele[ws]"`, and in async functions with the aiohttp backend. With other backends, the call raises `NotImplementedError`. See [WebSockets](https://docs.clientele.dev/api-websocket/). For custom HTTP backends, the new methods `open_sync_websocket` and `open_async_websocket` are optional.
- **Breaking, streaming:** if the connection fails while a stream is read, the loop raises `StreamConnectionError`, or its subclass `StreamTimeout`, with every HTTP backend. It raised the exception of the HTTP library, which is now the `__cause__`.
- **Breaking, streaming:** a stream of a union (e.g. `Iterator[Cat | Dog]`) gives models. It gave dicts, without validation. A line that matches no member raises `pydantic.ValidationError`. On Python 3.11, use `typing_extensions.TypedDict` for a TypedDict in a union.
- **Breaking, streaming:** a line longer than 10 MiB raises `LineTooLarge`, so that a server can't use all the memory. Use `streaming_response=Lines(max_line_size=...)` to change the limit.
- **Breaking, streaming:** if a `response_parser` returns `None`, the line is skipped. It gave `None`.
- **Breaking, streaming:** a 3xx response raises `HTTPStatusError`. Its body was read as the stream.
- **Breaking, streaming:** `@cache.memoize` raises a `TypeError` for a streamed function. It returned a stream that was already read.
- **Streaming:** streamed functions return a `Stream` or `AsyncStream`: an iterator that you can use as a context manager, with the status and headers in `.response`. They returned generators, so `send()` and `throw()` are gone. A stream that is not read to the end or closed gives a `ResourceWarning`.
- **Streaming:** the body of an error response is read up to 1 MiB or for about 5 seconds.
- **Streaming:** a streamed request is sent when the decorated function is called, so `HTTPStatusError` is raised by `fn()` / `await fn()` rather than on first iteration. So are the backend's errors for failing to connect (refused, DNS) and timeouts waiting for the response headers; errors while reading the body are still raised during iteration.
- **Streaming:** lines are decoded as UTF-8, whatever charset the response declares, and split only on `\n` (with an optional `\r`). A raw U+2028 or U+2029 inside a JSON string no longer splits a JSONL record in two.
- **Streaming, requests backend:** lines are always `str` (they were `bytes` for responses without a declared charset), and data is delivered as it arrives rather than in 512-byte blocks.
- **Streaming, known limitation:** gzip- or deflate-compressed streams can arrive late with the niquests backend, and with the requests backend if `niquests` is installed (it replaces `urllib3` with `urllib3-future`). Send `Accept-Encoding: identity` if the server compresses them.
- **Streaming, aiohttp backend:** the timeout limits connecting and the wait for each read instead of the whole stream, so long-lived streams no longer die after the timeout. A stream that goes quiet for longer than the timeout raises `StreamTimeout`.
- **Testing:** `FakeHTTPBackend.queue_stream(path, chunks, *, status_code, headers)` queues a streaming response. Streaming a response queued with `queue_response` is deprecated. `queue_error` now also works for streams.
- **Testing:** `ResponseFactory.sse(*events)` makes the chunks of a server-sent events response for `queue_stream`.
- **Testing:** `FakeHTTPBackend.queue_websocket(path, messages)` queues a WebSocket, and returns what the client sent.
- `typing_extensions.TypedDict` classes are now treated as TypedDicts, so they work in `response_map` and get the same "Expected dict" `TypeError` as `typing.TypedDict`. On Python 3.11, use them for TypedDicts nested in other types, such as `list[UserDict]`. `typing-extensions` is now a declared dependency; it was already installed with pydantic.
- Generated clients get the same field names whichever Python runs `clientele generate`: a property named `type` is now `type_` on 3.11 too, as it already was on 3.12 and later.

**Security**

- Fix code injection from an OpenAPI document. A schema `type` that is not a JSON schema type, or a quote in a server URL, a path, a parameter name or a property name, was written to the client as Python code, and ran when the client was imported. An unknown `type` is now `typing.Any`, and the other values are escaped. Generate your clients again to remove such code, and check `config.py`, as described above.
- **Behaviour change:** a path parameter of `.` or `..` raises a `ValueError`. HTTP libraries remove these from a URL, so an ID of `..` in `DELETE /users/{id}/keys` called `DELETE /keys`.
- **Breaking:** a client no longer stores the cookies of a response and sends them with later requests. If one client made requests for many users, the session cookie of one user was sent with the request of another. If your client logs in with cookies, set `persist_cookies=True` in the config, or in the HTTP backend if you make it yourself, and use one client for each user. Cookies that you set yourself are still sent.
- An empty `verify` (e.g. an empty `VERIFY=` environment variable) no longer turns off TLS certificate verification with the `requests`, `niquests` and `aiohttp` backends. Only `False` does.
- **Behaviour change:** the `niquests` and `aiohttp` backends use a CA bundle path in `verify`. They ignored it, and trusted the default certificates.
- A header of one request replaces the header of the client with the same name in any case. With the default backend, `headers={"authorization": ...}` was sent next to the `Authorization` of the client.
- `@cache.memoize` no longer returns the response of one user to another when the credentials are in the HTTP backend, e.g. the `headers`, `auth` or `cookies` in the `client_options` of `HttpxHTTPBackend`.
- `@cache.memoize` no longer uses one cache entry for two different calls when a text argument has `:` or `=` in it, or is `null`, or when a function has a parameter of its own called `headers`. Entries in a persistent cache with `:`, `=` or `%` in a text argument are not used after the upgrade.
- The debug log and the message of `HTTPStatusError` and `APIException` no longer have the values of headers, query parameters and JSON fields with the name of a secret, e.g. `Authorization`, `X-API-Key` or `password`. The log has the size of a form or a file, not its content.
- `MANIFEST.md` no longer has the user, password or keys of the `--url` that the client was generated from. If yours has them, change them: the file is usually committed.
- The title and version of an OpenAPI document can no longer add lines to `MANIFEST.md`, or send control characters to the terminal.
- A response with a charset that is not for text (e.g. `idna`) no longer raises a `UnicodeError` or `LookupError` in place of `HTTPStatusError`, for streams and the `aiohttp` backend.

**Caching**

- **Behaviour change:** `@cache.memoize` no longer returns one API's response to a client of another API. The default key now has the base URL, so existing entries in a persistent cache are not used after the upgrade.
- **Behaviour change:** `@cache.memoize` no longer returns one user's response to another. The default key now has a digest of the headers, if there are any. A header that changes on every request (e.g. a request ID) stops the cache from working: use `key=` for these.
- `@cache.memoize` no longer ignores positional arguments when a call has an extra query argument.
- `@cache.memoize` works above `@retries.retry`.
- `@cache.memoize` accepts lists and dicts of dates, and models that contain them.
- **Behaviour change:** two functions that call the same path no longer share a cache entry. They can return different types. The default key now has the name of the function.

**Generated clients**

- Fix clients that couldn't be imported because of an output path without a trailing slash (`a/b`), or with `./` or `-` in it.
- Read unquoted response codes (`200:`) in YAML.
- Read an unquoted API version (`version: 1.0`) in YAML.
- Read OpenAPI documents as UTF-8 on every platform.
- Read OpenAPI 3.1 types in shared parameters, shared responses and the parameters of a path.
- Use all the types of `type: [string, integer]`, not only the first.
- Use the JSON schema of a response that has several media types, not the last one.
- Fix clients that couldn't be imported because of a `default`, `2XX`, `4XX` or `5XX` response next to other responses. `2XX` (or `default`, without a 2xx code) is the success response; the others raise an exception that has the response.
- Fix clients that couldn't be imported because of quotes or backslashes in enum values, property names and paths.
- Fix clients that couldn't be imported because of quotes or backslashes in descriptions.
- Fix integer enums, which were generated as strings.
- Fix enums that allow `null`, which had a member with the text `None`.
- Fix clients that couldn't be imported because of an enum value such as `-a-`.
- Fix clients that couldn't be imported because of a property that pydantic doesn't accept as a field name, e.g. `2fa` or `model_config`.
- Fix properties that replaced each other, e.g. `fooBar` and `foo_bar`. The second is now `foo_bar_2`.
- Fix clients that couldn't be imported because of a property with a character that Python names can't have, e.g. `m²`, or a digit after a dash.
- Fix clients that couldn't be imported because of a property named after a module or type that the class uses, e.g. `uuid`.
- Fix clients that couldn't be used because of a query parameter with the format `decimal`.
- Fix query parameters that replaced each other, e.g. `created` and `created<`, or a path and a query parameter with one name. The second is now `created_2`.
- Fix parameters named like one of clientele's own arguments, e.g. `result`, `data` or `query`. They now end with an underscore.
- Fix operations that replaced each other, e.g. `GET` and `POST` of one path without an `operationId`. The second is now `users_post`.
- Fix clients that couldn't be imported because of an operation name that isn't valid in Python, or that hides a name the module needs, e.g. `import`, `jobs:list` or `client`.
- Fix clients that couldn't be imported because of a component name that isn't valid in Python, or that hides a name the module needs, e.g. `3dModel`, `None` or `ListResponse`.
- Fix `allOf` losing properties from nested `allOf`, from parts without a `type`, and next to `allOf`.
- Fix clients that couldn't be imported because of a discriminator that isn't snake_case, or is a reserved word (e.g. `petType`, `type`).
- Fix clients that couldn't be imported because of a discriminator that is a plain `string`, or isn't in `required`.
- Fix clients that couldn't be imported because of an enum in a `response_map`.
- Fix responses that are a string, a number or a map, which were generated as empty models.
- Fix request bodies that are an array, a map, a union, a string or a number, which were generated as empty models.
- Fix components that are a string, a number, a map or have no type, which were generated as empty models.
- Fix `requestBody` references being ignored.
- Fix shared responses and request bodies that refer to another one.
- Send form, file and raw request bodies as the document says, not as JSON. A `format: binary` property is now `bytes`, and a body that is neither JSON nor a form (e.g. `image/png`) is `str | bytes`.
- Send a `type: number, format: decimal` property as a JSON number, not as a string. Its type is now `clientele.schemas.DecimalNumber`: a `decimal.Decimal` that is a number in JSON. JSON numbers are sent with the precision of a `float`.
- **Behaviour change:** `start-api` refuses a Swagger 2.0 document. It wrote a client without models, whose functions returned `None`. For this, and for any other version before 3.0, the exit code is now 1.

**Requests and responses**

- `client.request()` and `client.arequest()` serialise query values as decorated functions do.
- An enum member in a query or a path is sent as its value.
- Every HTTP backend sends the same query for a `bool` (`true`) and a `Decimal`.
- A `bool` in a path is sent as `true` or `false`, not `True` or `False`.
- Every HTTP backend joins the base URL and the path with one slash.
- The default backend keeps a query that is in the path when the call has more query arguments.
- Request bodies can be, or contain, lists of models, dates and UUIDs.
- Text responses that look like JSON are no longer parsed with the `requests`, `niquests` and `aiohttp` backends.
- The `aiohttp` backend reads the charset of a response.
- `HTTPStatusError` and `APIException` have a message, e.g. `HTTP 404 (GET https://api.example.com/users/1)`.
- `FakeHTTPBackend` uses the most specific path that has a response in its queue.
- The default backend no longer adds a slash to the GraphQL URL.
- GraphQL functions accept positional arguments.
- GraphQL functions accept `headers=`, as other functions do.
- GraphQL variables can be, or contain, models, dates and UUIDs.
- `response_map` accepts a union of models.
- On Python 3.10, an optional query parameter with `Query(alias=...)` is sent with its alias.
- Requests can send form, file and raw bodies: set `content_type`, e.g. `@client.post("/login", content_type="application/x-www-form-urlencoded")`. Custom HTTP backends get these bodies as `data` (bytes), not `json`.
- `@retries.retry` keeps the types of the function, so type checkers find wrong calls to it.

**Documentation**

- The examples put `result` first, so type checkers accept calls to the decorated functions.
- The reconfiguration example calls `configure(config=...)`. Without the name, it raised a `TypeError`.
- The httpx2 and fake backend examples work. They used a missing `base_url`, a module that does not exist and old arguments.

## 3.0.0

A major release: entries marked **Breaking**, **Behaviour change** or **Typing change** need attention when upgrading. Regenerate your clients and review the diff; an existing `config.py` is never overwritten.

- **Breaking:** custom HTTP backends' `handle_sync_stream` / `handle_async_stream` no longer take `inner_type` or `response_parser` and now yield lines as `str`.
- **Behaviour change:** request bodies include defaulted fields again; omitting unset fields is opt-in with `BaseConfig(request_body_exclude_unset=True)` ([#276](https://github.com/phalt/clientele/issues/276), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/276.md)).
- **Behaviour change:** newly generated `Config` classes read prefixed environment variables (e.g. `BILLING_CLIENT_BASE_URL`); set the prefix with `start-api --env-prefix` ([#281](https://github.com/phalt/clientele/issues/281), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/281.md)).
- **Typing change:** properties with no `required` list are generated as optional ([#268](https://github.com/phalt/clientele/issues/268), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/268.md)).
- **Typing change:** inline `enum`s are generated as `typing.Literal[...]`, fixing discriminated unions ([#278](https://github.com/phalt/clientele/issues/278), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/278.md)).
- **Typing change:** `uuid`, `date-time`, `date`, `time` and `duration` string formats map to `uuid.UUID` and `datetime` types ([#280](https://github.com/phalt/clientele/issues/280), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/280.md)).
- **Typing change:** 2xx no-content responses stay in `response_map` as `None`, and response `$ref`s are dereferenced ([#265](https://github.com/phalt/clientele/issues/265), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/265.md)).
- New `start-api --base-class` option to set the base class of generated models ([#282](https://github.com/phalt/clientele/issues/282), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/282.md)).
- `APIException` and `HTTPStatusError` now live in `clientele.http`, and `CacheBackend` in `clientele.api.config`; the old import paths still work.
- Fix generated clients left unformatted when `ruff` isn't on `PATH` ([#279](https://github.com/phalt/clientele/issues/279), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/279.md)).
- Fix request bodies with more than one content type (e.g. JSON and form data) generating the wrong input classes. Only the last content type's class was written, sometimes more than once, and if that content type used a `$ref`, the class written was an empty copy that replaced the real model ([#273](https://github.com/phalt/clientele/pull/273)).
- Fix duplicate enum members when values differ only by punctuation ([#277](https://github.com/phalt/clientele/issues/277), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/277.md)).
- Fix `schemas.py` failing to import when a `oneOf`/`anyOf` alias or array model comes before a component it references ([#291](https://github.com/phalt/clientele/issues/291), [spec](https://github.com/phalt/clientele/blob/main/specs/issues/291.md)).

## 2.3.1

- Models with aliases are now serialized using their alias names instead of the field names, ensuring that the output matches the expected API format.
- Models are now serialized with `exclude_unset=True`, meaning fields that were not explicitly set will be omitted from the serialized output rather than being included as `null` or their default value.

## 2.3.0

- Add `clientele.api.Query(alias=...)` for annotating a query parameter with its wire-format name via `typing.Annotated`, so a Python-friendly (snake_case) parameter name can be used without breaking the actual HTTP request. Clients generated from an OpenAPI spec now apply this automatically whenever a query parameter's name isn't already valid snake_case (e.g. `orderBy` → `order_by`).
- Fix generated/decorated functions sending query parameters under their sanitized Python name instead of the original API name whenever that name required sanitization (e.g. a spec's `yourInput` query parameter was sent as `?your_input=...` instead of `?yourInput=...`).
- Major refactoring of the project structure including removing of redundant code paths (mostly left over from the old generator logic).
- Reorganisation of the tests and their files to mirror the codebase more.

## 2.2.2

- Fix `HttpxHTTPBackend.close()`/`aclose()` not resetting the client reference — a closed-but-non-None client was returned on subsequent requests, causing `RuntimeError: Cannot send a request, as the client has been closed`.

## 2.2.1

- Fix POST/PUT/PATCH endpoints without a request body generating a required `data: None` parameter — the `data` parameter is now omitted entirely when the endpoint has no request body.

## 2.2.0

- Support OpenAPI `default` and `const` in schema generation ([#247](https://github.com/phalt/clientele/pull/247)).
- Fix `$ref` parameter types and double-nullable handling in client generation ([#247](https://github.com/phalt/clientele/pull/247)).
- Fix array response schemas being emitted as plain type aliases (`list[...]`) which pydantic rejects in `response_map` — they are now emitted as `clientele.schemas.ListResponse` subclasses, which support `len()`, indexing, and iteration directly ([#248](https://github.com/phalt/clientele/issues/248)).
- Fix generated `config.py` documenting `API_BASE_URL` as the environment variable name when pydantic-settings reads `BASE_URL` — the example now uses the correct name ([#248](https://github.com/phalt/clientele/issues/248)).
- Initial CI support for Python 3.15

## 2.1.0

- Introduce `RequestsHTTPBackend` for making HTTP requests using the `requests` library.
  - This backend implements synchronous HTTP requests only.
  - The library `requests` is not installed by default. See the documentation for installation instructions.
- Introduce `AIOHTTPBackend` for making HTTP requests using the `aiohttp` library.
  - This backend implements asynchronous HTTP requests only.
  - The library `aiohttp` is not installed by default. See the documentation for installation instructions.
- Introduce `NiquestsHTTPBackend` for making HTTP requests using the `niquests` library.
  - This backend implements both synchronous and asynchronous HTTP requests.
  - The library `niquests` is not installed by default. See the documentation for installation instructions.

## 2.0.0

This release includes many breaking changes, improved type support, and dependency changes.

- Installation has been split between `clientele` and `clientele[cli]`.
  - Core: `clientele` provides the core API framework without any CLI dependencies.
  - CLI: `clientele[cli]` provides additional dependencies for the CLI and OpenAPI client generation.
- Drastically improved typing support for injected parameters.
  - Previously we relied on a mypy plugin to handle the typing of injected parameters.
  - New type linting tools like `ty` do not offer a plugin, so we had to find a different approach.
  - We now use a custom type checker to provide accurate type information for injected parameters.
  - The new typing support is good enough that newer versions of `mypy`, `pyright` and `ty` should work with it out of the box.
- Client generator has been updated to use the new type checker conventions (inject parameters must go first in function signatures).
- Dev dependencies have been updated to latest versions.
- Migrate httpx to httpx2.
  - Given the feature freeze on httpx, we have opted to move to httpx2.
  - Clientele supports HttpBackends with httpx2 as a default.
  - In the future, we may add bundled support for other backends.
  - You can still use your own httpx backend by implementing the `HttpBackend` interface.
- Configuration options for httpx have been removed from `BaseConfig`.
  - This is the final step in moving to the HttpBackends interface.
- Cleaned up tests for the old style APIClients (before the Clientele framework was introduced).
- Handle generic alias reponse types better (#240).
- Refactor the old Standard APIClient generator to be a generic base class.

## 1.11.1

- Added test coverage for `DataType.ARRAY` handling in `get_type` function, covering both arrays with specified item types and arrays without items (defaulting to `typing.Any`).

## 1.11.0

### GraphQLClient support

- A method for building GraphQL integrations has been introduced.
- It follows the "Clientele" pattern of the standard `APIClient`.

**Query example**:

```python
@client.query('''
    query($owner: String!, $name: String!) {
        repository(owner: $owner, name: $name) {
            name
            stargazerCount
        }
    }
''')
def get_repo(owner: str, name: str, result: RepositoryData) -> Repository:
    return result.repository
```

**Mutation example**:

```python
@client.mutation('''
    mutation($title: String!) {
        createIssue(input: {title: $title}) {
            issue { id title }
        }
    }
''')
def create_issue(title: str, result: IssueData) -> Issue:
    return result.createIssue.issue
```

## 1.10.0

- Dropped `scaffold-api` command
- Dropped `generate-basic` command
- Drop `httpx_client` from `APIClient`
- Drop `httpx_async_client` from `APIClient`

## 1.9.2

This release includes testing tools to make API integration testing easier.

### ResponseFactory

- Added `ResponseFactory` to `clientele.testing` for quick response fixtures.
- Create common HTTP responses easily: `ok()`, `created()`, `not_found()`, `bad_request()`, `internal_server_error()`, and more.

### NetworkErrorFactory

- Added `NetworkErrorFactory` factory to `clientele.testing` for simulating network-level failures.
- Simulate common network errors like `timeout()`, `connection_refused()`, `connection_reset()`, and `dns_failure()`.
- `FakeHTTPBackend` now supports `queue_error()` to queue errors for specific paths.

## 1.9.1

- Fix streaming responses to truly yield instead of consuming the full response.
- Introduces new http_backend methods for handling streaming however the backend chooses.

## 1.9.0

### Retry support

- Built-in `retries.retry` decorator for handling retry logic.
- This is built on top of `stamina` - a popular and reliable retry package.
- The retry logic is customised to suit Clientele's exception handling.

```python
from clientele import api, retries

client = api.APIClient(api.BaseConfig(base_url="https://httpbin.org/"))

@retries.retry(attempts=3)
@client.get("/status/{status_code}")
def get_status(status_code: int, result: dict) -> dict:
    return result
```

### Improved testing

- We have drastically improved the testing support for Clientele.
- The `FakeHTTPBackend` is now designed for testing.
- The `queue_response` method now takes a `http.Response` object as well as the path.
- The new `configure_client_for_testing` function accepts an existing client and then returns it with a new testing backend.

```python
from clientele.testing import configure_client_for_testing
from clientele import http
from my_api_client import client, my_function

def my_test():
    # Swap normal backend for a Fake HTTP backend
    fake_backend: http.FakeHTTPBackend = configure_client_for_testing(my_api_client.client)

    # Configure HTTP responses
    fake_backend.queue_response(
        path="/users",
        response_obj=Response(
            status_code=201,
            content=b'{"id": 10, "name": "Bob"}',
            headers={"content-type": "application/json"},
        ),
    )

    # Call function as normal, but it now calls the fake backend
    response = my_function()

```

### Dropped `explore` command

- While it is a cool feature, it distracts from the purpose of Clientele, so it is being removed.

## 1.8.1

- Add `configure` method to `APIClient` - enabling reconfiguration of clients. Thank you [Christian Assing](https://github.com/chassing) for the contribution.

## 1.8.0

### Request Logging

- Added optional request/response logging to `APIClient` via the `logger` parameter in `BaseConfig`. Logs include method, URL, status code, and elapsed time in seconds.
- Uses a `Logger` Protocol with `@runtime_checkable` for flexibility.
- Thank you [Matías Giménez](https://github.com/justmatias) for the contribution.

### CLI commands update

- A new command `start-api` has been introduced.
- The new command will replace `scaffold-api` and `generate-basic` in 2.0.0
- Currently it behaves as an alias for both.
- If not url or file is provided, will call `generate-basic`, otherwise it calls `scaffold-api`.

Start a basic client with one command:

```sh
uvx clientele start-api -o /path/to/my_client
```

- Dropped the `generate` and `generate-class` commands from the CLI.

## 1.7.1

- Support for OpenAPI discriminated unions (`oneOf` + `discriminator`). Schemas with discriminators now generate proper Pydantic discriminated unions using `typing.Annotated[..., pydantic.Field(discriminator="...")]`.

## 1.7.0

### HTTP Backends

- Clientele now supports configurable HTTP backends.
- If you want to use `aiohttp`, `reqwests` or `niquests` you can write an `HTTPBackend` so Clientele can support it.
- Clientele ships with a default `HttpxHTTPBackend` that will be used if no other is configured.
- Introduces a new `clientele.http.Response` wrapper for generic handling of responses.
- The `response_parser` callbacks now take the generic `clientele.http.Response` instead of `httpx.Response`.
- Introduces a new `FakeHTTPBackend` that can be used for testing.

### Direct requests

- An optional approach for making requests with Clientele is now available.
- This approach does not enforce the decorator pattern.
- But still offers smart data hydration and response mapping.
- Support for both async and sync.

## 1.6.1

- `cache_backend` can now be set in the `BaseConfig`, and will be used if it is not None. This saves you having to annotate the cache backend repeatedly in decorators.

## 1.6.0

### Streaming responses

- Clientele now supports streaming responses via Server Sent Events.
- Streaming is controlled via the `streaming_response=True` parameter on all HTTP method decorators (`get`, `post`, `put`, `patch`, `delete`).
- Clientele will attempt to hydrate the response into the correct type supplied by the `result` parameter.
- `response_parser` callbacks are supported and will be applied to each streamed item.
- `response_map` is not currently supported for streaming endpoints.

```python
from typing import AsyncIterator
from pydantic import BaseModel
from clientele import api

client = api.APIClient(base_url="http://localhost:8000")

class Event(BaseModel):
    text: str

@client.get("/events", streaming_response=True)
async def stream_events(*, result: AsyncIterator[Event]) -> AsyncIterator[Event]:
    return result
```

Usage:

```python
async for event in await stream_events():
    print(event.text)
```

### Mypy support

- A mypy plugin has been added that correctly handles Clientele. You will no longer see issues for the `result` and `response` arguments. Big shout out to [Christian Assing](https://github.com/chassing) for this contribution.

### Other changes

- The `scaffold-api` command now outputs a standard `pyproject.toml` into the client directory. It will not be overwritten on subsequent regenerations.
- Big code refactor - reorganising the `request` preparation and type handling into separate files.

## 1.5.0

- Introduce `cache.memoize` decorator for sensible, http-specific caching of HTTP get requests.
- Add documentation covering common approaches to handling retry logic.

## 1.4.3

- A tiny fix with error handling and using `response_parser` with plain types.

## 1.4.2

- Fix `scaffold-api` generating post/put/patch/delete methods with a `,,` when dealing with optional args. Contributor: [@peterHoburg](https://github.com/peterHoburg).

## 1.4.1

- Correct `--regen` and `--asyncio` to be boolean flags in `scaffold-api` command. Contributor: [@peterHoburg](https://github.com/peterHoburg).
- Properly support `null` field for `anyOf` schemas in OpenAPI schema generation. They now produce `None` correctly.

## 1.4.0

- You can now pass `TypedDict` instances for the `data` parameter on `post`, `put`, `patch` and `delete` methods.
- Decorated functions now accept a `response_parser` callback that will handle the response parsing. Use this to customise the `result` value that is sent back to the function.

## 1.3.0

### Introducing **Clientele API** - a different way to think about Python API Clients

- Clientele API is a decorator-driven http client that can create elegant API integrations.
- Clientele API is considered a beta project for this release. It is an evolving idea that has been tested thoroughly and it works well in ideal conditions. Small changes to the API and usage may occur over time as we encounter unexpected scenarios.

### Generate scaffolding for OpenAPI projects with **clientele API**

- The `scaffold-api` command will produce scaffolding from an OpenAPI schema and uses the new clientele api.

### Explore APIs with **Clientele API** clients

- The `explore` command has been updated to support clients that use the clientele api pattern.

### Improved documentation

- New documentation added to cover **Clientele API**.
- Documentation sections have been reorganised to reflect the key features of Clientele.

### 2.0.0 deprecation notice

- When **clientele API** reaches maturity, support for the current "barebones" style of OpenAPI scaffolders will be deprecated.
- This will be marked as the `2.0.0` release.

## 1.2.0

- Print operation information in explorer by typing the name of the operation without parenthesis. Prints information such as the docstring, return type, and input arguments.

## 1.1.0

- Schema inspection in explore REPL has been improved. Typing a schema name without parentheses now displays the schema's docstring and fields instead of the verbose inherited Pydantic BaseModel documentation.
- Config objects now handle correctly in explore REPL. Supports old style config functions and the new style classes

## 1.0.1

- Correct package installation dependencies.

## 1.0.0

### 2025-12-27

Version 1.0.0 represents 12 months of work, planning, testing and using clientele with real APIs. It has major new features and some breaking changes. I recommend completely deleting your previous clients and rebuilding to ensure a smooth rollout.

For most of this year I've been constrained by a lack of time to build the features I have planned. With the assistance of supervised agents I have been able to build out most of what I needed, and then spent time correcting and improving the agent's code to be functionally correct.

The productivity boost has been immense and has helped me to realise the goals and ambitions I have for this project.

### Major new features

- 🆕 **Explorer CLI**: Use `clientele explore` to use a REPL and discover APIs interactively, even without writing any code.
- ⚙️ **Rebuilt configuration**: `config.py` has been re-engineered to use [pydantic settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/).
- 📜 **Rebuilt parser** - parsing OpenAPI schema into python objects is now handled entirely by [Cicerone](https://github.com/phalt/cicerone), our own OpenAPI parser that was built to meet our unique needs.
- Clientele now specifically offers 100% support for all major Python API frameworks: FastAPI, Django REST Framework, and Django-Ninja.
- Clientele is now tested and proven to generate clients for 2000+ openapi schemas as part of our CI. It runs weekly and we use it to ensure broad capability with all OpenAPI services.

### Clientele code generation improvements

- Fixed function parameter ordering (required parameters before optional ones).
- Nullable fields properly handled (OpenAPI 3.0 `nullable: true` and OpenAPI 3.1 array type notation)
- **Fixed**: Array responses without a `title` field now correctly generate type aliases instead of wrapper classes with a `test` property.
- **Fixed**: Responses with no content (e.g., 204 No Content) are now properly included in the status code map with `None` as the response type.
- Correctly handle reserved python keywords for schema model properties (i.e. `type`, `next` etc).
- **New**: Extended httpx configuration options in generated clients - timeout, follow_redirects, verify_ssl, http2, and max_redirects are now configurable.
- Removed the `validate` command from the CLI.
- Replaced `openapi-core` dependency with `cicerone==0.3.0` for OpenAPI schema parsing and introspection. This change provides faster, more minimal, and fully typed OpenAPI schema handling.
- **New**: Support for OpenAPI `deprecated` field - operations marked as deprecated will include deprecation warnings in generated docstrings.
- **New**: Support for OpenAPI `description` field - operation descriptions are now included in generated function docstrings for better documentation.
- Clientele is 100% typed, including the generated code, and verified using [ty](https://github.com/astral-sh/ty) instead of mypy.
- Updated all dependencies to their latest stable versions.

## 0.10.0

- **New**: Class-based client generator! Use `clientele generate-class` to generate a client with a `Client` class and methods instead of standalone functions.
- Class-based clients support both sync and async modes with `--asyncio t` flag.
- Class-based clients are perfect for object-oriented codebases and when you need to mock the client for testing.
- **New**: Dynamic configuration for class-based clients! Class-based clients now accept a `Config` object in their constructor, allowing you to create multiple clients with different configurations on the fly.
- The `config.py` file in class-based clients now generates a `Config` class instead of standalone functions, enabling runtime configuration changes.
- You can now instantiate clients with custom configuration: `client = Client(config=Config(api_base_url="https://api.example.com", bearer_token="my-token"))`.
- This addresses issues #42 and #49, enabling dynamic auth tokens and multiple clients with different configurations.
- Updated documentation with comprehensive examples of class-based client usage.
- Added `generate-class` command to CLI with full feature parity to the standard `generate` command.
- Add ABC (Abstract Base Class) pattern to generators with a `Generator` base class that all generators inherit from.
- Refactored all imports to import modules.
- **Changed**: Generated code is now auto-formatted with Ruff instead of Black.
- **Breaking change for class-based clients**: The `config.py` file structure has changed from functions to a class. Existing generated clients will need to be regenerated with `--regen t`.
- **Fixed**: OpenAPI `number` type now correctly maps to Python `float` instead of `int`. The `integer` type continues to map to `int`, and `number` with `format: "decimal"` continues to map to `decimal.Decimal`. This addresses issue #40.
- **New**: Python 3.13 and Python 3.14 support! Clientele and all generated clients now officially support Python 3.10, 3.11, 3.12, 3.13, and 3.14.
- Python 3.9 support has been dropped. If you need Python 3.9 support, please use version 0.9.0 or earlier.

## 0.9.0

- Support `patch` methods
- Fix `config.py` file being overwritten when generating new clients

## 0.8.3

- Fix bug with headers assignment

## 0.8.2

- Improved json support

## 0.8.1

- Function parameters no longer format to snake_case to maintain consistency with the OpenAPI schema.

## 0.8.0

- Improved support for Async clients which prevents a weird bug when running more than one event loop. Based on the suggestions from [this httpx issue](https://github.com/encode/httpcore/discussions/659).
- We now use [`ruff format`](https://astral.sh/blog/the-ruff-formatter) for coding formatting (not the client output).
- `Decimal` support now extends to Decimal input values.
- Input and Output schemas will now have properties that directly match those provided by the OpenAPI schema. This fixes a bug where previously, the snake-case formatting did not match up with what the API expected to send or receive.

## 0.7.1

- Support for `Decimal` types.

## 0.7.0

- Updated all files to use the templates engine.
- Generator files have been reorganised in clientele to support future templates.
- `constants.py` has been renamed to `config.py` to better reflect how it is used. It is not generated from a template like the other files.
- If you are using Python 3.10 or later, the `typing.Unions` types will generate as the short hand `|` instead.
- To regenerate a client (and to prevent accidental overrides) you must now pass `--regen t` or `-r t` to the `generate` command. This is automatically added to the line in `MANIFEST.md` to help.
- Clientele will now automatically run [black](https://black.readthedocs.io/en/stable/) code formatter once a client is generated or regenerated.
- Clientele will now generate absolute paths to refer to adjacent files in the generated client, instead of relative paths. This assumes you are running the `clientele` command in the root directory of your project.
- A lot of documentation and docs strings updates so that code in the generated client is easier to understand.
- Improved the utility for snake-casing enum keys. Tests added for the functions.
- Python 3.12 support.
- Add a "basic" client using the command `generate-basic`. This can be used to keep a consistent file structure for an API that does not use OpenAPI.

## 0.6.3

- Packaged application installs in the correct location. Resolving [#6](https://github.com/phalt/clientele/issues/6)
- Updated pyproject.toml to include a better selection of links.

## 0.6.2

- Ignore optional URL query parameters if they are `None`.

## 0.6.1

- Added `from __future__ import annotations` in files to help with typing evaluation.
- Update to use pydantic 2.4.
- A bunch of documentation and readme updates.
- Small wording and grammar fixes.

## 0.6.0

- Significantly improved handling for response schemas. Responses from API endpoints now look at the HTTP status code to pick the correct response schema to generate from the HTTP json data. When regenerating, you will notice a bit more logic generated in the `http.py` file to handle this.
- Significantly improved coverage of exceptions raised when trying to generate response schemas.
- Response types for a class are now sorted.
- Fixed a bug where `put` methods did not generate input data correctly.

## 0.5.2

- Fix pathing for `constants.py` - thanks to @matthewknight for the contribution!
- Added `CONTRIBUTORS.md`

## 0.5.1

- Support for HTTP PUT methods
- Headers objects use `exclude_unset` to avoid passing `None` values as headers, which httpx does not support.

Additionally, an async test client is now included in the test suite. It has identical tests to the standard one but uses the async client instead.

## 0.5.0

### Please delete the constants.py file when updating to this version to have new features take affect

- Paths are resolved correctly when generating clients in nested directories.
- `additional_headers()` is now applied to every client, allowing you to set up headers for all requests made by your client.
- When the client cannot match an HTTP response to a return type for the function it will now raise an `http.APIException`. This object will have the `response` attached to it for inspection by the developer.
- `MANIFEST` is now renamed to `MANIFEST.md` and will include install information for Clientele, as well as information on the command used to generate the client.

## 0.4.4

Examples and documentation now includes a very complex example schema built using [FastAPI](https://fastapi.tiangolo.com/) that offers the following variations:

- Simple request / response (no input just an output)
- A request with a URL/Path parameter.
- Models with `int`, `str`, `list`, `dict`, references to other models, enums, and `list`s of other models and enums.
- A request with query parameters.
- A response model that has optional parameters.
- An HTTP POST request that takes an input model.
- An HTTP POST request that takes path parameters and also an input model.
- An HTTP GET request that requires an HTTP header, and returns it.
- An HTTP GET endpoint that returns the HTTP bearer authorization token (also makes clientele generate the http authentication for this schema).

A huge test suite has been added to the CI pipeline for this project using a copy of the generated client from the schema above.

## 0.4.3

- `Enums` now inherit from `str` as well so that they serialize to JSON properly. See [this little nugget](https://hultner.se/quickbits/2018-03-12-python-json-serializable-enum.html).

## 0.4.2

- Correctly use `model_rebuild` for complex schemas where there are nested schemas, his may be necessary when one of the annotations is a ForwardRef which could not be resolved during the initial attempt to build the schema.
- Do not raise for status, instead attempt to return the response if it cannot match a response type.

## 0.4.1

- Correctly generate lists of nested schema classes
- Correctly build response schemas that are emphemeral (such as when they just return an array of other schemas, or when they have no $ref).

## 0.4.0

- Change install suggestion to use [pipx](https://github.com/pypa/pipx) as it works best as a global CLI tool.
- Improved support for OpenAPI 3.0.3 schemas (a test version is available in the example_openapi_specs directory).
- `validate` command for validating an OpenAPI schema will work with clientele.
- `version` command for showing the current version of clientele.
- Supports HTTP DELETE methods.
- Big refactor of how methods are generated to reduce duplicate code.
- Support optional header parameters in all request functions (where they are required).
- Very simple Oauth2 support - if it is discovered will set up HTTP Bearer auth for you.
- Uses `dict` and `list` instead of `typing.Dict` and `typing.List` respectively.
- Improved schema generation when schemas have $ref to other models.

## 0.3.2

- Minor changes to function name generation to make it more consistent.
- Optional parameters in schemas are working properly.

## 0.3.1

- Fixes a bug when generating HTTP Authentication schema.
- Fixes a bug when generating input classes for post functions, when the input schema doesn't exist yet.
- Generates pythonic function names in clients now, always (like `lower_case_snake_case`).

## 0.3.0

- Now generates a `MANIFEST` file with information about the build versions
- Added a `constants.py` file to the output if one does not exist yet, which can be used to store values that you do not want to change between subsequent re-generations of the clientele client, such as the API base url.
- Authentication patterns now use `constants.py` for constants values.
- Removed `ipython` from package dependencies and moved to dev dependencies.
- Documentation! [https://phalt.github.io/clientele/](https://phalt.github.io/clientele/)

## 0.2.0

- Improved CLI output
- Code organisation is now sensible and not just one giant file
- Now supports an openapi spec generated from a dotnet project (`Microsoft.OpenApi.Models`)
- async client support fully working
- HTTP Bearer support
- HTTP Basic support

## 0.1.0

- Initial version
- Mostly works with a simple FastAPI generated spec (3.0.2)
- Works with Twilio's spec (see example_openapi_specs/ directory) (3.0.1)
- Almost works with stripes

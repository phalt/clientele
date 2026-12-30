# Spec: Typed streams in generated clients (`sse-generator`)

Status: approved 29 December 2026. Target release: 4.1.0.

See [capability-map.md](capability-map.md) for the related modules, and [SPEC-sse-runtime.md](SPEC-sse-runtime.md) for the runtime that this spec uses.

## Objective

`clientele start-api` reads `itemSchema` from an OpenAPI document and writes the typed stream function that a user writes by hand today.

Clientele 4.0.0 can already read a typed stream (`streaming_response=SSE()` and `Stream[T]`). The generator does not use this. For a response with `itemSchema` it logs "Response 200 has no schema" and writes a function that reads the full body into a wrong model:

```python
@client.get("/sse")
def s_sse_get(result: schemas.SSseGet200Response) -> schemas.SSseGet200Response: ...


class SSseGet200Response(pydantic.BaseModel):
    data: dict[str, typing.Any] | None = None
```

A call to this function raises a `ValidationError`, or returns an empty model. So this change repairs functions that do not work now.

Users: developers who generate a client for an API with streams. FastAPI writes `itemSchema` for each endpoint that yields its items: from 0.134 for JSON Lines, and from 0.135 for server-sent events.

### Goals

1. Each success response with a supported stream media type and `itemSchema` gives a function that returns `Stream[T]`, or `AsyncStream[T]` with `--asyncio`.
2. `T` is the type of one item, and each item is validated.
3. An operation that has a JSON response and a stream keeps its JSON function, without the wrong model, and gets a second function for the stream.
4. A document without `itemSchema` gives the same files as 4.0.0.

### Not in this spec

- Changes to the runtime (`clientele/api`, `clientele/http`), and new dependencies.
- `text/event-stream` with `schema` and no `itemSchema`. See decision 2.
- WebSockets. OpenAPI does not describe them.
- `application/json-seq` and `multipart/mixed`. The runtime cannot read them.
- Typed request bodies that are streams.
- `$ref` to `components/mediaTypes`, and the other new parts of OpenAPI 3.2.
- Stream descriptions in the api.clientele.dev document. That is a possible next step in its own repository.

## What the standard says

From [OpenAPI 3.2.0](https://github.com/OAI/OpenAPI-Specification/blob/main/versions/3.2.0.md), "Sequential Media Types" and "Special Considerations for Server-Sent Events":

- `itemSchema` applies to each item. `schema` applies to the complete content, as an array of items.
- For `text/event-stream`, an item is the parsed event: an object with `data`, `event`, `id` and `retry`. This spec calls that object the envelope.
- `data` is a string. If it contains JSON, `contentMediaType` and `contentSchema` give its type. This spec calls that type the payload.
- The standard does not describe a sentinel, such as `[DONE]`. The [media type registry](https://spec.openapis.org/registry/media-type/sse) says this too.

FastAPI (0.135.2 and 0.170.3 give the same result) writes `itemSchema` in a document that says `openapi: 3.1.0`. So the generator must look for the keyword, and must not check the version.

| FastAPI endpoint | Media type | `itemSchema` |
|---|---|---|
| `EventSourceResponse`, yields `Item` | `text/event-stream` | Envelope, `data` has `contentSchema: Item` |
| `EventSourceResponse`, yields `ServerSentEvent`, or has no annotation | `text/event-stream` | Envelope, `data` is a plain string |
| Yields `Item`, no response class | `application/jsonl` | `Item` |
| Yields, no annotation | `application/jsonl` | `{}` |

## Behaviour

### Which responses are streams

A response is a stream if all of these are true:

- It is a success response: a `2xx` code, `2XX`, or `default` when there is no `2xx`. An error response is never a stream, because the runtime raises `HTTPStatusError` for it.
- It has a supported media type. The comparison ignores case and parameters such as `; charset=utf-8`.
- That media type has `itemSchema`.

| Media type | Decorator argument |
|---|---|
| `text/event-stream` | `streaming_response=clientele_api.SSE()` |
| `application/jsonl`, `application/x-ndjson`, `application/ndjson`, `application/x-jsonlines` | `streaming_response=True` |

If there are several supported streams, `text/event-stream` wins, because the runtime then sends a matching `Accept` header and checks the content type. If not, the order of the table wins. If there are several success codes with a stream, the first one wins, and the generator logs a warning for the others.

If both `schema` and `itemSchema` are present, `itemSchema` wins.

If `itemSchema` is on another media type, the generator logs a warning that names the media type and the operation, and writes what 4.0.0 writes.

### Which functions are written

| Success responses of the operation | Functions |
|---|---|
| Stream only, also with a `204` or another response without content | One, with the usual name. It returns the stream. |
| Stream, and content of another type, such as JSON | Two: the usual name for the other content, and `<name>_stream` for the stream |

```python
@client.post("/chat", response_map={200: schemas.Reply, 404: schemas.Error})
def chat(result: schemas.Error | schemas.Reply, data: schemas.ChatRequest) -> schemas.Error | schemas.Reply:
    return result


@client.post("/chat", streaming_response=clientele_api.SSE())
def chat_stream(
    result: clientele_api.Stream[schemas.Chunk], data: schemas.ChatRequest
) -> clientele_api.Stream[schemas.Chunk]:
    return result
```

Rules:

- Both functions have the same arguments, docstring and `content_type`.
- The function for the other content does not use any sequential media type.
- A stream function has no `response_map`. The runtime does not allow it.
- A name that another operation has is not taken. The generator collects the names of all operations first. If `chat_stream` is taken, the new function is `chat_stream_2`.

### The item type of lines

`T` is the schema class of `itemSchema`. In line mode the runtime validates only models and unions, and gives raw JSON for all other types. So the generator wraps the other types in a model:

| `itemSchema` | `T` |
|---|---|
| A model, by `$ref` or inline | The model |
| `oneOf` / `anyOf`, also with `null` | A union alias |
| An enum, a scalar, a map, or a `$ref` to one of these | `pydantic.RootModel[...]`. The value is in `.root`. |
| An array | `ListResponse[...]`, as for a JSON array |
| `{}` or `true` | `typing.Any` |

### The item type of server-sent events

First, resolve `$ref` and `allOf`. If `oneOf` or `anyOf` is next to `properties`, each member also gets those properties. The example in the OpenAPI standard has this form.

A schema is an envelope if all its properties are in `data`, `event`, `id`, `retry`, and it has `data` or `event`. Use the first rule that matches:

| # | `itemSchema` | `T` |
|---|---|---|
| 1 | A union, and each member is an envelope or a union of envelopes | A union alias of `SSEEvent` classes |
| 2 | An envelope, `event` has `const` or `enum` | One `SSEEvent` class |
| 3 | An envelope, `data` has a payload | The payload |
| 4 | An envelope, `data` is a plain string | `clientele_api.ServerSentEvent` |
| 5 | Another schema | That schema, as the payload. The document is not correct, but the meaning is clear. |

`data` has a payload if one of these is true:

- It has `contentSchema`. That is the payload.
- `contentMediaType` is a JSON type and there is no `contentSchema`. The payload is `typing.Any`.
- `data` itself is not a string, for example `$ref: Token` or `type: object`. The standard says that `data` is a string, but [its own learning site](https://learn.openapis.org/specification/media-types) has `data: { type: object }`. The payload is `data`.

The payload gets the same wrappers as the item of a line. This matters for `str`: FastAPI sends `data: "hi"` with JSON quotes. `Stream[str]` would keep the quotes, and `RootModel[str]` removes them.

Rule 3 does not give the name and ID of each event. The ID of the last event is in `.last_event_id` of the stream.

An `SSEEvent` class has these fields:

```python
class TokenEvent(clientele_api.SSEEvent):
    event: typing.Literal["token"]
    data: pydantic.Json[Token]


class DoneEvent(clientele_api.SSEEvent):
    event: typing.Literal["done"]


BuildEvent = typing.Annotated[TokenEvent | DoneEvent, pydantic.Field(discriminator="event")]
```

- `event` is a `Literal` of the string `const` or `enum`. It has no default, also if the schema does not list it in `required`, because the runtime always gives a value. Without a `const` or `enum`, it is not written.
- `data` is `pydantic.Json[payload]`, a `Literal` for a string `const`, or `str`. Other string formats stay `str`, because the standard says so.
- `id` and `retry` come from `SSEEvent`.
- The union has a discriminator if it has two or more members, each member has `event` values, and no value is in two members. A component that is such a union gets it too.
- `--base-class` does not apply to these classes, because the runtime needs `SSEEvent`. It applies to the payload.

### Names of classes

- A component that is an `SSEEvent` class, or a union of them, keeps its name. The base of the class changes to `SSEEvent`. So `isinstance(event, schemas.TokenEvent)` works. All other components stay the same.
- An inline event class is `<Function><Event name>Event`, such as `BuildEventsTokenEvent`. Without an event name, its number in the union is used.
- An inline union of events is `<Function>Event`.
- Other inline schemas use `title`, as the generator does now. Without a title: `<Function>EventData` for a payload, `<Function>Item` for a line.
- If the name is taken by an equal schema, use that class. If it is taken by a different schema, add `_2`, `_3`.

### Sentinel

If the `text/event-stream` media type object has `x-speakeasy-sse-sentinel` with a string, write `clientele_api.SSE(sentinel="...")`. [Speakeasy](https://www.speakeasy.com/openapi/content/server-sent-events) defines this extension, in this place. OpenAPI has no keyword for it, and without it `[DONE]` raises `StreamValidationError`.

A document can also describe the last event with standard keywords, as a union member with `data: { const: "[DONE]" }`. Rule 1 then gives it as an item.

### Errors and options

The runtime does not change, so a user of a generated stream must know these points. They go in the docs:

- An error status raises `HTTPStatusError` from the call. The JSON function returns the error model instead, if the document has it. The body is in `error.response`.
- An event or a line that the document does not describe raises an exception. `ignore_unknown` is not set.
- `timeout` in `config.py` is 5 seconds, and limits the wait for each read. FastAPI sends a comment every 15 seconds, so a quiet stream needs a higher value.
- For another option, such as `max_reconnects`, write that function in your own module, with the `client` and `schemas` of the generated package. A new generation overwrites `client.py`.
- `chat_stream` does not set `stream: true` in the body. The caller sets it. If the server answers with JSON, the call raises `UnexpectedContentType`.
- A stream of lines sends no special `Accept` header. If the server needs one, use `headers=` in the call.

## Design

```
clientele/generators/api/streams.py       → new: find streams, choose the item type, write event classes
clientele/generators/api/clients.py       → collect names first, write one or two functions
clientele/generators/api/generator.py     → tell the schemas template if it needs the import for SSEEvent
clientele/generators/api/templates/       → `streaming_response` in both method templates, conditional import
clientele/generators/shared/schemas.py    → give event components the SSEEvent base
clientele/generators/cicerone_compat.py   → keep the stream keywords
```

`cicerone` 0.3.0 accepts `openapi: 3.2.0` and keeps unknown keywords, so the pin stays. So this work does not wait for the `cicerone-oas32` module, or for a rewrite of cicerone. Our own `cicerone_compat.py` loses the data, in these places:

| Place | Problem | Change |
|---|---|---|
| `_normalize_schema_keys` | Normalizes only the key `schema`, so `type: [string, "null"]` stays in `itemSchema` | Also normalize `itemSchema` |
| `normalize_openapi_31_schema` | Does not go into `contentSchema` | Go into it |
| `schema_to_dict` | Drops `contentMediaType` and `contentSchema` of components | Keep them |
| `schema_to_dict` | Drops all keywords next to `$ref` in a component. The OpenAPI example has `$ref`, `required` and `oneOf` together, so as a component it becomes an event without types. | Give these keywords to the code for streams. The output for other schemas must not change. |
| `response_to_dict` | Drops `itemSchema` and extensions of `components/responses` | Keep `itemSchema` and the sentinel |

`normalize_openapi_31_schema` also sets `format: binary` on a string with `contentMediaType`, which gives `bytes`. Do not change that rule, because it is correct for files. The code for events reads `contentMediaType` first.

Components are written before the functions. So the generator must find the event components before it writes `schemas.py`, as it does for discriminators in `_collect_discriminator_tags`.

One related bug is fixed too: a request body that has `itemSchema` and no `schema`, with a media type such as `application/jsonl`, stops the generator with `KeyError: 'schema'`. The type of `data` becomes `str | bytes`, with that content type, as for `text/event-stream` now.

## Guardrails

- Always:
  - Generate the same files as 4.0.0 for a document without `itemSchema`. The version in `MANIFEST.md` is the only difference.
  - Keep the name of each function that 4.0.0 writes.
  - Treat all text from the document as hostile. Event names, sentinels and constants go through `utils.string_literal` or `repr`, and names go through the existing name functions.
  - Log a warning if a stream in the document does not become a stream function.
- Ask first:
  - A change to the runtime, or to a generated class that is not for streams.
  - Support for another vendor extension.
- Never:
  - Check the version of the document to find streams.
  - Guess a sentinel, or skip unknown events, without a word from the document.
  - Stop the generator because of a stream that it cannot read.

## Tests

| Layer | What | Where |
|---|---|---|
| Unit | Each row of each table in "Behaviour", names, warnings | `tests/generators/api/` |
| Compatibility layer | Each row of the table in "Design" | `tests/generators/test_cicerone_compat.py` |
| End to end | New documents `streams_sse.yaml` and `streams_lines.yaml`. The independent reader in `tests/e2e/openapi.py` learns `itemSchema`. | `tests/e2e/` |
| Round trip | A FastAPI app, its own OpenAPI document, a generated client, and real calls: sync and async | `tests/integration/` |
| Types | mypy and ty accept the generated package, and see `Token` for `event.data` | `tests/mypy/`, end to end |
| Hostile text | Quotes, new lines and code in event names, constants and the sentinel | `tests/generators/api/` |

Use a real HTTP server for the round trip. The `ASGITransport` of httpx2 collects the full body first.

## Definition of done

1. A client generated from the FastAPI app reads all rows of the FastAPI table, sync and async, with validated items.
2. The event stream example in the OpenAPI 3.2.0 standard, used as a response, inline and as a component, gives a discriminated union of three `SSEEvent` classes. The events of the example are read, with the name of the third one corrected to `addJson`.
3. An operation with JSON and a stream gives two functions, and both work against one server.
4. `make generate-test-clients` gives no difference, apart from the version, for the documents that have no `itemSchema`.
5. mypy and ty find no errors in the generated packages of the tests.
6. The generator finishes for every document in "Not in this spec" that has a stream.
7. The docs have a section on streams in `openapi-cli.md`, with a link from `api-stream.md`. It has the points in "Errors and options".
8. `CHANGELOG.md` and `docs/CHANGELOG.md` have a `4.1.0` section. It says that a new generation changes the return type of stream functions.
9. The full test suite, ruff, ty and import-linter pass. The `verify-clientele` skill passes with the built wheel.

## Work

One pull request, in this order. Each step is one commit with its tests.

1. Keep the stream keywords in `cicerone_compat.py`. Fix the `KeyError` for request bodies.
2. Streams of lines: detection, item types, templates, one function.
3. Server-sent events: rules 3, 4 and 5, and the sentinel.
4. `SSEEvent` classes: rules 1 and 2, and event components.
5. Two functions for JSON and a stream.
6. End-to-end documents, round trip, docs and changelog.

## Decisions

| # | Question | Choice | Not chosen, and why |
|---|---|---|---|
| 1 | How to find a stream | The `itemSchema` keyword | The version: FastAPI writes `3.1.0`. The media type alone: it gives no type. |
| 2 | `text/event-stream` with only `schema` | Not in 4.1. The output stays as in 4.0.0. | OpenAI's document does this, for example, on 15 operations. By the standard, `schema` is the array of all events. In practice it is one payload, or one envelope, so the generator would have to guess. |
| 3 | JSON and a stream in one operation | Two functions | `SSE(allow_json=True)`: both types go in one union, and existing code that calls the JSON function breaks. A `stream` argument with overloads: the runtime has one mode for each function. |
| 4 | FastAPI's envelope with a payload | `Stream[Item]` | An `SSEEvent` class for each: users then write `event.data.name`, and nothing in the document says that `event` or `id` is used. |
| 5 | Event components | The component gets the `SSEEvent` base | A second class for each function: `isinstance` with the component is then false, without an error. |
| 6 | Values that are not models | `RootModel` | The plain type: in line mode an enum is not validated, and a `str` keeps its JSON quotes. The runtime can change this later. |
| 7 | Sentinel | `x-speakeasy-sse-sentinel` only | A guess from the text `[DONE]`. Fern's `x-fern-streaming`: it is on the operation, and does more than this. |
| 8 | Events that the document does not have | Raise an exception | `ignore_unknown=True`: it hides a document that is out of date. The user can write the function by hand. |
| 9 | `cicerone` | Stay on 0.3.0 | Typed `itemSchema` in cicerone first: not necessary, and it delays this. |

## Known limits

- A component that is an event class and also the type of a JSON request body is sent with `data` as an object, not as a string. `pydantic.Json` works in this way.
- Two members of a union with the same `event` value get no discriminator. pydantic then selects the member that fits best.

## Evidence

A prototype of this design was made on commit `b106ded` and is not kept. It ran against real HTTP servers on 29 December 2026:

- The FastAPI table: all rows, on 0.135.2. The union was also read with an async client.
- 17 hand-written item schemas, for server-sent events and lines, which include the OpenAPI example, `[DONE]` as a constant, enums, scalars, maps, lists and `null`.
- JSON and a stream in one operation, `components/responses` with a `204`, an error status in both functions, and `--base-class`.
- `best.json` and `clientele_api.json` gave the same `client.py` and `schemas.py` as before.
- mypy and ty saw `TokenEvent | DoneEvent`, and `Token` for `event.data`.

The prototype also showed two errors in the first design, and the rules above now correct them. The code for the corrections is not proven yet:

- A union inside a union (`AllEvent = BuildEvent | PingEvent`) gave a class that the runtime rejects. pydantic itself accepts nested unions with a discriminator on `event`.
- The OpenAPI example as a component lost its types, because of the keywords next to `$ref`.

Not tested in the prototype: hostile text, the rule for equal schemas with one title, the discriminator on a component union, and the warnings.

## Amendments

Made while building. Where these differ from the text above, these win.

- `schema_to_dict` does not change. `cicerone_compat.component_schemas` reads the raw components, so the output for other schemas cannot change.
- Text from the document goes through `repr`, which also escapes lone surrogates.
- `data` without a `type` is text. An event name can also come from the `mapping` of a discriminator on `event`.
- An inline object without properties is `RootModel[dict[str, typing.Any]]`, because an empty model drops the data.
- A reference that leads nowhere, and a constant that Python cannot put in a `Literal`, are left out. The type is then less strict.
- An inline schema of an error response gives no class, if the operation has only a stream function.
- A payload of a stream that is itself an event class of another stream gets a `RootModel`, because the runtime refuses such a union.
- Known limit: the runtime (`clientele/http/body.py`) treats each content type with "json" in its name as JSON. So a request body of `application/jsonl` text is sent as one JSON string. Two strict `xfail` tests show it. This is in the runtime, which this spec does not change.
- Clientele now uses Cicerone 1.0, which has typed `itemSchema` and `contentSchema`. `cicerone_compat.py` and its tests are gone, and `streams.py` reads the typed objects. The rules for the types stay the same.

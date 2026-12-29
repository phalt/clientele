# Clientele

**Your LLM's favourite Python API client.**

Clientele is a strongly typed framework for API interactions. You write function signatures. Clientele handles the HTTP.

<div style="text-align: center; padding-top:10px;">
<p>
    <a href="https://pypi.org/project/clientele">
    <img alt="Package version" src="https://img.shields.io/pypi/v/clientele?color=%2334D058&label=latest%20version">
    </a>
    <img alt="Python versions" src="https://img.shields.io/badge/python-3.11+-blue">
    <img alt="PyPI - License" src="https://img.shields.io/pypi/l/clientele">
    <a href="https://codecov.io/github/phalt/clientele">
    <img alt="codecov" src="https://codecov.io/github/phalt/clientele/graph/badge.svg?token=7OH7QLCGBM">
    </a>
    <a href="https://pepy.tech/projects/clientele">
    <img alt="PyPI Downloads" src="https://static.pepy.tech/personalized-badge/clientele?period=total&units=INTERNATIONAL_SYSTEM&left_color=GREY&right_color=GREEN&left_text=Downloads">
    </a>
</p>
</div>

## Install

```sh
uv add clientele
```

Or use `pip install clientele`. Clientele needs Python 3.11 or later.

<div data-run-examples hidden></div>

## Example

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


class Pokemon(BaseModel):
    id: int
    name: str


@client.get("/pokemon/{id}")
def get_pokemon(result: Pokemon, id: int) -> Pokemon:
    """Fetch one Pokemon by its id."""
    return result
```

```pycon
>>> get_pokemon(id=25)
Pokemon(id=25, name='pikachu')
```

You never pass `result`. Clientele fills it with the validated response.

[See more examples](api-examples.md)

## The signature describes the API call

Write one decorated function for each API operation. If you have written a FastAPI route, you know the syntax.

| You write | Clientele handles |
|---|---|
| `@client.get("/pokemon/{id}")` | Method and URL |
| `id: int` | Path parameter |
| `limit: int` | Query parameter |
| `data: NewUser` | JSON request body |
| `result: Pokemon` | Validated response body |

Use `async def` for an async request. One client can have both sync and async functions.

## Typed arguments, responses and errors

ty, mypy and pyright reject a call with a wrong argument. Pydantic validates the response, and names the field that is wrong.

Give each status code its own type, then match on it:

```python {.no-run}
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.example.com")


class NewUser(BaseModel):
    name: str


class User(BaseModel):
    id: int
    name: str


class NameTaken(BaseModel):
    suggestion: str


@client.post("/users", response_map={201: User, 409: NameTaken})
def create_user(result: User | NameTaken, data: NewUser) -> User | NameTaken:
    return result


match create_user(data=NewUser(name="Ada")):
    case User(id=id):
        print(f"Created {id}")
    case NameTaken(suggestion=name):
        print(f"Try {name}")
```

A status code that is not in the map raises an [`APIException`](api-exceptions.md).

## Change the HTTP, keep the signature

Caching and retries are decorators:

```python
from clientele import cache, retries


@cache.memoize(ttl=300)
@retries.retry(attempts=3)
@client.get("/pokemon/{id}")
def get_pokemon(result: Pokemon, id: int) -> Pokemon:
    return result
```

- [HTTP library](api-http-backends.md): httpx2, niquests, requests, aiohttp, or your own
- [Caching](api-cache.md): in memory, or your own backend
- [Retries](api-retries.md): by status code, with backoff
- Protocols: REST, [streaming](api-stream.md) and [GraphQL](api-graphql.md)

## Generate it from OpenAPI

You get a function for each operation and a Pydantic model for each schema:

```sh
uv add "clientele[cli]"
uv run clientele start-api -f openapi.json -o my_client/
```

![clientele start-api generating a typed API client from an OpenAPI schema](clientele_start_api.svg)

When the API changes, add `--regen` and review the diff.

Clientele is tested with the schemas of [FastAPI](server-fastapi.md), [Django REST Framework](server-drf.md) (with drf-spectacular) and [Django Ninja](server-django-ninja.md). [`server_examples/`](https://github.com/phalt/clientele/tree/main/server_examples) has a working demo of each.

## Test it without a network

The fake backend returns the responses you queue and records each request:

```python
from clientele.testing import ResponseFactory, configure_client_for_testing

fake = configure_client_for_testing(client)
fake.queue_response("/pokemon/25", ResponseFactory.ok({"id": 25, "name": "pikachu"}))

assert get_pokemon(id=25).name == "pikachu"
assert fake.requests[0]["method"] == "GET"
```

[Read the testing guide](api-testing.md)

## Use it with an LLM

Each function is also an agent tool. Register it in Pydantic AI, the OpenAI Agents SDK or an MCP server: they build the tool schema from the signature and the docstring.

To have a coding agent write the client, give it this prompt:

```text
Read https://clientele.dev/llms.txt. Write a Clientele client for <API docs URL> that covers <operations>. Test each function with `configure_client_for_testing`. Run the type checker and the tests.
```

[clientele.dev](https://clientele.dev) has more prompts, and rules for your `AGENTS.md`.

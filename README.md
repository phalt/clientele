# Clientele

**Your LLM's favourite Python API client.**

Clientele is a strongly typed framework for API interactions. You write function signatures. Clientele handles the HTTP.

[![Package version](https://img.shields.io/pypi/v/clientele?color=%2334D058&label=latest%20version)](https://pypi.org/project/clientele)
![Python versions](https://img.shields.io/badge/python-3.11+-blue)
![PyPI - License](https://img.shields.io/pypi/l/clientele)
[![codecov](https://codecov.io/github/phalt/clientele/graph/badge.svg?token=7OH7QLCGBM)](https://codecov.io/github/phalt/clientele)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/clientele?period=total&units=INTERNATIONAL_SYSTEM&left_color=GREY&right_color=GREEN&left_text=Downloads)](https://pepy.tech/projects/clientele)

## Install

```sh
uv add clientele
```

Or use `pip install clientele`. Clientele needs Python 3.11 or later.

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

[See more examples](https://docs.clientele.dev/api-examples/)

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

```python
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

A status code that is not in the map raises an [`APIException`](https://docs.clientele.dev/api-exceptions/).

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

- [HTTP library](https://docs.clientele.dev/api-http-backends/): httpx2, niquests, requests, aiohttp, or your own
- [Caching](https://docs.clientele.dev/api-cache/): in memory, or your own backend
- [Retries](https://docs.clientele.dev/api-retries/): by status code, with backoff
- Protocols: REST, [streaming](https://docs.clientele.dev/api-stream/) and [GraphQL](https://docs.clientele.dev/api-graphql/)

## Generate it from OpenAPI

You get a function for each operation and a Pydantic model for each schema:

```sh
uv add "clientele[cli]"
uv run clientele start-api -f openapi.json -o my_client/
```

![clientele start-api generating a typed API client from an OpenAPI schema](https://raw.githubusercontent.com/phalt/clientele/refs/heads/main/docs/clientele_start_api.svg)

When the API changes, add `--regen` and review the diff.

Clientele is tested with the schemas of [FastAPI](https://docs.clientele.dev/server-fastapi/), [Django REST Framework](https://docs.clientele.dev/server-drf/) (with drf-spectacular) and [Django Ninja](https://docs.clientele.dev/server-django-ninja/). [`server_examples/`](https://github.com/phalt/clientele/tree/main/server_examples) has a working demo of each.

## Test it without a network

The fake backend returns the responses you queue and records each request:

```python
from clientele.testing import ResponseFactory, configure_client_for_testing

fake = configure_client_for_testing(client)
fake.queue_response("/pokemon/25", ResponseFactory.ok({"id": 25, "name": "pikachu"}))

assert get_pokemon(id=25).name == "pikachu"
assert fake.requests[0]["method"] == "GET"
```

[Read the testing guide](https://docs.clientele.dev/api-testing/)

## Use it with an LLM

Each function is also an agent tool. Register it in Pydantic AI, the OpenAI Agents SDK or an MCP server: they build the tool schema from the signature and the docstring.

To have a coding agent write the client, give it this prompt:

```text
Read https://clientele.dev/llms.txt. Write a Clientele client for <API docs URL> that covers <operations>. Test each function with `configure_client_for_testing`. Run the type checker and the tests.
```

[clientele.dev](https://clientele.dev) has more prompts, and rules for your `AGENTS.md`.

## Documentation

Read the [full documentation](https://docs.clientele.dev/).

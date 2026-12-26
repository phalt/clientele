# Clientele by example

Each example is complete. Copy it into a file and run it.

## GET request

```python
from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@client.get("/pokemon/{pokemon_name}")
def get_pokemon_info(result: dict, pokemon_name: str) -> dict:
    return result
```

- `result: dict` gives you the JSON without validation.

## Receive specific data in result

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


class PokemonInfo(BaseModel):
    name: str
    id: int


@client.get("/pokemon/{pokemon_name}")
def get_pokemon_info(result: PokemonInfo, pokemon_name: str) -> PokemonInfo:
    return result
```

- Pydantic validates the response against the model.
- The result has only the fields that the model declares.

## Return specific data after result

```python
from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@client.get("/pokemon/{pokemon_name}")
def get_pokemon_info(result: dict, pokemon_name: str) -> str:
    return result.get("name")
```

- The function can return a different type from `result`.
- You can also use the body of the function to log or store the result.

## Query parameters

### Using parameters

```python
from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


@client.get("/pokemon/")
def get_pokemon_page(result: dict, limit: int, offset: int) -> dict:
    return result
```

```python
get_pokemon_page(limit=10, offset=30)
```

- Parameters that are not in the path become query parameters.
- A parameter with the value `None` is not sent.

### Using query dict

```python
from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


@client.get("/pokemon/")
def get_pokemon_page(result: dict) -> dict:
    return result
```

```python
get_pokemon_page(query={"limit": 10, "offset": 30})
```

- `query` works on every function. You don't declare it in the signature.

### Using aliases

If the API uses a name that is not a good Python name, such as `orderBy`, set an alias:

```python
from typing import Annotated

from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


@client.get("/pokemon/")
def get_pokemon_page(result: dict, order_by: Annotated[str, api.Query(alias="orderBy")]) -> dict:
    return result
```

```python
get_pokemon_page(order_by="name")
```

- The request has `?orderBy=name`.
- Clients generated from an OpenAPI schema have aliases for all names that are not snake_case.

## POST request

```python
from clientele import api

client = api.APIClient(base_url="https://httpbin.org")


@client.post("/post")
def post_input_data(result: dict, data: dict) -> dict:
    return result
```

- `data` is sent as JSON.
- PUT, PATCH and DELETE work in the same way.

## Data validation

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://httpbin.org")


class InputData(BaseModel):
    name: str
    email: str


@client.post("/post")
def post_input_data(result: dict, data: InputData) -> dict:
    return result
```

- Pydantic validates `data` before the request is sent.

## Forms, files and raw content

A body is sent as JSON, unless you set `content_type`:

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://httpbin.org")


class Login(BaseModel):
    username: str
    password: str


class Upload(BaseModel):
    title: str
    file: bytes


@client.post("/post", content_type="application/x-www-form-urlencoded")
def login(result: dict, data: Login) -> dict:
    return result


@client.post("/post", content_type="multipart/form-data")
def upload(result: dict, data: Upload) -> dict:
    return result


@client.put("/put", content_type="image/png")
def put_image(result: dict, data: bytes) -> dict:
    return result
```

- A form takes a model or a `dict`. A list is sent as a repeated field, and `None` is left out.
- In a `multipart/form-data` body, `bytes` are sent as a file that has the name of its field.
- Any other content type takes `str` or `bytes`, and sends it as it is.
- The whole body is held in memory.
- Clients generated from an OpenAPI document set `content_type` when an operation doesn't accept JSON.

## Inspect HTTP responses

```python
from clientele import api
from clientele.http import Response

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


@client.get("/pokemon/{pokemon_name}")
def get_pokemon_info(result: dict, response: Response, pokemon_name: str) -> dict:
    print(response.headers)
    return result

```

- Declare a `response` parameter after `result` to get the `clientele.http.Response`.

## Control response parsing

### Using a callback

```python
from clientele import api
from clientele.http import Response

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


def parse_response_myself(response: Response) -> dict:
    data = response.json()
    return {
        "my_custom_key": data["name"],
    }


@client.get("/pokemon/{pokemon_name}", response_parser=parse_response_myself)
def get_pokemon_info(result: dict, pokemon_name: str) -> str:
    return result["my_custom_key"]
```

- `response_parser` replaces the parsing and the validation of the response.
- Its return type must match the type of `result`.

### Using strong types

```python
from clientele import api
from clientele.http import Response
from pydantic import BaseModel

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


class MyResult(BaseModel):
    custom_key: str


def parse_response_myself(response: Response) -> MyResult:
    data = response.json()
    return MyResult(
        custom_key=data["name"],
    )


@client.get("/pokemon/{pokemon_name}", response_parser=parse_response_myself)
def get_pokemon_info(result: MyResult, pokemon_name: str) -> str:
    return result.custom_key
```

### Using a map

```python
from pydantic import BaseModel

from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


class OkResult(BaseModel):
    name: str

class NotFoundResult(BaseModel):
    name: str


@client.get("/pokemon/{pokemon_name}", response_map={200: OkResult, 404: NotFoundResult})
def get_pokemon_info(result: OkResult | NotFoundResult, pokemon_name: str) -> str:
    return result.name
```

- `response_map` gives each status code its own model.
- A status code that is not in the map raises `clientele.api.APIException`.

## Handling errors

```python
from pydantic import BaseModel

from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


class OnlyErrorResult(BaseModel):
    name: str


@client.get("/pokemon/{pokemon_name}", response_map={500: OnlyErrorResult})
def get_pokemon_info(result: OnlyErrorResult, pokemon_name: str) -> str:
    return result.name


try:
    get_pokemon_info("pikachu")
except api.APIException as e:
    print(f"Error occurred: {e.reason}")
    print(f"Response details: {e.response}")
```

- With a `response_map`, a status code that is not in it raises `APIException`.
- Without one, a 4xx or 5xx status code raises `HTTPStatusError`, a subclass of `APIException`.
- See [Exception handling](api-exceptions.md) for more.

## Configuration

### Using BaseConfig

```python
from clientele import api

my_config = api.BaseConfig(base_url="https://httpbin.org")

client = api.APIClient(config=my_config)


@client.get("/get")
def my_function(result: dict) -> dict:
    return result
```

- `BaseConfig` has the options for timeouts, headers, redirects and more.

### Custom headers

```python
from clientele import api

my_config = api.BaseConfig(
    base_url="https://httpbin.org", 
    headers={"Custom-Header": "Hello, Clientele!"}
)

client = api.APIClient(config=my_config)


@client.get("/get")
def return_headers(result: dict) -> str:
    """httpbin returns the headers it received."""
    return result["headers"]["Custom-Header"]
```

- See all the options in [Configuration](api-configuration.md).

## Async

### Make multiple requests in parallel

```python
import asyncio
from clientele import api

client = api.APIClient(base_url="https://pokeapi.co/api/v2")


@client.get("/pokemon/{pokemon_id}")
async def get_pokemon_name(result: dict, pokemon_id: int) -> str:
    return result["name"]


async def gather():
    async_tasks = [get_pokemon_name(pokemon_id=i) for i in range(1, 152)]
    return await asyncio.gather(*async_tasks)


def get_all_pokemon_names():
    return asyncio.run(gather())

```

- This example sends 151 requests in parallel.

## Caching

### Cache a function

```python
from clientele import api, cache

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@cache.memoize(ttl=300)  # Cache for 5 minutes
@client.get("/pokemon/{pokemon_id}")
def get_pokemon(result: dict, pokemon_id: int) -> dict:
    return result
```

```python
# First call - hits the API
pikachu = get_pokemon(pokemon_id=25)

# Second call - returns cached result (no HTTP request)
pikachu_cached = get_pokemon(pokemon_id=25)
```

### Caching Paginated Results

```python
from clientele import api, cache

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@cache.memoize(ttl=300)
@client.get("/pokemon")
def list_pokemon(result: dict, limit: int, offset: int) -> dict:
    return result
```

```python
# Each limit/offset combination is cached separately
page1 = list_pokemon(limit=20, offset=0)
page2 = list_pokemon(limit=20, offset=20)
page1_again = list_pokemon(limit=20, offset=0)  # Cached!
```

### Caching with Query Parameters

```python
from clientele import api, cache

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@cache.memoize(ttl=600)
@client.get("/ability")
def list_abilities(result: dict, limit: int, offset: int) -> dict:
    return result
```

```python
# Different query params = different cache entries
abilities1 = list_abilities(limit=10, offset=0)
abilities2 = list_abilities(limit=20, offset=0)  # Different cache entry
abilities3 = list_abilities(limit=10, offset=0)  # Uses cached abilities1
```

### Namespace Isolation with Custom Keys

```python
from clientele import api, cache

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

@cache.memoize(
    ttl=300,
    key=lambda pokemon_id, version_id: f"pokemon:{pokemon_id}:version:{version_id}"
)
@client.get("/pokemon/{pokemon_id}")
def get_pokemon_version(result: dict, pokemon_id: int, version_id: int) -> dict:
    # Custom key ensures different versions are cached separately
    return result

```

```python
# Each pokemon/version combination has its own cache entry
red_pikachu = get_pokemon_version(pokemon_id=25, version_id=1)
blue_pikachu = get_pokemon_version(pokemon_id=25, version_id=2)
```

### Short-Lived Cache for Rate Limiting

```python
from clientele import api, cache

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

# 10 seconds
@cache.memoize(ttl=10)
@client.get("/pokemon/{pokemon_id}")
def get_pokemon_burst(result: dict, pokemon_id: int) -> dict:
    return result

```

```python
# Multiple rapid calls within 10 seconds use cache
for _ in range(100):
    get_pokemon_burst(pokemon_id=25)  # Only makes 1 HTTP request
```

## Streaming

### Stream lines of JSON

```python
from typing import AsyncIterator

from clientele import api
from pydantic import BaseModel


client = api.APIClient(base_url="https://httpbin.org")


class Event(BaseModel):
    id: int
    url: str


@client.get("/stream/{n}", streaming_response=True)
async def stream_events(result: AsyncIterator[Event], n: int) -> AsyncIterator[Event]:
    return result
```

```python
async for event in await stream_events(n=4):
    print(event)
```

See [Streaming](api-stream.md) for more.

## Direct requests

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

class Pokemon(BaseModel):
    name: str
    height: int
    weight: int

# Direct GET request
result = client.request(
    "GET",
    "/pokemon/{pokemon_id}",
    response_map={200: Pokemon},
    pokemon_id=1
)
```

See [direct requests](api-direct-requests.md) for more.

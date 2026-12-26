# Direct requests

Use `client.request` to send a request without a decorated function. The response is still validated.

## GET requests

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://pokeapi.co/api/v2")

class Pokemon(BaseModel):
    name: str
    height: int
    weight: int

result = client.request(
    "GET",
    "/pokemon/{pokemon_id}",
    response_map={200: Pokemon},
    pokemon_id=1
)
```

- `response_map` is required.
- Other keyword arguments, such as `pokemon_id`, fill the path.
- Use `query={...}` for query parameters.

## POST requests

```python
result = client.request(
    "POST",
    "/pokemon",
    response_map={201: Pokemon},
    data=CreatePokemonRequest(name="PikachuTew")
)
```

## Async

`await client.arequest(...)` takes the same arguments.

## Trade-offs

Use this for one-off requests. For the operations that your code calls often, write a decorated function:

- Type checkers can't check the path and query arguments of a direct request, or the type that it returns.
- Direct requests can't stream a response.

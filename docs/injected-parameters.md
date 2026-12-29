# Injected parameters & typing

You declare `result` in the signature of a decorated function, but callers never pass it:

<div data-run-examples hidden></div>

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class User(BaseModel):
    id: int
    name: str


@client.get("/users/{user_id}")
def get_user(result: User, user_id: int) -> User:
    return result


print(get_user(user_id=42))
#> id=42 name='Grace'
```

Clientele fills `result` when the response arrives. This is an injected parameter. There are two:

| Parameter | Type | Required | Description |
|---|---|---|---|
| `result` | Your type | Yes | The response body, validated |
| `response` | `clientele.http.Response` | No | The HTTP response, for its status, headers and raw body |

```python
from clientele.http import Response


@client.get("/users/{user_id}")
def get_user_with_status(result: User, response: Response, user_id: int) -> tuple[User, int]:
    return result, response.status_code


print(get_user_with_status(user_id=42))
#> (User(id=42, name='Grace'), 200)
```

## Put them first

Put `result` first, then `response`, then the parameters that callers pass.

At runtime the order does not matter, because Clientele finds the parameters by name. Type checkers need `result` first: the type of the decorator removes the first parameter of your function, whatever its name is.

```python {.no-run}
# ✅ Type checkers see get_user(user_id: int) -> User
@client.get("/users/{user_id}")
def get_user(result: User, user_id: int) -> User:
    return result

# ❌ Type checkers see get_user(result: User) -> User
@client.get("/users/{user_id}")
def get_user(user_id: int, result: User) -> User:
    return result
```

`inspect.signature()` also shows the function without the injected parameters, so tools that read the signature at runtime see what callers see.

## Functions with `response`

The type of the decorator removes only `result`. If a function also declares `response`, ty and pyright report that the argument is missing from each call. The call works at runtime. With mypy, the plugin removes `response` too.

## Mypy plugin

Mypy finds wrong arguments without a plugin. The plugin also:

- removes `response` from the signature
- accepts a `dict` where a function expects a Pydantic model

It is part of Clientele. Add it to your mypy configuration:

=== "mypy.ini / setup.cfg"

    ```ini
    [mypy]
    plugins = clientele.mypy
    ```

=== "pyproject.toml"

    ```toml
    [tool.mypy]
    plugins = ["clientele.mypy"]
    ```

# Caching

Put `@cache.memoize` above `@client.get` to cache the result of a function:

<div data-run-examples hidden></div>

```python
from clientele import api, cache

client = api.APIClient(base_url="https://api.clientele.dev")


@cache.memoize(ttl=300)  # 5 minutes
@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    print("The server answered")
    return result


get_user(user_id=123)  # Sends a request
#> The server answered
get_user(user_id=123)  # Returns the cached result
```

It works in the same way on `async def` functions.

!!! warning "Only cache GET requests"
    POST, PUT, PATCH and DELETE change data on the server, and the request body is not part of the cache key.

## Options

| Parameter | Default | Description |
|---|---|---|
| `ttl` | `None` | How long to keep a result, in seconds. `None` means no limit |
| `key` | `None` | A function that makes the cache key |
| `backend` | `None` | Where to store results. `None` means the `cache_backend` of the config, or a shared `MemoryBackend` if there is none |
| `enabled` | `True` | Set to `False` to turn the cache off |

A result of `None` is not cached. A [streamed](api-stream.md) function can't be cached.

## Set the cache key

The default key has the function, the headers, the URL and the arguments, so you usually don't need your own. If you do, pass a function. It gets the arguments of the call, without `result` and `response`:

```python
@cache.memoize(ttl=600, key=lambda user_id: f"user:{user_id}")
@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


print(get_user(user_id=123))
#> {'id': 123, 'name': 'Alan', 'email': 'alan123@example.com'}
```

!!! warning "Your key replaces the whole default key"
    It has no headers and no base URL. If the response depends on who is signed in, put the user in the key, or one user can get the response of another.

## Turn the cache off

```python
import os

ENABLE_CACHE = os.getenv("ENABLE_CACHE", "true") == "true"


@cache.memoize(ttl=300, enabled=ENABLE_CACHE)
@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result


print(get_user(user_id=123))
#> {'id': 123, 'name': 'Alan', 'email': 'alan123@example.com'}
```

## Change the cache backend

The default `MemoryBackend` keeps 128 results in the memory of one process. When it is full, it removes the result that was used least recently.

Set a backend for all the functions of a client in the config:

```python
from clientele import api, cache

client = api.APIClient(
    config=api.BaseConfig(
        base_url="https://api.clientele.dev",
        cache_backend=cache.MemoryBackend(max_size=1000),
    )
)
```

Set the config before you decorate the functions. `memoize` reads `cache_backend` when it decorates a function, so a later `client.configure()` does not change it.

Or set a backend for one function:

```python
small_cache = cache.MemoryBackend(max_size=50)


@cache.memoize(ttl=300, backend=small_cache)
@client.get("/items/{item_id}")
def get_item(result: dict, item_id: int) -> dict:
    return result


print(get_item(item_id=1))
#> {'id': 1, 'name': 'Item 1'}
```

## Write a cache backend

To share a cache between processes, subclass `cache.CacheBackend`. This one uses Redis:

```python {.no-run}
import pickle
from typing import Any, Optional

import redis
from clientele import cache


class RedisBackend(cache.CacheBackend):
    """Cache responses in Redis."""

    def __init__(self, redis_url: str):
        self.redis = redis.from_url(redis_url)

    def get(self, key: str) -> Optional[Any]:
        """Retrieve a value from Redis."""
        data = self.redis.get(key)
        if data is None:
            return None
        return pickle.loads(data)

    def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Store a value in Redis with optional TTL."""
        serialized = pickle.dumps(value)
        if ttl is not None:
            self.redis.setex(key, ttl, serialized)
        else:
            self.redis.set(key, serialized)

    def delete(self, key: str) -> None:
        """Remove a value from Redis."""
        self.redis.delete(key)

    def clear(self) -> None:
        """Clear all values in the Redis database, including those that Clientele did not write."""
        self.redis.flushdb()

    def exists(self, key: str) -> bool:
        """Check if a key exists in Redis."""
        return bool(self.redis.exists(key))
```

Unpickling runs code. Use `pickle` only with a Redis server that nobody else can write to. If others can, store JSON instead.

Pass an instance as `backend` or `cache_backend`:

```python {.no-run}
redis_cache = RedisBackend(redis_url="redis://localhost:6379/0")


@cache.memoize(ttl=300, backend=redis_cache)
@client.get("/users/{user_id}")
def get_user(result: dict, user_id: int) -> dict:
    return result
```

## How the default key is made

The key has these parts:

1. The HTTP method.
2. The module and name of the function, because two functions can call one path and return different types.
3. A digest of the headers, if there are any, so users with different credentials never share a response.
4. The base URL and the path template.
5. The arguments, sorted by name. `%`, `:` and `=` in text are escaped (`%25`, `%3A` and `%3D`).

Example cache keys:

```python
# GET /books/{id} with id=25
# Key: "GET:my_app.clients.get_book:https://api.clientele.dev/books/{id}:id=25"

# GET /search with query="python", limit=10
# Key: "GET:my_app.clients.search:https://api.clientele.dev/search:limit=10:query=python"

# The same request with headers
# Key: "GET:my_app.clients.search:0f1c2d3e4a5b6c7d@https://api.clientele.dev/search:limit=10:query=python"
```

`result`, `response` and `data` are not in the key.

### Credentials that are not in the key

The digest has the headers of the client, the request and the HTTP backend, and the `auth`, `cookies` and `params` in the `client_options` of `HttpxHTTPBackend`. It can't have credentials that your own HTTP backend adds when it sends a request. For these, set a `key` that has the user in it.

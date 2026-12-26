from __future__ import annotations

import functools
import hashlib
import inspect
import json
import typing

from clientele import api
from clientele.api import request_context
from clientele.cache.backends import MemoryBackend
from clientele.cache.key_generator import IGNORE_KEYS, generate_cache_key
from clientele.cache.types import CacheBackend

# Type variable for generic function decoration
F = typing.TypeVar("F", bound=typing.Callable[..., typing.Any])

# Global default cache backend
_default_backend: CacheBackend = MemoryBackend()


def memoize(
    ttl: typing.Optional[int | float] = None,
    backend: typing.Optional[CacheBackend] = None,
    key: typing.Optional[typing.Callable[..., str]] = None,
    enabled: bool = True,
) -> typing.Callable[[F], F]:
    """Decorator to cache HTTP GET request results.

    This decorator should be applied ABOVE the @client.get() decorator:

        @memoize(ttl=300)
        @client.get("/pokemon/{id}")
        def get_pokemon(result: dict, id: int) -> dict:
            return result

    Args:
        ttl: Time-to-live in seconds (None = cache forever)
        backend: Cache backend to use (defaults to global MemoryBackend)
        key: Custom cache key function receiving the same args as the decorated function
             (excluding 'result' and 'response'). Should return a string cache key.
        enabled: Whether caching is enabled

    Returns:
        Decorated function with caching behavior

    Raises:
        TypeError: If the function has a streaming_response

    Examples:
        >>> # Basic usage with TTL
        >>> @memoize(ttl=300)
        >>> @client.get("/pokemon/{id}")
        >>> def get_pokemon(result: dict, id: int) -> dict:
        >>>     return result

        >>> # Custom cache key
        >>> @memoize(ttl=600, key=lambda id: f"pokemon:{id}")
        >>> @client.get("/pokemon/{id}")
        >>> def get_pokemon(result: dict, id: int) -> dict:
        >>>     return result

        >>> # Conditional caching based on config
        >>> ENABLE_CACHE = os.getenv("ENABLE_CACHE", "true") == "true"
        >>> @memoize(ttl=300, enabled=ENABLE_CACHE)
        >>> @client.get("/pokemon/{id}")
        >>> def get_pokemon(result: dict, id: int) -> dict:
        >>>     return result
    """

    def decorator(func: F) -> F:
        if not backend:
            cache_backend = _extract_cache_backend(func)
        else:
            cache_backend = backend

        if any(isinstance(item, request_context.RequestContext) and item.streaming for item in _closure_contents(func)):
            name = getattr(func, "__name__", "<function>")
            raise TypeError(f"@memoize can't be used on '{name}': a stream or WebSocket can be read only once.")

        path_template, http_method = _extract_request_context(func)
        client = _extract_client(func)

        def _generate_cache_key(args: tuple, kwargs: dict) -> str:
            """Generate cache key from arguments (shared by sync and async wrappers)."""
            if key is not None:
                sig = inspect.signature(func)
                try:
                    bound = sig.bind_partial(*args, **kwargs)
                    bound.apply_defaults()
                    key_args = {k: v for k, v in bound.arguments.items() if k not in IGNORE_KEYS}
                except TypeError:
                    key_args = {k: v for k, v in kwargs.items() if k not in IGNORE_KEYS}
                return key(**key_args)
            else:
                cache_key = generate_cache_key(func, args, kwargs, path_template)
                if client is not None:
                    # Two functions can call one path, and return different types
                    scope = _client_scope(client, kwargs.get("headers"))
                    cache_key = f"{func.__module__}.{getattr(func, '__qualname__', '')}:{scope}{cache_key}"
                return f"{http_method}:{cache_key}" if http_method else cache_key

        @functools.wraps(func)
        def sync_wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
            if not enabled:
                return func(*args, **kwargs)

            cache_key = _generate_cache_key(args, kwargs)

            # Try to get from cache
            cached_value = cache_backend.get(cache_key)
            if cached_value is not None:
                return cached_value

            # Cache miss - call original function
            result = func(*args, **kwargs)

            # Store in cache (only if result is not None)
            if result is not None:
                cache_backend.set(cache_key, result, ttl)

            return result

        @functools.wraps(func)
        async def async_wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
            if not enabled:
                return await func(*args, **kwargs)

            cache_key = _generate_cache_key(args, kwargs)

            # Try to get from cache
            cached_value = cache_backend.get(cache_key)
            if cached_value is not None:
                return cached_value

            # Cache miss - call original function
            result = await func(*args, **kwargs)

            # Store in cache (only if result is not None)
            if result is not None:
                cache_backend.set(cache_key, result, ttl)

            return result

        # Return appropriate wrapper based on whether function is async
        if inspect.iscoroutinefunction(func):
            return typing.cast(F, async_wrapper)
        else:
            return typing.cast(F, sync_wrapper)

    return decorator


def _extract_request_context(func: typing.Callable) -> tuple[typing.Optional[str], typing.Optional[str]]:
    """Extract path template and HTTP method from clientele decorator closure.

    This function inspects the closure of a function decorated with @client.get(), etc.
    to extract the _RequestContext object containing the path template and HTTP method.

    Args:
        func: The decorated function

    Returns:
        Tuple of (path_template, http_method) or (None, None) if not found

    Examples:
        >>> @client.get("/pokemon/{id}")
        >>> def get_pokemon(result: dict, id: int) -> dict:
        >>>     return result
        >>> _extract_request_context(get_pokemon)
        ("/pokemon/{id}", "GET")

        >>> def regular_function():
        >>>     pass
        >>> _extract_request_context(regular_function)
        (None, None)
    """
    for item in _closure_contents(func):
        item_dict = getattr(item, "__dict__", {})
        path_template, method = item_dict.get("path_template"), item_dict.get("method")
        if isinstance(path_template, str) and isinstance(method, str):
            return (path_template, method.upper())
    return (None, None)


def _closure_contents(func: typing.Callable) -> typing.Iterator[typing.Any]:
    """What a decorated function holds in its closure, including decorators between it and `@memoize`."""
    seen: typing.Optional[typing.Callable] = func
    while seen is not None:
        for cell in getattr(seen, "__closure__", None) or ():
            try:
                yield cell.cell_contents
            except ValueError:  # an empty cell
                continue
        seen = getattr(seen, "__wrapped__", None)


def _extract_client(func: typing.Callable) -> typing.Optional[api.APIClient]:
    """The APIClient that a decorated function sends its requests with, if there is one."""
    return next((item for item in _closure_contents(func) if isinstance(item, api.APIClient)), None)


def _client_scope(client: api.APIClient, headers: typing.Any) -> str:
    """
    The part of a cache key that identifies the API, and the caller.

    Two clients can have the same paths, and share a cache backend. Headers can also change a
    response, above all `Authorization`: without them in the key, one user gets another's data.
    They can hold secrets, so only their digest is in the key.
    """
    # A function can have a parameter of its own called `headers`, with any type
    request_headers = headers if isinstance(headers, dict) else {}
    backend_headers, backend_identity = _backend_identity(client.config.http_backend)
    merged: dict[str, typing.Any] = {}
    for source in (backend_headers, client.config.headers, request_headers):
        merged.update({name.lower(): value for name, value in source.items()})
    if not merged and not backend_identity:
        return client.config.base_url.rstrip("/")
    identity: list[typing.Any] = sorted(merged.items())
    if backend_identity:
        identity.append(backend_identity)
    digest = hashlib.sha256(json.dumps(identity, default=str).encode()).hexdigest()[:16]
    return f"{digest}@{client.config.base_url.rstrip('/')}"


def _backend_identity(http_backend: typing.Any) -> tuple[dict[str, typing.Any], dict[str, str]]:
    """
    The headers, and the other options that identify the caller, of an HTTP backend that the user made.

    An option without a readable value, such as an `httpx2.Auth`, is different for each object.
    """
    options = getattr(http_backend, "client_options", None) or {}
    headers = dict(options.get("headers") or getattr(http_backend, "headers", None) or {})
    return headers, {name: repr(options[name]) for name in ("auth", "cookies", "params") if options.get(name)}


def _extract_cache_backend(func: typing.Callable) -> CacheBackend:
    client = _extract_client(func)
    # Use config backend if it is set
    if client is not None and client.config.cache_backend is not None:
        return client.config.cache_backend
    return _default_backend

# Authentication

## Bearer token

Send an `Authorization` header with every request:

```python
from clientele import api

config = api.BaseConfig(
    base_url="https://api.example.com",
    headers={"Authorization": "Bearer my-token"},
)
client = api.APIClient(config=config)
```

An API key in a header, such as `X-API-Key`, works in the same way.

To keep the token out of your code, read it from the environment. `BaseConfig` reads the `HEADERS` variable as JSON:

```sh
export HEADERS='{"Authorization": "Bearer my-token"}'
```

See [Configuration](api-configuration.md) for how to add a prefix to the variable names.

## HTTP Basic authentication

`BaseConfig` has no option for this. Give `auth` to the HTTP backend:

```python
from clientele import api
from clientele.http import HttpxHTTPBackend

http_backend = HttpxHTTPBackend(
    client_options={"base_url": "https://api.example.com", "auth": ("username", "password")},
)
client = api.APIClient(config=api.BaseConfig(base_url="https://api.example.com", http_backend=http_backend))
```

`auth` also accepts an [`httpx2.Auth`](https://www.python-httpx.org/advanced/authentication/) object, for other types of authentication. A backend that you make yourself does not read `BaseConfig`, so put the timeout and other options in `client_options` too.

!!! warning "Clients generated before 2.0.0"
    Their `config.py` still declares `auth`, `limits`, `proxies`, `transport` and `cookies`. Clientele has ignored these since 2.0.0. Set them in `client_options`, as above. httpx2 calls the proxy option `proxy`.

## Different credentials for one call

Pass `headers` when you call the function. They replace headers of the client that have the same name. Type checkers report this argument, because it is not in the signature:

```python
get_user(user_id=1, headers={"Authorization": "Bearer another-token"})
```

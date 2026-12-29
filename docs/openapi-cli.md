
# 🏗️ Client creator

`clientele start-api` generates an API client from an OpenAPI schema, or an empty project to fill in yourself. It needs the `cli` extra: `uv add "clientele[cli]"`.

The schema must be OpenAPI 3.0 or later. For Swagger 2.0, convert the schema to OpenAPI 3 first, or `start-api` stops with exit code 1.

## Basic project template

Without a schema, `start-api` creates an empty project:

```sh
uv run clientele start-api -o path/to/my_client
```

![clientele start-api creating a basic API client project](clientele_start_api_basic.svg)

The new directory has these files:

```sh
my_client/
    config.py   # Client configuration
    client.py   # API client functions
    schemas.py  # API models
    MANIFEST.md # Information about the project
```

The files have only the configuration and some imports.

## OpenAPI project template

With a schema, the project also has:

- a typed, decorated function for each operation
- a Pydantic model for each schema

```sh
clientele start-api -u https://api.clientele.dev/openapi.json -o my_client/
```

![clientele start-api generating a typed API client from an OpenAPI schema](clientele_start_api.svg)

### From a URL

Use the `-u` or `--url` argument.

`-o` or `--output` is the target directory for the generated client.

```sh
clientele start-api -u https://api.clientele.dev/openapi.json -o my_client/
```

You can now call the bookshop at `api.clientele.dev`:

```python {.no-run}
from my_client import client

print(client.get_book(book_id=1))
```

### From a file

Use the `-f` or `--file` argument.

```sh
clientele start-api -f path/to/file.json -o my_client/
```

### Async

Add `--asyncio` to generate `async def` functions.

```sh
clientele start-api -f path/to/file.json -o my_client/ --asyncio
```

### Environment variable prefix

The generated `Config` in `config.py` reads its settings from environment variables and `.env`, prefixed with the output directory's name in upper case. For `-o billing_client/` that's `BILLING_CLIENT_BASE_URL`, `BILLING_CLIENT_TIMEOUT`, `BILLING_CLIENT_HEADERS` and so on, so two clients in one app don't share settings, and generic names like `TIMEOUT` don't collide with your app's own.

Use `--env-prefix` to pick a different prefix, or pass `""` to read the unprefixed names (`BASE_URL`, `TIMEOUT`, ...):

```sh
clientele start-api -f path/to/file.json -o billing_client/ --env-prefix BILLING_
```

The prefix is only used when `config.py` is created. `config.py` is never overwritten, so `--regen` keeps the prefix (or no prefix) your existing `config.py` has. To change it, edit `model_config = SettingsConfigDict(env_prefix=...)` in `config.py`.

### Model base class

Generated models subclass `pydantic.BaseModel`. To give them a shared base, for an app-wide `model_config` such as `extra="forbid"`, `frozen=True` or an `alias_generator`, pass a dotted path to your own `pydantic.BaseModel` subclass with `--base-class`:

```python
# my_app/models.py
import pydantic


class Base(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)
```

```sh
clientele start-api -f path/to/file.json -o my_client/ --base-class my_app.models.Base
```

`schemas.py` then imports it as `from my_app.models import Base as _ClienteleBase` and every generated model, including request, response and header models, subclasses it. Enums and list models (`ListResponse`) are unchanged. A model's own `model_config` (e.g. `populate_by_name=True, serialize_by_alias=True` on models with aliased fields) is merged over the base's.

The path is checked for its format but not imported when generating, so the class only has to be importable where the client runs. The option is recorded in `MANIFEST.md`, so the regen command there keeps it. Response models are validated with the base's config too, so `extra="forbid"` makes a response with a field the spec doesn't list fail validation.

### Regenerating

When your API changes, run the same command again with `-r` or `--regen` to update the client in place. Without it, clientele won't overwrite an existing client and will warn you instead. The exact command is also written into your client's `MANIFEST.md`.

```sh
clientele start-api -f path/to/file.json -o my_client/ --regen
```

Then review the git diff before you ship it. Here a new `/widgets/{widget_id}` endpoint was added to the schema:

![clientele regenerating a client and git diff showing the new function and model](clientele_regen.svg)

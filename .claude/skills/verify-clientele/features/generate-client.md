# Generate a client

`clientele start-api` writes a typed Python package from an OpenAPI document, or an empty one to fill in. The user imports it, calls it, edits its config, and generates it again when the API changes.

## Sub-features

- `generate-url` and `generate-file` read the document from a URL or a file.
- `generate-call` calls the generated functions on the real server.
- `generate-async` writes `async` functions.
- `generate-basic` writes a package without a document.
- `generate-again` refuses to overwrite a client without `--regen`, and never overwrites `config.py`.
- `generate-refuse` refuses a Swagger 2.0 document.
- `generate-types` passes mypy (strict) and ty.

## How to get to it (user POV)

- `clientele start-api -u URL -o DIR/`
- `clientele start-api -f FILE -o DIR/`, with `--asyncio`, `--regen`, `--env-prefix` or `--base-class`
- `clientele start-api -o DIR/`
- The command in the client's `MANIFEST.md`

## Driving it with sandbox.py

Preconditions: the baseline, and no `users_api/` in the project.

- **From a URL.** `sandbox exec $RUN generate -- sh -c 'clientele start-api -u $TARGET_URL/openapi.json -o users_api/ && ls users_api'`. The output has `client generated!`, and lists `MANIFEST.md`, `client.py`, `config.py` and `schemas.py`.
- **Call it.** `sandbox exec $RUN generate-call -- sh -c 'USERS_API_BASE_URL=$TARGET_URL python generated_client.py'`. It prints the server's address, the created user, `read back: True`, and `invalid id: HTTPValidationError`.
- **Check the wire.** `tail -4 $RUN/evidence/requests.jsonl`. It has a `POST /users` with Dave's name and email, then two `GET /users/...`.
- **Refuse to overwrite.** `sandbox exec $RUN generate-again -- sh -c 'echo "# mine" >> users_api/config.py; echo "# mine" >> users_api/client.py; clientele start-api -u $TARGET_URL/openapi.json -o users_api/; grep -c "# mine" users_api/c*.py'`. The output has `please pass --regen`, and both files still have the line (`:1`).
- **Regenerate.** `sandbox exec $RUN generate-again -- sh -c 'clientele start-api -u $TARGET_URL/openapi.json -o users_api/ --regen; grep -c "# mine" users_api/c*.py'`. `client.py` is new (`:0`), and `config.py` keeps the line (`:1`).
- **From a file, async.** `sandbox exec $RUN generate-async -- sh -c 'python -c "import urllib.request as r, os; open(\"spec.json\", \"wb\").write(r.build_opener(r.ProxyHandler({})).open(os.environ[\"TARGET_URL\"] + \"/openapi.json\").read())" && clientele start-api -f spec.json -o async_api/ --asyncio && ASYNC_API_BASE_URL=$TARGET_URL python -c "import asyncio; from async_api import client; print(asyncio.run(client.list_users()))"'`. The last line of the output has Alice and Bob.
- **Without a document.** `sandbox exec $RUN generate-basic -- sh -c 'clientele start-api -o basic_api/ && python -c "import basic_api.client"'`. The exit code is 0.
- **Refuse Swagger 2.0.** `sandbox exec $RUN generate-refuse -- sh -c 'echo "{\"swagger\": \"2.0\", \"info\": {\"title\": \"Old\", \"version\": \"1\"}, \"paths\": {}}" > old.json; clientele start-api -f old.json -o old_api/'`. The output has `this is a Swagger 2.0 document`, the exit code is 1, and there is no `old_api/`.
- **Types.** `sandbox exec $RUN generate-types -- mypy users_api async_api generated_client.py`, then `sandbox exec $RUN generate-types -- ty check --output-format concise users_api async_api`. Neither finds an error.

## Gotchas

- The exit code is 0 when clientele refuses to overwrite a client. Read the output.
- The FastAPI document has no `servers`, so the generated base URL is `http://localhost`. Without `USERS_API_BASE_URL`, calls go to port 80.
- The prefix of the environment variables is the name of the output directory.

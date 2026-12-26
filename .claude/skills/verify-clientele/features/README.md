# Clientele verification map

What a user can do with clientele, and how to prove that each part works. Read this file, then the file of each feature that your change touches.

## Baseline

- A run from `sandbox.py up`, for which `sandbox.py doctor` passes. See [SKILL.md](../SKILL.md).
- In these files, `sandbox` is short for `uv run .claude/skills/verify-clientele/scripts/sandbox.py`. Define it once per shell:

  ```sh
  sandbox() { uv run .claude/skills/verify-clientele/scripts/sandbox.py "$@"; }
  ```

- The server starts with two users, Alice (1) and Bob (2). Users that a journey creates stay until `down`, so new ids depend on what ran before.

## Which files a change touches

| Change in | Drive |
|---|---|
| `clientele/cli.py`, `clientele/generators/` | [Generate a client](generate-client.md) |
| `clientele/api/`, `clientele/http/`, `clientele/schemas.py` | [Write a client](write-client.md), [Generate a client](generate-client.md) |
| type hints, `clientele/mypy.py` | [Write a client](write-client.md), sub-features `types-*` |
| `clientele/api/stream/`, a backend's stream methods | [Stream a response](stream.md) |
| `clientele/cache/`, `clientele/retries/` | [Cache and retry](cache-and-retry.md) |
| `clientele/testing.py`, `clientele/http/fake_backend.py` | [Test without a server](test-without-server.md) |

## Not in the map yet

- GraphQL, and the requests, aiohttp and niquests backends. `tests/e2e/test_backends.py` compares them over real HTTP. No journey here drives them as a user does.
- The Django servers in `server_examples/`. The e2e suite uses their OpenAPI documents, not the running servers.

## Format of a feature file

One paragraph about what the user gets, then four sections: `Sub-features`, `How to get to it (user POV)`, `Driving it with sandbox.py` and `Gotchas`. A step has a command and the result that proves it. If the product fails a step, report the failure and write the reason in `Gotchas`. Don't change the step to make it pass.

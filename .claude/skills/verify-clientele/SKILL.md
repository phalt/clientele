---
name: verify-clientele
description: Prove that a clientele change works for a user who installed it. Builds the wheel, installs it in a disposable project, and drives the CLI, generated clients, decorators, streams, cache, retries, fake backend and type checkers against a real server. Use before you say that a change to clientele/ works, or when you check a bug report or a release.
---

# Verify clientele

Clientele is a library and a CLI. A user installs a wheel, writes or generates a client in their own project, and calls a server. This skill does the same.

## When to use it, and when not

`make test-e2e` is the regression suite. It calls every generated operation of every OpenAPI document in the repository, compares all HTTP backends, and checks that the wheel installs. Don't repeat that by hand. A bug that a test can catch needs a test there: for generated clients, a small document in `tests/e2e/specs`.

Use this skill for what the suite can't show: what a person sees when they use the change, what a type checker says about their code, when stream items arrive, and whether a documented example works.

## Launch

From the root of the repository:

```sh
uv sync
RUN=$(uv run .claude/skills/verify-clientele/scripts/sandbox.py up)
```

`up` returns when the run is ready, and prints its directory, for example `/tmp/clientele-verify-x1y2z3`. It needs access to PyPI. It makes:

| Path in `$RUN` | Contents |
|---|---|
| `venv/` | the wheel of this checkout with the `cli` extra, plus `mypy` and `ty` |
| `project/` | the user's project: a copy of [`journeys/`](journeys/) |
| `evidence/` | transcripts, and each request that the server received (`requests.jsonl`) |

The server is `server_examples/fastapi` on a free port, plus `/events` (a slow stream) and `/flaky/{key}` (503, then 200). Each run has its own directory and port, so several runs can exist at once. If shell variables don't survive between your commands, write the path of `$RUN` in full.

## Doctor

```sh
uv run .claude/skills/verify-clientele/scripts/sandbox.py doctor $RUN
```

It changes nothing. It exits with 1 if clientele isn't imported from the wheel, if the wheel is older than the code in the checkout, or if the server isn't this run's. Run it first, and again when a result is a surprise. **The wheel is a snapshot: after you edit `clientele/`, run `down`, then `up`.**

## Drive

```sh
uv run .claude/skills/verify-clientele/scripts/sandbox.py exec $RUN NAME -- COMMAND...
```

`exec` runs a command in `project/` with the virtual environment on `PATH` and the server's address in `TARGET_URL`. It prints the output, returns the command's exit code, and saves a transcript as `evidence/NAME.N.txt`. Use `sh -c '...'` in single quotes when the command needs `$TARGET_URL`, `&&` or `>`.

Pick the features that your change touches from the [feature map](features/README.md), and follow their files. To prove a change that no journey covers, write a small script in `$RUN/project/`, as the user would, and run it with `exec`.

## Evidence

- Use the public API and the `clientele` command. Don't import private functions, and don't run code from the checkout.
- Show the action and its result. For a request, check `requests.jsonl` too: a return value doesn't prove what was sent.
- For a bug fix, run the same script on the code before the fix (`git stash`, or a worktree of `main`) and show that it fails there.
- `exec` numbers the transcripts, so a failed attempt stays next to the one that passed. Report both.
- `FakeHTTPBackend` is a feature to verify, not a way to verify the others.
- Report what you didn't drive. Don't count one entry point as proof of another.

## Cleanup

```sh
uv run .claude/skills/verify-clientele/scripts/sandbox.py down $RUN
```

It stops the run's own server, and removes `venv/`, `wheels/` and `project/`. `$RUN/evidence/` stays, with a copy of the project in `evidence/project/`. Run it after a failed run too. `/tmp` doesn't outlive the computer or container: copy what a pull request needs into its description.

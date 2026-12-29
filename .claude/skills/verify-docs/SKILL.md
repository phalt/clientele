---
name: verify-docs
description: Prove that the Python examples in README.md and docs/ work when a reader copies them. Runs every block against api.clientele.dev or a local copy of that server, and compares what it prints with the page. Use after you change a docs page or the public API, before a docs deploy or a release, and when a reader reports a broken example.
---

# Verify the docs

A reader copies an example, runs it, and expects what the page shows. The checker does the same. `verify-clientele` proves the library. This skill proves the pages.

## Run it

```sh
make test-docs                              # this checkout, against https://api.clientele.dev
make test-docs SERVER=http://localhost:8000 # against a local copy of the server
```

For a local server, in a clone of `phalt/api.clientele.dev`: `uv run uvicorn example_api.main:app --ws-max-size 65536`.

Before a docs deploy, use the released package too, because that is what readers install:

```sh
uv run --isolated --no-project --with 'clientele[ws]' --with aiohttp --with requests --with niquests \
  python .claude/skills/verify-docs/scripts/check_docs.py
```

The first line of the output says which `clientele` it used. Pass pages as arguments to check only those.

### The Run buttons

CI presses each Run button in Chromium, Firefox and WebKit. To do it here:

```sh
uv run zensical build --strict
uvx playwright@1.63.0 install chromium
uv run --no-project --with playwright==1.63.0 python .claude/skills/verify-docs/scripts/check_run_buttons.py
```

It uses the released package that `docs/run/packages.json` pins, not this checkout.

## What it checks

- The blocks of a page run in order, in one namespace and a new process, with top-level `await`. The Run buttons on the site follow the same rule.
- Output is the same as the `#>` lines of the block. In a `pycon` block, the value is the same as the page shows. `...` matches anything.
- Every decorated function is called. An example that only defines a function sends nothing, so it proves nothing.

It does not check the changelog or the three server integration pages (`make test-e2e` covers those servers), nor the shell commands. `docs/openapi-cli.md` is mostly shell commands: run them by hand if you change them.

## Write an example

1. Use `https://api.clientele.dev`. Its [operations](https://api.clientele.dev/docs) are a bookshop, and `/anything` returns the request. If a path is missing, add it to that repository first.
2. End with a call and a `print`.
3. Run the checker with `--fix`. It writes the `#>` lines. **Read them: `--fix` accepts a wrong answer too.**

| In the page | Meaning |
|---|---|
| ```` ```python {.no-run} ```` | It can't run: a part of a file, or it needs a model, a key or another server |
| ```` ```python {.no-browser} ```` | It runs in Python, but the Run button can't, because it uses niquests, requests or aiohttp |
| `# books.py` as the first line | The block is also saved as that file, so later blocks can import it |

Use `.no-run` only for a reason in this table, not to hide a failure.

## When it fails

- `never called`: add a call.
- `the page shows ..., the example printed ...`: decide which is right. If the server changed, fix the server, or run `--fix` and read the diff.
- All pages fail with a connection error: the server is down, or this computer can't reach it. Use a local copy.
- A timeout only on the first page: the server was asleep. Run it again.

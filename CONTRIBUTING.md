# Contributing

First things first: thank you for contributing! This project will be successful thanks to everyone who contributes, and we're happy to have you.

## AI disclosure

Within Clientele we use coding agents to prototype and test out ideas, and then take the idea to fruition using human-crafted code.

You, the human and the author of changes are responsible for the contributions, and if you cannot confidently explain or demonstrate understanding of the changes you are contributing, then they will not be accepted.

## Bug or issue?

To raise a bug or issue please use [our GitHub](https://github.com/phalt/clientele/issues).

Please check the issue has not been raised before by using the search feature.

When submitting an issue or bug, please make sure you provide thorough detail on:

1. The version of clientele you are using
2. Any errors or outputs you see in your terminal
3. The OpenAPI schema you are using (this is particularly important).

## Contribution

If you want to directly contribute you can do so in two ways:

1. Documentation
2. Code

### Documentation

We use [Zensical](https://zensical.org/) and [GitHub pages](https://pages.github.com/) to deploy our docs.

Fixing grammar, spelling mistakes, or expanding the documentation to cover features that are not yet documented, are all valuable contributions.

Please see the **Set up** instructions below to run the docs locally on your computer.

The examples call [api.clientele.dev](https://api.clientele.dev), and `make test-docs` runs all of them. The lines that start with `#>` are what an example prints. [`verify-docs`](.claude/skills/verify-docs/SKILL.md) says how to write an example, and how to mark one that can't run.

#### Run the examples

Readers can run and edit the Python examples in the browser. `docs/run/` does this with [Pyodide](https://pyodide.org/).

- A page has Run buttons if it contains `<div data-run-examples hidden></div>`.
- The blocks of a page share one namespace. Run on a block gives the same result as running the page from the top to that block.
- A block that never ends stops the blocks after it, so mark it `{.no-run}`.
- `docs/run/packages.json` pins Pyodide and each package. Change the version of `clientele` there after a release.

### Code

Contribution by writing code for new features, or fixing bugs, is a great way to contribute to the project.

#### Set up

Clone the repo:

```sh
git@github.com:phalt/clientele.git
cd clientele
```

Move to a feature branch:

```sh
git branch -B my-branch-name
```

Install UV (if not already installed):

```sh
# On macOS and Linux:
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or using pip:
pip install uv
```

Install all the dependencies:

```sh
make install
```

This will use UV to create a virtual environment and install all dependencies. UV handles the virtual environment automatically, so you don't need to manually activate it.

To make sure you have things set up correctly, please run the tests:

```sh
make test
```

The dev dependencies include niquests, which replaces `urllib3` with `urllib3-future`. To test the requests backend with the real `urllib3`, as CI also does:

```sh
make test-requests-urllib3
```

You can also test clientele against all schemas from the APIs-guru/openapi-directory repository (4000+ schemas):

```sh
make test-openapi-directory
```

This command clones the openapi-directory, generates test clients for all schemas, and reports results. This is useful for ensuring clientele works with real-world OpenAPI schemas.

The end-to-end tests in `tests/e2e` run the real CLI, call every generated function against a real HTTP server, and compare each request and result with the OpenAPI document. `make test` runs them, and this also builds the wheel and installs it in a new environment:

```sh
make test-e2e
```

To cover a bug in a generated client, add a small OpenAPI document to `tests/e2e/specs`. It needs no test code.

Coding agents can also use the `verify-clientele` skill in `.claude/skills`. It installs the wheel in a disposable project, uses it as a user does, and keeps the evidence.

### Preparing changes for review

Once you've made changes, here's a good checklist to run through before publishing for review:

Regenerate the test clients to see what has changed, and if tests pass:

```sh
make generate-test-clients
make test
```

Check your `git diff` to see if anything drastic has changed. If unexpected changes appear, something has gone wrong. We want to make sure the clients don't change drastically when adding new features unless it's intended.

Format and lint the code:

```sh
make format
```

The generated code is automatically formatted with Ruff, which provides both code formatting and linting fixes.

Check the import contracts:

```sh
make lint-imports
```

[Import Linter](https://import-linter.readthedocs.io/) checks that modules only import in the directions we want: `clientele.http` is the transport, `clientele.api` builds on it, and the optional features (`cache`, `retries`, `graphql`, `testing`) build on `clientele.api`. A layer never imports one above it. For example, the HTTP backends raise `clientele.http.HTTPStatusError` and stream raw lines, and `clientele.api` turns those lines into return types. The runtime and the code generator (`cli`, `generators`) never import each other, and the runtime only imports its base dependencies. The contracts, and the reasons for them, are under `[tool.importlinter]` in `pyproject.toml`. If one breaks, change the import rather than the contract: move what you need down a layer, or pass it in from above.

Make sure you add to `CHANGELOG.md` and `docs/CHANGELOG.md` what changes you have made.

Make sure you add your name to `CONTRIBUTORS.md` as well!

### Making a pull request

Please push your changes up to a feature branch and make a new [pull request](https://github.com/phalt/clientele/compare) on GitHub.

Please add a description to the PR and some information about why the change is being made.

After a review, you might need to make more changes.

Once accepted, a core contributor will merge your changes!

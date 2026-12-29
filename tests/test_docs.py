"""
The code in README.md and docs/ must work as it is written.

`make test-docs` runs the examples against https://api.clientele.dev. These tests need no network. They check the
signatures, and the examples that `make test-docs` can't run or that a fake backend can answer.
"""

import ast
import asyncio
import pathlib
import re
import sys
import textwrap
import types
import typing

import pydantic
import pytest

from clientele import api, testing

REPO_ROOT = pathlib.Path(__file__).parents[1]
PAGES = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "docs").glob("*.md"))]
INJECTED = {"result", "response"}


def python_blocks(page: pathlib.Path) -> list[str]:
    # The language can have markers for the Run buttons, e.g. {.no-run}
    pattern = r"^( *)```python(?: \{[^}\n]*\})?\n(.*?)^\1```"
    blocks = re.findall(pattern, page.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(code) for _, code in blocks]


def is_client_call(decorator: ast.expr) -> bool:
    return (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in {"get", "post", "put", "patch", "delete", "query", "mutation", "websocket"}
    )


@pytest.mark.parametrize("page", [page for page in PAGES if page.name != "CHANGELOG.md"], ids=lambda page: page.name)
def test_injected_parameters_are_first(page):
    """Type checkers see the wrong signature if they aren't. See docs/injected-parameters.md."""
    wrong = []
    for code in python_blocks(page):
        if "❌" in code:
            continue
        try:
            tree = ast.parse(code)
        except SyntaxError:
            # Some blocks show only part of a file, e.g. `await` outside a function
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                map(is_client_call, node.decorator_list)
            ):
                names = [argument.arg for argument in node.args.args]
                injected = [argument.arg for argument in node.args.kwonlyargs if argument.arg in INJECTED]
                injected += [name for name in names if name in INJECTED]
                if names[: len(injected)] != injected:
                    wrong.append(node.name)
    assert wrong == []


def example(page: str, text: str, base_url: str) -> str:
    """The one block of a page that has `text`, changed to call a local server."""
    [code] = [code for code in python_blocks(REPO_ROOT / "docs" / page) if text in code]
    return code.replace("https://api.clientele.dev", base_url)


def test_reconfiguration_example(httpserver, monkeypatch):
    httpserver.expect_request("/users/123", headers={"Authorization": "Bearer secret"}).respond_with_json(
        {"id": 123, "name": "Ada"}
    )
    # The user's own settings, which the example imports
    settings = types.ModuleType("application.config")
    setattr(settings, "app_config", types.SimpleNamespace(url=httpserver.url_for(""), token="secret"))
    monkeypatch.setitem(sys.modules, "application", types.ModuleType("application"))
    monkeypatch.setitem(sys.modules, "application.config", settings)

    exec(example("api-configuration.md", "app.run()", "http://localhost:1"), {"__name__": "__main__"})

    httpserver.check_assertions()
    assert len(httpserver.log) == 1


async def finish(call: typing.Awaitable[typing.Any], client: api.APIClient) -> typing.Any:
    try:
        return await call
    finally:
        await client.aclose()


def test_testing_examples(monkeypatch):
    """The examples import a client of the reader."""

    class User(pydantic.BaseModel):
        id: int
        name: str

    class Error(pydantic.BaseModel):
        error: str

    client = api.APIClient(base_url="https://api.example.com")

    @client.get("/users/{user_id}", response_map={200: User, 404: Error})
    def get_user(result: User | Error, user_id: int) -> User | Error:
        return result

    @client.post("/users", response_map={201: User})
    def create_user(result: User, data: dict) -> User:
        return result

    module = types.ModuleType("my_api_client")
    vars(module).update(client=client, get_user=get_user, create_user=create_user)
    monkeypatch.setitem(sys.modules, "my_api_client", module)

    names: dict[str, typing.Any] = {}
    exec(example("api-testing.md", "def test_my_api", ""), names)
    names["test_my_api"]()
    exec(example("api-testing.md", "fetched = ", ""), {})
    exec(example("api-testing.md", "not_found(\n", ""), {})


def test_sse_testing_example():
    names: dict[str, typing.Any] = {}
    exec(example("api-testing.md", "def test_build_events", "http://localhost:1"), names)
    names["test_build_events"]()


def test_sse_examples():
    names: dict[str, typing.Any] = {"client": api.APIClient(base_url="https://api.example.com")}
    fake = testing.configure_client_for_testing(names["client"])
    exec(example("api-stream.md", "async def chat(", ""), names)
    exec(example("api-stream.md", "class TokenEvent(", ""), names)
    headers = {"content-type": "text/event-stream"}
    fake.queue_stream(
        "/chat",
        testing.ResponseFactory.sse('{"type": "delta", "text": "hi"}', '{"type": "new"}', "[DONE]"),
        headers=headers,
    )
    fake.queue_stream(
        "/builds/1/events",
        testing.ResponseFactory.sse({"event": "token", "data": {"text": "ok"}}, {"event": "done"}),
        headers=headers,
    )

    async def read_chat() -> list[typing.Any]:
        return [chunk async for chunk in await names["chat"](data={"prompt": "Hi"})]

    assert [chunk.text for chunk in asyncio.run(read_chat())] == ["hi"]
    token, done = names["build_events"](build_id=1)
    assert (token.data.text, done.event) == ("ok", "done")

"""The code in README.md and docs/ must work as it is written."""

import ast
import asyncio
import inspect
import pathlib
import re
import sys
import textwrap
import types
import typing

import pytest

from clientele import api, testing

REPO_ROOT = pathlib.Path(__file__).parents[1]
PAGES = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "docs").glob("*.md"))]
INJECTED = {"result", "response"}


def python_blocks(page: pathlib.Path) -> list[str]:
    blocks = re.findall(r"^( *)```python\n(.*?)^\1```", page.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(code) for _, code in blocks]


def is_client_call(decorator: ast.expr) -> bool:
    return (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in {"get", "post", "put", "patch", "delete", "query", "mutation"}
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
    return code.replace("https://api.example.com", base_url)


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


@pytest.mark.parametrize(
    "backend", ["HttpxHTTPBackend", "RequestsHTTPBackend", "AiohttpHTTPBackend", "NiquestsHTTPBackend"]
)
def test_http_backend_example(backend, httpserver):
    httpserver.expect_request("/users/1").respond_with_json({"id": 1})
    names: dict[str, typing.Any] = {}
    exec(example("api-http-backends.md", f"{backend}(\n", httpserver.url_for("")), names)

    if "get_user" not in names:
        client = api.APIClient(config=names["cfg"])
        assert client.request("GET", "/users/1", response_map={200: dict}) == {"id": 1}
        return
    for name in ("get_user", "get_user_async"):
        if name in names:
            result = names[name](user_id=1)
            if inspect.isawaitable(result):
                result = asyncio.run(finish(result, names["api"]))
            assert result == {"id": 1}


def test_fake_backend_example(capsys):
    exec(example("api-http-backends.md", "FakeHTTPBackend(default_response", ""), {})

    created, requests = capsys.readouterr().out.splitlines()
    assert created == "{'id': 123, 'created': True}"
    assert "'method': 'POST'" in requests


def test_custom_backend_example(httpserver):
    httpserver.expect_request("/lines").respond_with_data("a\nb\n", content_type="text/plain")
    names: dict[str, typing.Any] = {}
    exec(example("api-http-backends.md", "class MyBackend(", httpserver.url_for("").rstrip("/")), names)

    @names["client"].get("/lines", streaming_response=True)
    def lines(result: api.Stream[str]) -> api.Stream[str]:
        return result

    assert list(lines()) == ["a", "b"]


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


def test_llm_tools_examples(monkeypatch):
    books = types.ModuleType("books")
    names = vars(books)
    exec(example("api-llm-tools.md", "# books.py", "https://api.example.com"), names)
    monkeypatch.setitem(sys.modules, "books", books)
    for text in ("def is_in_stock(", "class NotFound(", "def tools_for(", "def list_genres(", "def summarise("):
        exec(example("api-llm-tools.md", text, ""), names)
    exec(example("api-llm-tools.md", "def test_create_order(", ""), names)
    names["test_create_order"]()

    assert list(inspect.signature(names["search_books"]).parameters) == ["q", "genre", "limit"]
    assert list(inspect.signature(names["list_genres"]).parameters) == []

    fake = testing.configure_client_for_testing(names["client"])
    fake.queue_response("/books/1", testing.ResponseFactory.ok({"id": 1, "title": "Dune", "in_stock": True}))
    fake.queue_response("/books/2", testing.ResponseFactory.not_found({"error": "No such book"}))
    fake.queue_response("/users/7/orders", testing.ResponseFactory.ok([{"id": 9, "status": "paid"}]))
    fake.queue_stream("/books/1/summary", ['{"text": "Sand"}\n{"text": "worms"}\n'])

    assert names["is_in_stock"](book_id=1) is True
    assert names["get_book"](book_id=2).error == "No such book"
    [my_orders] = names["tools_for"](user_id=7)
    assert list(inspect.signature(my_orders).parameters) == []
    assert my_orders()[0].id == 9
    assert names["summarise"](book_id=1) == "Sandworms"

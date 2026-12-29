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

import pydantic
import pytest

from clientele import api, cache, testing
from clientele.cache import decorator as cache_decorator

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
    return code.replace("https://api.example.com", base_url)


def test_several_hosts_example(httpserver):
    for party in ("a", "b"):
        httpserver.expect_request(
            f"/{party}/users/1", headers={"Authorization": f"Bearer token-{party}"}
        ).respond_with_json({"from": party})
    code = example("api-configuration.md", "client.using(party_a)", "")
    for party in ("a", "b"):
        code = code.replace(f"https://party-{party}.example.com", httpserver.url_for(f"/{party}"))
    names: dict[str, typing.Any] = {}
    exec(code, names)
    assert (names["user_from_a"], names["user_from_b"]) == ({"from": "a"}, {"from": "b"})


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


@pytest.mark.parametrize("page", ["README.md", "docs/index.md"])
def test_home_page_examples(page, httpserver, monkeypatch, capsys):
    """The blocks of the page build on each other, so they run in order, in one namespace."""
    monkeypatch.setattr(cache_decorator, "_default_backend", cache.MemoryBackend())
    httpserver.expect_request("/users", method="POST").respond_with_json({"id": 7, "name": "Ada"}, status=201)
    httpserver.expect_request("/pokemon/25").respond_with_json({"id": 25, "name": "pikachu"})
    names: dict[str, typing.Any] = {}
    pokemon = []
    for code in python_blocks(REPO_ROOT / page):
        code = re.sub(r"https://(api\.example\.com|pokeapi\.co/api/v2)", httpserver.url_for("").rstrip("/"), code)
        exec(code, names)
        if not pokemon:
            pokemon.append(names["get_pokemon"](id=25))

    assert repr(pokemon[0]) == "Pokemon(id=25, name='pikachu')"
    assert capsys.readouterr().out == "Created 7\n"


@pytest.mark.parametrize(
    "text, authorization",
    [("Bearer my-token", "Bearer my-token"), ("HttpxHTTPBackend(", "Basic dXNlcm5hbWU6cGFzc3dvcmQ=")],
)
def test_authentication_examples(text, authorization, httpserver):
    httpserver.expect_request("/me", headers={"Authorization": authorization}).respond_with_json({"id": 1})
    names: dict[str, typing.Any] = {}
    exec(example("api-authentication.md", text, httpserver.url_for("").rstrip("/")), names)
    assert names["client"].request("GET", "/me", response_map={200: dict}) == {"id": 1}


def test_cache_examples(httpserver):
    httpserver.expect_request("/users/123").respond_with_json({"id": 123})
    names: dict[str, typing.Any] = {}
    exec(example("api-cache.md", "# Sends a request", httpserver.url_for("").rstrip("/")), names)
    assert len(httpserver.log) == 1

    exec(example("api-cache.md", "cache_backend=", ""), names)
    assert names["client"].config.cache_backend.max_size == 1000


def test_retries_examples(httpserver):
    httpserver.expect_ordered_request("/status/503").respond_with_json({}, status=503)
    httpserver.expect_ordered_request("/status/503").respond_with_json({"ok": True})
    names: dict[str, typing.Any] = {}
    code = example("api-retries.md", "on_status=", "")
    exec(code.replace("https://httpbin.org", httpserver.url_for("").rstrip("/")), names)
    assert names["get_status"](status_code=503) == {"ok": True}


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
                result = asyncio.run(finish(result, names["client"]))
            assert result == {"id": 1}


def test_change_backend_example(httpserver):
    httpserver.expect_request("/users/1").respond_with_json({"id": 1})
    names: dict[str, typing.Any] = {}
    exec(example("api-http-backends.md", "from_config(config)", httpserver.url_for("").rstrip("/")), names)
    assert names["get_user"](user_id=1) == {"id": 1}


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


def test_websocket_examples():
    names: dict[str, typing.Any] = {}
    exec(example("api-websocket.md", "async def join_room(", "http://localhost:1"), names)
    fake = testing.configure_client_for_testing(names["client"])
    record = fake.queue_websocket("/rooms/general", [{"type": "joined", "author": "Ada"}])
    assert asyncio.run(names["talk"]()) == ["Ada"]
    assert record.sent == ['{"type":"say","text":"hi"}']

    exec(example("api-websocket.md", "def shout(", "http://localhost:1"), names)
    fake = testing.configure_client_for_testing(names["client"])
    record = fake.queue_websocket("/echo", ["HI"])
    assert names["shout"]("hi") == "HI"
    assert record.sent == ["HI"]

    exec(example("api-websocket.md", "def test_numbers(", "http://localhost:1"), names)
    names["test_numbers"]()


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

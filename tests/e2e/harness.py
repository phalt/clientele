"""
Drive a generated client the way a user does, and compare it with its OpenAPI document.

`generate_client` runs the real CLI. `ContractServer` is a real HTTP server that answers from the
document. `check_client` calls every generated function and returns each difference it finds.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import http.server
import importlib
import inspect
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import types
import typing
from urllib import parse

import pydantic
from werkzeug import formparser

from clientele import api
from clientele.cache.decorator import _extract_request_context
from tests.e2e.openapi import Document, Operation

RESERVED_ARGUMENTS = {"result", "response", "data"}
FORMS = ("application/x-www-form-urlencoded", "multipart/form-data")


def run(command: list[str], cwd: pathlib.Path, **environment: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, **environment}
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=300)


def run_cli(*args: str, cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return run([sys.executable, "-m", "clientele.cli", *args], cwd=cwd)


def generate_client(spec: pathlib.Path, directory: pathlib.Path, *options: str) -> pathlib.Path:
    """Run `clientele start-api` on a spec and return the generated package's directory."""
    # Import names must be unique, because every client in a test run shares sys.modules
    output = directory / f"generated_{re.sub(r'[^a-z0-9]', '_', spec.stem.lower())}{len(options)}"
    completed = run_cli("start-api", "-f", str(spec), "-o", str(output), "--regen", *options, cwd=directory)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return output


@contextlib.contextmanager
def import_client(package: pathlib.Path) -> typing.Iterator[types.ModuleType]:
    """Import a generated package's `client` module, and forget the package afterwards."""
    sys.path.insert(0, str(package.parent))
    importlib.invalidate_caches()
    try:
        yield importlib.import_module(f"{package.name}.client")
    finally:
        sys.path.remove(str(package.parent))
        for name in [n for n in sys.modules if n == package.name or n.startswith(f"{package.name}.")]:
            del sys.modules[name]


@dataclasses.dataclass(frozen=True)
class Request:
    operation: Operation | None
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes


class ContractServer:
    """An HTTP server that answers each documented operation with a sample of its success response."""

    def __init__(self, document: Document) -> None:
        self.document = document
        self.optional = True
        # Answer with the stream of an operation, and not with its other content
        self.streaming = False
        # One loop for all async calls, because an HTTP client can't be used from another one
        self.loop = asyncio.new_event_loop()
        self.requests: list[Request] = []
        contract = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_request(self) -> None:
                contract._respond(self)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_request

            def log_message(self, format: str, *args: typing.Any) -> None:
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def __enter__(self) -> ContractServer:
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.close()

    def success_body(self, operation: Operation) -> tuple[int, typing.Any, bool]:
        """The status, JSON value and "has a JSON body" flag this server sends for an operation."""
        success = self.document.success_response(operation)
        if success is None:
            return 200, None, False
        status, response = success
        schema = self.document.json_schema(response)
        if schema is None:
            return status, None, False
        return status, self.document.sample(schema, optional=self.optional), True

    def stream_body(self, operation: Operation) -> tuple[str, str, list[typing.Any]]:
        """The media type and text of the stream this server sends, with one item of each kind, and their values."""
        stream = self.document.stream(operation)
        assert stream is not None
        media_type, media = stream
        kinds = self.document.stream_items(media["itemSchema"])
        if media_type != "text/event-stream":
            values = [self.document.sample(kind, optional=self.optional) for kind in kinds]
            return media_type, "".join(f"{json.dumps(value)}\n" for value in values), values
        events = [self.document.sample_event(kind, optional=self.optional) for kind in kinds]
        text = "".join("".join(f"{k}: {v}\n" for k, v in fields.items()) + "\n" for fields, _ in events)
        if sentinel := media.get("x-speakeasy-sse-sentinel"):
            text += f"data: {sentinel}\n\n"
        return media_type, text, [{"event": f.get("event", "message"), "data": value} for f, value in events]

    def _respond(self, handler: http.server.BaseHTTPRequestHandler) -> None:
        url = parse.urlsplit(handler.path)
        body = handler.rfile.read(int(handler.headers.get("Content-Length", 0)))
        operation = self.document.find_operation(handler.command, parse.unquote(url.path))
        query = parse.parse_qs(url.query, keep_blank_values=True)
        self.requests.append(Request(operation, handler.command, url.path, query, dict(handler.headers), body))

        content_type = "application/json"
        if operation and self.streaming:
            status, has_body = 200, True
            content_type, text, _ = self.stream_body(operation)
            payload = text.encode()
        else:
            status, value, has_body = self.success_body(operation) if operation else (404, None, False)
            payload = json.dumps(value).encode() if has_body else b""
        handler.send_response(status)
        if has_body:
            handler.send_header("Content-Type", content_type)
        if status != 204:
            handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)


def _shape(path: str) -> str:
    """A path template without its parameter names, which the generator may rename."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def _wire_text(value: typing.Any) -> list[str]:
    """How a sampled query value must look in the URL (`style: form`, `explode: true`)."""
    if isinstance(value, list):
        return [text for item in value for text in _wire_text(item)]
    if isinstance(value, bool):
        return ["true" if value else "false"]
    return [str(value)]


def _dump(value: typing.Any) -> typing.Any:
    if isinstance(value, pydantic.BaseModel):
        return value.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return pydantic.TypeAdapter(typing.Any).dump_python(value, mode="json", by_alias=True, exclude_unset=True)


def generated_functions(module: types.ModuleType) -> list[typing.Callable[..., typing.Any]]:
    return [
        value
        for value in vars(module).values()
        if isinstance(value, types.FunctionType) and value.__module__ == module.__name__
    ]


def _contains(sent: typing.Any, expected: typing.Any) -> bool:
    """
    True if a request body has everything it should.

    It can have more, because clientele sends unset optional properties with their defaults (#276).
    """
    if isinstance(sent, dict) and isinstance(expected, dict):
        return all(key in sent and _contains(sent[key], value) for key, value in expected.items())
    if isinstance(sent, list) and isinstance(expected, list):
        return len(sent) == len(expected) and all(map(_contains, sent, expected))
    return sent == expected and type(sent) is type(expected)


class _Mismatch(Exception):
    pass


def _build_arguments(
    function: typing.Callable[..., typing.Any], operation: Operation, template: str, document: Document, optional: bool
) -> tuple[dict[str, typing.Any], dict[str, typing.Any], typing.Any]:
    """The call's arguments, plus the query values and JSON body the server must receive."""
    hints = typing.get_type_hints(function, include_extras=True)

    def convert(name: str, value: typing.Any) -> typing.Any:
        try:
            return pydantic.TypeAdapter(hints[name]).validate_python(value)
        except pydantic.ValidationError as error:
            raise _Mismatch(f"argument {name!r} rejects a valid value: {error.errors()[0]['msg']}") from error

    arguments: dict[str, typing.Any] = {}
    # Path parameters keep their position in the template, whatever name they are given
    python_names = re.findall(r"\{([^}]+)\}", template)
    api_names = re.findall(r"\{([^}]+)\}", operation.path)
    definitions = {p["name"]: p for p in operation.parameters_in("path")}
    for python_name, api_name in zip(python_names, api_names):
        definition = definitions.get(api_name)
        if definition is None:
            # The document doesn't define this parameter, but the caller can still pass it
            arguments[python_name] = "text"
            continue
        if python_name not in hints:
            raise _Mismatch(f"path parameter {api_name!r} has no argument")
        arguments[python_name] = convert(python_name, document.sample(definition.get("schema", {})))

    by_api_name = {}
    for name, hint in hints.items():
        aliases = [meta.alias for meta in getattr(hint, "__metadata__", ()) if hasattr(meta, "alias")]
        by_api_name[aliases[0] if aliases else name] = name
    query = {}
    for parameter in operation.parameters_in("query"):
        required = parameter.get("required", False)
        if not required and not optional:
            continue
        api_name = parameter["name"]
        python_name = by_api_name.get(api_name)
        if python_name is None or python_name in RESERVED_ARGUMENTS | {"return"}:
            raise _Mismatch(f"query parameter {api_name!r} has no argument")
        value = document.sample(parameter.get("schema", {}))
        arguments[python_name] = convert(python_name, value)
        query[api_name] = _wire_text(value)

    body = None
    documented = document.request_body(operation)
    if documented is not None and operation.method in ("post", "put", "patch"):
        if "data" not in hints:
            raise _Mismatch("the request body has no `data` argument")
        media_type, schema = documented
        body = document.sample(schema, optional=optional)
        if not _is_json(media_type) and media_type not in FORMS:
            # The caller encodes any other content
            body = "text"
        arguments["data"] = convert("data", body)
    return arguments, query, body


def _is_json(media_type: str) -> bool:
    return "json" in media_type or "*" in media_type


def _form_text(value: typing.Any) -> list[str]:
    """How a sampled property must look in a form: a list is repeated, and an object is JSON."""
    if isinstance(value, list):
        return [text for item in value for text in _form_text(item)]
    return [value if isinstance(value, str) else json.dumps(value)]


def _check_body(request: Request, media_type: str, expected: typing.Any) -> None:
    sent_type = {name.lower(): value for name, value in request.headers.items()}.get("content-type", "")
    sent: typing.Any
    if _is_json(media_type):
        media_type, sent = "application/json", json.loads(request.body or b"null")
    elif media_type in FORMS:
        environ = {
            "CONTENT_TYPE": sent_type,
            "CONTENT_LENGTH": str(len(request.body)),
            "wsgi.input": io.BytesIO(request.body),
        }
        _, form, files = formparser.parse_form_data(environ)
        sent = {**form.to_dict(flat=False), **{name: [f.read().decode() for f in fs] for name, fs in files.lists()}}
        expected = {name: text for name, value in expected.items() if value is not None and (text := _form_text(value))}
        # An empty form has no parts, so it has no boundary to check
        if not expected and not request.body:
            return
    else:
        sent = request.body.decode()
    if not sent_type.startswith(media_type):
        raise _Mismatch(f"the content type was {sent_type}, not {media_type}")
    if not _contains(sent, expected):
        raise _Mismatch(f"the body was {json.dumps(sent)}, not {json.dumps(expected)}")


def _check_call(
    function: typing.Callable[..., typing.Any], operation: Operation, template: str, server: ContractServer
) -> None:
    arguments, query, body = _build_arguments(function, operation, template, server.document, server.optional)
    server.requests.clear()
    try:
        result = function(**arguments)
        if inspect.isawaitable(result):
            result = server.loop.run_until_complete(result)
        if server.streaming:
            result = _read_stream(result, server)
    except Exception as error:
        raise _Mismatch(f"the call failed: {type(error).__name__}: {str(error).splitlines()[:1]}") from error

    request = server.requests[-1]
    if request.operation != operation:
        raise _Mismatch(f"the request went to {request.method} {request.path}")
    if request.query != query:
        raise _Mismatch(f"the query was {request.query}, not {query}")
    if body is not None:
        documented = server.document.request_body(operation)
        assert documented is not None
        _check_body(request, documented[0], body)

    if server.streaming:
        _check_items(result, server.stream_body(operation)[2])
        return
    _, expected, has_body = server.success_body(operation)
    if has_body and _dump(result) != expected:
        raise _Mismatch(f"the result was {json.dumps(_dump(result))}, not {json.dumps(expected)}")


def _read_stream(stream: typing.Any, server: ContractServer) -> list[typing.Any]:
    async def read() -> list[typing.Any]:
        return [item async for item in stream]

    return server.loop.run_until_complete(read()) if isinstance(stream, api.AsyncStream) else list(stream)


def _check_items(items: list[typing.Any], expected: list[typing.Any]) -> None:
    received = []
    for item, value in zip(items, expected):
        if isinstance(item, (api.ServerSentEvent, api.SSEEvent)):
            received.append({"event": item.event, "data": _dump(item.data)})
        else:
            received.append(_dump(item))
            if isinstance(value, dict) and value.keys() == {"event", "data"}:
                # The function gives only the data of each event
                expected = [each["data"] if each is value else each for each in expected]
    if len(items) != len(expected) or received != expected:
        raise _Mismatch(f"the items were {items}, not {json.dumps(expected)}")


def _is_stream_function(function: typing.Callable[..., typing.Any]) -> bool:
    return typing.get_origin(typing.get_type_hints(function)["result"]) in (api.Stream, api.AsyncStream)


def check_client(module: types.ModuleType, server: ContractServer) -> dict[str, str]:
    """
    Call every generated function against the server.

    Returns the first difference for each documented operation that doesn't behave as documented.
    Each operation is tried with every optional value, and then with only the required ones.
    """
    functions: dict[tuple[str, str], list[typing.Any]] = collections.defaultdict(list)
    for function in generated_functions(module):
        template, method = _extract_request_context(function)
        if template is not None and method is not None:
            functions[(method.lower(), _shape(template))].append((function, template))

    problems: dict[str, str] = {}
    for operation in server.document.operations:
        found = functions.get((operation.method, _shape(operation.path)))
        if not found:
            problems[operation.label] = "no function calls this operation"
            continue
        # An operation that answers with a stream has a function for it, and one more if it has other content too
        has_stream = server.document.stream(operation) is not None
        kinds = [False] * (not has_stream or server.document.has_other_content(operation)) + [True] * has_stream
        if has_stream and [_is_stream_function(function) for function, _ in found] != kinds:
            problems[operation.label] = f"the functions are {[function.__name__ for function, _ in found]}"
            continue
        for server.streaming, (function, template) in zip(kinds, found):
            for server.optional in (True, False):
                try:
                    _check_call(function, operation, template, server)
                except _Mismatch as mismatch:
                    problems[operation.label] = str(mismatch)
                    break
    return problems

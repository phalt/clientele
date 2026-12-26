"""An OpenAPI document is data. Nothing in it may become code in the generated client."""

import ast
import json
import pathlib

import pytest

from clientele import cli
from clientele.generators.api.generator import APIGenerator

CALL = "PWNED.run()"
PAYLOADS = [CALL, f'" + {CALL} + "', f"' + {CALL} + '", f'"""\n{CALL}\n"""', f"x]\n{CALL}\n["]


def _document(payload: str, where: str) -> dict:
    def at(place: str, value: str) -> str:
        return payload if place == where else value

    return {
        "openapi": "3.0.0",
        "info": {"title": "Untrusted", "version": "1"},
        "servers": [{"url": at("server", "https://api.example.com")}],
        "paths": {
            "/things": {
                "get": {
                    "operationId": at("operation", "get_things"),
                    "summary": at("summary", "Things"),
                    "parameters": [
                        {"name": "q", "in": "query", "schema": {"type": at("query type", "string")}},
                        {"name": "X-Thing", "in": "header", "schema": {"type": at("header type", "string")}},
                    ],
                    "responses": {
                        "200": {"description": "OK", "content": {"application/json": {"schema": {"type": "object"}}}}
                    },
                }
            }
        },
        "components": {
            "schemas": {
                "Thing": {"type": "object", "properties": {"name": {"type": at("property type", "string")}}},
                "Things": {"type": "array", "items": {"type": at("item type", "string")}},
                "Either": {"oneOf": [{"type": at("union type", "string")}, {"type": "integer"}]},
                "Colour": {"type": "string", "enum": [at("enum value", "red")]},
            }
        },
    }


def _runs_payload(source: str) -> bool:
    """True if the payload is code, or is in an annotation as text, which pydantic evaluates."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id == "PWNED":
            return True
        annotation = getattr(node, "annotation", None)
        if annotation is not None and CALL in ast.unparse(annotation):
            return True
    return False


@pytest.mark.parametrize("payload", PAYLOADS)
@pytest.mark.parametrize(
    "where",
    [
        "server",
        "operation",
        "summary",
        "query type",
        "header type",
        "property type",
        "item type",
        "union type",
        "enum value",
    ],
)
def test_document_text_never_becomes_code(tmp_path: pathlib.Path, where: str, payload: str) -> None:
    file = tmp_path / "openapi.json"
    file.write_text(json.dumps(_document(payload, where)))
    output = tmp_path / "client"

    spec = cli._load_openapi_spec(file=str(file))
    APIGenerator(spec=spec, output_dir=str(output), asyncio=False, regen=True, url=None, file=str(file)).generate()

    for module in ("client.py", "schemas.py", "config.py"):
        assert not _runs_payload((output / module).read_text()), module

"""
Put code in every place of the test documents, one at a time, and look for it in the generated clients.

`test_untrusted_documents.py` has the places that were unsafe. This finds new ones: a template that
writes text without escaping it fails here, if a document in `tests/e2e/specs` uses that text.
"""

import ast
import copy
import json
import pathlib
import shutil
import typing

import pytest
import yaml

from clientele import cli
from clientele.generators.api import clients, generator, writer
from clientele.generators.shared import schemas

SPECS = sorted((pathlib.Path(__file__).parents[2] / "e2e" / "specs").iterdir())
CALL = "PWNED.run()"
# As an expression, out of a string in double or single quotes, and as a statement of its own
PAYLOADS = [CALL, f'" + {CALL} + "', f"' + {CALL} + '", f'"""\n{CALL}\n"""', f"\n{CALL}\n"]

# The names that OpenAPI gives a meaning to. The documents choose all others.
OPENAPI_NAMES = frozenset(
    """
    additionalProperties allOf anyOf components const content default deprecated description discriminator enum
    exclusiveMaximum exclusiveMinimum format get header in info items mapping maximum maxItems maxLength minimum
    minItems minLength multipleOf name nullable oneOf openapi operationId parameters path patch paths pattern post
    properties propertyName put query $ref requestBodies requestBody required responses schema schemas servers
    summary title type url version
    """.split()
)

Place = tuple[typing.Union[str, int], ...]


def _load(spec: pathlib.Path) -> dict:
    # JSON has the same types for the document as the generator uses, e.g. no dates
    document = json.loads(json.dumps(yaml.safe_load(spec.read_text(encoding="utf-8")), default=str))
    return {"servers": [{"url": "https://api.example.com"}], **document}


def _places(node: typing.Any, path: Place = ()) -> typing.Iterator[tuple[str, Place]]:
    """Every name and every value in a document."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield "name", (*path, key)
            yield from _places(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _places(value, (*path, index))
    else:
        yield "value", path


def _attack(document: dict, kind: str, path: Place, payload: str) -> dict:
    attacked = copy.deepcopy(document)
    parent: typing.Any = attacked
    for step in path[:-1]:
        parent = parent[step]
    if kind == "value":
        parent[path[-1]] = payload
    else:
        items = [(payload if key == path[-1] else key, value) for key, value in parent.items()]
        parent.clear()
        parent.update(items)
    return attacked


def _has_payload(source: str) -> bool:
    """True if the payload is code, or broke the code, or is text in an annotation, which pydantic evaluates."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "PWNED":
            return True
        for annotation in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            if annotation is not None and _has_payload_as_forward_reference(annotation):
                return True
    return False


def _has_payload_as_forward_reference(node: ast.AST) -> bool:
    # Text in `Literal[...]`, and in a call such as `Query(alias=...)`, is only text
    if isinstance(node, ast.Call) or (isinstance(node, ast.Subscript) and "Literal" in ast.unparse(node.value)):
        return False
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and "PWNED.run" in node.value:
        return True
    return any(_has_payload_as_forward_reference(child) for child in ast.iter_child_nodes(node))


def _attacks() -> typing.Iterator[tuple[str, dict, str, Place]]:
    """One attack on each kind of place, e.g. the `type` of a query parameter, and the `type` of a property."""
    seen = set()
    for spec in SPECS:
        document = _load(spec)
        for kind, path in _places(document):
            # Names that the document chose, and positions in a list, don't make a new kind of place
            shape = (kind, tuple(step if step in OPENAPI_NAMES else "*" for step in path))
            if shape not in seen:
                seen.add(shape)
                yield spec.name, document, kind, path


def test_no_place_in_a_document_can_hold_code(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        generator.APIGenerator, "format_client", lambda self: None
    )  # slow, and doesn't change the meaning
    for module in (clients, generator, schemas):
        monkeypatch.setattr(module.console, "quiet", True)
    file, output = tmp_path / "openapi.json", tmp_path / "client"
    unsafe, generated = [], 0

    for name, document, kind, path in _attacks():
        for payload in PAYLOADS:
            file.write_text(json.dumps(_attack(document, kind, path, payload)))
            writer._file_buffers.clear()
            shutil.rmtree(output, ignore_errors=True)
            try:
                spec = cli._load_openapi_spec(file=str(file))
                generator.APIGenerator(
                    spec=spec, output_dir=str(output), asyncio=False, regen=True, url=None, file=None, limits=True
                ).generate()
            except Exception:
                writer._file_buffers.clear()
                continue  # The document isn't valid any more, so there is no client
            generated += 1
            for module in ("client.py", "schemas.py", "config.py"):
                if _has_payload((output / module).read_text(encoding="utf-8")):
                    unsafe.append((name, "/".join(map(str, path)), kind, payload, module))

    assert unsafe == []
    assert generated > 1000  # If not, most attacks made a document that isn't valid, and proved nothing

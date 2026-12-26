"""
Every documented operation, called through a generated client against a real HTTP server.

Each document in `specs/` covers one way that a generated client can differ from its document. The
example and real-world documents check that nothing else does.

`KNOWN_GAPS` lists the operations that clientele doesn't support yet. The test also fails when a gap
is closed, so the list can't go out of date.
"""

import collections
import pathlib
import sys

import pytest

from clientele import http
from tests.e2e import harness
from tests.e2e.openapi import Document

REPO_ROOT = pathlib.Path(__file__).parents[2]

SKIPPED = {
    "google.yaml",  # The same document as medium.yaml
    "complex_api.yaml",  # Not valid: it defines path parameters that aren't in its paths
}

SPECS = sorted(
    path
    for pattern in (
        "tests/e2e/specs/*",
        "tests/fixtures/*.yaml",
        "tests/fixtures/openapi_examples/*.json",
        "tests/fixtures/realworld/*.yaml",
        "tests/fixtures/regression/*",
        "example_openapi_specs/*",
        "server_examples/*/openapi.*",
    )
    for path in REPO_ROOT.glob(pattern)
    if path.stat().st_size and path.name not in SKIPPED
)

NOT_JSON = "the request body isn't JSON"
DECIMAL_AS_TEXT = '"1.5"'

# For each document: how many operations have each problem
KNOWN_GAPS: dict[str, dict[str, int]] = {
    "tests/fixtures/openapi_examples/uspto.json": {NOT_JSON: 1},
    "tests/fixtures/realworld/ably.yaml": {NOT_JSON: 1},
    "tests/fixtures/realworld/twilio.yaml": {NOT_JSON: 60},
    # `type: number, format: decimal` is a Decimal, which pydantic writes to JSON as a string
    "example_openapi_specs/best.json": {DECIMAL_AS_TEXT: 4},
}


def _name(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


@pytest.mark.parametrize("spec", SPECS, ids=_name)
def test_generated_client_matches_its_document(spec, tmp_path):
    package = harness.generate_client(spec, tmp_path)
    document = Document.load(spec)

    with harness.ContractServer(document) as server, harness.import_client(package) as module:
        module.client.configure(config=type(module.client.config)(base_url=server.url))
        problems = harness.check_client(module, server)

    gaps = KNOWN_GAPS.get(_name(spec), {})
    found = collections.Counter(
        next((gap for gap in gaps if gap in problem), f"{operation}: {problem}")
        for operation, problem in problems.items()
    )
    assert found == gaps


def test_async_client_matches_its_document(tmp_path):
    package = harness.generate_client(REPO_ROOT / "tests/e2e/specs/parameter_names.yaml", tmp_path, "--asyncio")
    document = Document.load(REPO_ROOT / "tests/e2e/specs/parameter_names.yaml")

    with harness.ContractServer(document) as server, harness.import_client(package) as module:
        module.client.configure(config=type(module.client.config)(base_url=server.url))
        assert harness.check_client(module, server) == {}


@pytest.mark.parametrize("output", ["pkg", "pkg/", "nested/pkg", "nested/pkg/", "./pkg", "./pkg/"])
def test_client_can_be_imported_from_every_output_path(output, tmp_path):
    spec = REPO_ROOT / "server_examples/fastapi/openapi.json"
    completed = harness.run_cli("start-api", "-f", str(spec), "-o", output, cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr

    module = ".".join(part for part in output.split("/") if part not in ("", "."))
    imported = harness.run([sys.executable, "-c", f"import {module}.client"], cwd=tmp_path)
    assert imported.returncode == 0, imported.stderr


@pytest.mark.parametrize("version", ["1.0", "2026-01-02"])
def test_unquoted_yaml_version(version, tmp_path):
    spec = tmp_path / "spec.yaml"
    spec.write_text(f"openapi: 3.0.3\ninfo: {{title: Versions, version: {version}}}\npaths: {{}}\n")

    package = harness.generate_client(spec, tmp_path)

    assert f"API VERSION: {version}" in (package / "MANIFEST.md").read_text()


def test_document_is_read_as_utf_8(tmp_path):
    spec = tmp_path / "spec.yaml"
    spec.write_text('openapi: 3.0.3\ninfo: {title: Café, version: "1"}\npaths: {}\n', encoding="utf-8")

    # A locale whose encoding isn't UTF-8, as on many Windows computers
    ascii_locale = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0", "PYTHONIOENCODING": "utf-8"}
    command = [sys.executable, "-m", "clientele.cli", "start-api", "-f", str(spec), "-o", "client"]
    completed = harness.run(command, cwd=tmp_path, **ascii_locale)

    assert completed.returncode == 0, completed.stderr


def test_undocumented_and_default_errors_raise(httpserver, tmp_path):
    package = harness.generate_client(REPO_ROOT / "tests/e2e/specs/default_response.yaml", tmp_path)
    httpserver.expect_request("/default-error").respond_with_json({"message": "broken"}, status=500)
    httpserver.expect_oneshot_request("/range-errors").respond_with_json({"resource": "pet"}, status=404)
    httpserver.expect_oneshot_request("/range-errors").respond_with_json({"message": "busy"}, status=503)

    with harness.import_client(package) as module:
        module.client.configure(config=type(module.client.config)(base_url=httpserver.url_for("")))

        with pytest.raises(http.HTTPStatusError) as caught:
            module.default_error()
        assert caught.value.response.json() == {"message": "broken"}

        assert module.range_errors() == module.schemas.Missing(resource="pet")
        with pytest.raises(http.APIException, match="Unexpected status code 503"):
            module.range_errors()


def test_null_is_not_an_enum_member(tmp_path):
    package = harness.generate_client(REPO_ROOT / "tests/e2e/specs/enums.yaml", tmp_path)

    with harness.import_client(package) as module:
        assert list(module.schemas.Nullable) == ["a", "b"]

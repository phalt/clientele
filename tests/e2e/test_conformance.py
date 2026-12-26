"""
Every documented operation, called through a generated client against a real HTTP server.

Each document in `specs/` covers one way that a generated client can differ from its document.
"""

import pathlib
import sys

import pytest

from tests.e2e import harness
from tests.e2e.openapi import Document

REPO_ROOT = pathlib.Path(__file__).parents[2]

SPECS = sorted(
    path
    for pattern in (
        "tests/e2e/specs/*",
        "server_examples/*/openapi.*",
    )
    for path in REPO_ROOT.glob(pattern)
    if path.stat().st_size
)


def _name(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


@pytest.mark.parametrize("spec", SPECS, ids=_name)
def test_generated_client_matches_its_document(spec, tmp_path):
    package = harness.generate_client(spec, tmp_path)
    document = Document.load(spec)

    with harness.ContractServer(document) as server, harness.import_client(package) as module:
        module.client.configure(config=type(module.client.config)(base_url=server.url))
        assert harness.check_client(module, server) == {}


def test_async_client_matches_its_document(tmp_path):
    package = harness.generate_client(REPO_ROOT / "server_examples/fastapi/openapi.json", tmp_path, "--asyncio")
    document = Document.load(REPO_ROOT / "server_examples/fastapi/openapi.json")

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

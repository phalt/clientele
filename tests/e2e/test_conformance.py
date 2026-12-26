"""
Every documented operation, called through a generated client against a real HTTP server.

Each document in `specs/` covers one way that a generated client can differ from its document.
"""

import pathlib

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

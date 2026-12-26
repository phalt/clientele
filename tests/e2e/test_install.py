"""
Build the wheel, install it the way a user does, and use it.

The other tests run from the source tree with every development dependency, so they can't see a
missing dependency or a template that isn't in the wheel. These need `uv` and network access, so they
only run with `-m install`.
"""

import json
import pathlib
import subprocess

import pytest

from tests.e2e import harness
from tests.e2e.openapi import Document

pytestmark = pytest.mark.install

REPO_ROOT = pathlib.Path(__file__).parents[2]
SPEC = REPO_ROOT / "tests/fixtures/openapi_examples/petstore.json"

# Imports every module that must work without an extra
IMPORT_RUNTIME = """
import importlib, pkgutil
import clientele

optional = ("clientele.cli", "clientele.generators", "clientele.mypy", "clientele.http.aiohttp_backend",
            "clientele.http.requests_backend", "clientele.http.niquests_backend", "clientele.http.websocket_engine")
for module in pkgutil.walk_packages(clientele.__path__, "clientele.", onerror=lambda name: None):
    if not module.name.startswith(optional):
        importlib.import_module(module.name)
"""


def _uv(*args: str) -> None:
    completed = harness.run(["uv", *args], cwd=REPO_ROOT)
    assert completed.returncode == 0, completed.stderr


@pytest.fixture(scope="module")
def wheel(tmp_path_factory) -> pathlib.Path:
    directory = tmp_path_factory.mktemp("wheel")
    _uv("build", "--wheel", "--out-dir", str(directory))
    return next(directory.glob("*.whl"))


@pytest.fixture(scope="module")
def install(wheel, tmp_path_factory):
    def _install(extra: str = "") -> pathlib.Path:
        environment = tmp_path_factory.mktemp("environment") / "venv"
        _uv("venv", str(environment))
        _uv("pip", "install", "--python", str(environment), f"clientele{extra} @ {wheel.as_uri()}")
        return environment / "bin"

    return _install


def test_generate_with_the_cli_and_use_the_client_without_it(install, tmp_path):
    with_cli, runtime_only = install("[cli]"), install()

    def run(command: list[str], **environment: str) -> subprocess.CompletedProcess[str]:
        completed = harness.run(command, cwd=tmp_path, **environment)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return completed

    run([str(with_cli / "clientele"), "start-api", "-f", str(SPEC), "-o", "petstore/"])
    run([str(with_cli / "clientele"), "start-api", "-o", "scaffold/"])

    python = str(runtime_only / "python")
    run([python, "-c", IMPORT_RUNTIME])
    run([python, "-c", "import scaffold.client"])

    document = Document.load(SPEC)
    with harness.ContractServer(document) as server:
        code = "from petstore import client; print(client.list_pets().model_dump_json(exclude_unset=True))"
        completed = run([python, "-c", code], PETSTORE_BASE_URL=server.url)
        _, expected, _ = server.success_body(document.operations[0])
    assert json.loads(completed.stdout) == expected


def test_cli_without_its_extra_says_what_to_install(install, tmp_path):
    completed = harness.run([str(install() / "clientele"), "version"], cwd=tmp_path)
    assert completed.returncode == 1
    assert "pip install 'clientele[cli]'" in completed.stdout


def test_websocket_engine_with_its_extra(install, tmp_path):
    python = str(install("[ws]") / "python")
    completed = harness.run([python, "-c", "import clientele.http.websocket_engine"], cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr

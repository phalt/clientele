import contextlib
import importlib
import itertools
import json
import pathlib
import sys
import types
import typing

import pytest

from clientele import cli
from clientele.generators.api import generator

_numbers = itertools.count()


@contextlib.contextmanager
def _import_path(directory: pathlib.Path) -> typing.Iterator[None]:
    sys.path.insert(0, str(directory))
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path.remove(str(directory))


@pytest.fixture
def generate(tmp_path: pathlib.Path) -> typing.Iterator[typing.Callable[..., types.ModuleType]]:
    """Generate a client from a document, as the CLI does, and import its `client` module."""
    packages = []

    def _generate(
        document: dict, asyncio: bool = False, base_class: str | None = None, limits: bool = False
    ) -> types.ModuleType:
        name = f"generated_from_document_{next(_numbers)}"
        packages.append(name)
        file = tmp_path / f"{name}.json"
        file.write_text(json.dumps(document), encoding="utf-8")
        generator.APIGenerator(
            spec=cli._load_openapi_spec(file=str(file)),
            output_dir=str(tmp_path / name),
            asyncio=asyncio,
            regen=True,
            url=None,
            file=str(file),
            base_class=base_class,
            limits=limits,
        ).generate()
        with _import_path(tmp_path):
            return importlib.import_module(f"{name}.client")

    yield _generate
    for module in [m for m in sys.modules if m.partition(".")[0] in packages]:
        del sys.modules[module]

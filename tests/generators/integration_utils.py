"""Shared utilities for generator integration tests."""

from __future__ import annotations

from pathlib import Path

import cicerone

from clientele.generators.shared import utils

# Path to example OpenAPI specs directory
EXAMPLE_SPECS_DIR = Path(__file__).parents[2] / "example_openapi_specs"


def load_spec(spec_filename: str):
    """
    Load an OpenAPI spec from the example_openapi_specs directory.

    Args:
        spec_filename: Name of the spec file (e.g., 'simple.json', 'best.json')

    Returns:
        Loaded OpenAPI Spec object
    """
    spec_path = EXAMPLE_SPECS_DIR / spec_filename
    return cicerone.parse_file(str(spec_path))


def get_spec_path(spec_filename: str) -> Path:
    """
    Get the full path to a spec file in the example_openapi_specs directory.

    Args:
        spec_filename: Name of the spec file (e.g., 'simple.json', 'best.json')

    Returns:
        Path object pointing to the spec file
    """
    return EXAMPLE_SPECS_DIR / spec_filename


def schema(definition: dict) -> cicerone.Schema:
    """A schema, from what a document has."""
    return cicerone.Schema.model_validate(definition)


def schemas(definitions: dict[str, dict]) -> dict[str, cicerone.Schema | bool]:
    return {name: schema(definition) for name, definition in definitions.items()}


def document(definition: dict, version: str = "3.1.0") -> cicerone.OpenAPI:
    """A document, with the fields that each document must have."""
    return cicerone.parse_dict({"openapi": version, "info": {"title": "API", "version": "1"}, **definition})


def python_type(definition: dict) -> str:
    return utils.get_type(schema(definition), document({"components": {"schemas": {"Pet": {"type": "object"}}}}))

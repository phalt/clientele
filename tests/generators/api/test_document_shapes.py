"""The code that the generator writes for documents that use the less common parts of OpenAPI."""

import pytest
from click.testing import CliRunner

from clientele import cli
from clientele.generators.api.generator import APIGenerator
from tests.generators.integration_utils import document, python_type

RESPONSES = {"200": {"description": "OK"}}


@pytest.fixture
def generate(tmp_path):
    """Generate a client, and return the code of client.py and schemas.py."""

    def run(definition: dict, version: str = "3.1.0") -> tuple[str, str]:
        output_dir = tmp_path / "generated"
        APIGenerator(
            spec=document(definition, version),
            output_dir=str(output_dir),
            asyncio=False,
            regen=True,
            url=None,
            file="api.json",
        ).generate()
        return (output_dir / "client.py").read_text(), (output_dir / "schemas.py").read_text()

    return run


def body(schema: dict | bool) -> dict:
    return {"200": {"description": "OK", "content": {"application/json": {"schema": schema}}}}


def query(name: str, **schema) -> dict:
    return {"name": name, "in": "query", "required": True, "schema": schema}


def test_the_parameter_of_an_operation_replaces_the_one_of_its_path(generate):
    client, _ = generate(
        {
            "paths": {
                "/a": {
                    "parameters": [query("q", type="string"), query("shared", type="boolean")],
                    "get": {
                        "operationId": "get_a",
                        "parameters": [query("q", type="integer")],
                        "responses": RESPONSES,
                    },
                }
            }
        }
    )
    assert "q: int, shared: bool" in client


def test_a_path_that_is_a_reference(generate):
    client, _ = generate(
        {
            "paths": {"/a": {"$ref": "#/components/pathItems/A"}},
            "components": {"pathItems": {"A": {"get": {"operationId": "get_a", "responses": RESPONSES}}}},
        }
    )
    assert '@client.get("/a")' in client


def test_a_reference_to_part_of_another_schema(generate):
    _, schemas = generate(
        {
            "paths": {},
            "components": {
                "schemas": {
                    "A": {"type": "object", "properties": {"z": {"$ref": "#/components/schemas/B/properties/z"}}},
                    "B": {
                        "type": "object",
                        "properties": {"z": {"type": "integer"}, "named": {"$ref": "#/components/schemas/B"}},
                    },
                    "Named": {
                        "type": "object",
                        "properties": {"b": {"$ref": "#/components/schemas/B/properties/named"}},
                    },
                }
            },
        }
    )
    assert "z: typing.Optional[int] = None" in schemas
    assert 'b: typing.Optional["B"] = None' in schemas


def test_a_reference_to_part_of_another_schema_that_contains_itself(generate):
    ref = {"$ref": "#/components/schemas/A/properties/children"}
    _, schemas = generate(
        {
            "paths": {},
            "components": {
                "schemas": {"A": {"type": "object", "properties": {"children": {"type": "array", "items": ref}}}}
            },
        }
    )
    assert "children: typing.Optional[list[list[typing.Any]]] = None" in schemas


def test_parameters_that_are_references(generate):
    client, _ = generate(
        {
            "paths": {
                "/a": {
                    "get": {
                        "operationId": "get_a",
                        "parameters": [
                            {"$ref": "#/components/parameters/Chain"},
                            {"$ref": "#/components/parameters/page~1size"},
                            {"$ref": "#/components/parameters/Missing"},
                        ],
                        "responses": RESPONSES,
                    }
                }
            },
            "components": {
                "parameters": {
                    "Chain": {"$ref": "#/components/parameters/Page"},
                    "Page": query("page", type="integer"),
                    "page/size": query("size", type="integer"),
                }
            },
        }
    )
    assert "page: int, size: int" in client
    assert "Missing" not in client


def test_a_parameter_with_a_media_type_and_no_schema(generate):
    parameter = {"name": "filter", "in": "query", "required": True, "content": {"application/json": {"schema": {}}}}
    client, _ = generate(
        {"paths": {"/a": {"get": {"operationId": "get_a", "parameters": [parameter], "responses": RESPONSES}}}}
    )
    assert "filter: str" in client or "filter_: str" in client


def test_responses_and_bodies_that_are_references(generate):
    ref = {"$ref": "#/components/schemas/A"}
    client, _ = generate(
        {
            "paths": {
                "/a": {
                    "post": {
                        "operationId": "post_a",
                        "requestBody": {"$ref": "#/components/requestBodies/A"},
                        "responses": {"200": {"$ref": "#/components/responses/A"}},
                    },
                    "get": {
                        "operationId": "get_a",
                        "responses": {"200": {"$ref": "#/components/responses/Missing"}},
                    },
                }
            },
            "components": {
                "requestBodies": {
                    "A": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/A"}}}}
                },
                "responses": {"A": body(ref)["200"]},
                "schemas": {"A": {"type": "object", "properties": {"id": {"type": "integer"}}}},
            },
        }
    )
    assert "def post_a(result: schemas.A, data: schemas.A) -> schemas.A:" in client
    assert "def get_a(result: None) -> None:" in client


def test_example_data_is_not_read_as_a_schema(generate):
    example = {"schema": {"type": ["string", "null"]}, "oneOf": [1], "discriminator": {"propertyName": "x"}}
    _, schemas = generate(
        {
            "paths": {},
            "components": {
                "schemas": {"A": {"type": "object", "default": example, "properties": {"id": {"default": example}}}}
            },
        }
    )
    assert repr(example).replace("'", '"') in schemas.replace("'", '"').replace("\n", "")


def test_a_component_can_have_any_schema_keyword_as_its_name(generate):
    _, schemas = generate(
        {
            "paths": {},
            "components": {
                "schemas": {
                    "properties": {"type": "object", "properties": {"type": {"type": ["string", "null"]}}},
                    "type": {"type": "object", "properties": {"items": {"$ref": "#/components/schemas/properties"}}},
                }
            },
        }
    )
    assert "class Properties(pydantic.BaseModel)" in schemas
    assert "type_: typing.Optional[str]" in schemas
    assert 'items: typing.Optional["Properties"]' in schemas


@pytest.mark.parametrize(
    "schema, expected",
    [
        ({"type": "null"}, "None"),
        ({"type": ["null"]}, "None"),
        ({"type": ["string", "null"]}, "typing.Optional[str]"),
        ({"type": ["string", "integer"]}, "str | int"),
        ({"type": ["string", "integer", "null"]}, "typing.Optional[str | int]"),
        ({"type": ["string", "null"], "format": "date"}, "typing.Optional[datetime.date]"),
        ({"type": "array", "items": True}, "list[typing.Any]"),
        ({"type": "string", "contentMediaType": "image/png"}, "bytes"),
        ({"type": "string", "contentMediaType": "image/png", "contentEncoding": "base64"}, "str"),
        ({"type": "string", "nullable": True}, "typing.Optional[str]"),
        ({"const": None}, "typing.Literal[None]"),
        ({"type": "made-up"}, "typing.Any"),
        ({"$ref": "#/components/schemas/Pet"}, '"Pet"'),
        ({"$ref": "#/components/schemas/Missing"}, "typing.Any"),
        ({"const": 1.5}, "typing.Any"),
        ({"const": {"a": 1}}, "typing.Any"),
        ({"$ref": "#/nowhere"}, "typing.Any"),
    ],
)
def test_types(schema, expected):
    assert python_type(schema) == expected


def test_true_and_false_as_properties(generate):
    _, schemas = generate(
        {
            "paths": {},
            "components": {
                "schemas": {
                    "A": {
                        "type": "object",
                        "required": ["x"],
                        "properties": {"x": True},
                        "additionalProperties": False,
                    },
                    "Map": {"type": "object", "additionalProperties": True},
                }
            },
        }
    )
    assert "x: typing.Any" in schemas
    assert "Map = dict[str, typing.Any]" in schemas


def test_the_mistakes_in_a_document_are_warnings(tmp_path):
    spec = tmp_path / "api.yaml"
    spec.write_text(
        """
openapi: 3.0.3
info: {title: API, version: 1.0}
paths:
  /a:
    get:
      operationId: get_a
      deprecated: 12
      responses: {200: {description: OK}}
"""
    )
    output_dir = tmp_path / "client"
    result = CliRunner().invoke(cli.cli_group, ["start-api", "-f", str(spec), "-o", str(output_dir)])
    assert result.exit_code == 0
    assert "Warning: #/paths/~1a/get/deprecated" in result.output.replace("\n", "")
    assert "def get_a(result: None) -> None:" in (output_dir / "client.py").read_text()


def test_a_file_that_is_not_an_openapi_document(tmp_path):
    spec = tmp_path / "api.yaml"
    spec.write_text("a: [")
    result = CliRunner().invoke(cli.cli_group, ["start-api", "-f", str(spec), "-o", str(tmp_path / "client")])
    assert "Can't read this document" in result.output
    assert not (tmp_path / "client").exists()


def test_a_union_with_a_name_that_is_not_ascii(generate):
    refs = [{"$ref": "#/components/schemas/Über"}, {"$ref": "#/components/schemas/Cat"}]
    _, schemas = generate(
        {
            "paths": {},
            "components": {"schemas": {"U": {"oneOf": refs}, "Über": {"type": "object"}, "Cat": {"type": "object"}}},
        }
    )
    assert "U = Über | Cat" in schemas


@pytest.mark.parametrize("version, expected", [("3.0.3", "id: typing.Optional[str]"), ("3.1.0", "id: str")])
def test_keywords_next_to_a_reference_in_all_of(generate, version, expected):
    base = {"type": "object", "properties": {"id": {"type": "string"}}}
    item = {"allOf": [{"$ref": "#/components/schemas/Base", "required": ["id"]}]}
    _, schemas = generate({"paths": {}, "components": {"schemas": {"Base": base, "Item": item}}}, version)
    assert expected in schemas[schemas.index("class Item") :]


@pytest.mark.parametrize("extra", [{"type": "array"}, {"oneOf": [{"type": "string"}]}, {"type": ["string", "integer"]}])
def test_a_component_that_is_a_reference_with_keywords(generate, extra):
    alias = {"$ref": "#/components/schemas/Tags", **extra}
    tags = {"type": "array", "items": {"type": "string"}}
    _, schemas = generate({"paths": {}, "components": {"schemas": {"Alias": alias, "Tags": tags}}})
    assert "\nAlias = Tags\n" in schemas
    assert schemas.index("class Tags") < schemas.index("Alias = Tags")


def test_order_with_apostrophes_in_an_enum(generate):
    members = [{"enum": ["don't know"]}, {"$ref": "#/components/schemas/Text"}, {"enum": ["won't say"]}]
    _, schemas = generate(
        {"paths": {}, "components": {"schemas": {"Answer": {"oneOf": members}, "Text": {"type": "string"}}}}
    )
    assert schemas.index("Text = str") < schemas.index("Answer = ")


def test_a_default_of_another_type_is_not_used(generate):
    properties = {
        "a": {"type": "boolean", "default": "no"},
        "b": {"type": "boolean", "default": False},
        "c": {"type": "number", "default": 1},
    }
    _, schemas = generate({"paths": {}, "components": {"schemas": {"A": {"type": "object", "properties": properties}}}})
    assert "a: typing.Optional[bool] = None" in schemas
    assert "b: bool = False" in schemas
    assert "c: float = 1" in schemas

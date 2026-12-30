"""With `--limits`, a generated client checks the limits in its document, such as `maxLength`."""

import decimal
import pathlib
import typing

import pydantic
import pytest
import yaml
from click.testing import CliRunner

from clientele import cli
from clientele.generators.shared import limits

SPEC = pathlib.Path(__file__).parents[2] / "e2e" / "specs" / "limits.yaml"


@pytest.fixture
def schemas(generate):
    return generate(yaml.safe_load(SPEC.read_text(encoding="utf-8")), limits=True).schemas


@pytest.mark.parametrize(
    "field,accepted,rejected",
    [
        ("name", "x" * 5, "x" * 6),
        ("nickname", None, "x" * 6),
        ("score", 10, 11),
        ("above", 1.1, 1),
        ("below", 2, 2.1),
        ("half", 1.5, 1.6),
        ("price", 0.5, 0.4),
        ("amount", decimal.Decimal("0.1"), decimal.Decimal("0.09")),
        ("amount", decimal.Decimal("1.15"), decimal.Decimal("1.155")),
        ("code", "ab", "a"),
        ("tags", ["a", "b", "c"], []),
        ("tags", ["a"], ["x" * 6]),
        ("either", 1, 0),
        ("quotes", '"text"', "other"),
    ],
)
def test_models_check_the_limits(schemas, field, accepted, rejected):
    values = {"name": "a", "score": 1}
    schemas.Limits(**{**values, field: accepted})
    with pytest.raises(pydantic.ValidationError):
        schemas.Limits(**{**values, field: rejected})


@pytest.mark.parametrize("amount", ["0.1", "0.3", "1.15", "70.07"])
def test_a_decimal_on_a_bound_or_a_multiple_is_accepted_from_json(schemas, amount):
    # A float can't hold 0.1 or 0.01 exactly, but a decimal that is exactly on the bound must pass
    limits = schemas.Limits.model_validate_json(f'{{"name": "a", "score": 1, "amount": {amount}}}')
    assert limits.amount == decimal.Decimal(amount)


def test_a_pattern_that_utf_8_can_not_hold_is_written_to_the_client(generate):
    # JSON allows a lone surrogate in a string, and the file of the client is UTF-8
    properties = {"text": {"type": "string", "pattern": "^a\ud800"}}
    document = {
        "openapi": "3.0.3",
        "info": {"title": "Surrogate", "version": "1"},
        "paths": {
            "/text": {
                "get": {
                    "operationId": "get_text",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Text"}}},
                        }
                    },
                }
            }
        },
        "components": {"schemas": {"Text": {"type": "object", "properties": properties}}},
    }
    model = generate(document, limits=True).schemas.Text
    limited_str = typing.get_args(model.model_fields["text"].annotation)[0]
    assert limited_str.__metadata__[0].metadata[0].pattern == "^a\ud800"
    with pytest.raises(pydantic.ValidationError):
        model(text="b")


def test_list_models_check_their_length(schemas):
    assert list(schemas.Codes(["ab", "cd"])) == ["ab", "cd"]
    for rejected in ([], ["ab", "cd", "ef"], ["a"]):
        with pytest.raises(pydantic.ValidationError):
            schemas.Codes(rejected)


def test_a_limit_that_pydantic_can_not_check_is_left_out(schemas):
    assert schemas.Limits(name="a", score=1, lookahead="anything").lookahead == "anything"


def test_fields_keep_the_names_of_field_arguments(schemas):
    assert {"pattern", "max_length"} <= set(schemas.Limits.model_fields)


@pytest.mark.parametrize("option,has_limits", [(None, False), ("--no-limits", False), ("--limits", True)])
def test_limits_are_optional(tmp_path, option, has_limits):
    options = [option] if option else []
    result = CliRunner().invoke(cli.cli_group, ["start-api", "-f", str(SPEC), "-o", str(tmp_path / "client"), *options])
    assert result.exit_code == 0, result.output

    for module in ("client.py", "schemas.py"):
        assert ("max_length=" in (tmp_path / "client" / module).read_text()) == has_limits
    # The command to generate the client again makes the same choice
    manifest = (tmp_path / "client" / "MANIFEST.md").read_text()
    assert [arg for arg in manifest.split() if arg.endswith("-limits") or arg == "--limits"] == options


@pytest.mark.parametrize("use_limits,function_name", [(False, "pydantic"), (True, "pydantic_")])
def test_only_a_client_with_limits_imports_pydantic(generate, use_limits, function_name):
    # Without `--limits`, the client is the same as in earlier versions, and a function can be named `pydantic`
    path = {"get": {"operationId": "pydantic", "responses": {"200": {"description": "OK"}}}}
    parameters = [{"name": "id", "in": "path", "required": True, "schema": {"type": "string", "maxLength": 3}}]
    document = {
        "openapi": "3.0.3",
        "info": {"title": "Names", "version": "1"},
        "paths": {"/items/{id}": {**path, "parameters": parameters}},
    }
    client = generate(document, limits=use_limits)
    assert ("import pydantic" in pathlib.Path(client.__file__).read_text()) == use_limits
    assert callable(getattr(client, function_name))
    assert (client.pydantic is pydantic) == use_limits


def test_limits_are_not_read_without_the_option(generate, monkeypatch):
    def fail(*args):
        raise AssertionError("the limits were read")

    monkeypatch.setattr(limits, "with_limits", fail)
    schemas = generate(yaml.safe_load(SPEC.read_text(encoding="utf-8"))).schemas
    assert schemas.Limits(name="x" * 6, score=11).score == 11


def test_a_stream_checks_the_limits_of_each_member_of_a_union(generate):
    item = {"anyOf": [{"type": "integer", "maximum": 5}, {"type": "integer", "minimum": 9}]}
    responses = {"200": {"description": "OK", "content": {"application/jsonl": {"itemSchema": item}}}}
    document = {
        "openapi": "3.2.0",
        "info": {"title": "Stream", "version": "1"},
        "paths": {"/numbers": {"get": {"operationId": "numbers", "responses": responses}}},
    }
    numbers = pydantic.TypeAdapter(generate(document, limits=True).schemas.NumbersItem)
    assert [numbers.validate_python(number) for number in (5, 9)] == [5, 9]
    with pytest.raises(pydantic.ValidationError):
        numbers.validate_python(7)

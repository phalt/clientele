import pydantic
import pytest

from clientele.generators import cicerone_compat
from clientele.generators.shared import limits, schemas, utils


@pytest.mark.parametrize(
    "schema,expected",
    [
        ({"type": "string", "minLength": 1, "maxLength": 5}, "Annotated[str, Field(min_length=1, max_length=5)]"),
        ({"type": "string", "pattern": "^a$"}, "Annotated[str, Field(pattern='^a$')]"),
        ({"type": "integer", "minimum": 0, "maximum": 4}, "Annotated[int, Field(ge=0, le=4)]"),
        ({"type": "integer", "minimum": 0.0}, "Annotated[int, Field(ge=0)]"),
        (
            {"type": "number", "exclusiveMinimum": 0.5, "multipleOf": 2},
            "Annotated[float, Field(gt=0.5, multiple_of=2)]",
        ),
        ({"type": "number", "format": "decimal", "maximum": 9}, "Annotated[decimal.Decimal, Field(le=9)]"),
        ({"type": "array", "items": {"type": "string"}, "maxItems": 3}, "Annotated[list[str], Field(max_length=3)]"),
        # Null has no limits
        ({"type": "string", "maxLength": 5, "nullable": True}, "typing.Optional[Annotated[str, Field(max_length=5)]]"),
        # OpenAPI 3.0 has booleans
        ({"type": "integer", "minimum": 1, "exclusiveMinimum": True}, "Annotated[int, Field(gt=1)]"),
        ({"type": "integer", "maximum": 1, "exclusiveMaximum": False}, "Annotated[int, Field(le=1)]"),
        ({"type": "integer", "exclusiveMaximum": True}, "int"),
        # Limits of the JSON value that say nothing about the Python value, or about another type
        ({"type": "string", "format": "uuid", "maxLength": 36}, "uuid.UUID"),
        ({"type": "string", "enum": ["a"], "maxLength": 1}, "typing.Literal['a']"),
        ({"type": "integer", "maxLength": 1}, "int"),
    ],
)
def test_types_have_the_limits_of_their_schema(schema, expected):
    expected = expected.replace("Annotated[", "typing.Annotated[").replace("Field(", "pydantic.Field(")
    assert utils.get_type(schema, use_limits=True) == expected


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "(?=a)b"},
        {"type": "string", "pattern": "("},
        {"type": "string", "maxLength": -1},
        {"type": "string", "maxLength": 1.5},
        {"type": "string", "maxLength": True},
        {"type": "string", "maxLength": "5"},
        {"type": "string", "maxLength": [5]},
        {"type": "string", "pattern": 5},
    ],
    ids=str,
)
def test_limits_that_pydantic_does_not_accept_are_left_out(schema):
    assert utils.get_type(schema, use_limits=True) == "str"


@pytest.mark.parametrize(
    "limit",
    [{"multipleOf": 0}, {"multipleOf": -1}, {"maximum": float("inf")}, {"minimum": float("nan")}, {"minimum": 10**400}],
    ids=["zero", "negative", "infinity", "nan", "too large"],
)
def test_numbers_that_pydantic_can_not_use_are_left_out(limit):
    assert utils.get_type({"type": "number", **limit}, use_limits=True) == "float"


def test_a_limit_that_is_left_out_gives_one_warning(capsys):
    limits._is_argument_accepted_by_pydantic.cache_clear()
    for _ in range(2):
        utils.get_type({"type": "string", "pattern": "(?!once)"}, use_limits=True)
    assert capsys.readouterr().out.count("Warning") == 1


@pytest.mark.parametrize("pattern", ["Name", '"Name"', "'Name'", "\\d\n", 'a"b\'c\\"', "\ud800", "é"])
def test_a_pattern_is_the_same_text_in_the_client(pattern):
    type_string = utils.get_type({"type": "string", "pattern": pattern}, use_limits=True)
    for convert in (str, utils.remove_forward_ref_quotes, utils.resolve_forward_refs_for_client):
        annotation = eval(convert(type_string), {"typing": __import__("typing"), "pydantic": pydantic})
        assert annotation.__metadata__[0].metadata[0].pattern == pattern


def test_each_of_several_types_gets_its_limits():
    schema = {"type": ["string", "integer", "null"], "maxLength": 5, "minimum": 1}
    assert utils.get_type(cicerone_compat.normalize_openapi_31_schema(schema), use_limits=True) == (
        "typing.Optional[typing.Annotated[str, pydantic.Field(max_length=5)]"
        " | typing.Annotated[int, pydantic.Field(ge=1)]]"
    )


def test_a_pattern_about_decimals_keeps_its_text_in_a_json_body():
    schema = {"type": "array", "items": {"type": "number", "format": "decimal"}, "maxItems": 1}
    assert schemas._json_type(
        {"anyOf": [schema, {"type": "string", "pattern": "^decimal.Decimal$"}]}, use_limits=True
    ) == (
        "typing.Annotated[list[DecimalNumber], pydantic.Field(max_length=1)]"
        " | typing.Annotated[str, pydantic.Field(pattern='^decimal.Decimal$')]"
    )
